"""Terminal commands for the password, the vault and the Notfall-Sperre (security-model §3.6, §3.10, §3.18).

    kassensturz passwort                  change the password (old once, new twice)
    kassensturz reset-password            forget the password: the vault is deleted, new password twice
    kassensturz auto-entsperren [an|aus]  vault key in the login keychain for unattended syncing (mac mode)
    kassensturz notfall                   Notfall-Sperre from the Terminal
    kassensturz entsperren                lift the Notfall-Sperre (password; new vault key)

The web app can do none of the first three and cannot lift the lock: a thief with the phone can
neither lock the owner out nor re-key his backups. Passwords are read with getpass, never echoed,
never taken from argv.
"""

from __future__ import annotations

import getpass as _getpass
import importlib
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from . import emergency, keychain as keychain_module, security_migration
from .db import Database
from .security import AuthError, Security, VaultLocked, password_problem

log = logging.getLogger("kassensturz.cli")

# Steps of other lanes after a password change or reset (e.g. re-encrypting the backups, B4). Each is
# called with keyword arguments only and returns an exit code; a missing module is skipped.
PASSWORD_HOOKS = (
    ("kassensturz.backup", "on_password_change"),
)
RESET_HOOKS = (
    ("kassensturz.backup", "on_password_reset"),
)
REUSE_WARNING = "Nicht dasselbe Passwort wie in der Testversion im Internet und nirgends sonst verwendet."


def getpass(prompt: str) -> str:  # indirection so tests can answer it
    return _getpass.getpass(prompt)


class _Terminal:
    def __init__(self, ask: Optional[Callable[[str], str]], ask_line: Optional[Callable[[str], str]],
                 say: Callable[[str], Any]):
        self.ask = ask or getpass
        self.ask_line = ask_line or input
        self.say = say

    def yes(self, question: str, default: bool = False) -> bool:
        answer = (self.ask_line(question + (" (ja/nein) [ja] " if default else " (ja/nein) ")) or "").strip().lower()
        return default if not answer else answer in ("ja", "j")

    def new_password(self, *, old: Optional[str] = None) -> Optional[str]:
        """A new password, typed twice, that meets the policy (and differs from `old`)."""
        self.say("Neues Kassensturz-Passwort: mindestens 12 Zeichen, kein häufiges Passwort, ohne „kassensturz“. "
                 + REUSE_WARNING)
        for _attempt in range(5):
            first = self.ask("Neues Kassensturz-Passwort: ")
            problem = password_problem(first)
            if problem is None and old is not None and first == old:
                problem = "Das neue Passwort muss sich vom bisherigen unterscheiden."
            if problem:
                self.say(problem)
                continue
            if self.ask("Noch einmal: ") != first:
                self.say("Die beiden Eingaben stimmen nicht überein.")
                continue
            return first
        return None


def _open(config: Any) -> tuple[Database, Security]:
    db = Database(config.db_path)
    return db, Security(db, keychain=keychain_module.default(config))


def _mac(config: Any) -> bool:
    return getattr(config, "mode", None) == "mac"


def _hooks(hooks: tuple, say: Callable[[str], Any], **kwargs: Any) -> None:
    for module_name, func_name in hooks:
        try:
            func = getattr(importlib.import_module(module_name), func_name)
        except (ImportError, AttributeError):
            continue
        try:
            code = func(**kwargs, say=say)
        except Exception:  # noqa: BLE001 - reported, the password change itself is done
            log.exception("Schritt %s.%s nach dem Passwortwechsel fehlgeschlagen", module_name, func_name)
            code = 1
        if code:
            say(f"Hinweis: Ein Folgeschritt ({module_name}) hat nicht geklappt. Siehe kassensturz check.")


def _blocked(db: Database, config: Any, say: Callable[[str], Any]) -> bool:
    if security_migration.pending(db, mac_mode=_mac(config)):
        say("Bitte zuerst die Umstellung abschließen: kassensturz setup")
        return True
    return False


