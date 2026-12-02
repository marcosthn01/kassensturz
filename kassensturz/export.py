"""`kassensturz export [datei] [--jahr 2026]`: every booking as a CSV file, only in the Terminal.

There is no full export over the network (security-model §3.13): a thief with the unlocked phone cannot
download everything at once. This file is the owner's own copy: IBANs in full, cells that a spreadsheet
could run as a formula are neutralised, the file is created 0600 and never through a link, and the
Terminal says plainly that it is not encrypted.
"""

from __future__ import annotations

import csv
import io
import os
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

from .db import Database
from .engine.taxonomy import Categories
from .engine.text import format_date_de

HEADER = ["Datum", "Wertstellung", "Konto", "Konto-IBAN", "Händler", "Gegenpartei", "IBAN Gegenpartei",
          "Text des Absenders", "Hauptkategorie", "Kategorie", "Betrag", "Währung", "Status", "Zwischen deinen Konten",
          "Ausgeschlossen", "Vertrag", "Notiz", "Stichwörter", "Gläubiger-ID", "Mandatsreferenz", "Aufteilung"]
FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n", "|", "%")
CLOUD_FOLDERS = ("Library/Mobile Documents", "Library/CloudStorage", "Dropbox", "Google Drive", "OneDrive")
UNENCRYPTED = ("Achtung: Die Datei ist NICHT verschlüsselt. Sie enthält alle Umsätze und volle IBANs. Lösch sie, wenn "
               "du sie nicht mehr brauchst, und leg sie nicht in iCloud, Dropbox oder einen geteilten Ordner.")


def safe_cell(value: Any) -> str:
    """A cell that Excel, Numbers or LibreOffice will not run as a formula."""
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ")
    return "'" + text if text[:1] in FORMULA_START else text


