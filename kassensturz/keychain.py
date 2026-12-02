"""The vault key in the macOS login keychain, for unattended syncing after a restart (security-model §3.10).

- Writing goes through ``/usr/bin/security -i`` with the command on **stdin**, never in argv, so the
  key never shows up in a process list. Reading uses ``security find-generic-password … -w``: the key
  comes back on stdout. Both through :mod:`kassensturz.macos` (absolute path, timeout, small
  environment). The item: service „Kassensturz Tresor", account = the macOS user.
- Honest limit: any process of the same macOS user can read this item without a prompt. It opens only
  the read-only bank consent and the push key; backups never depend on it (§3.13).
- Only the Terminal switches it: ``kassensturz auto-entsperren an|aus`` and the question in
  ``kassensturz setup``. There is no switch in the web app.
- On a computer without the macOS keychain (Linux, Windows, a development copy) nothing is stored:
  the vault key stays in memory, and every message says so in plain German.
"""

from __future__ import annotations

import getpass as _getpass
import os
import re
import sys
from typing import Any, Callable, Optional

from . import macos
from .db import Database
from .security import AuthError, Security, VaultLocked

SERVICE = macos.KEYCHAIN_SERVICE  # "Kassensturz Tresor"
ACCOUNT = re.compile(r"[A-Za-z0-9._-]{1,64}")
FERNET_KEY = re.compile(r"[A-Za-z0-9_-]{43}=")

# Plain texts for the owner (api-contract §3.16, build-plan §1.2): no command inside; the command to switch it is
# `command` in status() and `auto_unlock_command` in GET /api/settings.
UNAVAILABLE = ("Auf diesem Computer gibt es keinen Schlüsselbund. Nach jedem Neustart musst du dich einmal anmelden, "
               "bevor Kassensturz wieder abruft oder Mitteilungen schickt.")
TEXT_ON = ("An: Nach einem Neustart des Macs ruft Kassensturz von selbst weiter ab. Dafür liegt der Schlüssel zu deinem "
           "gespeicherten Bankzugang im Schlüsselbund, dem Passwort-Speicher deines Macs.")
TEXT_OFF = ("Aus: Nach einem Neustart des Macs ruft Kassensturz erst wieder ab, wenn du dich einmal angemeldet hast. "
            "Umstellen kannst du das am Mac.")
TEXT_BROKEN = ("An, aber der Schlüssel fehlt im Schlüsselbund, dem Passwort-Speicher deines Macs. Schalte es am Mac noch "
               "einmal ein.")
COMMAND_ON = "kassensturz auto-entsperren an"
COMMAND_OFF = "kassensturz auto-entsperren aus"


def current_user() -> str:
    try:
        import pwd  # not on Windows; there is no macOS keychain there anyway

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, OSError, AttributeError):
        return os.environ.get("USER", "")


class Keychain:
    """The one keychain item. ``platform`` and ``runner`` are injectable for tests."""

    def __init__(self, runner: Optional[macos.Runner] = None, *, account: Optional[str] = None,
                 platform: Optional[str] = None, exists: Callable[[str], bool] = os.path.exists):
        self.runner = runner or macos.Runner()
        self.account = account if account is not None else current_user()
        self.platform = platform or sys.platform
        self.exists = exists

    def available(self) -> bool:
        return self.platform == "darwin" and self.exists(macos.SECURITY) and bool(ACCOUNT.fullmatch(self.account or ""))

    def store(self, key: bytes) -> bool:
        """Write (or replace) the item and read it back. True only when the read-back matches."""
        text = bytes(key).decode("ascii", "replace")
        if not self.available() or not FERNET_KEY.fullmatch(text):
            return False
        # One `security -i` command line on stdin. Every value is from a safe alphabet, so quoting is plain.
        command = (f'add-generic-password -U -s "{SERVICE}" -a "{self.account}" -l "{SERVICE}" '
                   f'-j "Kassensturz: automatisches Entsperren nach einem Neustart" -w "{text}"\n')
        result = self.runner.run([macos.SECURITY, "-i"], input_text=command, timeout=20)
        if result.error:
            return False
        return self.read() == bytes(key)

    def read(self) -> Optional[bytes]:
        if not self.available():
            return None
        result = self.runner.run([macos.SECURITY, "find-generic-password", "-s", SERVICE, "-a", self.account, "-w"])
        if not result.ok:
            return None
        text = (result.stdout or "").strip()
        return text.encode("ascii") if FERNET_KEY.fullmatch(text) else None

    def present(self) -> Optional[bool]:
        """True / False, or None when it cannot be told (garbled output, timeout, not a Mac)."""
        if not self.available():
            return None
        probe = macos.Tools(self.runner).keychain_item_exists(self.account, SERVICE)
        return {"present": True, "absent": False}.get(probe.state)

    def delete(self) -> str:
        """deleted / absent / unavailable / failed."""
        if not self.available():
            return "unavailable"
        probe = macos.Tools(self.runner).keychain_delete(self.account, SERVICE)
        return probe.state if probe.state in ("deleted", "absent") else "failed"


def default(config: Any = None) -> Optional[Keychain]:
    """The keychain for this mode: only in mac mode (security-model §3.10, dev mode keeps the key in memory)."""
    if getattr(config, "mode", None) != "mac":
        return None
    return Keychain()