def passwort(config: Any, *, ask=None, ask_line=None, say: Callable[[str], Any] = print,
             security: Optional[Security] = None) -> int:
    """`kassensturz passwort`: 0 changed, 1 not changed, 2 not possible."""
    term = _Terminal(ask, ask_line, say)
    db, sec = (security.db, security) if security is not None else _open(config)
    try:
        if _blocked(db, config, say):
            return 2
        if not sec.is_set_up():
            say("Es ist noch kein Kassensturz-Passwort festgelegt. Am Mac: kassensturz setup")
            return 2
        old = None
        for _attempt in range(3):
            candidate = term.ask("Bisheriges Kassensturz-Passwort: ")
            try:
                sec.verify_password(candidate, "terminal")
                old = candidate
                break
            except AuthError as exc:
                say(str(exc))
        if old is None:
            say("Abgebrochen. Das Passwort ist unverändert.")
            return 1
        new = term.new_password(old=old)
        if new is None:
            say("Abgebrochen. Das Passwort ist unverändert.")
            return 1
        try:
            result = sec.change_password(old, new, "terminal")
        except (AuthError, VaultLocked) as exc:
            say(str(exc))
            return 1
        say("Das neue Passwort gilt ab sofort. Alle Geräte sind abgemeldet; Mitteilungen schaltest du nach der "
            "Anmeldung wieder ein.")
        if result.get("lost"):
            say(f"{result['lost']} Eintrag/Einträge im Tresor ließen sich nicht übernehmen und sind gelöscht.")
        if result.get("keychain") == "failed":
            say("Der neue Tresor-Schlüssel ließ sich nicht in den Schlüsselbund schreiben. Danach: kassensturz "
                "auto-entsperren an")
        _hooks(PASSWORD_HOOKS, say, db=db, data_dir=Path(config.data_dir), old_password=old, new_password=new)
        return 0
    finally:
        if security is None:
            db.close()


def reset_password(config: Any, *, ask=None, ask_line=None, say: Callable[[str], Any] = print,
                   security: Optional[Security] = None) -> int:
    """`kassensturz reset-password`: the old password is forgotten together with the vault (bank keys and
    consents, the push key), every session and push device. The new password is asked first, so there is
    never a moment without one."""
    from .__main__ import reset_credentials

    term = _Terminal(ask, ask_line, say)
    db, sec = (security.db, security) if security is not None else _open(config)
    try:
        say("Passwort zurücksetzen: Der Tresor wird gelöscht (Bankzugang und Freigaben, Mitteilungen), alle Geräte "
            "werden abgemeldet. Deine Konten und Umsätze bleiben.")
        if not term.yes("Passwort zurücksetzen?"):
            say("Abgebrochen. Es wurde nichts verändert.")
            return 1
        new = term.new_password()
        if new is None:
            say("Abgebrochen. Es wurde nichts verändert.")
            return 1
        reset_credentials(db, config.data_dir, security=sec)
        sec.set_password(new)
        say("Erledigt. Das neue Passwort gilt ab sofort. Den Bankzugang richtest du mit „kassensturz bank "
            "--neuer-schluessel“ neu ein" + (", das automatische Entsperren mit „kassensturz auto-entsperren an“."
                                             if _mac(config) else "."))
        _hooks(RESET_HOOKS, say, db=db, data_dir=Path(config.data_dir), new_password=new)
        return 0
    finally:
        if security is None:
            db.close()


def auto_entsperren(config: Any, action: Optional[str], *, ask=None, say: Callable[[str], Any] = print,
                    keychain: Any = None, db: Optional[Database] = None) -> int:
    """`kassensturz auto-entsperren [an|aus]`. Without an action: the status."""
    own = db is None
    db = db or Database(config.db_path)
    chain = keychain if keychain is not None else keychain_module.default(config)
    try:
        if _blocked(db, config, say):
            return 2
        if action == "an":
            return keychain_module.enable(db, keychain=chain, ask=ask, say=say)
        if action == "aus":
            return keychain_module.disable(db, keychain=chain, ask=ask, say=say)
        info = keychain_module.status(db, chain, probe=True)
        say(info["text"])
        if info.get("command"):
            say(f"Umstellen: {info['command']}")
        return 0 if info["state"] in ("on", "off") else 1
    finally:
        if own:
            db.close()