def _amount(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")


def rows(db: Database, year: Optional[int] = None) -> list[list[str]]:
    cats = Categories.load(db)
    where, params = "", ()
    if year is not None:
        where, params = "WHERE t.booking_date BETWEEN ? AND ?", (f"{year:04d}-01-01", f"{year:04d}-12-31")
    data = db.all(
        f"""SELECT t.id, t.booking_date, t.value_date, t.amount_cents, t.currency, t.counterparty, t.counterparty_iban,
                   t.purpose, t.merchant, t.merchant_override, t.category_id, t.status, t.is_transfer, t.excluded,
                   t.contract_id, t.note, t.tags, t.creditor_id, t.mandate_ref, a.name AS account_name,
                   a.iban AS account_iban
            FROM transactions t JOIN accounts a ON a.id=t.account_id {where}
            ORDER BY t.booking_date, t.id""", params)
    contracts = {c["id"]: c["user_name"] or c["name"] for c in db.all("SELECT id, name, user_name FROM contracts")}
    # A split booking (api-contract §3.4) is written once per part: the part's category and amount, and in
    # „Aufteilung“ which part of how many and the whole booking's amount.
    parts: dict[int, list[dict]] = {}
    for part in db.all("SELECT tx_id, category_id, amount_cents FROM splits ORDER BY tx_id, sort, id"):
        parts.setdefault(part["tx_id"], []).append(part)
    out = []
    for r in data:
        pieces = parts.get(r["id"])
        if not pieces or sum(p["amount_cents"] for p in pieces) != r["amount_cents"]:
            pieces = [{"category_id": r["category_id"], "amount_cents": r["amount_cents"]}]
        for index, piece in enumerate(pieces, start=1):
            group = cats.group(piece["category_id"])
            note = f"Teil {index} von {len(pieces)} (Buchung {_amount(int(r['amount_cents']))})" if len(pieces) > 1 else ""
            out.append([
                format_date_de(r["booking_date"]), format_date_de(r["value_date"]) if r["value_date"] else "",
                safe_cell(r["account_name"]), safe_cell(r["account_iban"] or ""), safe_cell(r["merchant_override"] or r["merchant"]),
                safe_cell(r["counterparty"]), safe_cell(r["counterparty_iban"] or ""), safe_cell(r["purpose"]),
                safe_cell(group["name"] if group else ""),
                safe_cell(cats.name(piece["category_id"]) if piece["category_id"] else ""),
                _amount(int(piece["amount_cents"])), safe_cell(r["currency"] or "EUR"),
                "gebucht" if r["status"] == "booked" else "vorgemerkt", "ja" if r["is_transfer"] else "",
                "ja" if r["excluded"] else "", safe_cell(contracts.get(r["contract_id"], "")), safe_cell(r["note"]),
                safe_cell(r["tags"]), safe_cell(r["creditor_id"] or ""), safe_cell(r["mandate_ref"] or ""), note,
            ])
    return out


def render(db: Database, year: Optional[int] = None) -> tuple[bytes, int]:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(HEADER)
    lines = rows(db, year)
    writer.writerows(lines)
    return ("﻿" + buffer.getvalue()).encode("utf-8"), len(lines)


def write_private(path: Path, data: bytes) -> None:
    """Create the file 0600 and never follow a link (O_EXCL: an existing file was removed before)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)


def in_cloud_folder(path: Path, home: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for name in CLOUD_FOLDERS:
        try:
            resolved.relative_to((home / name).resolve())
            return True
        except ValueError:
            continue
    return False


def default_name(year: Optional[int], today: Optional[date] = None) -> str:
    stamp = (today or date.today()).isoformat()
    return f"kassensturz-export-{year}-{stamp}.csv" if year else f"kassensturz-export-{stamp}.csv"


def command(config: Any, file: Optional[str] = None, year: Optional[int] = None, *,
            ask_line: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print,
            home: Optional[Path] = None, db: Optional[Database] = None) -> int:
    """0 written, 1 cancelled, 2 not possible."""
    from . import security_migration

    ask_line = ask_line or input
    if year is not None and not 2000 <= int(year) <= 2100:
        say("Bitte ein Jahr zwischen 2000 und 2100 angeben, z. B. --jahr 2026.")
        return 2
    path = Path(file).expanduser() if file else Path.cwd() / default_name(year)
    if path.suffix.lower() != ".csv":
        path = path.with_name(path.name + ".csv")
    if path.is_symlink():
        say("Dort liegt eine Verknüpfung. Kassensturz schreibt nicht durch Verknüpfungen; bitte einen anderen Namen wählen.")
        return 2
    if not path.parent.is_dir():
        say(f"Den Ordner {path.parent} gibt es nicht.")
        return 2
    own = db is None
    db = db or Database(config.db_path)
    try:
        if security_migration.pending(db, mac_mode=getattr(config, "mode", None) == "mac"):
            say("Bitte zuerst die Umstellung abschließen: kassensturz setup")
            return 2
        if in_cloud_folder(path, home or Path.home()):
            say("Dieser Ordner wird in die Cloud hochgeladen. Die Exportdatei ist nicht verschlüsselt.")
            if (ask_line("Trotzdem dort speichern? Zum Bestätigen „ja“ tippen: ") or "").strip().lower() != "ja":
                say("Abgebrochen.")
                return 1
        if path.exists():
            if (ask_line(f"{path.name} gibt es schon. Überschreiben? Zum Bestätigen „ja“ tippen: ") or "").strip().lower() != "ja":
                say("Abgebrochen.")
                return 1
            if not path.is_file():
                say("Dort liegt keine Datei. Abgebrochen.")
                return 2
            path.unlink()
        data, count = render(db, year)
        try:
            write_private(path, data)
        except OSError:
            say(f"Die Datei {path} ließ sich nicht schreiben.")
            return 2
    finally:
        if own:
            db.close()
    scope = f" aus {year}" if year else ""
    say(f"{count} Buchung(en){scope} gespeichert: {path}")
    say(UNENCRYPTED)
    return 0
