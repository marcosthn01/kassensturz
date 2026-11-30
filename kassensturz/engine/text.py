"""Text, money and date helpers shared by importers and the analysis engine."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Optional

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})
_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def squash(text: Optional[str]) -> str:
    """Collapse all whitespace runs and trim."""
    return _WS.sub(" ", text or "").strip()


def fold(text: Optional[str]) -> str:
    """Lowercase ASCII form for matching: umlauts transliterated, accents removed."""
    text = (text or "").translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _WS.sub(" ", text.lower()).strip()


def alnum_key(text: Optional[str]) -> str:
    """Only letters and digits of the folded text, used for keys and fuzzy comparison."""
    return _NON_ALNUM.sub("", fold(text))


def normalize_iban(iban: Optional[str]) -> str:
    return re.sub(r"\s+", "", iban or "").upper()


_AMOUNT = re.compile(r"[-+]?\(?\s*\d[\d.,'\s  ]*\)?\s*-?")


def parse_amount(text: object) -> Optional[int]:
    """Parse a money string into cents.

    Handles German ("1.234,56", "12,34-") and English ("1,234.56") notation, currency
    symbols and codes, a leading or trailing sign and accounting parentheses.
    """
    if text is None:
        return None
    if isinstance(text, bool):
        return None
    if isinstance(text, int):
        return text * 100
    if isinstance(text, float):
        return int(round(text * 100))
    raw = str(text).strip()
    if not raw:
        return None
    cleaned = re.sub(r"(?i)eur|€|\$|usd|chf|gbp|£", "", raw).strip()
    cleaned = cleaned.replace("−", "-").replace("–", "-")
    match = _AMOUNT.search(cleaned)
    if not match:
        return None
    token = match.group(0).strip()
    negative = token.startswith("-") or token.endswith("-") or (token.startswith("(") and token.endswith(")"))
    digits = re.sub(r"[^\d.,]", "", token)
    if not digits or not re.search(r"\d", digits):
        return None
    last_comma, last_dot = digits.rfind(","), digits.rfind(".")
    if last_comma >= 0 and last_dot >= 0:
        # Both present: the one further right separates the decimals.
        decimal_sep = "," if last_comma > last_dot else "."
    elif last_comma >= 0 or last_dot >= 0:
        # Only one kind: it is a decimal separator when it occurs once with one or two digits
        # after it ("12,5", "12.34"); otherwise it groups thousands ("1.234", "1,234,567").
        sep = "," if last_comma >= 0 else "."
        tail = digits[digits.rfind(sep) + 1 :]
        decimal_sep = sep if digits.count(sep) == 1 and len(tail) in (1, 2) else ""
    else:
        decimal_sep = ""
    if decimal_sep:
        whole, _, frac = digits.rpartition(decimal_sep)
    else:
        whole, frac = digits, ""
    whole = re.sub(r"[.,]", "", whole) or "0"
    frac = (re.sub(r"[.,]", "", frac) + "00")[:2]
    cents = int(whole) * 100 + int(frac)
    return -cents if negative else cents


_DATE_PATTERNS = [
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})"), "ymd"),
    (re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})"), "dmy"),
    (re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2})(?!\d)"), "dmy2"),
    (re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})"), "dmy"),
    (re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2})(?!\d)"), "dmy2"),
    (re.compile(r"^(\d{4})(\d{2})(\d{2})$"), "ymd"),
]


def parse_date(text: object) -> Optional[str]:
    """Parse a date in the formats banks use into an ISO string, or None."""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.date().isoformat()
    if isinstance(text, date):
        return text.isoformat()
    raw = str(text).strip()
    for pattern, order in _DATE_PATTERNS:
        match = pattern.match(raw)
        if not match:
            continue
        a, b, c = (int(g) for g in match.groups())
        if order == "ymd":
            year, month, day = a, b, c
        elif order == "dmy":
            day, month, year = a, b, c
        else:
            day, month, year = a, b, 2000 + c
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def to_date(value: str) -> date:
    return date.fromisoformat(value[:10])


def format_eur(cents: Optional[int], *, sign: bool = False) -> str:
    """German money format: 1.234,56 €."""
    if cents is None:
        return "–"
    negative = cents < 0
    whole, frac = divmod(abs(int(cents)), 100)
    grouped = f"{whole:,}".replace(",", ".")
    prefix = "-" if negative else ("+" if sign and cents > 0 else "")
    return f"{prefix}{grouped},{frac:02d} €"


def format_date_de(value: str) -> str:
    d = to_date(value)
    return f"{d.day}.{d.month}.{d.year}"


def month_key(value: str) -> str:
    return value[:7]


def add_months(d: date, months: int) -> date:
    """Shift by whole months, clamping the day to the target month's length."""
    index = d.year * 12 + (d.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(d.day, days_in_month(year, month)))


def days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - timedelta(days=1)).day


def month_bounds(month: str) -> tuple[date, date]:
    """First and last day of a YYYY-MM month."""
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, 1), date(year, mon, days_in_month(year, mon))


def next_business_day(d: date) -> date:
    """Banks execute weekend bookings on the following Monday."""
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d
