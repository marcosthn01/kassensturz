"""Text, money and date helpers shared by importers and the analysis engine."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from datetime import date, datetime, timedelta
from typing import Any, Optional

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})
_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


# Bidi and direction marks (U+202A–U+202E, U+2066–U+2069, U+200E, U+200F, U+061C): the same pattern as
# update_scan.BIDI (which must stay importable on its own). Built from code points so this file stays free of them.
BIDI = re.compile("[" + "".join(map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C))) + "]")


def strip_bidi(text: Optional[str]) -> str:
    """Bank and third-party text without direction-changing characters (a name must read as it is stored)."""
    return BIDI.sub("", text) if text else (text or "")


def squash(text: Optional[str]) -> str:
    """Collapse all whitespace runs and trim."""
    return _WS.sub(" ", text or "").strip()


def fold(text: Optional[str]) -> str:
    """Lowercase ASCII form for matching: umlauts transliterated, accents removed."""
    if not text:
        return ""
    if text.isascii():
        return _WS.sub(" ", text.lower()).strip()  # the same result, without the Unicode work
    text = text.translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _WS.sub(" ", text.lower()).strip()


def search_fold(text: Optional[str]) -> str:
    """`fold` for the search (SW-07): the „…“ of a masked IBAN („DE…2051“) stays one character."""
    if not text or text.isascii():
        return fold(text)
    return fold(text.replace("\u2026", "\ue000")).replace("\ue000", "\u2026")


def alnum_key(text: Optional[str]) -> str:
    """Only letters and digits of the folded text, used for keys and fuzzy comparison."""
    return _NON_ALNUM.sub("", fold(text))


def drop_invisible(text: str) -> str:
    """The text without invisible format characters (Unicode category Cf: U+200B, U+2060, U+FEFF, U+00AD, direction
    marks …), which would otherwise split an IBAN or a number without being seen (SEC4-02, SEC4-06)."""
    if text.isascii():
        return text
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def normalize_iban(iban: Optional[str]) -> str:
    """An IBAN without spaces and invisible format characters, upper case."""
    return re.sub(r"\s+", "", drop_invisible(iban or "")).upper()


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


MINUS = "−"  # the real minus sign, as web/lib/format.js writes amounts


def format_eur(cents: Optional[int], *, sign: bool = False) -> str:
    """German money format: 1.234,56 € (negative: −1.234,56 € with the real minus sign U+2212)."""
    if cents is None:
        return "–"
    negative = cents < 0
    whole, frac = divmod(abs(int(cents)), 100)
    grouped = f"{whole:,}".replace(",", ".")
    prefix = MINUS if negative else ("+" if sign and cents > 0 else "")
    return f"{prefix}{grouped},{frac:02d} €"


def format_eur_whole(cents: Optional[int]) -> str:
    """Whole euros for sentences and titles: 1.991 € (rounded half away from zero; negative with U+2212)."""
    if cents is None:
        return "–"
    whole = (abs(int(cents)) + 50) // 100
    return f"{MINUS if cents < 0 and whole else ''}{whole:,} €".replace(",", ".")


_SEARCH_AMOUNT = re.compile(r"[-+]?(\d{1,3}(\.\d{3})+|\d+)([.,]\d{1,2})?")


def search_amount(term: str) -> Optional[tuple[int, bool]]:
    """An amount typed into the search: (cents, whole) or None. Accepts „1.234,56“, „−12,49“, „-12,49“, „12,49 €“,
    „12.49“; `whole` is True for a plain whole number without sign or separators („2051“ may also be IBAN digits)."""
    cleaned = re.sub(r"(?i)\s*(eur|€)\s*$", "", (term or "").strip()).replace(MINUS, "-").replace("–", "-")
    cleaned = cleaned.replace(" ", "")
    if not cleaned or not _SEARCH_AMOUNT.fullmatch(cleaned):
        return None
    cents = parse_amount(cleaned)
    if cents is None:
        return None
    return cents, cleaned.isdigit()


def format_date_de(value: str) -> str:
    d = to_date(value)
    return d.strftime("%d.%m.%Y")


MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember"]
# The short month names of Intl.DateTimeFormat("de-DE", {month: "short"}).
MONTHS_SHORT_DE = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sept.", "Okt.", "Nov.", "Dez."]


def format_day_de(value: Any, today: Optional[date] = None) -> str:
    """A day as the app writes it in sentences: '2026-12-13' -> '13. Dez.' (the year only when it is not
    today's year: '13. Dez. 2027'). Never relative ('morgen'): texts with it are stored and would go stale.
    The cancellation letter keeps format_date_de ('13.12.2026')."""
    d = value if isinstance(value, date) and not isinstance(value, datetime) else to_date(str(value))
    text = f"{d.day}. {MONTHS_SHORT_DE[d.month - 1]}"
    return text if d.year == (today or date.today()).year else f"{text} {d.year}"


def format_moment_de(moment: datetime, today: Optional[date] = None) -> str:
    """A local time as the app writes it: '1. Dez., 9:12 Uhr' (the year only when it is not today's year)."""
    local = moment.astimezone() if moment.tzinfo else moment
    return f"{format_day_de(local.date(), today)}, {local.hour}:{local.minute:02d} Uhr"


def month_name_de(month: str) -> str:
    """'2026-11' -> 'November'."""
    return MONTHS_DE[int(month[5:7]) - 1]


def month_short_de(month: str) -> str:
    """'2026-11' -> 'Nov.'."""
    return MONTHS_SHORT_DE[int(month[5:7]) - 1]


def mask_iban(iban: Optional[str]) -> Optional[str]:
    """An IBAN as the app may show it (security-model §3.23): country code and last four, 'DE…1234'."""
    text = normalize_iban(iban)
    if not text:
        return None
    if len(text) < 8:
        return "…" + text[-2:]
    return f"{text[:2]}…{text[-4:]}"


# Something that looks like an IBAN inside a text (any letter case, with or without the usual spaces).
_IBAN_IN_TEXT = re.compile(r"(?i)\b([a-z]{2})\d{2}(?: ?[a-z0-9]{4}){2,7}(?: ?[a-z0-9]{1,3})?\b")


def mask_ibans_in_text(text: Optional[str]) -> str:
    """Every IBAN-like run in a text masked like `mask_iban` ('DE…1234'); the rest unchanged."""
    return _IBAN_IN_TEXT.sub(lambda m: f"{m.group(1).upper()}…{m.group(0).replace(' ', '')[-4:].upper()}", text or "")


ACCOUNT_NAME_MAX = 60


def account_label(name: Optional[str], limit: int = ACCOUNT_NAME_MAX) -> str:
    """An account name as it may be stored and shown (security-model §3.23): every IBAN masked, no direction
    marks, one line, at most `limit` characters, a longer name cut at a word boundary with „…“."""
    # Squash first, then mask: an IBAN split by invisible characters is whole again before it is masked (SEC4-06).
    # Invisible format characters (Cf) are dropped, not turned into a space: a space would split a 4-digit group or
    # the country code so that the mask no longer finds the IBAN. Other non-printables (controls, U+2028) become a space.
    text = squash(strip_bidi("".join(ch if ch.isprintable() else " " for ch in drop_invisible(str(name or "")))))
    text = squash(mask_ibans_in_text(text))
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 3:
        cut = cut[:space]
    return cut.rstrip(" ,;:-–·/") + "…"


def subject_text(text: Optional[str], limit: int = 40) -> str:
    """A third-party name as the separate `subject` of a Hinweis: one line, at most `limit` characters."""
    clean = squash("".join(ch if ch.isprintable() else " " for ch in str(text or "")))
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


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


def _easter(year: int) -> date:
    """Easter Sunday (Gregorian calendar, anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=64)
def bank_holidays(year: int) -> frozenset:
    """Nationwide German public holidays: banks book nothing on these days."""
    easter = _easter(year)
    return frozenset({
        date(year, 1, 1), easter - timedelta(days=2), easter + timedelta(days=1), date(year, 5, 1),
        easter + timedelta(days=39), easter + timedelta(days=50), date(year, 10, 3), date(year, 12, 25), date(year, 12, 26),
    })


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in bank_holidays(d.year)


def next_business_day(d: date) -> date:
    """Banks execute bookings due on a weekend or holiday on the following business day."""
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def previous_business_day(d: date) -> date:
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d
