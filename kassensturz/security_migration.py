"""One-time switch to the read-only installation (security-model §3.2, §4.8).

Runs only in the Terminal, inside `kassensturz setup`, never at server start. Until it has run, the
server serves no data: on a database that still holds removed connectors' credentials in every
mode, on a mac-mode installation until the whole switch (including the new password) is done.

    report = prepare(db, data_dir, old_password)   steps 2–9: to-do list, wipe, drop `secrets`
    finish(db, new_password, old_vault_key=report.vault_key)   step 10: new password, new vault key
    run_interactive(db, data_dir)                  both, with the questions and output in German

The to-do list names only types, dates and mail hosts, never a secret value. It is stored in
`settings.security_migration`; only `kassensturz umstieg erledigt` ticks items off.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from cryptography.fernet import Fernet, InvalidToken

from .db import KEPT_CONNECTION_TYPES, SECURITY_VERSION, Database
from .security import AuthError, Security, VaultLocked, password_problem

log = logging.getLogger("kassensturz.migration")

SETTING = "security_migration"
REMOVED_LABELS = {
    "fints": "DKB über FinTS",
    "dkb_web": "DKB-Web-Login",
    "traderepublic": "Trade Republic (live)",
    "imap": "E-Mail-Belege",
}
# Mail hosts of the old IMAP connector's providers, to name the host in the to-do list.
MAIL_HOSTS = {
    "yahoo": "imap.mail.yahoo.com", "gmail": "imap.gmail.com", "gmx": "imap.gmx.net", "webde": "imap.web.de",
    "icloud": "imap.mail.me.com", "outlook": "outlook.office365.com", "tonline": "secureimap.t-online.de", "posteo": "posteo.de",
}
OLD_FILES = (".netzwerk", ".dkb-web", ".vaultkey")
STALE_BACKUP_AGE = 3600  # seconds
MIN_PASSWORD = 12
MAX_PASSWORD = 1024
HOSTNAME = re.compile(r"[A-Za-z0-9.-]{1,253}")
KEY_LOST = "Der Bankschlüssel ließ sich nicht übernehmen. Am Mac: kassensturz bank --neuer-schluessel"
SAME_PASSWORD = ("Das neue Passwort muss sich vom bisherigen unterscheiden: alte Kopien und Sicherungen "
                 "sind nur durch das alte Passwort geschützt.")


class MigrationError(Exception):
    """A German message for the Terminal."""


@dataclass
class Report:
    removed: list[str]
    had_secrets: bool
    had_keyfile: bool
    todos: list[dict]
    already_done: bool = False
    vault_key: Optional[bytes] = field(default=None, repr=False)  # in memory only, for finish()
    old_install: bool = False  # a database with a password, connections or accounts from before

    @property
    def brand_new(self) -> bool:
        """Nothing from before: no password, no removed connector, no secrets, no key file, no data."""
        return not (self.removed or self.had_secrets or self.had_keyfile or self.old_install)


class _Undecryptable(Exception):
    pass


# -- state -------------------------------------------------------------------------------------


def completed(db: Database) -> bool:
    setting = db.get_setting(SETTING) or {}
    return bool(isinstance(setting, dict) and setting.get("completed"))


def pending(db: Database, *, mac_mode: bool) -> bool:
    """True while the server must stay in blocked mode `migration`."""
    if db.security_migration_pending:
        return True
    return bool(mac_mode and not completed(db))


def todos(db: Database) -> list[dict]:
    setting = db.get_setting(SETTING) or {}
    return [dict(t) for t in setting.get("todos") or []] if isinstance(setting, dict) else []


def open_todos(db: Database) -> list[dict]:
    return [t for t in todos(db) if not t.get("done")]


def mark_done(db: Database, todo_id: str) -> bool:
    setting = db.get_setting(SETTING) or {}
    changed = False
    for item in setting.get("todos") or []:
        if item.get("id") == todo_id and not item.get("done"):
            item["done"] = True
            item["done_at"] = _now().isoformat(timespec="seconds")
            changed = True
    if changed:
        db.set_setting(SETTING, setting)
    return changed


def check_new_password(password: str) -> None:
    """Policy for the new password (security-model §3.6): the one in security.py, shared by every
    place that sets a password."""
    problem = password_problem(password)
    if problem:
        raise MigrationError(problem)


# -- steps 2–9 ---------------------------------------------------------------------------------


def prepare(db: Database, data_dir: Path | str, old_password: Optional[str] = None, *,
            tempdir: Optional[Path | str] = None) -> Report:
    """Steps 2–9 of §3.2. Idempotent: a second run changes nothing."""
    data_dir = Path(data_dir)
    keyfile = data_dir / ".vaultkey"
    vault_key = _old_vault_key(db, keyfile, old_password)
    setting = db.get_setting(SETTING)
    if db.security_migration_pending or not isinstance(setting, dict):
        report = _switch(db, vault_key, keyfile.exists())
    else:
        report = Report(removed=list(setting.get("removed") or []), had_secrets=bool(setting.get("had_secrets")),
                        had_keyfile=bool(setting.get("had_keyfile")), todos=todos(db), already_done=True,
                        old_install=_old_install(setting))
    report.vault_key = vault_key
    setting = db.get_setting(SETTING) or {}
    if not setting.get("cleanup_done"):
        _cleanup(db, data_dir, tempdir)
        setting = db.get_setting(SETTING) or {}
        setting["cleanup_done"] = True
        db.set_setting(SETTING, setting)
    else:
        _delete_old_files(data_dir)
    db.migrate()  # migrations that come after the read-only one
    return report


def _old_vault_key(db: Database, keyfile: Path, old_password: Optional[str]) -> Optional[bytes]:
    if db.get_setting("auth") is None:
        return None  # never set up, or reset: nothing can be decrypted
    security = Security(db)
    if old_password:
        try:
            security.verify_password(old_password, "terminal")
        except AuthError as exc:
            raise MigrationError("Das bisherige Passwort stimmt nicht.") from exc
        try:
            return security.unwrap_vault_key(old_password)
        except VaultLocked as exc:
            raise MigrationError("Der Tresor lässt sich mit diesem Passwort nicht öffnen.") from exc
    if keyfile.is_file() and not keyfile.is_symlink():
        try:
            key = keyfile.read_bytes().strip()
            Fernet(key)
            return key
        except (OSError, ValueError):
            pass
    raise MigrationError("Bitte gib dein bisheriges Kassensturz-Passwort ein.")


def _open(fernet: Optional[Fernet], blob: Any) -> Any:
    if blob is None:
        return None
    if fernet is None:
        raise _Undecryptable()
    try:
        return json.loads(fernet.decrypt(bytes(blob)).decode("utf-8"))
    except (InvalidToken, ValueError, TypeError):
        raise _Undecryptable() from None


def _switch(db: Database, vault_key: Optional[bytes], had_keyfile: bool) -> Report:
    """Steps 2–5 in one transaction: list, wipe, detach, delete, move the EB blobs, drop `secrets`."""
    columns = db.columns("connections")
    old_schema = "secrets" in columns
    rows = db.all("SELECT * FROM connections ORDER BY id")
    fernet = Fernet(vault_key) if vault_key else None
    removed = [r for r in rows if r["type"] not in KEPT_CONNECTION_TYPES]
    kept_eb = [r for r in rows if r["type"] == "enablebanking"]
    had_secrets = old_schema and any(r.get("secrets") is not None or r.get("state") is not None for r in rows)

    # Step 2: what the owner has to change, from types, dates and hosts only.
    found: dict[str, Any] = {"types": {r["type"] for r in removed}, "tr_until": None, "mail_hosts": []}
    for row in removed:
        config = _json(row.get("config"))
        if row["type"] == "traderepublic" and old_schema:
            try:
                state = _open(fernet, row.get("state")) or {}
            except _Undecryptable:
                state = {}
            until = _cookie_expiry(state)
            if until and (found["tr_until"] is None or until > found["tr_until"]):
                found["tr_until"] = until
        if row["type"] == "imap":
            host = MAIL_HOSTS.get(str(config.get("provider") or ""))
            custom = str(config.get("host") or "").strip()
            if not host and custom and HOSTNAME.fullmatch(custom):
                host = custom.lower()
            if host and host not in found["mail_hosts"]:
                found["mail_hosts"].append(host)
    found["eb"] = bool(kept_eb) and old_schema  # a key pasted through the old web form existed as a file
    found["old_install"] = bool(db.get_setting("auth") is not None or rows or db.scalar("SELECT 1 FROM accounts LIMIT 1"))
    found["push"] = bool(db.get_setting("push_subscriptions"))
    found["wallet_link"] = bool(db.get_setting("wallet_token"))
    found["wallet_file"] = bool(db.get_setting("wallet_file") or db.scalar("SELECT 1 FROM wallet_events LIMIT 1"))
    todo_list = build_todos(found, had_secrets=had_secrets, had_keyfile=had_keyfile)

    # Step 4 (prepared in memory): each EB connection's secrets and state become one vault blob.
    moved: list[tuple] = []
    if old_schema:
        for row in kept_eb:
            config = _json(row.get("config"))
            config.pop("redirect_url", None)  # not a setting any more
            try:
                secrets_ = _open(fernet, row.get("secrets")) or {}
                state = _open(fernet, row.get("state")) or {}
            except _Undecryptable:
                secrets_, state = None, None
            if secrets_ is None or fernet is None or not secrets_.get("private_key"):
                moved.append((None, None, json.dumps(config), "new", KEY_LOST if row.get("secrets") is not None else None, row["id"]))
                continue
            if config.get("app_id"):
                config.setdefault("checked_at", _now().isoformat(timespec="seconds"))
            blob = fernet.encrypt(json.dumps({"secrets": secrets_, "state": state}).encode("utf-8"))
            consent = state.get("valid_until") if state.get("session_id") and isinstance(state.get("valid_until"), str) else None
            moved.append((blob, consent, json.dumps(config), row["status"], row["last_error"], row["id"]))

    setting = {
        "date": _now().isoformat(timespec="seconds"),
        "removed": sorted(found["types"]),
        "had_secrets": had_secrets,
        "had_keyfile": had_keyfile,
        "old_install": found["old_install"],  # setup offers to delete Time Machine snapshots only after an old install
        "todos": todo_list,
        "cleanup_done": False,
        "completed": None,
    }
    con = db.conn()
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        if "vault_blob" not in columns:
            con.execute("ALTER TABLE connections ADD COLUMN vault_blob BLOB")
        if "consent_until" not in columns:
            con.execute("ALTER TABLE connections ADD COLUMN consent_until TEXT")
        # Step 3: wipe, detach and delete every removed connection (receipts and accounts stay).
        for row in removed:
            con.execute("UPDATE emails SET connection_id=NULL WHERE connection_id=?", (row["id"],))
            con.execute("UPDATE accounts SET connection_id=NULL WHERE connection_id=?", (row["id"],))
            con.execute("DELETE FROM sync_log WHERE connection_id=?", (row["id"],))
            if old_schema:
                con.execute("UPDATE connections SET secrets=NULL, state=NULL WHERE id=?", (row["id"],))
            con.execute("UPDATE connections SET config='{}', name='', last_error=NULL WHERE id=?", (row["id"],))
            con.execute("DELETE FROM connections WHERE id=?", (row["id"],))
        for blob, consent, config, status, last_error, connection_id in moved:
            con.execute("UPDATE connections SET vault_blob=?, consent_until=?, config=?, status=?, last_error=? WHERE id=?",
                        (blob, consent, config, status, last_error, connection_id))
        if old_schema:
            con.execute("UPDATE connections SET secrets=NULL, state=NULL")
            con.execute("ALTER TABLE connections DROP COLUMN secrets")
            con.execute("ALTER TABLE connections DROP COLUMN state")
        if db.version < SECURITY_VERSION:
            con.execute(f"PRAGMA user_version={SECURITY_VERSION}")
        # Step 5.
        con.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (SETTING, json.dumps(setting)))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return Report(removed=setting["removed"], had_secrets=had_secrets, had_keyfile=had_keyfile, todos=todo_list,
                  old_install=found["old_install"])


def _old_install(setting: Any) -> bool:
    """An earlier record: ``old_install`` as stored, or (older records without it) its removed types and items."""
    if not isinstance(setting, dict):
        return False
    if "old_install" in setting:
        return bool(setting.get("old_install"))
    items = setting.get("todos") if isinstance(setting.get("todos"), list) else []
    return bool(setting.get("removed") or setting.get("had_secrets") or setting.get("had_keyfile")
                or any(isinstance(t, dict) and t.get("id") == "alte_sicherungen" for t in items))


def _cleanup(db: Database, data_dir: Path, tempdir: Optional[Path | str]) -> None:
    """Steps 6–9: old files, sessions and push devices, new VAPID key and wallet token, VACUUM."""
    _delete_old_files(data_dir)
    with db.transaction():
        db.set_setting("sessions", {})
        db.set_setting("push_subscriptions", [])
        db.execute("DELETE FROM settings WHERE key IN ('vapid', 'wallet_token', 'auto_unlock')")
        # The Apple Pay link changes; only its hash is stored. The owner gets a new one with "Link erneuern".
        db.set_setting("wallet_token_hash", hashlib.sha256(secrets.token_urlsafe(24).encode()).hexdigest())
    db.vacuum()
    delete_stale_backups(Path(tempdir) if tempdir else Path(tempfile.gettempdir()))


def _delete_old_files(data_dir: Path) -> None:
    for name in OLD_FILES:
        path = data_dir / name
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
        except OSError as exc:
            log.warning("Alte Datei %s ließ sich nicht löschen: %s", name, exc.__class__.__name__)


def delete_stale_backups(base: Path, now: Optional[float] = None) -> int:
    """Old full-database downloads left in temp folders (`kassensturz-backup-*.sqlite`, > 1 hour)."""
    now = time.time() if now is None else now
    deleted = 0
    try:
        folders = [p for p in base.iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return 0
    for folder in folders:
        try:
            candidates = list(folder.glob("kassensturz-backup-*.sqlite*"))
        except OSError:
            continue
        for path in candidates:
            try:
                if path.is_file() and not path.is_symlink() and now - path.stat().st_mtime > STALE_BACKUP_AGE:
                    path.unlink()
                    deleted += 1
            except OSError:
                continue
        try:
            if candidates and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    return deleted


# -- step 10 -------------------------------------------------------------------------------------


def finish(db: Database, new_password: str, *, old_vault_key: Optional[bytes]) -> None:
    """Step 10: a new password that is not the old one, and a new vault key for every blob."""
    if db.security_migration_pending:
        raise MigrationError("Erst die Umstellung ausführen (kassensturz setup).")
    check_new_password(new_password)
    if db.get_setting("auth") is not None:
        try:
            Security(db).verify_password(new_password, "terminal-new")
        except AuthError:
            pass  # different from the old one: good
        else:
            raise MigrationError(SAME_PASSWORD)
    old = Fernet(old_vault_key) if old_vault_key else None
    new_key = Fernet.generate_key()
    new = Fernet(new_key)
    security = Security(db)
    setting = db.get_setting(SETTING) or {}
    with db.transaction():
        for row in db.all("SELECT id, vault_blob FROM connections WHERE vault_blob IS NOT NULL"):
            try:
                plain = old.decrypt(bytes(row["vault_blob"])) if old else None
            except InvalidToken:
                plain = None
            if plain is None:
                db.execute("UPDATE connections SET vault_blob=NULL, consent_until=NULL, status='new', last_error=? WHERE id=?",
                           (KEY_LOST, row["id"]))
            else:
                db.execute("UPDATE connections SET vault_blob=? WHERE id=?", (new.encrypt(plain), row["id"]))
        security._store_password(new_password, new_key)
        db.set_setting("sessions", {})
        setting["completed"] = _now().isoformat(timespec="seconds")
        setting["password_changed"] = True
        db.set_setting(SETTING, setting)


# -- Terminal ------------------------------------------------------------------------------------


def build_todos(found: dict, *, had_secrets: bool, had_keyfile: bool) -> list[dict]:
    types = found.get("types") or set()
    items: list[tuple[str, str, bool]] = []
    dkb = [REMOVED_LABELS[t] for t in ("fints", "dkb_web") if t in types]
    if dkb:
        items.append(("dkb_zugang", f"DKB: Im DKB-Banking dein Passwort und deine PIN ändern. Kassensturz hatte sie früher "
                                    f"gespeichert ({', '.join(dkb)}).", True))
    if "traderepublic" in types:
        text = ("Trade Republic: In der TR-App alle Geräte und Web-Sitzungen abmelden und die PIN ändern. Bis dahin könnte "
                "eine alte Sitzung aus einer alten Kopie noch handeln.")
        if found.get("tr_until"):
            text += f" Die gespeicherte Sitzung war bis {found['tr_until'].strftime('%d.%m.%Y')} gültig."
        items.append(("trade_republic", text, True))
    if "imap" in types:
        hosts = ", ".join(found.get("mail_hosts") or [])
        items.append(("mail_app_passwort", f"E-Mail{f' ({hosts})' if hosts else ''}: Das App-Passwort für Kassensturz beim "
                                           "Mail-Anbieter widerrufen.", had_secrets))
        items.append(("mail_zwei_faktor", "PayPal und alle Dienste, die diese E-Mail-Adresse nutzen: Zwei-Faktor-Schutz "
                                          "einschalten.", False))
    if found.get("old_install"):
        items.append(("alte_sicherungen", "Alte Sicherungsdateien löschen: kassensturz-backup-*.sqlite auf dem iPhone "
                                          "(Dateien → Downloads und iCloud Drive) und am Mac (Downloads), danach "
                                          "„Zuletzt gelöscht“ leeren.", had_secrets))
    if had_secrets or had_keyfile:
        items.append(("time_machine", "Time Machine: Sicherungen von vor der Umstellung löschen – oder erst alle Punkte "
                                      "oben erledigen. Sie enthalten noch deine alten Zugangsdaten.", False))
    if found.get("wallet_file"):
        items.append(("icloud_applepay", "iCloud Drive → Ordner „Kassensturz“ → applepay.txt löschen, falls vorhanden.", False))
    if found.get("push"):
        items.append(("iphone_mitteilungen", "Kassensturz einmal auf dem iPhone öffnen (das entfernt die alte "
                                             "Mitteilungs-Anmeldung) und Mitteilungen neu einschalten.", False))
    if found.get("wallet_link"):
        items.append(("applepay_link", "Apple-Pay-Kurzbefehl: in Kassensturz „Link erneuern“ tippen und den neuen Link in "
                                       "den Kurzbefehl kopieren. Der alte Link funktioniert nicht mehr.", False))
    if found.get("eb"):
        items.append(("enable_banking", "Enable Banking: am Mac „kassensturz bank --neuer-schluessel“ ausführen und dafür eine "
                                        "neue Application anlegen; danach die alte .pem-Datei aus Downloads löschen und "
                                        "„Zuletzt gelöscht“ leeren.", False))
    return [{"id": key, "text": text, "urgent": bool(urgent or had_keyfile), "done": False} for key, text, urgent in items]


def describe(report: Report) -> list[str]:
    """The owner's personal list, in German, for the Terminal."""
    lines = []
    if report.removed:
        lines.append("Entfernt: " + ", ".join(REMOVED_LABELS.get(t, t) for t in report.removed) + ".")
    if report.had_keyfile:
        lines.append("Wichtig: Der Tresor-Schlüssel lag als Datei neben der Datenbank. Eine Time-Machine-Sicherung kann "
                     "beides enthalten – erledige die Punkte deshalb bald.")
    items = [t for t in report.todos if not t.get("done")]
    if items:
        lines.append("Deine persönliche Liste:")
        for number, item in enumerate(items, 1):
            lines.append(f"  {number}. {'[dringend] ' if item.get('urgent') else ''}{item['text']}")
        lines.append("Abhaken am Mac: kassensturz umstieg erledigt")
    else:
        lines.append("Es gibt nichts weiter zu tun.")
    return lines


