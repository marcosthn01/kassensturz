"""Pure parsing: one raw receipt mail → the few facts Kassensturz needs (build-plan §4.4).

What leaves this module, and so the spool, is only: an opaque id (a hash of the Message-ID), the date,
the sender's domain, a merchant name from our own sender list, the kind, the amounts (the total first),
an order number, the subject (one line, at most 120 characters) and, for PayPal, the payee named in the
mail. Never the address, the display name or the body. Nothing here touches the network, the disk, the
database or the vault; the text helpers are the server's own pure ones (kassensturz/engine).

Spoofed mail: anyone can write "From: …@amazon.de". A mail counts only when the topmost
Authentication-Results header, the one Yahoo's own server added on arrival, reports DKIM or DMARC
"pass" for the sender's domain (security-model §3.24).
"""

from __future__ import annotations

import email
import email.errors
import email.header
import email.policy
import email.utils
import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.message import Message
from typing import Optional, Union

from kassensturz.engine import receipts
from kassensturz.engine.text import fold, subject_text

from . import senders as sender_list

SUBJECT_MAX = 120
MAX_NESTING = 50  # multipart parts; a deeper mail is skipped before parsing (Python's parser recurses per level)
MULTIPART = re.compile(rb"(?i)content-type:\s*multipart/")
HINT_MAX = 60
TEXT_MAX = 200_000
KINDS = ("receipt", "invoice", "paypal", "price_change")
PAYING_KINDS = ("receipt", "invoice", "paypal")
YAHOO_AUTHSERV = re.compile(r"(?:^|\.)yahoo\.com\Z")
# Words a receipt's subject carries (German and English). Marketing mail from the same shops does not.
RECEIPT_SUBJECT = re.compile(
    r"rechnung|bestell|beleg|quittung|kaufbestaetigung|zahlung|abbuchung|buchung|receipt|invoice|\border\b|"
    r"payment|purchase|ticket|fahrkarte|\bfahrt\b|\btrip\b|\bride\b|gekauft|\bkauf\b|abonnement|subscription|"
    r"mitgliedschaft|gutschrift|erstattung|refund|lieferung|versand|zahlungsbestaetigung"
)
ORDER_LABELLED = re.compile(
    r"(?i)(?:bestell(?:ungs)?(?:-?\s?nummer|-?\s?nr\.?)|auftrags(?:-?\s?nummer|-?\s?nr\.?)|rechnungs(?:-?\s?nummer|-?\s?nr\.?)|"
    r"buchungs(?:-?\s?nummer|-?\s?nr\.?|code)|transaktions(?:code|nummer|-id)|order\s+(?:number|no\.?|id)|"
    r"transaction\s+id|invoice\s+(?:number|no\.?)|order\s*#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9/-]{3,39})"
)
ORDER_AMAZON = re.compile(r"\b(\d{3}-\d{7}-\d{7})\b")
ORDER_CLEAN = re.compile(r"[A-Za-z0-9/-]{4,40}\Z")
DKIM_PASS = re.compile(r"\bdkim\s*=\s*pass\b([^;]*)")
DMARC_PASS = re.compile(r"\bdmarc\s*=\s*pass\b([^;]*)")
PROP = re.compile(r"\b(header\.d|header\.i|header\.from)\s*=\s*([^\s;]+)")
COMMENT = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class Receipt:
    id: str
    date: str
    sender_domain: str
    merchant: str
    merchant_hint: Optional[str]
    kind: str
    amounts: tuple
    order_number: Optional[str]
    subject: str

    @property
    def total_cents(self) -> Optional[int]:
        return self.amounts[0] if self.amounts else None


@dataclass(frozen=True)
class Skipped:
    """Why a mail was not turned into a receipt. Only this code is counted, nothing of the mail."""

    reason: str  # sender | other_sender | unverified | not_receipt


def header_text(message: Message, name: str) -> str:
    """A header as text (MIME encoded words decoded), or ''."""
    value = message.get(name)
    if value is None:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(str(value))))
    except (UnicodeError, LookupError, ValueError, email.errors.HeaderParseError):
        return str(value)


def one_line(text: str, limit: int) -> str:
    """One line, no control, invisible or direction-changing characters, at most ``limit`` characters."""
    return subject_text(text, limit)


# Raw From/Subject headers beyond these limits are never decoded (security-model: hostile input stays cheap).
MAX_HEADER_CHARS = 2048
MAX_ENCODED_WORDS = 20
ENCODED_WORD = re.compile(r"=\?[^?\s]{1,40}\?[bBqQ]\?")


def sender_address(message: Message) -> Optional[str]:
    """The one sender address, lower-case; None for no or several From headers or addresses."""
    values = message.get_all("From") or []
    if len(values) != 1:
        return None
    try:
        pairs = email.utils.getaddresses([header_text(message, "From")])
    except (ValueError, TypeError):
        return None
    addresses = [addr.strip().lower() for _name, addr in pairs if addr and "@" in addr]
    if len(addresses) != 1:
        return None
    return addresses[0]


def address_domain(address: str) -> Optional[str]:
    domain = address.rsplit("@", 1)[1].strip().strip("<>").rstrip(".") if "@" in address else ""
    return domain if sender_list.DOMAIN.fullmatch(domain) else None


def _aligned(domain: str, other: str) -> bool:
    other = other.strip().strip("<>").lower().rstrip(".")
    if other.startswith("@"):
        other = other[1:]
    if "@" in other:
        other = other.rsplit("@", 1)[1]
    if not other or not sender_list.DOMAIN.fullmatch(other):
        return False
    return domain == other or domain.endswith("." + other) or other.endswith("." + domain)


