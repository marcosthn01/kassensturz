"""Understanding receipt and invoice mails (sender, subject, amounts, kind).

The IMAP connector that fetched these mails is gone (security-model §3.1: an app password always
opens the whole mailbox). Receipts already stored stay in the `emails` table and are still matched
to bookings; these helpers are kept for them and for a possible later, separately decided source.
Nothing here touches the network.
"""

from __future__ import annotations

import email
import html
import re

from .text import fold, parse_amount, squash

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


def html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</td>|</li>|</h\d>", "\n", markup)
    markup = re.sub(r"(?s)<[^>]+>", " ", markup)
    text = html.unescape(markup)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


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