def run_interactive(db: Database, data_dir: Path | str, *, ask: Optional[Callable[[str], str]] = None,
                    say: Callable[[str], Any] = print, tempdir: Optional[Path | str] = None) -> int:
    """For `kassensturz setup`: old password, switch, personal list, new password. Exit code."""
    ask = ask or getpass.getpass
    data_dir = Path(data_dir)
    if completed(db) and not db.security_migration_pending:
        if _old_install(db.get_setting(SETTING)) or open_todos(db):
            # The wording of the switch only for a real upgrade; a brand-new installation never had an old version.
            say("Die Umstellung auf die Nur-Lesen-Version ist schon erledigt.")
            for line in describe(Report(removed=[], had_secrets=False, had_keyfile=False, todos=todos(db))):
                say(line)
        return 0
    needs_old = db.get_setting("auth") is not None
    keyfile_hint = (data_dir / ".vaultkey").is_file()
    report: Optional[Report] = None
    for _attempt in range(3):
        old = None
        if needs_old:
            old = ask("Dein bisheriges Kassensturz-Passwort" + (" (Enter = Schlüsseldatei verwenden)" if keyfile_hint else "") + ": ")
        try:
            report = prepare(db, data_dir, old or None, tempdir=tempdir)
            break
        except MigrationError as exc:
            say(str(exc))
    if report is None:
        say("Abgebrochen. Es wurde nichts verändert. Starte „kassensturz setup“ erneut.")
        return 1
    fresh = report.brand_new and not needs_old
    if fresh:
        say("Lege jetzt dein Kassensturz-Passwort fest: mindestens 12 Zeichen, nirgends sonst benutzt.")
    else:
        say("Umstellung auf die Nur-Lesen-Version: alte Zugangsdaten sind gelöscht.")
        for line in describe(report):
            say(line)
        say("Jetzt ein neues Kassensturz-Passwort: mindestens 12 Zeichen, anders als das bisherige und "
            "nicht dasselbe wie in der Testversion.")
    for _attempt in range(5):
        new = ask("Neues Kassensturz-Passwort: ")
        again = ask("Noch einmal: ")
        if new != again:
            say("Die beiden Eingaben stimmen nicht überein.")
            continue
        try:
            finish(db, new, old_vault_key=report.vault_key)
        except MigrationError as exc:
            say(str(exc))
            continue
        say("Gespeichert." if fresh else "Fertig. Das neue Passwort gilt ab sofort; alle Geräte müssen sich neu anmelden.")
        return 0
    say("Abgebrochen. Die alten Zugangsdaten sind gelöscht, das Passwort ist noch das alte. "
        "Starte „kassensturz setup“ erneut, um ein neues festzulegen.")
    return 1