def authenticated(message: Message, domain: str) -> bool:
    """True when Yahoo's own Authentication-Results header (the topmost one) reports DKIM or DMARC "pass"
    for ``domain`` (relaxed alignment: the same domain or a parent or child of it)."""
    values = message.get_all("Authentication-Results") or []
    if not values:
        return False
    text = " ".join(str(values[0]).split()).lower()
    while COMMENT.search(text):
        text = COMMENT.sub(" ", text)
    authserv, _, results = text.partition(";")
    server = authserv.strip().split(" ")[0].rstrip(".") if authserv.strip() else ""
    if not YAHOO_AUTHSERV.search(server):
        return False
    for result in results.split(";"):
        result = result.strip()
        for pattern, keys in ((DMARC_PASS, ("header.from",)), (DKIM_PASS, ("header.d", "header.i"))):
            found = pattern.search(result)
            if not found:
                continue
            for key, value in PROP.findall(found.group(1)):
                if key in keys and _aligned(domain, value):
                    return True
    return False


def message_id(message: Message, fallback: str) -> str:
    """An opaque, stable id: a hash of the Message-ID (or of the fallback when there is none)."""
    raw = " ".join(str(message.get("Message-ID") or "").split())[:998]
    seed = ("mid:" + raw) if raw else ("uid:" + fallback)
    return hashlib.sha256(("kassensturz-yahoo\n" + seed).encode("utf-8", "replace")).hexdigest()[:32]


def mail_date(message: Message, today: date) -> date:
    """The mail's own date in local time; today for a missing, broken or future date."""
    try:
        moment = email.utils.parsedate_to_datetime(header_text(message, "Date"))
    except (TypeError, ValueError, IndexError, OverflowError):
        return today
    if moment is None:
        return today
    try:
        day = (moment.astimezone() if moment.tzinfo else moment).date()
    except (ValueError, OverflowError, OSError):
        return today
    return today if day > today + timedelta(days=1) else day


def order_number(subject: str, text: str) -> Optional[str]:
    for source in (subject, text[:20_000]):
        for pattern in (ORDER_AMAZON, ORDER_LABELLED):
            for found in pattern.finditer(source):
                value = found.group(1).strip("-/")
                if ORDER_CLEAN.fullmatch(value) and any(ch.isdigit() for ch in value):
                    return value
    return None


def oversized_header(message: Message) -> bool:
    """A From or Subject header longer than 2 KB or with more than 20 encoded words: no receipt has one, and
    decoding it costs time (a hostile mail). Checked on the raw header, before any MIME decoding."""
    for name in ("From", "Subject"):
        for value in message.get_all(name) or []:
            text = str(value)
            if len(text) > MAX_HEADER_CHARS or len(ENCODED_WORD.findall(text, 0, MAX_HEADER_CHARS + 1)) > MAX_ENCODED_WORDS:
                return True
    return False


def parse_message(raw: bytes, senders: tuple, *, today: Optional[date] = None, fallback_id: str = "") -> Union[Receipt, Skipped]:
    """One raw mail (bytes as Yahoo sent them) → a :class:`Receipt`, or :class:`Skipped` with the reason."""
    today = today or datetime.now().date()
    if len(MULTIPART.findall(raw)) > MAX_NESTING:
        return Skipped("not_receipt")  # nested deeper than any receipt: never handed to the MIME parser
    message = email.message_from_bytes(raw, policy=email.policy.compat32)
    if oversized_header(message):
        return Skipped("sender")
    address = sender_address(message)
    domain = address_domain(address) if address else None
    if domain is None:
        return Skipped("sender")
    sender = sender_list.match(domain, senders)
    if sender is None:
        return Skipped("other_sender")
    if not authenticated(message, domain):
        return Skipped("unverified")
    subject = one_line(header_text(message, "Subject"), SUBJECT_MAX)
    if receipts.member_message(address, subject):
        return Skipped("not_receipt")  # a member-to-member or guest-host message, not a receipt
    text = receipts.message_text(message)[:TEXT_MAX]
    info = receipts.classify(sender.label, domain, subject, text)
    kind = info["kind"]
    if kind not in KINDS:
        return Skipped("not_receipt")
    amounts = tuple(a for a in info["amounts"] if isinstance(a, int) and 0 < a < 10_000_000)[:6]
    if kind in PAYING_KINDS and (not amounts or not RECEIPT_SUBJECT.search(fold(subject))):
        return Skipped("not_receipt")
    if kind == "price_change":
        amounts = ()
    hint = one_line(info["merchant_hint"] or "", HINT_MAX) or None
    return Receipt(
        id=message_id(message, fallback_id),
        date=mail_date(message, today).isoformat(),
        sender_domain=domain,
        merchant=sender.label,
        merchant_hint=hint,
        kind=kind,
        amounts=amounts,
        order_number=order_number(subject, text) if kind != "price_change" else None,
        subject=subject,
    )


def record(receipt: Receipt, fetched_at: str) -> dict:
    """The spool file's content (kassensturz/mail_import.py validates exactly these keys)."""
    return {
        "format": "kassensturz-beleg",
        "version": 1,
        "id": receipt.id,
        "date": receipt.date,
        "sender_domain": receipt.sender_domain,
        "merchant": receipt.merchant,
        "merchant_hint": receipt.merchant_hint,
        "kind": receipt.kind,
        "amounts": list(receipt.amounts),
        "total_cents": receipt.total_cents,
        "order_number": receipt.order_number,
        "subject": receipt.subject,
        "fetched_at": fetched_at,
    }