def status(db: Database, keychain: Optional[Keychain], *, probe: bool = False) -> dict:
    """For the settings page and the self-check: {on: bool, state, text, command}. Never reads the key itself;
    with ``probe`` it asks the keychain whether the item exists (a subprocess: not for every request)."""
    on = db.get_setting("auto_unlock", False) is True
    if keychain is None or not keychain.available():
        return {"on": False, "state": "unavailable", "text": UNAVAILABLE, "command": None}
    if not on:
        return {"on": False, "state": "off", "text": TEXT_OFF, "command": COMMAND_ON}
    if not probe:
        return {"on": True, "state": "on", "text": TEXT_ON, "command": COMMAND_OFF}
    present = keychain.present()
    if present is False:
        return {"on": True, "state": "missing", "text": TEXT_BROKEN, "command": COMMAND_ON}
    return {"on": True, "state": "on" if present else "unknown", "text": TEXT_ON, "command": COMMAND_OFF}


# -- Terminal ------------------------------------------------------------------------------------


def _password(security: Security, password: Optional[str], ask: Callable[[str], str], say: Callable[[str], Any]) -> Optional[str]:
    """The checked password (given, or asked up to three times); the vault is unlocked afterwards."""
    candidates = [password] if password else []
    for attempt in range(3):
        if attempt >= len(candidates):
            candidates.append(ask("Kassensturz-Passwort: "))
        try:
            security.unlock(candidates[attempt], "terminal")
            return candidates[attempt]
        except (AuthError, VaultLocked) as exc:
            say(str(exc))
    return None


def enable(db: Database, *, keychain: Optional[Keychain], password: Optional[str] = None,
           ask: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print) -> int:
    """`kassensturz auto-entsperren an`. Exit code 0 ok, 1 failed, 2 not possible here."""
    ask = ask or _getpass.getpass
    if keychain is None or not keychain.available():
        say(UNAVAILABLE)
        return 2
    security = Security(db, keychain=keychain)
    if not security.is_set_up():
        say("Es ist noch kein Kassensturz-Passwort festgelegt. Am Mac: kassensturz setup")
        return 2
    if _password(security, password, ask, say) is None:
        say("Abgebrochen. Es wurde nichts verändert.")
        return 1
    if security.write_keychain() != "stored":
        say("Der Schlüssel ließ sich nicht im Schlüsselbund speichern. Ist der Mac entsperrt? Danach noch einmal: "
            "kassensturz auto-entsperren an")
        return 1
    db.set_setting("auto_unlock", True)
    say(TEXT_ON)
    return 0


def disable(db: Database, *, keychain: Optional[Keychain], password: Optional[str] = None,
            ask: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print) -> int:
    """`kassensturz auto-entsperren aus`: delete the item and rotate the vault key, because the old one
    sat in the keychain (and so maybe in a copy of it)."""
    ask = ask or _getpass.getpass
    security = Security(db, keychain=keychain)
    was_on = security.auto_unlock
    present = keychain.present() if keychain is not None and keychain.available() else None
    db.set_setting("auto_unlock", False)
    if not was_on and not present:
        security.forget_keychain()
        say(TEXT_OFF)
        return 0
    if not security.is_set_up():
        security.forget_keychain()
        say(TEXT_OFF)
        return 0
    checked = _password(security, password, ask, say)
    if checked is None:
        deleted = security.forget_keychain()
        say("Automatisches Entsperren ist aus" + (" und der Schlüssel ist aus dem Schlüsselbund gelöscht" if deleted in
            ("deleted", "absent") else "") + ". Ohne Passwort konnte Kassensturz den Tresor-Schlüssel nicht erneuern; "
            "hole das mit „kassensturz auto-entsperren aus“ nach.")
        return 1
    result = security.rotate_vault_key(checked)
    say(TEXT_OFF)
    say("Der Tresor hat einen neuen Schlüssel; der alte aus dem Schlüsselbund öffnet nichts mehr.")
    if result.get("lost"):
        say(f"{result['lost']} Eintrag/Einträge im Tresor ließen sich nicht übernehmen und sind gelöscht.")
    return 0


AUTO_QUESTION = "Automatisch weiter abrufen?"


def _yes_default(ask_line: Callable[[str], str], say: Callable[[str], Any]) -> bool:
    """Like setup_mac.TerminalUI.confirm with Enter = ja: asks again on an unclear answer (e.g. „jaa“)."""
    for _ in range(5):
        answer = (ask_line("Automatisch weiter abrufen? (ja/nein, Enter = ja) ") or "").strip().lower()
        if answer in ("", "ja", "j"):
            return True
        if answer in ("nein", "n"):
            return False
        say("Bitte „ja“ oder „nein“ eingeben.")
    return False


def setup_interactive(db: Database, data_dir: Any = None, *, password: Optional[str] = None,
                      ask: Optional[Callable[[str], str]] = None, ask_line: Optional[Callable[[str], str]] = None,
                      say: Callable[[str], Any] = print, keychain: Optional[Keychain] = None,
                      confirm: Optional[Callable[..., bool]] = None) -> int:
    """The question in `kassensturz setup` (called by setup_mac.ACCOUNT_STEPS after the new password). ``confirm`` is
    the setup's own yes/no question (TerminalUI.confirm); without it the same question is asked through ``ask_line``."""
    ask_line = ask_line or input
    keychain = keychain if keychain is not None else Keychain()
    if not keychain.available():
        db.set_setting("auto_unlock", False)
        say(UNAVAILABLE)
        return 0
    say("Soll Kassensturz nach einem Neustart des Macs von selbst weiter abrufen? Dafür liegt der Tresor-Schlüssel "
        "im Schlüsselbund deines Macs. Jedes Programm, das unter deinem Benutzer läuft, könnte ihn dort lesen; er "
        "öffnet aber nur den Lesezugang zur Bank und die Mitteilungen, nie deine Sicherungen.")
    wanted = confirm(AUTO_QUESTION, default=True) if confirm is not None else _yes_default(ask_line, say)
    if wanted:
        return enable(db, keychain=keychain, password=password, ask=ask, say=say)
    return disable(db, keychain=keychain, password=password, ask=ask, say=say)