def walk_todos(db: Database, *, ask_line: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print) -> int:
    """`kassensturz umstieg erledigt`: ask for each open item whether it is done."""
    ask_line = ask_line or input
    items = open_todos(db)
    if not items:
        say("Alle Punkte der Umstiegs-Liste sind erledigt.")
        return 0
    for item in items:
        say(("[dringend] " if item.get("urgent") else "") + item["text"])
        answer = (ask_line("Erledigt? (ja/nein) ") or "").strip().lower()
        if answer in ("ja", "j"):
            mark_done(db, item["id"])
    remaining = len(open_todos(db))
    say("Alle Punkte erledigt." if not remaining else f"Noch offen: {remaining}. Später wieder: kassensturz umstieg erledigt")
    return 0 if not remaining else 1


# -- helpers ---------------------------------------------------------------------------------------


def _json(text: Any) -> dict:
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _cookie_expiry(state: dict) -> Optional[datetime]:
    latest = None
    for cookie in state.get("cookies") or []:
        if not isinstance(cookie, dict):
            continue
        value = cookie.get("expires")
        if isinstance(value, (int, float)) and value > 0:
            if value > 1e11:
                value = value / 1000
            try:
                moment = datetime.fromtimestamp(value, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                continue
            if latest is None or moment > latest:
                latest = moment
    return latest


def _now() -> datetime:
    return datetime.now(timezone.utc)
