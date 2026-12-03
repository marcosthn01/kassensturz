"""Receipts from the Yahoo fetcher: import the spool, report its status (docs/build-plan.md §4, security-model §3.24).

The server never reads mail and holds no mail credential. The separate fetcher (``kassensturz_mail/``,
its own LaunchAgent and sandbox; this package never imports it) writes one small JSON file per receipt to
``<data>/mail-spool/``. Here, in the scheduler (not in blocked mode):

- every ``beleg-<32 hex>.json`` is opened without following links, checked against a strict schema and
  size, stored in the ``emails`` table and deleted; a link, a folder, an oversized or invalid file is
  refused and removed (a link is removed itself, never its target);
- the existing receipt matching then links receipts to bookings (``engine.pipeline.refresh``).

For a Yahoo receipt the ``emails`` row holds: ``message_id`` = ``yahoo:<id>`` (a hash of the mail's
Message-ID), ``sender_name`` = the merchant name from the fetcher's own sender list (never the mail's
display name), ``sender_addr`` = ``@<domain>`` (never the address), ``subject`` (one line, ≤ 120
characters, shown only as „Text des Absenders"), ``snippet`` = the order number or '', ``amounts``,
``merchant_hint`` and ``kind``.

``status()`` serves ``GET /api/mail/status``, the self-check row ``mail`` and ``kassensturz yahoo status``:
the fetcher's ``status.json`` (fixed codes and counts) and ``~/.config/kassensturz/yahoo.json`` (written
only by ``kassensturz yahoo einrichten``: the masked address, the date, sandbox yes/no).
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .db import Database, utcnow

log = logging.getLogger("kassensturz.mail")

SPOOL_NAME = "mail-spool"
STATUS_NAME = "status.json"
CONFIG_NAME = "yahoo.json"
RECEIPT_NAME = re.compile(r"beleg-([0-9a-f]{32})\.json\Z")
MAX_FILE = 16 * 1024
MAX_STATUS = 4 * 1024
MAX_PER_RUN = 500
STALE_HOURS = 2
KINDS = ("receipt", "invoice", "paypal", "price_change")
PAYING = ("receipt", "invoice", "paypal")
KEYS = {"format", "version", "id", "date", "sender_domain", "merchant", "merchant_hint", "kind", "amounts",
        "total_cents", "order_number", "subject", "fetched_at"}
DOMAIN = re.compile(r"(?=.{4,100}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z",
                    re.ASCII)
ORDER = re.compile(r"[A-Za-z0-9/-]{4,40}\Z")
SETUP_COMMAND = "kassensturz yahoo einrichten"
STATUS_COMMAND = "kassensturz yahoo status"

# One fixed German sentence per result code of the fetcher (kassensturz_mail/fetch.py CODES). The owner meets the
# fetcher everywhere under one name, „das Belege-Programm“ (app, self-check, Terminal); a setup sentence names what he
# sets up, „die E-Mail-Belege“, and never carries the command (that is `command`).
REDO_SETUP = "Richte die E-Mail-Belege am Mac neu ein."
TEXTS = {
    "ok": "Der letzte Abruf hat geklappt.",
    "partial": "Der letzte Abruf hat geklappt; weitere Mails holt der nächste Abruf.",
    "not_configured": f"Das App-Passwort für Yahoo fehlt. {REDO_SETUP}",
    "keychain": f"Das Belege-Programm konnte das App-Passwort nicht lesen. {REDO_SETUP}",
    "secret": "Das App-Passwort des Belege-Programms ist nicht so geschützt, wie es sein soll. Das Belege-Programm hat "
              f"es deshalb nicht benutzt. {REDO_SETUP}",
    "login_failed": "Yahoo hat die Anmeldung abgelehnt. Wurde das App-Passwort widerrufen? Richte die E-Mail-Belege am "
                    "Mac mit einem neuen App-Passwort neu ein.",
    "tls": "Die sichere Verbindung zu Yahoo ist fehlgeschlagen (Zertifikat). Das Belege-Programm hat nichts gesendet.",
    "network": "Yahoo war nicht erreichbar. Besteht eine Internetverbindung?",
    "timeout": "Yahoo hat nicht rechtzeitig geantwortet. Der nächste Abruf versucht es wieder.",
    "not_read_only": "Yahoo hat nicht bestätigt, dass das Postfach nur zum Lesen geöffnet ist. Das Belege-Programm hat "
                     "deshalb nichts gelesen.",
    "server": "Yahoo hat unerwartet geantwortet. Der nächste Abruf versucht es wieder.",
    "senders": "Die Absenderliste des Belege-Programms ist beschädigt. Es liest nichts, bis sie repariert ist.",
    "spool_full": "Es warten schon viele Belege darauf, dass Kassensturz sie übernimmt. Das Belege-Programm pausiert so "
                  "lange.",
    "spool_unsafe": "Der Ordner für die Belege ist kein normaler eigener Ordner. Das Belege-Programm schreibt dort nichts.",
    "internal": "Im Belege-Programm ist ein unerwarteter Fehler aufgetreten.",
    "stuck": "Eine Mail ließ sich zweimal hintereinander nicht fertig lesen. Das Belege-Programm hat sie übersprungen; "
             "der nächste Abruf macht mit den neueren weiter.",
}
UNKNOWN_TEXT = "Das Belege-Programm hat einen unbekannten Zustand gemeldet."
OK_CODES = ("ok", "partial")
# Codes that need a new setup rather than a look at the status.
SETUP_CODES = ("not_configured", "login_failed", "keychain", "secret")


def spool_dir(data_dir: Any) -> Path:
    return Path(data_dir) / SPOOL_NAME


def config_dir(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".config" / "kassensturz"


# -- import ------------------------------------------------------------------------------------------


def _line(value: Any, limit: int, *, empty: bool = False) -> Optional[str]:
    """A one-line printable string of at most ``limit`` characters, else None. Direction marks are not printable:
    a receipt that carries one is refused as a whole, so none is ever stored (QA-11; the fetcher already writes
    every field through engine.text.subject_text, which removes them)."""
    if not isinstance(value, str) or len(value) > limit or (not value and not empty):
        return None
    if any(not ch.isprintable() for ch in value) or value != value.strip():
        return None
    return value


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10_000_000


def validate(data: Any, file_id: str, today: date) -> Optional[dict]:
    """The checked record of one spool file, or None. Every key and type is fixed (fail closed)."""
    if not isinstance(data, dict) or set(data) != KEYS:
        return None
    if data["format"] != "kassensturz-beleg" or data["version"] != 1 or data["id"] != file_id:
        return None
    try:
        day = date.fromisoformat(data["date"]) if isinstance(data["date"], str) and len(data["date"]) == 10 else None
    except ValueError:
        day = None
    if day is None or day > today + timedelta(days=2) or day < today - timedelta(days=400):
        return None
    domain = data["sender_domain"]
    if not isinstance(domain, str) or not DOMAIN.fullmatch(domain):
        return None
    merchant = _line(data["merchant"], 40)
    hint = None if data["merchant_hint"] is None else _line(data["merchant_hint"], 60)
    subject = _line(data["subject"], 120, empty=True)
    if merchant is None or subject is None or (data["merchant_hint"] is not None and hint is None):
        return None
    kind = data["kind"]
    amounts = data["amounts"]
    if kind not in KINDS or not isinstance(amounts, list) or len(amounts) > 6 or not all(_positive_int(a) for a in amounts):
        return None
    if kind in PAYING and not amounts:
        return None
    total = data["total_cents"]
    if total is not None and not (_positive_int(total) and total in amounts):
        return None
    order = data["order_number"]
    if order is not None and not (isinstance(order, str) and ORDER.fullmatch(order)):
        return None
    if _line(data["fetched_at"], 40) is None:
        return None
    return {"id": file_id, "date": day.isoformat(), "domain": domain, "merchant": merchant, "hint": hint,
            "kind": kind, "amounts": list(amounts), "order": order or "", "subject": subject}


def _read(path: Path) -> tuple[Optional[bytes], str]:
    """(content, "") for a regular small file opened without following links; else (None, reason)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None, "link"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None, "special"
        if info.st_size > MAX_FILE:
            return None, "size"
        data = os.read(fd, MAX_FILE + 1)
    except OSError:
        return None, "read"
    finally:
        os.close(fd)
    return (data, "") if len(data) <= MAX_FILE else (None, "size")


