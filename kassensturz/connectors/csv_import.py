"""Read bank exports: DKB (current and pre-2023 formats, account and Visa), the Trade Republic
transaction export, and the CSV files of other banks (ING, Sparkasse, comdirect, Volksbank, Commerzbank,
Postbank/Deutsche Bank, Consorsbank, N26) or any similar file.

Reading is defensive (a file is third-party data): UTF-16 and BOMs are understood, line endings normalised,
a file whose header line is unquoted is read without quote handling (an unbalanced quote in a purpose can then
not swallow the rows after it), a lost line is reported, a single field is capped at 2,000 characters, and an
unreadable file gets one friendly German sentence instead of an error.

`ParsedFile` (api-contract §3.15) tells the importer the own account (`iban`, or `card_last4` for a credit
card), the `bank`, a balance only when the file holds a real one (`balance_cents` with the date it is valid for),
and `shared` for a Gemeinschaftskonto.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Optional

from ..engine.text import fold, normalize_iban, parse_amount, parse_date, squash

UNREADABLE = ("Die Datei ist keine lesbare CSV-Datei. Bitte die Originaldatei aus dem Online-Banking wählen, nicht eine "
              "in Excel oder Numbers gespeicherte.")
NOT_AMOUNTS = ("In der Spalte für den Betrag stehen keine Beträge. Bitte die Originaldatei aus dem Online-Banking "
               "wählen, nicht eine in Excel oder Numbers gespeicherte.")
MAX_FIELD = 2000
MAX_AMOUNT_CENTS = 10_000_000 * 100  # 10 Mio €: no booking of a private account; a misread column
# A balance above MAX_AMOUNT_CENTS is ignored like an empty cell (SEC4-03, api-contract §3.15).
IMPLAUSIBLE_BALANCE = "Ein Kontostand in der Datei ist unplausibel und wurde nicht übernommen."
IBAN_PATTERN = re.compile(r"\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]){10,30})\b")


@dataclass
class ParsedFile:
    format: str
    label: str
    account_type: str = "giro"
    iban: Optional[str] = None  # the own account's IBAN (preamble or own-account column), never a counterparty's
    card: Optional[str] = None
    name: Optional[str] = None
    balance_cents: Optional[int] = None  # only when the file holds a real balance …
    balance_date: Optional[str] = None  # … and the day it is valid for (never "today")
    transactions: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trades: int = 0  # Trade Republic: bookings that bought or sold a security (holdings, engine.wealth)
    bank: Optional[str] = None  # "DKB", "ING", "Sparkasse", "comdirect", "Volksbank", "Commerzbank", "Postbank", …
    card_last4: Optional[str] = None
    # Finanzguru, a Referenzkonto without IBAN: the last four digits of its reference. Only to find a Girokonto/Tagesgeld
    # an import before round 4 keyed as csv:card:{last4} (V4-back-01); card_last4 stays credit-only.
    ref_last4: Optional[str] = None
    shared: bool = False  # a Gemeinschaftskonto (preamble) or two holders
    unread: int = 0  # rows after the header with content that could not be read as a booking


# -- reading --------------------------------------------------------------------------------------------------


def decode(data: bytes) -> str:
    """The text of a file: UTF-16 with BOM, UTF-8 (with or without BOM), else Windows-1252. Line endings become
    \\n (CR LF and a lone CR as old Macs write it). Binary files are refused."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            raise ValueError(UNREADABLE) from None
    else:
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = data.decode("latin-1")
    text = text.lstrip("﻿").replace("\r\n", "\n")
    # A file that uses CR alone as line end (old Macs) gets \n; a stray CR in a file with \n line ends is a space.
    text = text.replace("\r", " ") if "\n" in text else text.replace("\r", "\n")
    controls = sum(1 for ch in text[:20000] if ch < " " and ch not in "\t\n")
    if controls > max(32, len(text[:20000]) // 20):
        raise ValueError(UNREADABLE)  # a binary file (a spreadsheet, a PDF) with a .csv name
    return text


def _delimiter(text: str) -> str:
    sample = "\n".join(text.split("\n")[:30])
    counts = {d: sample.count(d) for d in (";", ",", "\t")}
    return max(counts, key=counts.get) if any(counts.values()) else ";"


class _Table:
    """The rows of a file, with the physical line each row starts on."""

    def __init__(self, text: str):
        self.lines = text.split("\n")
        self.delimiter = _delimiter(text)
        self.rows, self.starts = self._parse(text, csv.QUOTE_MINIMAL, 0)
        self.lost = 0

    def _parse(self, text: str, quoting: int, first_line: int) -> tuple[list[list[str]], list[int]]:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=self.delimiter, quotechar='"', quoting=quoting)
        rows, starts, line = [], [], first_line
        for row in reader:
            starts.append(line)
            cells = []
            for cell in row:
                cell = cell.strip().strip("﻿")
                if quoting == csv.QUOTE_NONE and len(cell) >= 2 and cell[0] == '"' and cell[-1] == '"':
                    cell = cell[1:-1].replace('""', '"').strip()
                cells.append(cell[:MAX_FIELD])
            rows.append(cells)
            line = first_line + reader.line_num
        return rows, starts

    def settle(self, header: int) -> None:
        """The header row is known. An unquoted header: the rows from there on are read without quote handling.
        Then the non-empty physical lines after the header are compared with what was read."""
        if header >= len(self.starts):
            return
        start = self.starts[header]
        if not self.lines[start].lstrip().startswith('"'):
            rows, starts = self._parse("\n".join(self.lines[start:]), csv.QUOTE_NONE, start)
            self.rows, self.starts = self.rows[:header] + rows, self.starts[:header] + starts
        physical = sum(1 for line in self.lines[start + 1:] if line.strip())
        read = 0
        for row in self.rows[header + 1:]:
            if any(row):
                read += 1 + sum(sum(1 for part in cell.split("\n")[1:] if part.strip()) for cell in row)
        self.lost = max(0, physical - read)


def _rows(text: str) -> list[list[str]]:
    return _Table(text).rows


def _header_index(rows: list[list[str]], *needles: str) -> Optional[int]:
    for index, row in enumerate(rows[:40]):
        folded = [fold(cell) for cell in row]
        if all(any(needle in cell for cell in folded) for needle in needles):
            return index
    return None


def _col(header: list[str], *names: str) -> Optional[int]:
    """The column whose folded name is one of `names` (exact; a few long names also by prefix)."""
    folded = [fold(h).rstrip(":") for h in header]
    for name in names:
        for index, cell in enumerate(folded):
            if cell == name:
                return index
    for name in names:
        if len(name) < 6:
            continue  # never „date“, „wert“ or „datum“ by prefix
        for index, cell in enumerate(folded):
            if cell.startswith(name):
                return index
    return None