def notfall(config: Any, *, ask=None, ask_line=None, say: Callable[[str], Any] = print,
            security: Optional[Security] = None, sync: Any = None) -> int:
    """`kassensturz notfall`. 0 everything done, 1 the bank consent is still open."""
    from .jobs import JobManager
    from .sync import SyncService

    term = _Terminal(ask, ask_line, say)
    db, sec = (security.db, security) if security is not None else _open(config)
    try:
        if _blocked(db, config, say):
            return 2
        if not term.yes("Notfall-Sperre auslösen? Danach geht Kassensturz nur nach „kassensturz entsperren“ "
                        "hier im Terminal wieder auf."):
            say("Abgebrochen. Es wurde nichts verändert.")
            return 1
        service = sync or SyncService(db, sec, JobManager(), config.data_dir)
        if sec.is_set_up() and not sec.unlocked and not sec.try_auto_unlock(force=True):
            password = term.ask("Kassensturz-Passwort, damit auch die Bankfreigabe endet (Enter = überspringen): ")
            if password:
                try:
                    sec.unlock(password, "terminal")
                except (AuthError, VaultLocked) as exc:
                    say(str(exc))
        record = emergency.lock_everything(db, sec, service, by="terminal")
        say("Notfall-Sperre ist aktiv.")
        for line in emergency.summary_lines(record):
            say("  " + line)
        say("Aufheben nur hier am Mac: kassensturz entsperren")
        return 1 if record["steps"].get("bank") == "not_revoked" else 0
    finally:
        if security is None:
            db.close()


def entsperren(config: Any, *, ask=None, ask_line=None, say: Callable[[str], Any] = print,
               security: Optional[Security] = None, sync: Any = None) -> int:
    """`kassensturz entsperren`: 0 lifted, 1 not lifted, 2 nothing to lift."""
    from .jobs import JobManager
    from .sync import SyncService

    term = _Terminal(ask, ask_line, say)
    db, sec = (security.db, security) if security is not None else _open(config)
    try:
        if not isinstance(db.get_setting("remote_lock"), dict):
            say("Kassensturz ist nicht gesperrt.")
            return 2
        password = None
        for _attempt in range(3):
            candidate = term.ask("Kassensturz-Passwort: ")
            try:
                sec.verify_password(candidate, "terminal")
                password = candidate
                break
            except AuthError as exc:
                say(str(exc))
        if password is None:
            say("Abgebrochen. Kassensturz bleibt gesperrt.")
            return 1
        if emergency.bank_pending(db):
            say("Bei der Notfall-Sperre ließ sich die Bankfreigabe nicht beenden.")
            if term.yes("Jetzt beenden?", default=True):
                service = sync or SyncService(db, sec, JobManager(), config.data_dir)
                result = emergency.finish_bank(db, sec, service, password, "terminal")
                say(emergency.BANK_TEXTS.get(result, ""))
                if result == "not_revoked" and not term.yes("Trotzdem entsperren?"):
                    say("Kassensturz bleibt gesperrt.")
                    return 1
        result = emergency.lift(db, sec, password, "terminal")
        say("Kassensturz ist wieder entsperrt. Der Tresor hat einen neuen Schlüssel.")
        if result.get("keychain") == "stored":
            say("Der neue Schlüssel liegt im Schlüsselbund (automatisch entsperren ist an).")
        elif result.get("keychain") == "failed":
            say("Der neue Schlüssel ließ sich nicht in den Schlüsselbund schreiben. Danach: kassensturz auto-entsperren an")
        say("Melde dich auf deinen Geräten neu an. Die Bankfreigabe erteilst du in der App neu (Konten → DKB).")
        return 0
    finally:
        if security is None:
            db.close()


def register(sub: Any) -> None:
    """Add the commands to the argparse subparsers of `kassensturz`."""
    sub.add_parser("passwort", help="Kassensturz-Passwort ändern (nur hier am Mac)")
    auto = sub.add_parser("auto-entsperren", help="Nach einem Neustart automatisch weiter abrufen (Schlüsselbund)")
    auto.add_argument("aktion", nargs="?", choices=["an", "aus"], help="an oder aus; ohne Angabe: Stand zeigen")
    sub.add_parser("notfall", help="Notfall-Sperre: alle Anmeldungen beenden, Tresor sperren, Bankfreigabe beenden")
    sub.add_parser("entsperren", help="Notfall-Sperre aufheben (nur hier am Mac)")


def run(command: str, args: Any, config: Any) -> Optional[int]:
    """Run one of this module's commands; None when `command` is not one of them."""
    if command == "passwort":
        return passwort(config)
    if command == "auto-entsperren":
        return auto_entsperren(config, getattr(args, "aktion", None))
    if command == "notfall":
        return notfall(config)
    if command == "entsperren":
        return entsperren(config)
    if command == "reset-password":
        return reset_password(config)
    return None