def _remove(path: Path) -> None:
    try:
        os.unlink(path)  # a link is removed itself, never what it points to
    except IsADirectoryError:
        log.warning("Im Beleg-Ordner liegt ein Ordner mit dem Namen eines Belegs; er bleibt liegen.")
    except OSError:
        pass


def safe_spool(data_dir: Any) -> Optional[Path]:
    """The spool folder when it is our own real folder; None when it is missing, a link or foreign."""
    folder = spool_dir(data_dir)
    try:
        info = os.lstat(folder)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        log.warning("Der Beleg-Ordner ist kein normaler Ordner; Kassensturz übernimmt nichts daraus.")
        return None
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        log.warning("Der Beleg-Ordner gehört einem anderen Benutzer; Kassensturz übernimmt nichts daraus.")
        return None
    return folder


def import_spool(db: Database, data_dir: Any, *, today: Optional[date] = None) -> dict:
    """Import and delete waiting receipt files. → {imported, duplicates, refused}."""
    today = today or date.today()
    stats = {"imported": 0, "duplicates": 0, "refused": 0}
    folder = safe_spool(data_dir) if data_dir is not None else None
    if folder is None:
        return stats
    try:
        with os.scandir(folder) as entries:
            names = sorted(entry.name for entry in entries if RECEIPT_NAME.fullmatch(entry.name))[:MAX_PER_RUN]
    except OSError:
        return stats
    accepted: list = []
    for name in names:
        path = folder / name
        raw, reason = _read(path)
        record = None
        if raw is not None:
            try:
                record = validate(json.loads(raw.decode("utf-8")), RECEIPT_NAME.fullmatch(name).group(1), today)
            except (UnicodeDecodeError, ValueError):
                record = None
        if record is None:
            stats["refused"] += 1
            log.warning("Beleg-Datei abgelehnt (%s)", reason or "ungültiger Inhalt")
            _remove(path)
            continue
        accepted.append((path, record))
    if not accepted:
        return stats
    now = utcnow()
    with db.transaction():
        for _path, record in accepted:
            amounts = json.dumps(record["amounts"])
            sender_addr = "@" + record["domain"]
            if record["order"] and db.scalar(
                    "SELECT 1 FROM emails WHERE sender_addr=? AND snippet=? AND amounts=? AND kind=? LIMIT 1",
                    (sender_addr, record["order"], amounts, record["kind"])):
                stats["duplicates"] += 1  # the same order again (order and shipping confirmation)
                continue
            cursor = db.execute(
                """INSERT OR IGNORE INTO emails(connection_id, message_id, date, sender_name, sender_addr, subject, snippet,
                                                amounts, merchant_hint, kind, created_at)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("yahoo:" + record["id"], record["date"], record["merchant"], sender_addr, record["subject"],
                 record["order"], amounts, record["hint"], record["kind"], now),
            )
            if getattr(cursor, "rowcount", 1) == 0:
                stats["duplicates"] += 1
            else:
                stats["imported"] += 1
    for path, _record in accepted:
        _remove(path)
    return stats


def pending_count(data_dir: Any) -> int:
    """Receipt files waiting in the spool for the server."""
    folder = safe_spool(data_dir)
    if folder is None:
        return 0
    try:
        with os.scandir(folder) as entries:
            return sum(1 for entry in entries if RECEIPT_NAME.fullmatch(entry.name))
    except OSError:
        return 0


def imported_count(db: Database) -> int:
    return int(db.scalar("SELECT COUNT(*) FROM emails WHERE message_id LIKE 'yahoo:%'") or 0)


# -- status ------------------------------------------------------------------------------------------


def _read_small_json(path: Path, limit: int) -> Optional[dict]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        data = os.read(fd, limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _moment(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100_000 else 0


def read_config(home: Optional[Path] = None) -> Optional[dict]:
    """``~/.config/kassensturz/yahoo.json`` (only `kassensturz yahoo einrichten` writes it), checked."""
    data = _read_small_json(config_dir(home) / CONFIG_NAME, MAX_STATUS)
    if not data or data.get("format") != "kassensturz-yahoo":
        return None
    masked = data.get("address_masked")
    since = _moment(data.get("configured_at"))
    if not isinstance(masked, str) or not 3 <= len(masked) <= 120 or since is None:
        return None
    # Only an explicit `true` counts as sandboxed: a missing or broken key never reads as protected.
    return {"address_masked": masked, "configured_at": since, "sandbox": data.get("sandbox") is True,
            "sandbox_declined_at": data.get("sandbox_declined_at") if isinstance(data.get("sandbox_declined_at"), str) else None}


def read_fetcher_status(data_dir: Any) -> Optional[dict]:
    """The fetcher's ``status.json``, checked: only known codes, times and counts survive."""
    data = _read_small_json(spool_dir(data_dir) / STATUS_NAME, MAX_STATUS)
    if not data or data.get("format") != "kassensturz-abholer":
        return None
    last_run = _moment(data.get("last_run"))
    if last_run is None:
        return None
    result = data.get("result") if data.get("result") in TEXTS else "unknown"
    return {"last_run": last_run, "last_success": _moment(data.get("last_success")), "result": result,
            "found": _count(data.get("found")), "read": _count(data.get("read")),
            "unverified": _count(data.get("unverified")), "more": data.get("more") is True}


def mask_address(address: str) -> str:
    """„m…@yahoo.de“: the first character of the local part and the domain."""
    text = str(address or "").strip()
    if "@" not in text:
        return "…"
    local, domain = text.rsplit("@", 1)
    return f"{local[:1]}…@{domain}"


def masked_or_none(value: Any) -> Optional[str]:
    """A stored address masked once more for the app (security-model §3.23): `None` unless it comes out as
    „x…@domain“, so a full address can never leave the server even if yahoo.json held one."""
    masked = mask_address(value) if isinstance(value, str) else ""
    return masked if "…" in masked and "@" in masked and len(masked) <= 120 else None


def german_moment(moment: datetime) -> str:
    """„1. Dez., 10:30 Uhr“ (the year only when it is not this year), like every time in the app."""
    from .engine.text import format_moment_de

    return format_moment_de(moment)


def status(data_dir: Any, *, home: Optional[Path] = None, now: Optional[datetime] = None, mac: bool = True,
           db: Optional[Database] = None) -> dict:
    """The fetcher's state for the app, the self-check and the Terminal. No mail text, no full address."""
    now = now or datetime.now(timezone.utc)
    imported = imported_count(db) if db is not None else 0
    base = {"available": mac, "configured": False, "address": None, "state": "off", "last_run": None, "count": None,
            "imported": imported, "error": None, "sandbox": None, "stale": False}
    if not mac:
        return {**base, "text": "Belege aus deinem Yahoo-Postfach gibt es nur in der Installation auf deinem Mac.",
                "command": None}
    config = read_config(home)
    if config is None:
        # Plain text; the command is `command` (shown as copyable text, api-contract §3.20).
        return {**base, "text": "Nicht eingerichtet (freiwillig).", "command": SETUP_COMMAND}
    report = read_fetcher_status(data_dir)
    out = {**base, "configured": True, "address": masked_or_none(config["address_masked"]), "sandbox": config["sandbox"]}
    limit = timedelta(hours=STALE_HOURS)
    if report is None or report["last_run"] < config["configured_at"]:
        stale = now - config["configured_at"] > limit
        out.update(state="warn" if stale else "waiting", stale=stale)
        out["text"] = ("Eingerichtet, aber seit über 2 Stunden kein Abruf. Ist der Mac wach und angemeldet?" if stale
                       else "Eingerichtet. Der erste Abruf steht noch aus.")
        out["command"] = STATUS_COMMAND
        return out
    out.update(last_run=report["last_run"].isoformat(timespec="seconds"), count=report["found"])
    stale = now - report["last_run"] > limit
    result = report["result"]
    if result not in OK_CODES:
        error = TEXTS.get(result, UNKNOWN_TEXT)
        out.update(state="warn", error=error, stale=stale,
                   text=f"Letzter Abruf: {german_moment(report['last_run'])}. {error}",
                   command=SETUP_COMMAND if result in SETUP_CODES else STATUS_COMMAND)
        return out
    found = report["found"]
    news = "keine neuen Belege" if found == 0 else "1 neuer Beleg" if found == 1 else f"{found} neue Belege"
    text = f"Letzter Abruf: {german_moment(report['last_run'])} · {news}."
    if report["unverified"]:
        text += (f" {report['unverified']} Mail(s) ließen sich nicht als echt bestätigen (Absender-Prüfung von Yahoo) "
                 "und wurden übersprungen.")
    if stale:
        out.update(state="warn", stale=True, command=STATUS_COMMAND,
                   text=text + " Seit über 2 Stunden kein Abruf. Ist der Mac wach und angemeldet?")
        return out
    if result == "partial":
        text += " Weitere Mails holt der nächste Abruf."
    out.update(state="ok", text=text, command=STATUS_COMMAND)
    return out