def _cell(row: list[str], index: Optional[int]) -> str:
    return row[index].strip() if index is not None and index < len(row) else ""


def valid_iban(text: str) -> bool:
    iban = normalize_iban(text)
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban):
        return False
    digits = "".join(str(int(ch, 36)) for ch in iban[4:] + iban[:4])
    return int(digits) % 97 == 1


def _ibans(cells: list[str]) -> list[str]:
    found = []
    for cell in cells:
        for match in IBAN_PATTERN.finditer(cell.upper()):
            found.append(normalize_iban(match.group(1)))
    return found


def _pick_iban(candidates: list[str]) -> Optional[str]:
    """The first IBAN with a valid checksum, else the first that looks like one."""
    return next((i for i in candidates if valid_iban(i)), candidates[0] if candidates else None)


def _last4(text: str) -> Optional[str]:
    digits = re.findall(r"\d", text or "")
    return "".join(digits[-4:]) if len(digits) >= 4 else None


def _dot_amount(text: str) -> Optional[int]:
    """An amount with a dot as decimal separator („-23.45“, „2950.0“), as N26 writes them."""
    value = (text or "").strip().replace(" ", "")
    if not re.fullmatch(r"[-+]?\d+(\.\d+)?", value):
        return parse_amount(text)
    return int((Decimal(value) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# -- the preamble (the lines above the header) ------------------------------------------------------------------


def _preamble(rows: list[list[str]], upto: int, parsed: ParsedFile) -> None:
    candidates: list[str] = []
    for row in rows[:upto]:
        if not row:
            continue
        key = fold(row[0]).rstrip(":")
        values = [c for c in row[1:] if c]
        candidates.extend(_ibans(row))
        if key == "gemeinschaftskonto" or any(fold(c) == "gemeinschaftskonto" for c in row):
            parsed.shared = True
        if not values:
            continue
        if key.startswith(("kontostand vom", "saldo vom")):
            parsed.balance_cents = parse_amount(values[0])
            match = re.search(r"(\d{1,2}\.\d{1,2}\.\d{2,4})", row[0])
            parsed.balance_date = parse_date(match.group(1)) if match else None
        elif key in ("saldo", "kontostand", "neuer kontostand"):
            parsed.balance_cents = parse_amount(values[0])
        elif key == "datum" and parse_date(values[0]):
            parsed.balance_date = parse_date(values[0])
        elif key == "bis" and parse_date(values[0]) and not parsed.balance_date:
            parsed.balance_date = parse_date(values[0])
        elif key.startswith("kontonummer"):
            parsed.name = values[0].split("/")[-1].strip() if "/" in values[0] else parsed.name
        elif key in ("kunde", "kontoinhaber", "inhaber") and re.search(r"\bund\b|&", values[0]):
            parsed.shared = True  # two holders
        elif key in ("girokonto", "tagesgeld", "girokonto u18", "dkb festgeld", "gemeinschaftskonto") or "konto" in key:
            if _ibans(row):
                parsed.name = row[0] if key != "konto" else parsed.name
                if "tagesgeld" in key or "festgeld" in key:
                    parsed.account_type = "savings"
        if key in ("karte", "kreditkarte"):
            parsed.card = values[-1]
            parsed.card_last4 = _last4(values[-1])
            parsed.name = values[0] if len(values) > 1 else "Kreditkarte"
    iban = _pick_iban(candidates)
    if iban:
        parsed.iban = iban
    if parsed.balance_cents is None:
        parsed.balance_date = None


# -- DKB ---------------------------------------------------------------------------------------------------------


def _dkb_giro(rows: list[list[str]], start: int, parsed: ParsedFile) -> None:
    header = rows[start]
    c_date, c_value = _col(header, "buchungsdatum"), _col(header, "wertstellung")
    c_status = _col(header, "status")
    c_payer = _col(header, "zahlungspflichtige*r", "zahlungspflichtige:r", "zahlungspflichtige", "auftraggeber")
    c_payee = _col(header, "zahlungsempfaenger*in", "zahlungsempfaenger:in", "zahlungsempfaenger", "empfaenger")
    c_purpose, c_type, c_iban = _col(header, "verwendungszweck"), _col(header, "umsatztyp"), _col(header, "iban")
    c_amount = _col(header, "betrag (eur)", "betrag (€)", "betrag")
    c_creditor = _col(header, "glaeubiger-id", "glaeubiger id", "glaeubiger-identifikationsnummer", "glaeubiger-identifikation")
    c_mandate, c_ref = _col(header, "mandatsreferenz"), _col(header, "kundenreferenz")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
            parsed.unread += 1 if any(row) else 0
            continue
        counterparty = _cell(row, c_payee) if cents < 0 else _cell(row, c_payer)
        parsed.transactions.append({
            "booking_date": day, "value_date": parse_date(_cell(row, c_value)) or day, "amount_cents": cents,
            "counterparty": counterparty, "counterparty_iban": normalize_iban(_cell(row, c_iban)) or None,
            "purpose": _cell(row, c_purpose), "booking_text": _cell(row, c_type),
            "creditor_id": _cell(row, c_creditor) or None, "mandate_ref": _cell(row, c_mandate) or None,
            "e2e_ref": _cell(row, c_ref) or None,
            "status": "pending" if fold(_cell(row, c_status)).startswith("vorgemerkt") else "booked",
        })


def _dkb_giro_old(rows: list[list[str]], start: int, parsed: ParsedFile) -> None:
    header = rows[start]
    c_date, c_value, c_text = _col(header, "buchungstag"), _col(header, "wertstellung"), _col(header, "buchungstext")
    c_party = _col(header, "auftraggeber / beguenstigter", "auftraggeber / begunstigter", "auftraggeber")
    c_purpose = _col(header, "verwendungszweck")
    c_account, c_amount = _col(header, "kontonummer"), _col(header, "betrag (eur)", "betrag")
    c_creditor = _col(header, "glaeubiger-id", "glaeubiger id")
    c_mandate, c_ref = _col(header, "mandatsreferenz"), _col(header, "kundenreferenz")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
            parsed.unread += 1 if any(row) else 0
            continue
        iban = _cell(row, c_account).replace(" ", "")
        parsed.transactions.append({
            "booking_date": day, "value_date": parse_date(_cell(row, c_value)) or day, "amount_cents": cents,
            "counterparty": _cell(row, c_party), "counterparty_iban": iban if re.match(r"^[A-Z]{2}\d{2}", iban) else None,
            "purpose": _cell(row, c_purpose), "booking_text": _cell(row, c_text),
            "creditor_id": _cell(row, c_creditor) or None, "mandate_ref": _cell(row, c_mandate) or None, "e2e_ref": _cell(row, c_ref) or None,
        })


def _dkb_card(rows: list[list[str]], start: int, parsed: ParsedFile, old: bool) -> None:
    header = rows[start]
    c_date = _col(header, "belegdatum")
    c_value = _col(header, "wertstellung")
    c_text = _col(header, "beschreibung")
    c_amount = _col(header, "betrag (eur)", "betrag (€)", "betrag")
    c_status = _col(header, "status") if not old else _col(header, "umsatz abgerechnet und nicht im saldo enthalten",
                                                             "umsatz abgerechnet")
    c_type = _col(header, "umsatztyp")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date) or _cell(row, c_value)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
            parsed.unread += 1 if any(row) else 0
            continue
        status = fold(_cell(row, c_status))
        pending = status.startswith("vorgemerkt") or (old and status.startswith("nein"))
        text = _cell(row, c_text)
        parsed.transactions.append({
            "booking_date": day, "value_date": parse_date(_cell(row, c_value)) or day, "amount_cents": cents,
            "counterparty": text, "purpose": text, "booking_text": _cell(row, c_type) or "Kreditkarte",
            "status": "pending" if pending and not old else "booked",
        })


# -- Trade Republic ------------------------------------------------------------------------------------------------

ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
TRADE = re.compile(r"buy|sell|trade|saving|sparplan|order|round|spare|saveback|kauf")
NOT_TRADE = re.compile(r"dividend|distribution|interest|zins|tax|steuer|coupon|fee|gebuehr|gebühr")
BUY = re.compile(r"buy|kauf|saving|sparplan|round|spare|saveback")
SELL = re.compile(r"sell|verkauf")
CENT = Decimal("0.01")


def _decimal(text: str) -> Optional[Decimal]:
    """A number as the TR export writes it (``1.2``, ``0.123456``, ``1,5``, ``-12,50``). None when unreadable."""
    value = (text or "").strip().replace(" ", "")
    if not value:
        return None
    if "," in value and "." not in value:
        value = value.replace(",", ".")
    elif "," in value and "." in value:
        value = value.replace(".", "").replace(",", ".") if value.rfind(",") > value.rfind(".") else value.replace(",", "")
    if not re.fullmatch(r"[-+]?\d+(\.\d+)?", value):
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _cents(value: Optional[Decimal]) -> int:
    return int((value or Decimal(0)).quantize(CENT, rounding=ROUND_HALF_UP) * 100)


def _trade_details(row: list[str], col: dict, kind: str, cents: int) -> Optional[dict]:
    """The security part of a trade row (ISIN, shares, price, buy or sell), kept with the cash booking so
    that the holdings can be computed from the whole imported history (``engine.wealth``)."""
    isin = _cell(row, col["symbol"]).upper()
    shares = _decimal(_cell(row, col["shares"]))
    if not ISIN.fullmatch(isin) or shares is None or shares == 0 or not TRADE.search(kind) or NOT_TRADE.search(kind):
        return None
    if SELL.search(kind):
        side = "sell"
    elif BUY.search(kind):
        side = "buy"
    else:
        side = "buy" if cents < 0 else "sell"  # buying costs money, selling brings it
    price = _decimal(_cell(row, col["price"]))
    return {"isin": isin, "name": squash(_cell(row, col["name"]))[:80] or isin, "shares": str(abs(shares)),
            "price": str(abs(price)) if price else "", "side": side,
            "at": _cell(row, col["datetime"])[:25] or _cell(row, col["date"])[:10]}


def _trade_republic(rows: list[list[str]], start: int, parsed: ParsedFile) -> None:
    header = rows[start]
    col = {name: _col(header, name) for name in (
        "datetime", "date", "account_type", "category", "type", "name", "amount", "fee", "tax", "currency", "description",
        "transaction_id", "counterparty_name", "counterparty_iban", "payment_reference", "symbol", "shares", "price")}
    no_cash = 0
    for row in rows[start + 1:]:
        day = parse_date(_cell(row, col["date"]) or _cell(row, col["datetime"])[:10])
        if not day:
            continue
        gross = _decimal(_cell(row, col["amount"]))
        fee = _decimal(_cell(row, col["fee"]))
        tax = _decimal(_cell(row, col["tax"]))
        # The money that moved on the account: amount plus fee plus tax. A fee is always a cost; a tax keeps its sign
        # (a refund is positive). Not yet checked against a real export of the owner: confirm once with his own file.
        cash = (gross or Decimal(0)) - abs(fee or Decimal(0)) + (tax or Decimal(0))
        cents = _cents(cash)
        kind = fold(f"{_cell(row, col['category'])} {_cell(row, col['type'])}")
        if not cents or gross is None:
            if ISIN.fullmatch(_cell(row, col["symbol"]).upper()) and _decimal(_cell(row, col["shares"])):
                no_cash += 1  # shares without money (a split, a gift, a transfer in): not in the history
            continue
        hint = None
        if re.search(r"buy|sell|trade|saving|sparplan|order|round|spare", kind):
            hint = "sparen"
        elif re.search(r"interest|zins|dividend|distribution", kind):
            hint = "kapitalertrag"
        elif re.search(r"tax|steuer", kind):
            hint = "steuern"
        elif re.search(r"atm|withdrawal", kind):
            hint = "abhebung"
        counterparty = _cell(row, col["counterparty_name"]) or _cell(row, col["name"]) or _cell(row, col["description"])
        tx = {
            "uid": _cell(row, col["transaction_id"]) or None, "booking_date": day, "amount_cents": cents,
            "counterparty": counterparty, "counterparty_iban": normalize_iban(_cell(row, col["counterparty_iban"])) or None,
            "purpose": _cell(row, col["payment_reference"]) or _cell(row, col["description"]),
            "booking_text": _cell(row, col["type"]) or _cell(row, col["category"]), "category_hint": hint,
        }
        trade = _trade_details(row, col, kind, cents)
        if trade is not None:
            trade.update(gross=_cents(gross), fee=-abs(_cents(fee)), tax=_cents(tax))
            tx["raw"] = {"tr": trade}
            parsed.trades += 1
        parsed.transactions.append(tx)
    if no_cash:
        parsed.warnings.append(f"{no_cash} Wertpapier-Buchung(en) ohne Geldbetrag (z. B. ein Aktiensplit, ein Geschenk oder "
                               "ein Übertrag) zählen nicht zum Depotbestand. Prüfe die Stückzahl im Depot.")


# -- other banks ------------------------------------------------------------------------------------------------

# Per bank: how its export is recognised (header names, folded) and which column means what. Every name is matched
# exactly after folding (umlauts → ae/oe/ue, lower case).
ROLES = ("date", "value", "amount", "debit", "credit", "sign", "counterparty", "iban", "purpose", "text", "creditor",
         "mandate", "e2e", "info", "own_iban", "balance")
CREDITOR = ("glaeubiger id", "glaeubiger-id", "glaeubiger-identifikationsnummer", "glaubiger id", "glaubiger-id")
MANDATE = ("mandatsreferenz", "mandats-referenz")
LAYOUTS: tuple[tuple[str, tuple[str, ...], dict], ...] = (
    ("Sparkasse", ("auftragskonto", "beguenstigter/zahlungspflichtiger"), {
        "date": ("buchungstag",), "value": ("valutadatum",), "amount": ("betrag",), "own_iban": ("auftragskonto",),
        "counterparty": ("beguenstigter/zahlungspflichtiger",), "iban": ("kontonummer/iban",), "purpose": ("verwendungszweck",),
        "text": ("buchungstext",), "creditor": CREDITOR, "mandate": MANDATE, "e2e": ("kundenreferenz (end-to-end)",),
        "info": ("info",)}),
    ("Volksbank", ("iban auftragskonto", "name zahlungsbeteiligter"), {
        "date": ("buchungstag",), "value": ("valutadatum",), "amount": ("betrag",), "own_iban": ("iban auftragskonto",),
        "counterparty": ("name zahlungsbeteiligter",), "iban": ("iban zahlungsbeteiligter",), "purpose": ("verwendungszweck",),
        "text": ("buchungstext",), "creditor": CREDITOR, "mandate": MANDATE, "balance": ("saldo nach buchung",)}),
    ("Volksbank", ("empfaenger/zahlungspflichtiger", "vorgang/verwendungszweck"), {
        "date": ("buchungstag",), "value": ("valuta",), "amount": ("umsatz",), "sign": ("", "soll/haben"),
        "counterparty": ("empfaenger/zahlungspflichtiger",), "iban": ("iban",), "purpose": ("vorgang/verwendungszweck",),
        "e2e": ("kundenreferenz",)}),
    ("ING", ("buchung", "auftraggeber/empfaenger", "betrag"), {
        "date": ("buchung",), "value": ("wertstellungsdatum", "valuta"), "amount": ("betrag",),
        "counterparty": ("auftraggeber/empfaenger",), "purpose": ("verwendungszweck",), "text": ("buchungstext",)}),
    ("comdirect", ("buchungstag", "vorgang", "buchungstext", "umsatz in eur"), {
        "date": ("buchungstag",), "value": ("wertstellung (valuta)", "umsatztag"), "amount": ("umsatz in eur",),
        "purpose": ("buchungstext",), "text": ("vorgang",)}),
    ("Commerzbank", ("auftraggeberkonto", "umsatzart", "buchungstext"), {
        "date": ("buchungstag",), "value": ("wertstellung",), "amount": ("betrag",), "purpose": ("buchungstext",),
        "text": ("umsatzart",), "own_iban": ("iban auftraggeberkonto",)}),
    ("Postbank", ("beguenstigter / auftraggeber",), {
        "date": ("buchungstag",), "value": ("wert",), "amount": ("betrag",), "debit": ("soll",), "credit": ("haben",),
        "counterparty": ("beguenstigter / auftraggeber",), "iban": ("iban / kontonummer", "iban"),
        "purpose": ("verwendungszweck",), "text": ("umsatzart",), "creditor": CREDITOR, "mandate": MANDATE,
        "e2e": ("kunden-referenz", "kundenreferenz")}),
    ("Consorsbank", ("sender / empfaenger",), {
        "date": ("buchung", "buchungstag"), "value": ("valuta",), "amount": ("betrag in eur", "betrag"),
        "counterparty": ("sender / empfaenger",), "iban": ("iban",), "purpose": ("verwendungszweck",),
        "text": ("buchungstext",)}),
    ("N26", ("booking date", "partner name"), {
        "date": ("booking date",), "value": ("value date",), "amount": ("amount (eur)",), "counterparty": ("partner name",),
        "iban": ("partner iban",), "purpose": ("payment reference",), "text": ("type",)}),
    ("N26", ("date", "payee", "transaction type"), {
        "date": ("date",), "amount": ("amount (eur)",), "counterparty": ("payee",), "iban": ("account number",),
        "purpose": ("payment reference",), "text": ("transaction type",)}),
)
# Any other file: a header made of known names.
GENERIC = {
    "date": ("buchungstag", "buchungsdatum", "buchung", "datum", "date", "booking date", "belegdatum", "valuta", "wertstellung"),
    "value": ("wertstellung", "valuta", "valutadatum", "value date"),
    "amount": ("betrag (eur)", "betrag (€)", "betrag", "amount (eur)", "amount", "umsatz", "umsatz in eur", "betrag in eur"),
    "debit": ("soll", "debit"),
    "credit": ("haben", "credit"),
    "counterparty": ("zahlungsempfaenger", "empfaenger", "auftraggeber/empfaenger", "auftraggeber", "name", "payee",
                     "partner name", "gegenkonto name", "merchant", "beguenstigter/zahlungspflichtiger",
                     "beguenstigter/auftraggeber"),
    "purpose": ("verwendungszweck", "zweck", "payment reference", "description", "beschreibung", "memo", "notiz", "text"),
    "iban": ("iban", "kontonummer/iban", "account number", "partner iban"),
    "text": ("buchungstext", "umsatzart", "transaction type", "type", "art"),
    "creditor": CREDITOR,
    "mandate": MANDATE,
}
COMDIRECT_PARTY = re.compile(r"^(?:Auftraggeber|Empfänger|Empfaenger|Zahlungspflichtiger):\s*(.*?)\s*(?:Kto/IBAN:.*?)?"
                             r"(?:Buchungstext:\s*(.*))?$", re.IGNORECASE | re.DOTALL)


def _known(row: list[str], names: tuple[str, ...]) -> bool:
    folded = {fold(cell).rstrip(":") for cell in row}
    return all(name in folded for name in names)


def _columns(header: list[str], mapping: dict) -> dict:
    cols = {role: None for role in ROLES}
    folded = [fold(h).rstrip(":").strip() for h in header]
    for role, names in mapping.items():
        for name in names:
            if name in folded:
                cols[role] = folded.index(name)
                break
    if mapping.get("sign") and cols["sign"] is None and len(folded) > 1 and folded[-1] == "":
        cols["sign"] = len(folded) - 1  # Volksbank: an unnamed last column with S or H
    return cols


def _amount(row: list[str], cols: dict, dot: bool) -> Optional[int]:
    raw = _cell(row, cols["amount"])
    cents = (_dot_amount(raw) if dot else parse_amount(raw)) if raw else None
    if cents is None and (cols["debit"] is not None or cols["credit"] is not None):
        debit, credit = parse_amount(_cell(row, cols["debit"])), parse_amount(_cell(row, cols["credit"]))
        cents = (credit or 0) - abs(debit or 0) if (debit or credit) else None
    if cents is not None and cols["sign"] is not None:
        sign = fold(_cell(row, cols["sign"]))
        if sign.startswith("s"):
            cents = -abs(cents)
        elif sign.startswith("h"):
            cents = abs(cents)
    return cents


def _score(row: list[str]) -> int:
    folded = {fold(cell).rstrip(":") for cell in row if cell}
    return sum(1 for names in GENERIC.values() for name in names if name in folded)


def _find_header(rows: list[list[str]]) -> Optional[tuple[int, str, dict]]:
    """(row, bank, columns) of the header: a known bank layout, else the best row of known names whose next row
    reads as a booking (a date and an amount)."""
    for index, row in enumerate(rows[:60]):
        for bank, signature, mapping in LAYOUTS:
            if _known(row, signature):
                return index, bank, _columns(row, mapping)
    best: Optional[tuple[int, int, dict]] = None
    for index, row in enumerate(rows[:60]):
        score = _score(row)
        if score < 2:
            continue
        cols = _columns(row, GENERIC)
        if cols["date"] is None or (cols["amount"] is None and cols["debit"] is None and cols["credit"] is None):
            continue
        following = next((r for r in rows[index + 1:index + 6] if any(r)), None)
        if following is None or not parse_date(_cell(following, cols["date"])) or _amount(following, cols, False) is None:
            continue
        if best is None or score > best[0]:
            best = (score, index, cols)
    return (best[1], "", best[2]) if best else None


def _section_name(row: list[str]) -> Optional[str]:
    """comdirect: a line that starts a section („Girokonto“, „Visa-Karte (Kreditkarte)“, „Depot“), as fixed words."""
    cells = [c for c in row if c]
    if len(cells) != 1:
        return None
    name = fold(cells[0])
    if "visa" in name or "kreditkarte" in name:
        return "Kreditkarte"
    if "depot" in name:
        return "Depot"
    if "tagesgeld" in name:
        return "Tagesgeld"
    if "girokonto" in name and not name.startswith("umsaetze"):
        return "Girokonto"
    return None


def _other_bank(rows: list[list[str]], table: _Table, parsed: ParsedFile) -> None:
    found = _find_header(rows)
    if found is None:
        parsed.warnings.append("Keine Spalten für Datum und Betrag gefunden.")
        return
    start, bank, cols = found
    table.settle(start)
    rows = table.rows
    header = rows[start]
    cols = _columns(header, next((m for b, sig, m in LAYOUTS if b == bank and _known(header, sig)), GENERIC))
    _preamble(rows, start, parsed)
    parsed.bank = bank or None
    preamble_text = fold(" ".join(" ".join(r) for r in rows[:start]))
    if bank == "Postbank" and "umsatzliste" not in preamble_text and "postbank" not in preamble_text:
        parsed.bank = "Deutsche Bank"
    if bank == "ING":
        created = re.search(r"datei erstellt am:?\s*(\d{1,2}\.\d{1,2}\.\d{4})", preamble_text)
        period = re.search(r"zeitraum;?\s*\d{1,2}\.\d{1,2}\.\d{4}\s*-\s*(\d{1,2}\.\d{1,2}\.\d{4})", preamble_text)
        when = created or period
        parsed.balance_date = parse_date(when.group(1)) if when and parsed.balance_cents is not None else None
        if parsed.balance_cents is not None and parsed.balance_date is None:
            parsed.balance_cents = None  # a balance without its date is not used
    elif bank == "Postbank":
        period = re.search(r"zeitraum;?\s*\d{1,2}\.\d{1,2}\.\d{4}\s*-\s*(\d{1,2}\.\d{1,2}\.\d{4})", preamble_text)
        parsed.balance_date = parse_date(period.group(1)) if period and parsed.balance_cents is not None else None
        if parsed.balance_date is None:
            parsed.balance_cents = None
    elif bank not in ("comdirect",):
        parsed.balance_cents, parsed.balance_date = None, None
    dot = bank == "N26"
    section, skipped, newest_balance = "Girokonto", [], None
    pending_rows = []
    for row in rows[start + 1:]:
        if bank == "comdirect":
            name = _section_name(row)
            if name is not None:
                section = name
                if name != "Girokonto" and name not in skipped:
                    skipped.append(name)
                continue
            if section != "Girokonto":
                continue
            if fold(_cell(row, 0)).startswith("alter kontostand"):
                continue
        if not any(row) or row == header:
            continue
        raw_date = _cell(row, cols["date"])
        day = parse_date(raw_date)
        cents = _amount(row, cols, dot)
        if cents is None:
            parsed.unread += 1 if day else 0
            continue
        status = "booked"
        if bank == "comdirect" and fold(raw_date) == "offen":
            status = "pending"
        elif cols["info"] is not None and "vorgemerkt" in fold(_cell(row, cols["info"])):
            status = "pending"
        if not day and status != "pending":
            continue
        counterparty = _cell(row, cols["counterparty"])
        purpose = _cell(row, cols["purpose"]) if cols["purpose"] != cols["counterparty"] else ""
        if bank == "comdirect":
            match = COMDIRECT_PARTY.match(purpose)
            if match:
                counterparty, purpose = match.group(1).strip(), (match.group(2) or "").strip()
        if bank == "N26" and purpose.strip() == "-":
            purpose = ""
        iban = normalize_iban(_cell(row, cols["iban"]))
        own = normalize_iban(_cell(row, cols["own_iban"]))
        if own and not parsed.iban and re.match(r"^[A-Z]{2}\d{2}", own):
            parsed.iban = own
        tx = {
            "booking_date": day, "value_date": parse_date(_cell(row, cols["value"])) or day, "amount_cents": cents,
            "counterparty": counterparty, "purpose": purpose,
            "counterparty_iban": iban if re.match(r"^[A-Z]{2}\d{2}", iban) and iban != own else None,
            "booking_text": _cell(row, cols["text"]),
            "creditor_id": _cell(row, cols["creditor"]) or None, "mandate_ref": _cell(row, cols["mandate"]) or None,
            "e2e_ref": _cell(row, cols["e2e"]) or None, "status": status,
        }
        if cols["balance"] is not None and day and (newest_balance is None or day > newest_balance[0]):
            value = parse_amount(_cell(row, cols["balance"]))
            if value is not None:
                newest_balance = (day, value)
        if day is None:
            pending_rows.append(tx)
            continue
        parsed.transactions.append(tx)
    newest = max((t["booking_date"] for t in parsed.transactions), default=None)
    for tx in pending_rows:  # comdirect „offen“: no date yet, the newest day of the file
        tx["booking_date"] = tx["value_date"] = newest or date.today().isoformat()
        parsed.transactions.append(tx)
    if newest_balance is not None:
        parsed.balance_date, parsed.balance_cents = newest_balance
    if bank == "comdirect":
        parsed.balance_date = newest if parsed.balance_cents is not None else None
        if parsed.balance_date is None:
            parsed.balance_cents = None
        if skipped:
            parsed.warnings.append("Aus dieser Datei wurde nur das Girokonto übernommen, nicht: " + ", ".join(skipped)
                                   + ". Exportiere sie einzeln.")
    amounts = [abs(t["amount_cents"]) for t in parsed.transactions]
    raw_amounts = [_cell(r, cols["amount"]) for r in rows[start + 1:] if _cell(r, cols["amount"])]
    if any(a > MAX_AMOUNT_CENTS for a in amounts) or (raw_amounts and sum(1 for a in raw_amounts if parse_date(a)) > len(raw_amounts) // 2):
        raise ValueError(NOT_AMOUNTS)
    if bank in ("ING", "Postbank", "Deutsche Bank", "Volksbank", "Commerzbank", "Sparkasse", "comdirect", "Consorsbank", "N26"):
        parsed.label = f"{parsed.bank} (CSV)"


# -- Finanzguru ---------------------------------------------------------------------------------------------------

FINANZGURU_LABEL = "Finanzguru (CSV)"
# Finanzguru's categories (folded; the sub-category is looked up first, then the main category) → our taxonomy key.
# Unknown names give no hint: then Kassensturz's own guess applies, and the owner's rules always win (categorize).
FINANZGURU_CATEGORIES = {
    # Wohnen
    "miete": "miete", "kaltmiete": "miete", "warmmiete": "miete", "nebenkosten": "nebenkosten", "hausgeld": "nebenkosten",
    "strom": "strom_gas", "gas": "strom_gas", "strom & gas": "strom_gas", "energie": "strom_gas", "heizung": "strom_gas",
    "internet": "internet_telefon", "internet & telefon": "internet_telefon", "telefon & internet": "internet_telefon",
    "mobilfunk": "internet_telefon", "handy": "internet_telefon", "telefon": "internet_telefon",
    "rundfunk": "rundfunk", "rundfunkbeitrag": "rundfunk", "gez": "rundfunk",
    # Lebensmittel, Essen & Trinken
    "lebensmittel": "supermarkt", "supermarkt": "supermarkt", "supermaerkte": "supermarkt", "drogerie": "drogerie",
    "drogerien": "drogerie", "restaurant": "restaurant", "restaurants": "restaurant", "restaurants & cafes": "restaurant",
    "essen gehen": "restaurant", "fast food": "restaurant", "cafe": "cafe", "cafes": "cafe", "baeckerei": "cafe",
    "lieferdienst": "lieferdienst", "lieferdienste": "lieferdienst", "essen bestellen": "lieferdienst", "bar": "bar",
    "bars": "bar", "bars & clubs": "bar", "ausgehen": "bar",
    # Mobilität
    "oepnv": "oepnv", "bus & bahn": "oepnv", "nahverkehr": "oepnv", "oeffentliche verkehrsmittel": "oepnv",
    "fernverkehr": "fernverkehr", "bahn": "fernverkehr", "tanken": "tanken", "tankstelle": "tanken",
    "kraftstoff": "tanken", "auto": "auto", "kfz": "auto", "parken": "auto", "werkstatt": "auto", "taxi": "sharing",
    "carsharing": "sharing", "sharing": "sharing", "mietwagen": "sharing",
    # Shopping
    "kleidung": "kleidung", "bekleidung": "kleidung", "mode": "kleidung", "schuhe": "kleidung", "elektronik": "elektronik",
    "technik": "elektronik", "online-shopping": "online", "online shopping": "online", "onlineshopping": "online",
    "moebel": "einrichtung", "einrichtung": "einrichtung", "baumarkt": "einrichtung", "haushalt": "einrichtung",
    # Freizeit
    "streaming": "abos", "abos": "abos", "abonnements": "abos", "musik": "abos", "video": "abos", "sport": "sport",
    "fitness": "sport", "fitnessstudio": "sport", "kino": "kultur", "kultur": "kultur", "events": "kultur",
    "konzerte": "kultur", "hobby": "hobby", "hobbys": "hobby", "spiele": "hobby", "gaming": "hobby", "buecher": "medien",
    "zeitungen": "medien", "zeitschriften": "medien", "medien": "medien",
    # Reisen
    "reisen": "urlaub", "urlaub": "urlaub", "hotel": "unterkunft", "hotels": "unterkunft", "unterkunft": "unterkunft",
    "ferienwohnung": "unterkunft", "flug": "flug", "fluege": "flug",
    # Gesundheit
    "apotheke": "apotheke", "arzt": "arzt", "aerzte": "arzt", "zahnarzt": "arzt", "friseur": "pflege",
    "koerperpflege": "pflege", "pflege": "pflege", "kosmetik": "pflege",
    # Versicherungen
    "krankenversicherung": "krankenversicherung", "haftpflicht": "sachversicherung",
    "haftpflichtversicherung": "sachversicherung", "hausrat": "sachversicherung", "hausratversicherung": "sachversicherung",
    "kfz-versicherung": "sachversicherung", "autoversicherung": "sachversicherung", "sachversicherung": "sachversicherung",
    "lebensversicherung": "vorsorge", "berufsunfaehigkeit": "vorsorge", "altersvorsorge": "vorsorge",
    "rentenversicherung": "vorsorge", "vorsorge": "vorsorge",
    # Finanzen
    "bankgebuehren": "bankgebuehren", "gebuehren": "bankgebuehren", "kontofuehrung": "bankgebuehren",
    "kredit": "kredit", "kredite": "kredit", "darlehen": "kredit", "ratenkredit": "kredit", "leasing": "kredit",
    "steuern": "steuern", "steuer": "steuern",
    # Bildung, Familie, Geschenke, Bargeld
    "bildung": "weiterbildung", "weiterbildung": "weiterbildung", "kurse": "weiterbildung", "studium": "weiterbildung",
    "kinder": "kinder", "kinderbetreuung": "kinder", "kita": "kinder", "haustier": "haustier", "haustiere": "haustier",
    "tierbedarf": "haustier", "geschenke": "geschenk", "geschenk": "geschenk", "spenden": "spende", "spende": "spende",
    "bargeld": "abhebung", "bargeldabhebung": "abhebung", "geldautomat": "abhebung",
    # Einnahmen
    "gehalt": "gehalt", "lohn": "gehalt", "lohn & gehalt": "gehalt", "gehalt & lohn": "gehalt", "kindergeld": "staat",
    "elterngeld": "staat", "rente": "staat", "staatliche leistungen": "staat", "arbeitslosengeld": "staat",
    "zinsen": "kapitalertrag", "dividenden": "kapitalertrag", "zinsen & dividenden": "kapitalertrag",
    "kapitalertraege": "kapitalertrag", "erstattung": "erstattung", "erstattungen": "erstattung",
    "rueckerstattung": "erstattung", "rueckzahlung": "erstattung", "nebeneinkuenfte": "nebeneinkunft",
    "nebenjob": "nebeneinkunft",
    # Sparen & eigene Konten
    "sparen": "sparen", "sparplan": "sparen", "geldanlage": "sparen", "investieren": "sparen", "wertpapiere": "sparen",
    "depot": "sparen", "umbuchung": "umbuchung", "umbuchungen": "umbuchung", "eigene konten": "umbuchung",
    "kreditkarte": "kreditkartenabrechnung", "kreditkartenabrechnung": "kreditkartenabrechnung",
}
# The bank from the first word(s) of „Name Referenzkonto“ (folded) → the name Kassensturz uses everywhere.
FINANZGURU_BANKS = (
    ("deutsche bank", "Deutsche Bank"), ("trade republic", "Trade Republic"), ("ing-diba", "ING"), ("ing", "ING"),
    ("dkb", "DKB"), ("sparkasse", "Sparkasse"), ("comdirect", "comdirect"), ("n26", "N26"),
    ("commerzbank", "Commerzbank"), ("postbank", "Postbank"), ("consorsbank", "Consorsbank"),
    ("volksbank", "Volksbank"), ("raiffeisenbank", "Volksbank"), ("hypovereinsbank", "HypoVereinsbank"),
    ("targobank", "Targobank"), ("santander", "Santander"), ("revolut", "Revolut"), ("c24", "C24"),
    ("tomorrow", "Tomorrow"), ("1822direkt", "1822direkt"), ("norisbank", "norisbank"), ("bunq", "bunq"),
)
_FG_SAVINGS = re.compile(r"tagesgeld|extra-?konto|sparkonto|sparbuch|festgeld")
_FG_CREDIT = re.compile(r"kreditkarte|\bvisa\b|mastercard|\bamex\b|american express")


def _is_finanzguru(row: list[str]) -> bool:
    folded = {fold(cell).rstrip(":") for cell in row}
    payee = any(name in folded for name in ("beguenstigter/auftraggeber", "begunstigter/auftraggeber"))
    return "referenzkonto" in folded and "analyse-hauptkategorie" in folded and payee


def _finanzguru_hint(main: str, sub: str, transfer: bool) -> Optional[str]:
    if transfer:
        return "sparen" if fold(main) == "sparen" else "umbuchung"
    return FINANZGURU_CATEGORIES.get(fold(sub)) or FINANZGURU_CATEGORIES.get(fold(main))


def _finanzguru_bank(name: str) -> Optional[str]:
    folded = fold(name)
    for prefix, bank in FINANZGURU_BANKS:
        if folded == prefix or folded.startswith(prefix + " ") or folded.startswith(prefix + "-"):
            return bank
    return None


def _finanzguru(rows: list[list[str]], start: int) -> list[ParsedFile]:
    """A Finanzguru export: one ParsedFile per Referenzkonto, in the order the accounts first appear."""
    header = rows[start]
    names = ("buchungstag", "referenzkonto", "name referenzkonto", "betrag", "kontostand", "waehrung",
             "beguenstigter/auftraggeber", "iban beguenstigter/auftraggeber", "verwendungszweck", "e-ref",
             "mandatsreferenz", "glaeubiger-id", "analyse-hauptkategorie", "analyse-unterkategorie", "analyse-umbuchung")
    col = {name: _col(header, name) for name in names}
    if col["beguenstigter/auftraggeber"] is None:  # spellings without the umlaut transliteration
        col["beguenstigter/auftraggeber"] = _col(header, "begunstigter/auftraggeber")
        col["iban beguenstigter/auftraggeber"] = _col(header, "iban begunstigter/auftraggeber")
    if col["glaeubiger-id"] is None:
        col["glaeubiger-id"] = _col(header, "glaubiger-id", "glaeubiger id")
    parts: dict[str, ParsedFile] = {}
    newest: dict[str, tuple[str, int]] = {}
    unread = 0
    for row in rows[start + 1:]:
        if not any(row) or row == header:
            continue
        day = parse_date(_cell(row, col["buchungstag"]))
        cents = parse_amount(_cell(row, col["betrag"]))
        reference = normalize_iban(_cell(row, col["referenzkonto"]))
        if not day or cents is None or not reference:
            unread += 1
            continue
        part = parts.get(reference)
        if part is None:
            name = squash(_cell(row, col["name referenzkonto"]))[:80]
            folded = fold(name)
            kind = "savings" if _FG_SAVINGS.search(folded) else ("credit" if _FG_CREDIT.search(folded) else "giro")
            iban = reference if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", reference) else None
            part = parts[reference] = ParsedFile("finanzguru", FINANZGURU_LABEL, account_type=kind, iban=iban,
                                                 name=name or None, bank=_finanzguru_bank(name))
            if iban is None:
                part.ref_last4 = _last4(reference)
                if kind == "credit":
                    # Only a card is keyed by its last four digits; a Girokonto/Tagesgeld without IBAN by its name
                    # (SEC4-01), found under an older import's csv:card:{last4} too (V4-back-01).
                    part.card_last4 = part.ref_last4
        transfer = fold(_cell(row, col["analyse-umbuchung"])) == "ja"
        counter_iban = normalize_iban(_cell(row, col["iban beguenstigter/auftraggeber"]))
        part.transactions.append({
            "booking_date": day, "value_date": day, "amount_cents": cents,
            "currency": (_cell(row, col["waehrung"]) or "EUR")[:3].upper(),
            "counterparty": _cell(row, col["beguenstigter/auftraggeber"]),
            "counterparty_iban": counter_iban if re.match(r"^[A-Z]{2}\d{2}", counter_iban) else None,
            "purpose": _cell(row, col["verwendungszweck"]), "booking_text": "",
            "e2e_ref": _cell(row, col["e-ref"]) or None, "mandate_ref": _cell(row, col["mandatsreferenz"]) or None,
            "creditor_id": _cell(row, col["glaeubiger-id"]) or None,
            "category_hint": _finanzguru_hint(_cell(row, col["analyse-hauptkategorie"]),
                                              _cell(row, col["analyse-unterkategorie"]), transfer),
            "status": "booked",
        })
        balance = parse_amount(_cell(row, col["kontostand"])) if _cell(row, col["kontostand"]) else None
        if balance is not None and abs(balance) > MAX_AMOUNT_CENTS:
            # An absurd Kontostand counts like an empty cell (SEC4-03).
            balance = None
            if IMPLAUSIBLE_BALANCE not in part.warnings:
                part.warnings.append(IMPLAUSIBLE_BALANCE)
        # The newest row of the account that has a Kontostand (the first one of that day in the file's order).
        if balance is not None and (reference not in newest or day > newest[reference][0]):
            newest[reference] = (day, balance)
    for reference, (day, balance) in newest.items():
        parts[reference].balance_date, parts[reference].balance_cents = day, balance
    out = list(parts.values())
    if out and unread:
        out[0].unread += unread
    amounts = [abs(t["amount_cents"]) for part in out for t in part.transactions]
    if any(a > MAX_AMOUNT_CENTS for a in amounts):
        raise ValueError(NOT_AMOUNTS)
    return out


def parse_csv(data: bytes, filename: str = "") -> ParsedFile:
    """One export of one account. A Finanzguru export with several accounts: use `parse_csv_parts`; here its first
    account only (with a warning)."""
    parts = parse_csv_parts(data, filename)
    if len(parts) > 1:
        parts[0].warnings.append("Diese Datei enthält mehrere Konten.")
    return parts[0]


def parse_csv_parts(data: bytes, filename: str = "") -> list[ParsedFile]:
    """Every account of an export: one ParsedFile for the single-account formats, one per Referenzkonto for a
    Finanzguru export (api-contract §3.15). Never empty."""
    try:
        return _parse_parts(data, filename)
    except csv.Error:
        raise ValueError(UNREADABLE) from None


def _finish(parsed: ParsedFile, lost: int) -> ParsedFile:
    if parsed.card and not parsed.name:
        parsed.name = "Kreditkarte"
    if parsed.card and not parsed.card_last4:
        parsed.card_last4 = _last4(parsed.card)
    if parsed.balance_cents is not None and abs(parsed.balance_cents) > MAX_AMOUNT_CENTS:
        # A misread or absurd balance never reaches an account (SEC4-03).
        parsed.balance_cents, parsed.balance_date = None, None
        if IMPLAUSIBLE_BALANCE not in parsed.warnings:
            parsed.warnings.append(IMPLAUSIBLE_BALANCE)
    for tx in parsed.transactions:
        tx["counterparty"] = squash(tx.get("counterparty"))
        tx["purpose"] = squash(tx.get("purpose"))
    lost += parsed.unread
    if lost:
        parsed.warnings.append(f"{lost} Zeilen konnten nicht gelesen werden." if lost > 1 else
                               "1 Zeile konnte nicht gelesen werden.")
    if not parsed.transactions and not parsed.warnings:
        parsed.warnings.append("Die Datei enthält keine erkennbaren Buchungen.")
    return parsed


def _parse_parts(data: bytes, filename: str) -> list[ParsedFile]:
    text = decode(data)
    table = _Table(text)
    rows = table.rows
    start = next((index for index, row in enumerate(rows[:40]) if _is_finanzguru(row)), None)
    if start is not None:
        table.settle(start)
        parts = _finanzguru(table.rows, start)
        if not parts:
            return [_finish(ParsedFile("finanzguru", FINANZGURU_LABEL), table.lost)]
        return [_finish(part, table.lost if index == 0 else 0) for index, part in enumerate(parts)]
    return [_parse(data, filename, table)]


def _parse(data: bytes, filename: str, table: Optional[_Table] = None) -> ParsedFile:
    table = table or _Table(decode(data))
    rows = table.rows
    if (start := _header_index(rows, "buchungsdatum", "zahlungsempf", "betrag")) is not None:
        parsed = ParsedFile("dkb_giro", "DKB Konto (CSV)", bank="DKB")
        table.settle(start)
        rows = table.rows
        _preamble(rows, start, parsed)
        _dkb_giro(rows, start, parsed)
    elif (start := _header_index(rows, "belegdatum", "beschreibung", "betrag")) is not None and _header_index(rows, "umsatz abgerechnet") is None:
        parsed = ParsedFile("dkb_card", "DKB Kreditkarte (CSV)", account_type="credit", bank="DKB")
        table.settle(start)
        rows = table.rows
        _preamble(rows, start, parsed)
        _dkb_card(rows, start, parsed, old=False)
    elif (start := _header_index(rows, "umsatz abgerechnet", "belegdatum")) is not None:
        parsed = ParsedFile("dkb_card_old", "DKB Kreditkarte (CSV, alt)", account_type="credit", bank="DKB")
        table.settle(start)
        rows = table.rows
        _preamble(rows, start, parsed)
        _dkb_card(rows, start, parsed, old=True)
    elif (start := _header_index(rows, "buchungstag", "auftraggeber / beg", "betrag")) is not None:
        parsed = ParsedFile("dkb_giro_old", "DKB Konto (CSV, alt)", bank="DKB")
        table.settle(start)
        rows = table.rows
        _preamble(rows, start, parsed)
        _dkb_giro_old(rows, start, parsed)
    elif (start := _header_index(rows, "transaction_id", "amount", "datetime")) is not None:
        parsed = ParsedFile("traderepublic", "Trade Republic (CSV)", bank="Trade Republic")
        parsed.name = "Trade Republic Konto"
        table.settle(start)
        rows = table.rows
        _trade_republic(rows, start, parsed)
    else:
        parsed = ParsedFile("generic", f"CSV {filename}".strip())
        _other_bank(rows, table, parsed)
    return _finish(parsed, table.lost)
