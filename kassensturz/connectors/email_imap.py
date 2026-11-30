"""Receipts and invoices from the mailbox (IMAP).

Kassensturz looks only at mails that look like a receipt, an invoice, a PayPal payment or a
price change. It keeps sender, subject, date, a short excerpt and the amounts, never the
whole mail, and links each receipt to the matching booking. Mails stay unread and unchanged.
"""

from __future__ import annotations

import email
import html
import imaplib
import json
import re
import ssl
from datetime import date, datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from typing import Optional

import certifi

from ..db import utcnow
from ..engine.text import fold, parse_amount, squash
from .base import Connector, Field

PRESETS = {
    "yahoo": ("Yahoo", "imap.mail.yahoo.com"),
    "gmail": ("Gmail", "imap.gmail.com"),
    "gmx": ("GMX", "imap.gmx.net"),
    "webde": ("WEB.DE", "imap.web.de"),
    "icloud": ("iCloud", "imap.mail.me.com"),
    "outlook": ("Outlook / Hotmail", "outlook.office365.com"),
    "tonline": ("T-Online", "secureimap.t-online.de"),
    "posteo": ("Posteo", "posteo.de"),
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

SUBJECT_HINT = re.compile(
    r"rechnung|bestell|beleg|quittung|kaufbestaetigung|zahlung|abbuchung|lastschrift|buchungsbestaetigung|"
    r"receipt|invoice|your order|payment|preis|beitrag|kuendig|vertrag|abo\b|abonnement|mitgliedschaft|subscription|"
    r"ticket|fahrkarte|gutschrift|erstattung|refund"
)
KNOWN_SENDERS = re.compile(
    r"paypal|amazon|apple|google|zalando|ebay|otto|booking|airbnb|lieferando|uber|bolt|netflix|spotify|bahn|flixbus|"
    r"ryanair|lufthansa|eurowings|mediamarkt|saturn|ikea|dm\.de|rossmann|klarna|aboutyou|hm\.com|decathlon|thalia|"
    r"wolt|deliveroo|steam|playstation|microsoft|adobe|disney|dazn|audible|getyourguide|eventim|swm|stadtwerke|telekom|"
    r"vodafone|o2|congstar|1und1|check24|verivox|huk|allianz|getsafe"
)
PRICE_CHANGE = re.compile(r"preiserhoehung|preisanpassung|preisaenderung|neue preise|beitragsanpassung|beitragserhoehung|price (increase|change)")
CANCELLATION = re.compile(r"kuendigungsbestaetigung|kuendigung (bestaetigt|eingegangen|erhalten)|bestaetigung (deiner|ihrer) kuendigung")
PAYPAL_TO = re.compile(r"(?:Zahlung an|bezahlt an|an|sent a payment to|payment to)\s+(.{2,60}?)\s+(?:gesendet|geschickt|sent)\b", re.I)
AMOUNT_NEAR = re.compile(
    r"(gesamtbetrag|gesamtsumme|endbetrag|rechnungsbetrag|zahlungsbetrag|zu zahlen|bestellwert|gesamtpreis|summe|total|"
    r"betrag|gesamt|amount|you sent|sie haben)[^0-9\n]{0,40}?((?:€|eur)\s*)?(\d{1,3}(?:[.\s]\d{3})*,\d{2}|\d+[.,]\d{2})(\s*(?:€|eur))?",
    re.I,
)
ANY_EUR = re.compile(r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:€|EUR)|(?:€|EUR)\s*(\d{1,3}(?:\.\d{3})*,\d{2})")


def _decode(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return squash(str(make_header(decode_header(value))))
    except Exception:
        return squash(value)


def html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</td>|</li>|</h\d>", "\n", markup)
    markup = re.sub(r"(?s)<[^>]+>", " ", markup)
    text = html.unescape(markup)
    return re.sub(r"[ \t ]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def message_text(message: email.message.Message) -> str:
    plain, rich = [], []
    for part in message.walk():
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        content_type = part.get_content_type()
        if content_type not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, AssertionError):
            continue
        (plain if content_type == "text/plain" else rich).append(text)
    if plain and sum(len(p.strip()) for p in plain) > 40:
        return "\n".join(plain)
    return "\n".join(html_to_text(r) for r in rich) or "\n".join(plain)


def extract_amounts(text: str) -> list[int]:
    """Money amounts in the mail, the ones next to words like "Gesamtbetrag" first."""
    found: list[int] = []
    for match in AMOUNT_NEAR.finditer(text):
        cents = parse_amount(match.group(3))
        if cents and 0 < cents < 10_000_000 and cents not in found:
            found.append(cents)
    for match in ANY_EUR.finditer(text):
        cents = parse_amount(match.group(1) or match.group(2))
        if cents and 0 < cents < 10_000_000 and cents not in found:
            found.append(cents)
    return found[:6]


def classify(sender_name: str, sender_addr: str, subject: str, text: str) -> dict:
    folded_subject = fold(subject)
    folded_start = fold(text[:3000])
    if PRICE_CHANGE.search(folded_subject) or (PRICE_CHANGE.search(folded_start) and "preis" in folded_subject):
        kind = "price_change"
    elif CANCELLATION.search(folded_subject):
        kind = "cancellation"
    elif "paypal" in sender_addr.lower():
        kind = "paypal"
    elif re.search(r"rechnung|invoice", folded_subject):
        kind = "invoice"
    else:
        kind = "receipt"
    hint = None
    if kind == "paypal":
        for source in (subject, text[:2000]):
            match = PAYPAL_TO.search(source)
            if match:
                hint = squash(match.group(1)).strip(" .,:;\"'")
                break
    else:
        hint = re.sub(r"(?i)\b(service|team|kundenservice|no-?reply|noreply|info|newsletter|shop|online)\b", "", sender_name).strip(" -|:") or None
    amounts = [] if kind in ("price_change", "cancellation") else extract_amounts(subject + "\n" + text)
    return {"kind": kind, "merchant_hint": hint[:60] if hint else None, "amounts": amounts}


def is_candidate(sender_addr: str, subject: str) -> bool:
    return bool(SUBJECT_HINT.search(fold(subject)) or KNOWN_SENDERS.search(sender_addr.lower()))


class IMAPConnector(Connector):
    type = "imap"
    label = "E-Mail-Belege"
    institution = "E-Mail"
    description = (
        "Liest Kaufbelege, Rechnungen, PayPal-Zahlungen und Preisänderungen aus deinem Postfach und hängt sie an die "
        "passende Buchung. Bei PayPal-Zahlungen steht dann der echte Händler statt „PayPal“. Mails bleiben ungelesen."
    )
    fields = [
        Field("provider", "Anbieter", type="select", default="yahoo",
              options=[{"value": key, "label": label} for key, (label, _host) in PRESETS.items()] + [{"value": "custom", "label": "Anderer"}]),
        Field("user", "E-Mail-Adresse"),
        Field("password", "App-Passwort", type="password", secret=True,
              help="Bei Yahoo und Gmail ein App-Passwort, nicht das normale Passwort (Konto → Sicherheit → App-Passwort erstellen)."),
        Field("host", "IMAP-Server", required=False, advanced=True, help="Nur bei „Anderer“ nötig."),
        Field("folders", "Ordner", default="INBOX", advanced=True, help="Mehrere mit Komma trennen."),
        Field("days", "Zeitraum beim ersten Abruf (Tage)", type="number", default=180, advanced=True),
    ]
    auto_hours = 3
    secret_bound_fields = ("provider", "host", "user")

    @classmethod
    def validate(cls, config: dict) -> None:
        host = (config.get("host") or "").strip()
        if host and not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise ValueError("Bitte nur den Servernamen angeben, z. B. imap.example.de.")

    def _host(self) -> str:
        provider = self.config.get("provider") or "yahoo"
        if provider in PRESETS:
            return PRESETS[provider][1]
        if not self.config.get("host"):
            raise ValueError("Bitte den IMAP-Server angeben.")
        return self.config["host"]

    def sync(self) -> dict:
        context = ssl.create_default_context(cafile=certifi.where())
        folders = [f.strip() for f in (self.config.get("folders") or "INBOX").split(",") if f.strip()]
        first_days = int(self.config.get("days") or 180)
        state_folders = self.state.setdefault("folders", {})
        stored = 0
        scanned = 0
        with imaplib.IMAP4_SSL(self._host(), 993, ssl_context=context, timeout=60) as imap:
            try:
                imap.login(self.config["user"], self.secrets["password"])
            except imaplib.IMAP4.error as exc:
                raise ValueError("Anmeldung am Postfach fehlgeschlagen. Stimmt das App-Passwort?") from exc
            for folder in folders:
                self.job.check()
                status, _ = imap.select(f'"{folder}"', readonly=True)
                if status != "OK":
                    self.job.say(f"Ordner {folder} nicht gefunden.")
                    continue
                validity = (imap.response("UIDVALIDITY")[1] or [b"0"])[0]
                validity = validity.decode() if isinstance(validity, bytes) else str(validity)
                info = state_folders.get(folder, {})
                last_uid = int(info.get("last_uid", 0)) if info.get("validity") == validity else 0
                if last_uid:
                    status, data = imap.uid("SEARCH", None, f"UID {last_uid + 1}:*")
                else:
                    since = date.today() - timedelta(days=first_days)
                    status, data = imap.uid("SEARCH", None, f"SINCE {since.day:02d}-{MONTHS[since.month - 1]}-{since.year}")
                uids = [int(x) for x in (data[0] or b"").split() if int(x) > last_uid] if status == "OK" else []
                self.job.say(f"{folder}: {len(uids)} neue Mails")
                for start in range(0, len(uids), 150):
                    self.job.check()
                    batch = uids[start:start + 150]
                    status, rows = imap.uid("FETCH", ",".join(map(str, batch)),
                                            "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
                    if status != "OK":
                        continue
                    candidates = []
                    for row in rows:
                        if not isinstance(row, tuple):
                            continue
                        meta = row[0].decode(errors="replace")
                        uid_match = re.search(r"UID (\d+)", meta)
                        size_match = re.search(r"RFC822\.SIZE (\d+)", meta)
                        headers = email.message_from_bytes(row[1])
                        sender_name, sender_addr = parseaddr(_decode(headers.get("From")))
                        subject = _decode(headers.get("Subject"))
                        scanned += 1
                        if uid_match and is_candidate(sender_addr, subject):
                            candidates.append((int(uid_match.group(1)), int(size_match.group(1)) if size_match else 0))
                    for uid, size in candidates:
                        stored += self._store_message(imap, uid, size)
                if uids:
                    state_folders[folder] = {"validity": validity, "last_uid": max(uids)}
        return {"mails_geprueft": scanned, "belege_neu": stored}

    def _store_message(self, imap: imaplib.IMAP4_SSL, uid: int, size: int) -> int:
        part = "BODY.PEEK[]" if size < 1_500_000 else "BODY.PEEK[HEADER]"
        status, rows = imap.uid("FETCH", str(uid), f"({part})")
        if status != "OK" or not rows or not isinstance(rows[0], tuple):
            return 0
        message = email.message_from_bytes(rows[0][1])
        message_id = (message.get("Message-ID") or f"<uid-{uid}@{self.config.get('user')}>").strip()
        if self.db.scalar("SELECT 1 FROM emails WHERE message_id=?", (message_id,)):
            return 0
        sender_name, sender_addr = parseaddr(_decode(message.get("From")))
        subject = _decode(message.get("Subject"))
        try:
            sent = parsedate_to_datetime(message.get("Date")).astimezone()
        except (TypeError, ValueError):
            sent = datetime.now()
        text = message_text(message) if part == "BODY.PEEK[]" else ""
        info = classify(sender_name, sender_addr, subject, text)
        if info["kind"] in ("receipt", "invoice", "paypal") and not info["amounts"]:
            return 0
        self.db.execute(
            """INSERT OR IGNORE INTO emails(connection_id, message_id, date, sender_name, sender_addr, subject, snippet, amounts,
                                            merchant_hint, kind, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (self.ctx.connection["id"], message_id, sent.date().isoformat(), sender_name[:100], sender_addr[:200], subject[:300],
             squash(text)[:280], json.dumps(info["amounts"]), info["merchant_hint"], info["kind"], utcnow()),
        )
        return 1
