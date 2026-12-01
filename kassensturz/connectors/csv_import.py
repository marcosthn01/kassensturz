"""Read bank exports: DKB (current and pre-2023 formats, account and Visa), the Trade Republic
transaction export, and generic CSV files of other banks (ING, Sparkasse, N26, comdirect …).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Optional

from ..engine.text import fold, normalize_iban, parse_amount, parse_date, squash


@dataclass
class ParsedFile:
    format: str
    label: str
    account_type: str = "giro"
    iban: Optional[str] = None
    card: Optional[str] = None
    name: Optional[str] = None
    balance_cents: Optional[int] = None
    balance_date: Optional[str] = None
    transactions: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trades: int = 0  # Trade Republic: bookings that bought or sold a security (holdings, engine.wealth)


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _rows(text: str) -> list[list[str]]:
    sample = "\n".join(text.splitlines()[:30])
    counts = {d: sample.count(d) for d in (";", ",", "\t")}
    delimiter = max(counts, key=counts.get) if any(counts.values()) else ";"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, quotechar='"')
    return [[cell.strip().strip("﻿") for cell in row] for row in reader]


def _header_index(rows: list[list[str]], *needles: str) -> Optional[int]:
    for index, row in enumerate(rows[:40]):
        folded = [fold(cell) for cell in row]
        if all(any(needle in cell for cell in folded) for needle in needles):
            return index
    return None


def _col(header: list[str], *names: str) -> Optional[int]:
    folded = [fold(h) for h in header]
    for name in names:
        for index, cell in enumerate(folded):
            if cell == name:
                return index
    for name in names:
        for index, cell in enumerate(folded):
            if cell.startswith(name):
                return index
    return None


def _cell(row: list[str], index: Optional[int]) -> str:
    return row[index].strip() if index is not None and index < len(row) else ""


def _preamble(rows: list[list[str]], upto: int, parsed: ParsedFile) -> None:
    for row in rows[:upto]:
        if not row:
            continue
        key = fold(row[0])
        values = [c for c in row[1:] if c]
        if not values:
            continue
        if key.startswith(("kontostand vom", "saldo vom")):
            parsed.balance_cents = parse_amount(values[0])
            match = re.search(r"(\d{1,2}\.\d{1,2}\.\d{2,4})", row[0])
            parsed.balance_date = parse_date(match.group(1)) if match else None
        elif key.startswith("saldo"):
            parsed.balance_cents = parse_amount(values[0])
        elif key.startswith("kontonummer"):
            iban = re.search(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", values[0].replace(" ", ""))
            parsed.iban = iban.group(0) if iban else None
            parsed.name = values[0].split("/")[-1].strip() if "/" in values[0] else parsed.name
        elif key in ("girokonto", "tagesgeld", "girokonto u18", "dkb festgeld", "gemeinschaftskonto") or "konto" in key:
            iban = re.search(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", values[0].replace(" ", ""))
            if iban:
                parsed.iban = iban.group(0)
                parsed.name = row[0]
                if "tagesgeld" in key or "festgeld" in key:
                    parsed.account_type = "savings"
        elif key in ("karte", "kreditkarte:", "kreditkarte"):
            parsed.card = values[-1]
            parsed.name = values[0] if len(values) > 1 else "Kreditkarte"


def _dkb_giro(rows: list[list[str]], start: int, parsed: ParsedFile) -> None:
    header = rows[start]
    c_date, c_value = _col(header, "buchungsdatum"), _col(header, "wertstellung")
    c_status = _col(header, "status")
    c_payer, c_payee = _col(header, "zahlungspflichtige*r", "zahlungspflichtige"), _col(header, "zahlungsempfanger*in", "zahlungsempfaenger*in", "zahlungsempfaenger")
    c_purpose, c_type, c_iban = _col(header, "verwendungszweck"), _col(header, "umsatztyp"), _col(header, "iban")
    c_amount = _col(header, "betrag (eur)", "betrag (€)", "betrag")
    c_creditor, c_mandate, c_ref = _col(header, "glaubiger-id", "glaeubiger-id"), _col(header, "mandatsreferenz"), _col(header, "kundenreferenz")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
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
    c_party, c_purpose = _col(header, "auftraggeber / begunstigter", "auftraggeber / beguenstigter", "auftraggeber"), _col(header, "verwendungszweck")
    c_account, c_amount = _col(header, "kontonummer"), _col(header, "betrag (eur)", "betrag")
    c_creditor, c_mandate, c_ref = _col(header, "glaubiger-id", "glaeubiger-id"), _col(header, "mandatsreferenz"), _col(header, "kundenreferenz")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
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
    c_status = _col(header, "status") if not old else _col(header, "umsatz abgerechnet")
    c_type = _col(header, "umsatztyp")
    for row in rows[start + 1:]:
        day, cents = parse_date(_cell(row, c_date) or _cell(row, c_value)), parse_amount(_cell(row, c_amount))
        if not day or cents is None:
            continue
        status = fold(_cell(row, c_status))
        pending = status.startswith("vorgemerkt") or (old and status.startswith("nein"))
        text = _cell(row, c_text)
        parsed.transactions.append({
            "booking_date": day, "value_date": parse_date(_cell(row, c_value)) or day, "amount_cents": cents,
            "counterparty": text, "purpose": text, "booking_text": _cell(row, c_type) or "Kreditkarte",
            "status": "pending" if pending and not old else "booked",
        })


ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
TRADE = re.compile(r"buy|sell|trade|saving|sparplan|order|round|spare|saveback|kauf")
NOT_TRADE = re.compile(r"dividend|distribution|interest|zins|tax|steuer|coupon|fee|gebuehr|gebühr")
BUY = re.compile(r"buy|kauf|saving|sparplan|round|spare|saveback")
SELL = re.compile(r"sell|verkauf")


def _decimal(text: str) -> Optional[Decimal]:
    """A number as the TR export writes it (``1.2``, ``0.123456``, ``1,5``). None when unreadable."""
    value = (text or "").strip().replace(" ", "")
    if not value:
        return None
    if "," in value and "." not in value:
        value = value.replace(",", ".")
    elif "," in value and "." in value:
        value = value.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", value):
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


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
        day = parse_date(_cell(row, col["date"]) or _cell(row, col["datetime"]))
        raw = _cell(row, col["amount"])
        if not day:
            continue
        try:
            cents = int(round(float(raw.replace(",", "")) * 100)) if re.fullmatch(r"-?[\d,]*\.?\d+", raw) else parse_amount(raw)
        except ValueError:
            cents = parse_amount(raw)
        kind = fold(f"{_cell(row, col['category'])} {_cell(row, col['type'])}")
        if not cents:
            if ISIN.fullmatch(_cell(row, col["symbol"]).upper()) and _decimal(_cell(row, col["shares"])):
                no_cash += 1  # shares without money (a gift, a split, a transfer in): not in the history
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
            tx["raw"] = {"tr": trade}
            parsed.trades += 1
        parsed.transactions.append(tx)
    if no_cash:
        parsed.warnings.append(f"{no_cash} Wertpapier-Buchung(en) ohne Geldbetrag (z. B. Geschenk-Aktien oder ein Übertrag) "
                               "zählen nicht zum Depotbestand. Prüfe die Stückzahlen im Depot.")


def _generic(rows: list[list[str]], parsed: ParsedFile) -> None:
    date_names = ("buchungstag", "buchungsdatum", "buchung", "datum", "date", "booking date", "belegdatum", "valuta", "wertstellung")
    start = None
    for index, row in enumerate(rows[:40]):
        if _col(row, *date_names) is not None and (_col(row, "betrag", "amount", "umsatz", "wert", "soll", "haben", "betrag (eur)") is not None):
            start = index
            break
    if start is None:
        parsed.warnings.append("Keine Spalten für Datum und Betrag gefunden.")
        return
    header = rows[start]
    c_date = _col(header, *date_names)
    c_value = _col(header, "wertstellung", "valuta", "value date")
    c_amount = _col(header, "betrag (eur)", "betrag", "amount (eur)", "amount", "umsatz", "wert")
    c_debit, c_credit = _col(header, "soll", "debit"), _col(header, "haben", "credit")
    c_party = _col(header, "zahlungsempfanger", "zahlungsempfaenger", "empfanger", "empfaenger", "auftraggeber/empfanger",
                   "auftraggeber/empfaenger", "auftraggeber", "beguenstigter/zahlungspflichtiger", "name", "payee", "partner name",
                   "gegenkonto name", "beschreibung", "merchant")
    c_purpose = _col(header, "verwendungszweck", "zweck", "payment reference", "description", "beschreibung", "memo", "notiz", "text")
    c_iban = _col(header, "iban", "kontonummer/iban", "kontonummer", "account number", "partner iban")
    c_text = _col(header, "buchungstext", "umsatzart", "transaction type", "type", "art")
    for row in rows[start + 1:]:
        day = parse_date(_cell(row, c_date))
        if not day:
            continue
        cents = parse_amount(_cell(row, c_amount)) if c_amount is not None else None
        if cents is None and (c_debit is not None or c_credit is not None):
            debit, credit = parse_amount(_cell(row, c_debit)), parse_amount(_cell(row, c_credit))
            cents = (credit or 0) - abs(debit or 0) if (debit or credit) else None
        if cents is None:
            continue
        iban = normalize_iban(_cell(row, c_iban))
        parsed.transactions.append({
            "booking_date": day, "value_date": parse_date(_cell(row, c_value)) or day, "amount_cents": cents,
            "counterparty": _cell(row, c_party), "purpose": _cell(row, c_purpose) if c_purpose != c_party else "",
            "counterparty_iban": iban if re.match(r"^[A-Z]{2}\d{2}", iban) else None, "booking_text": _cell(row, c_text),
        })


def parse_csv(data: bytes, filename: str = "") -> ParsedFile:
    text = decode(data)
    rows = _rows(text)
    if (start := _header_index(rows, "buchungsdatum", "zahlungsempf", "betrag")) is not None:
        parsed = ParsedFile("dkb_giro", "DKB Konto (CSV)")
        _preamble(rows, start, parsed)
        _dkb_giro(rows, start, parsed)
    elif (start := _header_index(rows, "belegdatum", "beschreibung", "betrag")) is not None and _header_index(rows, "umsatz abgerechnet") is None:
        parsed = ParsedFile("dkb_card", "DKB Kreditkarte (CSV)", account_type="credit")
        _preamble(rows, start, parsed)
        _dkb_card(rows, start, parsed, old=False)
    elif (start := _header_index(rows, "umsatz abgerechnet", "belegdatum")) is not None:
        parsed = ParsedFile("dkb_card_old", "DKB Kreditkarte (CSV, alt)", account_type="credit")
        _preamble(rows, start, parsed)
        _dkb_card(rows, start, parsed, old=True)
    elif (start := _header_index(rows, "buchungstag", "auftraggeber / beg", "betrag")) is not None:
        parsed = ParsedFile("dkb_giro_old", "DKB Konto (CSV, alt)")
        _preamble(rows, start, parsed)
        _dkb_giro_old(rows, start, parsed)
    elif (start := _header_index(rows, "transaction_id", "amount", "datetime")) is not None:
        parsed = ParsedFile("traderepublic", "Trade Republic (CSV)")
        parsed.name = "Trade Republic Konto"
        _trade_republic(rows, start, parsed)
    else:
        parsed = ParsedFile("generic", f"CSV {filename}".strip())
        _generic(rows, parsed)
    if parsed.card and not parsed.name:
        parsed.name = "Kreditkarte"
    for tx in parsed.transactions:
        tx["counterparty"] = squash(tx.get("counterparty"))
        tx["purpose"] = squash(tx.get("purpose"))
    if not parsed.transactions and not parsed.warnings:
        parsed.warnings.append("Die Datei enthält keine erkennbaren Buchungen.")
    return parsed
