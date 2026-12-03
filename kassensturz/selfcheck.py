"""Self-check of the Mac installation (security-model §4.7): `kassensturz check`, the server's blocked
mode and the list on Einstellungen › Sicherheit (`GET /api/security/status`).

Every tool runs through :mod:`kassensturz.macos` (absolute path, 10-second timeout, defensive parsers:
an answer that does not look as expected is ``unknown``, never ``ok``). Each result is
``{id, status: ok|warn|fail|unknown, title, detail, fix, command, details, effect, neutral}`` in German
(api-contract §3.19): ``detail`` says what it means for the owner and ``fix`` what to do, both in plain words
without commands, files or package names; ``command`` is the one Terminal command to copy (or None);
``details`` holds the technical detail for „Details“.

Effects:
- **block**: a ``fail`` (and, for most checks, an ``unknown``) puts the server into blocked mode: every
  data endpoint and the scheduler answer 503 ``{"blocked": "<id>"}``;
- **red**: a ``fail`` is shown on the start page and sent as a weekly content-free push; not blocking;
- **warn**: shown, nothing else.

The server runs everything at start and every 10 minutes, and `tailscale`, `devices` and `serve` every
60 seconds. The gate's freshness rule (a serve check younger than 2 minutes, otherwise
``serve_unverified``) lives here too. Outside mac mode nothing blocks; only the database checks run.
"""

from __future__ import annotations

import errno
import importlib.metadata
import json
import logging
import os
import plistlib
import re
import stat
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from . import macos, tailnet
from .config import PROJECT_DIR, Config
from .db import Database
from .logsetup import FILE_ONLY

log = logging.getLogger("kassensturz.selfcheck")

STATUSES = ("ok", "warn", "fail", "unknown")
SERVE_FRESH = 120  # seconds (gate condition 7)
FAST_INTERVAL = 60
FULL_INTERVAL = 600
EB_APP_INTERVAL = 6 * 3600
REPORT_NAME = "selfcheck.json"
REPORT_FRESH = 20 * 60
LABEL = "de.kassensturz.server"
MAIL_LABEL = "de.kassensturz.mail"
PUSH_SETTING = "security_check_push"
RED_PUSH_DAYS = 7
BLOCK_PUSH_HOURS = 24
# Plain fixes (no command inside; the command goes to `command`).
SETUP = "Führe die Einrichtung am Mac noch einmal aus."
SETUP_COMMAND = "kassensturz setup"
CHECK_COMMAND = "kassensturz check"
DEVICES_FIX = "Prüf am Mac, welche Geräte Kassensturz öffnen dürfen."
DEVICES_COMMAND = "kassensturz geraete"
SANDBOX_WORD = "die Abschirmung von deinen übrigen Dateien"
VM_PROCESSES = ("com.docker", "docker", "qemu", "virtualbox", "vboxheadless", "vmware", "prl_vm_app", "parallels",
                "utm", "multipassd", "orbstack", "colima", "lima")


@dataclass(frozen=True)
class Spec:
    id: str
    title: str
    effect: str  # block | red | warn
    unknown_blocks: bool = True
    fast: bool = False
    terminal_only: bool = False
    system: bool = True  # needs macOS tools (skipped outside mac mode)


SPECS = (
    Spec("mode", "Betriebsart", "block", system=False),
    Spec("sandbox", "Sandbox", "block"),
    Spec("filevault", "FileVault", "block"),
    Spec("bind", "Nur auf diesem Mac erreichbar", "block"),
    Spec("tailscale", "Tailscale", "block", fast=True),
    Spec("devices", "Freigegebene Geräte", "block", fast=True),
    Spec("serve", "Tailscale-Freigabe", "block", fast=True),
    Spec("peers", "Fremde Geräte im Tailscale-Netz", "warn"),
    Spec("tailnet_lock", "Tailnet Lock", "block"),
    Spec("node_key", "Tailscale-Schlüssel des Macs", "warn"),
    Spec("local_users", "Andere Benutzer und Programme", "warn"),
    Spec("connectors", "Nur lesende Bankzugänge", "block", system=False),
    Spec("eb_consent", "Bankfreigabe", "warn", system=False),
    Spec("eb_app", "Enable-Banking-Application", "block", unknown_blocks=False, system=False),
    Spec("vault", "Tresor", "block", system=False),
    Spec("files", "Dateirechte", "warn"),
    Spec("timemachine", "Time Machine", "warn"),
    Spec("backup", "Verschlüsselte Sicherungen", "warn", system=False),
    Spec("macos", "Mac-Einstellungen", "warn"),
    Spec("packages", "Programmversionen", "warn", system=False),
    Spec("updates", "Updates", "warn"),  # only ever ok: a tip after 60 days without looking (reads setup.json)
    Spec("push", "Mitteilungen", "warn", system=False),
    Spec("mail", "Belege aus dem Yahoo-Postfach", "warn", system=False),  # reads only its status files
    Spec("emergency", "Notfall-Sperre", "red", system=False),
    Spec("migration", "Umstiegs-Liste", "red", system=False),
    Spec("old_copies", "Alte Kassensturz-Kopien", "warn", terminal_only=True),
)
SPEC = {s.id: s for s in SPECS}
FAST_IDS = tuple(s.id for s in SPECS if s.fast)


@dataclass(frozen=True)
class Result:
    id: str
    status: str
    detail: str
    fix: str = ""
    # Terminal only: the server has just started and not written its first report yet („wird noch geprüft“).
    # Shown as pending, counted like a warning (exit 1); the server itself blocks on its own result.
    pending: bool = False
    # A neutral note (e.g. an optional part that is not set up): status ok, nothing to do; the Terminal shows „–“
    # and the API reports `neutral: true`, so the Sicherheit page can show a neutral symbol instead of ✓.
    neutral: bool = False
    # Exactly one Terminal command to copy (COMMAND), or None. `detail` and `fix` never name a command, a file or a
    # package (api-contract §3.19, build-plan §1.2); technical detail goes to `details`, shown behind „Details“.
    command: Optional[str] = None
    details: str = ""
    # A tip (status ok, nothing is wrong, not counted as „zum Ansehen“): the Terminal shows it with „i“, its `fix`
    # and its `command` even when it folds the ✓ rows (no Time Machine, no update check for 60 days).
    info: bool = False

    @property
    def spec(self) -> Spec:
        return SPEC[self.id]

    @property
    def title(self) -> str:
        return self.spec.title

    @property
    def effect(self) -> str:
        return self.spec.effect

    @property
    def blocks(self) -> bool:
        if self.effect != "block" or self.pending:
            return False
        return self.status == "fail" or (self.status == "unknown" and self.spec.unknown_blocks)

    @property
    def red(self) -> bool:
        return self.effect == "red" and self.status == "fail"

    def as_dict(self) -> dict:
        return {"id": self.id, "status": self.status, "title": self.title, "detail": self.detail, "fix": self.fix,
                "command": self.command, "details": self.details, "effect": self.effect,
                "neutral": bool(self.neutral and self.status == "ok"),
                # A tip (OWN-14, api-contract §3.19): nothing broken, but a fix worth showing with its command.
                "tip": bool(self.info and self.status == "ok" and self.fix)}


COMMAND = re.compile(r"kassensturz [a-z0-9 -]+")


def _r(check_id: str, status: str, detail: str, fix: str = "", command: Optional[str] = None, details: str = "", *,
       neutral: bool = False, pending: bool = False, info: bool = False) -> Result:
    assert status in STATUSES
    assert command is None or COMMAND.fullmatch(command), command
    assert not info or status == "ok", "a tip is never a warning"
    return Result(check_id, status, detail, fix, pending=pending, neutral=neutral, command=command, details=details,
                  info=info)


# -- the environment the checks run in --------------------------------------------------------------


def _current_user() -> str:
    from .keychain import current_user

    return current_user()


def read_canary(path: Path) -> str:
    """denied (the sandbox works) / readable / missing / error."""
    try:
        with open(path, "rb") as handle:
            handle.read(1)
        return "readable"
    except PermissionError:
        return "denied"
    except FileNotFoundError:
        return "missing"
    except OSError as exc:
        return "denied" if exc.errno in (errno.EPERM, errno.EACCES) else "error"


@dataclass
class Env:
    config: Config
    db: Database
    tools: macos.Tools
    home: Path
    terminal: bool = False
    server_pid: Optional[int] = None  # the server's own PID; in the Terminal the LaunchAgent's
    security: Any = None
    sync: Any = None
    keychain: Any = None
    canary: Callable[[Path], str] = read_canary
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    me: str = ""
    report: Optional[dict] = None  # the server's last report (Terminal only)
    _status: Any = field(default=None, repr=False)

    def pins(self) -> Optional[tailnet.Pins]:
        return tailnet.load_pins(self.db)

    def tailscale(self) -> macos.Probe:
        if self._status is None:
            self._status = self.tools.tailscale_status()
        return self._status


# -- the checks ----------------------------------------------------------------------------------------


def check_mode(env: Env) -> Result:
    mode = env.config.mode
    if mode == "mac":
        return _r("mode", "ok", "Kassensturz läuft als eingerichtete Installation auf deinem Mac.")
    if mode == "test-instance":
        # Outside mac mode `mode` is a warning (security-model §4.7); there is nothing to do here.
        return _r("mode", "warn", "Das ist die öffentliche Testversion mit Beispieldaten. Gib hier nie echte Daten ein – "
                                  "deine echte Installation läuft auf deinem Mac.",
                  details="Die Schutzmaßnahmen des Macs (Sandbox, Tailscale, FileVault) gelten in der Testversion nicht.")
    return _r("mode", "warn", "Das ist eine Entwicklungsversion. Verbinde hier nie echte Konten – deine echte Installation "
                              "läuft auf deinem Mac.",
              "Richte Kassensturz für deine echten Konten auf deinem Mac ein.",
              details="Entwicklungsmodus: Die Schutzmaßnahmen des Macs gelten hier nicht. Die Installation am Mac startest "
                      "du mit install-mac.command.")


def _waiver(env: Env) -> Optional[dict]:
    try:
        from .setup_mac import sandbox_waiver

        return sandbox_waiver(env.home)
    except Exception:  # noqa: BLE001 - no recorded decision
        return None


SANDBOX_WAIVED = ("Kassensturz läuft ohne Sandbox, also ohne " + SANDBOX_WORD + "; das hast du bei der Einrichtung "
                  "so entschieden. Es könnte dann deine übrigen Dateien lesen.")
SANDBOX_RETRY = "Probier die Einrichtung noch einmal, damit Kassensturz abgeschirmt läuft."


def check_sandbox(env: Env) -> Result:
    waiver = _waiver(env)
    canary = env.home / ".kassensturz-canary"
    if env.terminal:
        plist = env.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        try:
            data = plistlib.loads(plist.read_bytes())
            args = data.get("ProgramArguments") if isinstance(data, dict) else None
        except (OSError, ValueError, plistlib.InvalidFileException):
            args = None
        if not isinstance(args, list) or not args:
            return _r("sandbox", "unknown", "Der Hintergrunddienst von Kassensturz ist nicht eingerichtet. Ob Kassensturz "
                                            "abgeschirmt läuft, lässt sich deshalb nicht prüfen.", SETUP, SETUP_COMMAND,
                      f"Die Datei ~/Library/LaunchAgents/{LABEL}.plist fehlt oder ist unlesbar.")
        if args[0] != macos.SANDBOX_EXEC:
            if waiver:
                return _r("sandbox", "warn", SANDBOX_WAIVED, SANDBOX_RETRY, SETUP_COMMAND)
            return _r("sandbox", "fail", "Der Hintergrunddienst startet Kassensturz ohne Sandbox, also ohne " + SANDBOX_WORD
                      + ".", SETUP, SETUP_COMMAND, "Der Hintergrunddienst startet nicht über /usr/bin/sandbox-exec.")
        server = _report_result(env, "sandbox")
        if server is None:
            if report_pending(env):
                return _r("sandbox", "unknown", "Wird noch geprüft: Kassensturz ist gerade gestartet und hat sich noch "
                                                "nicht selbst geprüft.",
                          "Schau in ein paar Minuten noch einmal nach.", CHECK_COMMAND, pending=True)
            return _r("sandbox", "unknown", "Kassensturz hat sich noch nicht selbst geprüft. Läuft es?",
                      "Warte ein paar Minuten und prüf noch einmal. Hilft das nicht, führe die Einrichtung noch einmal aus.",
                      SETUP_COMMAND, "Der Hintergrunddienst hat keinen frischen Bericht der Selbstprüfung geschrieben.")
        return server
    state = env.canary(canary)
    if state == "denied":
        return _r("sandbox", "ok", "Die Sandbox ist aktiv: Kassensturz kommt nicht an deine übrigen Dateien.")
    if waiver:
        return _r("sandbox", "warn", SANDBOX_WAIVED, SANDBOX_RETRY, SETUP_COMMAND)
    if state == "readable":
        return _r("sandbox", "fail", "Kassensturz läuft ohne Sandbox: Es kann Dateien außerhalb seiner Ordner lesen.", SETUP,
                  SETUP_COMMAND, "Die Prüfdatei ~/.kassensturz-canary ist lesbar.")
    if state == "missing":
        return _r("sandbox", "unknown", "Eine Prüfdatei fehlt, darum lässt sich nicht sehen, ob die Sandbox wirkt.",
                  "Führe die Einrichtung noch einmal aus; sie legt die Prüfdatei wieder an.", SETUP_COMMAND,
                  "Die Prüfdatei ~/.kassensturz-canary fehlt.")
    return _r("sandbox", "unknown", "Ob die Sandbox wirkt, ließ sich nicht prüfen.", SETUP, SETUP_COMMAND)


def _unclear(check_id: str, what: str, probe: Any, fix: str, command: Optional[str] = None) -> Result:
    """An answer that could not be read: plain words up front, the tool's own explanation behind „Details“."""
    return _r(check_id, "unknown", f"{what} ließ sich gerade nicht prüfen. Sicherheitshalber gilt das als unklar.", fix,
              command, str(getattr(probe, "detail", "") or ""))


def check_filevault(env: Env) -> Result:
    probe = env.tools.filevault()
    if probe.state == "on":
        return _r("filevault", "ok", "FileVault ist an: Die Festplatte deines Macs ist verschlüsselt.")
    if probe.state == "off":
        return _r("filevault", "fail", "Die Festplatte deines Macs ist nicht vollständig mit FileVault verschlüsselt. Ohne "
                                       "FileVault zeigt Kassensturz keine Daten.",
                  "Schalte FileVault ein: Systemeinstellungen → Datenschutz & Sicherheit → FileVault.", details=probe.detail)
    return _unclear("filevault", "Ob FileVault an ist", probe, "Prüf es am Mac noch einmal.", CHECK_COMMAND)


def _private_dir_problem(path: Path) -> Optional[str]:
    try:
        info = os.lstat(path)
    except OSError:
        return f"Den Ordner {path.name} gibt es nicht."
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return f"{path.name} ist kein normaler Ordner."
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        return f"Der Ordner {path.name} gehört einem anderen Benutzer."
    if stat.S_IMODE(info.st_mode) & 0o077:
        return f"Andere Benutzer dürfen in den Ordner {path.name}."
    return None


def check_bind(env: Env) -> Result:
    pins = env.pins()
    config = env.config
    if env.terminal:
        transport = (pins.transport if pins else None) or config.transport
        socket_path = Path(pins.socket) if pins and pins.socket else config.socket_file
        port = (pins.port if pins and pins.port else None) or config.port
    else:
        transport, socket_path, port = config.transport, config.socket_file, config.port
        if pins is not None and pins.transport and pins.transport != transport:
            return _r("bind", "fail", "Der laufende Kassensturz und deine Einrichtung passen nicht zusammen.", SETUP,
                      SETUP_COMMAND, f"Eingerichtet: {pins.transport}, laufend: {transport}.")
    pid = env.server_pid
    if env.terminal and pid is None:
        return _r("bind", "unknown", "Kassensturz läuft gerade nicht.",
                  "Starte Kassensturz am Mac neu, indem du die Einrichtung noch einmal ausführst.", SETUP_COMMAND,
                  "Neu starten geht auch mit: launchctl kickstart -k gui/$(id -u)/de.kassensturz.server")
    if transport == "socket":
        problem = _private_dir_problem(socket_path.parent)
        if problem:
            return _r("bind", "fail", "Der Ordner für die Verbindung zu Kassensturz ist nicht richtig geschützt.", SETUP,
                      SETUP_COMMAND, problem)
        try:
            info = os.lstat(socket_path)
        except OSError:
            return _r("bind", "fail", "Die Verbindung zu Kassensturz fehlt.", SETUP, SETUP_COMMAND,
                      f"Die Socket-Datei {socket_path.name} fehlt.")
        if not stat.S_ISSOCK(info.st_mode):
            return _r("bind", "fail", "An der Stelle der Verbindung zu Kassensturz liegt etwas anderes.", SETUP,
                      SETUP_COMMAND, f"{socket_path.name} ist keine Socket-Datei.")
        if (hasattr(os, "getuid") and info.st_uid != os.getuid()) or stat.S_IMODE(info.st_mode) & 0o077:
            return _r("bind", "fail", "Die Verbindung zu Kassensturz ist für andere Benutzer dieses Macs offen.", SETUP,
                      SETUP_COMMAND)
        listeners = env.tools.listeners()
        if listeners is not None and pid is not None and any(item.pid == pid for item in listeners):
            return _r("bind", "fail", "Kassensturz ist zusätzlich über das Netzwerk erreichbar.", SETUP, SETUP_COMMAND,
                      "Der Dienst hört zusätzlich auf einem Netzwerk-Anschluss.")
        return _r("bind", "ok", "Kassensturz ist nur über eine Verbindung erreichbar, die nur dein Benutzer öffnen kann.")
    listeners = env.tools.listeners(port)
    if listeners is None:
        return _r("bind", "unknown", "Ob Kassensturz nur auf diesem Mac erreichbar ist, ließ sich nicht prüfen.",
                  "Prüf es am Mac noch einmal.", CHECK_COMMAND, f"Wer auf dem Anschluss {port} hört, ließ sich nicht sehen.")
    if not listeners:
        return _r("bind", "unknown", "Kassensturz antwortet gerade nicht.", "Prüf es am Mac noch einmal.", CHECK_COMMAND,
                  f"Auf dem Anschluss {port} hört gerade niemand.")
    for item in listeners:
        host = item.address.rsplit(":", 1)[0].strip("[]")
        if item.pid != pid:
            return _r("bind", "fail", "Ein anderes Programm hat sich an die Stelle von Kassensturz gesetzt.",
                      "Beende dieses Programm und führe dann die Einrichtung noch einmal aus.", SETUP_COMMAND,
                      f"„{item.command or 'unbekannt'}“ hört auf dem Anschluss {port} von Kassensturz.")
        if host not in ("127.0.0.1", "::1", "localhost"):
            return _r("bind", "fail", "Kassensturz ist nicht nur auf diesem Mac erreichbar, sondern auch im Netzwerk.", SETUP,
                      SETUP_COMMAND, f"Kassensturz hört auf {item.address}.")
    return _r("bind", "ok", "Kassensturz ist nur auf diesem Mac erreichbar.", details=f"Anschluss {port} auf localhost.")


TAILSCALE_FIX = "Öffne Tailscale oben in der Menüleiste und verbinde dich."


def check_tailscale(env: Env) -> Result:
    pins = env.pins()
    probe = env.tailscale()
    if probe.state == "running":
        status: macos.TailnetStatus = probe.data
        if pins is None:
            return _r("tailscale", "fail", "Kassensturz ist noch nicht mit Tailscale eingerichtet. Tailscale verbindet dein "
                                           "iPhone sicher mit deinem Mac.", SETUP, SETUP_COMMAND)
        if status.host != pins.host or status.owner_login.casefold() != pins.owner_login.casefold() or \
                (pins.self_stable_id and status.self_node.stable_id != pins.self_stable_id):
            return _r("tailscale", "fail", "Tailscale meldet einen anderen Mac, ein anderes Konto oder ein neues Gerät als "
                                           "bei der Einrichtung. Kassensturz zeigt deshalb keine Daten.", SETUP, SETUP_COMMAND,
                      f"Eingerichtet: {pins.host} ({pins.owner_login}); jetzt: {status.host} ({status.owner_login}).")
        return _r("tailscale", "ok", f"Tailscale läuft; angemeldet als {status.owner_login}.")
    if probe.state in ("stopped", "missing"):
        return _r("tailscale", "fail", probe.detail, TAILSCALE_FIX)
    return _unclear("tailscale", "Ob Tailscale läuft", probe, TAILSCALE_FIX)


def check_devices(env: Env, *, whois: bool = False) -> Result:
    pins = env.pins()
    if pins is None:
        return _r("devices", "fail", "Es ist noch kein Gerät freigegeben, das Kassensturz öffnen darf.", SETUP, SETUP_COMMAND)
    probe = env.tailscale()
    if probe.state != "running":
        return _r("devices", "unknown", "Ohne Tailscale lassen sich die freigegebenen Geräte nicht prüfen.", TAILSCALE_FIX)
    report = tailnet.device_report(pins, probe.data)
    problems = list(report.problems)
    if whois and not problems:
        extra = tailnet.whois_problems(env.tools, pins)
        if extra:
            problems += extra
    if problems:
        if report.setup_needed:
            return _r("devices", "fail", " ".join(problems), SETUP, SETUP_COMMAND)
        return _r("devices", "fail", " ".join(problems), DEVICES_FIX, DEVICES_COMMAND)
    names = ", ".join(d.name or d.stable_id for d in pins.devices) or "kein Gerät"
    if report.new_nodes:
        new = ", ".join(n.name for n in report.new_nodes)
        return _r("devices", "warn", f"Neues Gerät in deinem Tailscale: {new}. Es kommt nicht an Kassensturz heran, "
                                     f"solange du es nicht freigibst. Freigegeben: {names}.",
                  "Kennst du das Gerät und soll es Kassensturz öffnen, gib es am Mac frei. Sonst entferne es auf "
                  "login.tailscale.com.", "kassensturz geraete hinzufuegen")
    return _r("devices", "ok", f"Freigegeben: {names}.")


SERVE_FIX = "Führe die Einrichtung am Mac noch einmal aus; sie stellt die Freigabe richtig ein."


def check_serve(env: Env) -> Result:
    pins = env.pins()
    if pins is None:
        return _r("serve", "fail", "Kassensturz ist noch nicht in Tailscale freigegeben.", SETUP, SETUP_COMMAND)
    if env.terminal:
        target = pins.serve_target or ""
        socket_path = pins.socket
        port = pins.port or env.config.port
    else:
        target = tailnet.serve_target(env.config)
        socket_path = str(env.config.socket_file)
        port = env.config.port
        if pins.serve_target and pins.serve_target.rstrip("/") != target.rstrip("/"):
            return _r("serve", "fail", "Die Tailscale-Freigabe zeigt nicht auf dieses Kassensturz.", SERVE_FIX, SETUP_COMMAND,
                      f"Eingerichtet: {pins.serve_target}; laufend: {target}.")
    if not target:
        return _r("serve", "fail", "Kassensturz ist noch nicht in Tailscale freigegeben.", SETUP, SETUP_COMMAND)
    probe = env.tools.serve_status(pins.host, target, port, socket_path)
    if probe.state == "ok":
        return _r("serve", "ok", "Kassensturz ist über Tailscale freigegeben, sonst nichts.")
    if probe.state == "fail":
        return _r("serve", "fail", "Die Tailscale-Freigabe ist anders eingestellt, als Kassensturz es braucht.",
                  "Entferne die anderen Tailscale-Freigaben und führe dann die Einrichtung noch einmal aus.", SETUP_COMMAND,
                  probe.detail + " Andere Freigaben entfernen: tailscale serve reset")
    return _unclear("serve", "Die Tailscale-Freigabe", probe, "Öffne Tailscale und verbinde dich. Bleibt es unklar, führe "
                    "die Einrichtung noch einmal aus.", SETUP_COMMAND)


def check_peers(env: Env) -> Result:
    probe = env.tailscale()
    if probe.state != "running":
        return _r("peers", "unknown", "Ohne Tailscale lässt sich das nicht prüfen.", TAILSCALE_FIX)
    foreign = probe.data.foreign_nodes()
    if foreign:
        names = ", ".join(n.name for n in foreign[:8])
        return _r("peers", "warn", f"In deinem Tailscale-Netz sind Geräte anderer Nutzer oder geteilte Geräte: {names}. "
                                   "Sie können Kassensturz nicht öffnen, sind aber unnötig.",
                  "Prüf auf login.tailscale.com, ob du sie kennst, und entferne die anderen.")
    return _r("peers", "ok", "Im Tailscale-Netz sind nur deine eigenen Geräte.")


def _lock_waiver(env: Env) -> Optional[dict]:
    try:
        from .setup_mac import tailnet_lock_waiver

        return tailnet_lock_waiver(env.home)
    except Exception:  # noqa: BLE001 - no recorded decision
        return None


LOCK_FIX = "Schalte Tailnet Lock auf login.tailscale.com ein: Settings → Device management → Tailnet lock."
LOCK_WORD = ("Tailnet Lock sorgt dafür, dass niemand – auch nicht Tailscale selbst – heimlich ein fremdes Gerät in dein "
             "Tailscale-Netz bringen kann.")
LOCK_DETAILS = "Anleitung: tailscale.com/kb/1226"


def check_tailnet_lock(env: Env) -> Result:
    """Tailnet Lock on (security-model §4.2). Off or unreadable blocks, unless the owner decided in
    `kassensturz setup` to run without it (V13; stored in setup.json like the sandbox decision): then
    yellow. A Mac that is locked out (lock on, Mac not signed) stays red either way."""
    probe = env.tools.lock_status()
    if probe.state == "on":
        return _r("tailnet_lock", "ok", "Tailnet Lock ist an: Niemand kann heimlich ein fremdes Gerät in dein "
                                        "Tailscale-Netz bringen.", details=probe.detail)
    if probe.state == "locked_out":
        return _r("tailnet_lock", "fail", "Tailnet Lock ist an, aber dieser Mac ist darin noch nicht bestätigt. "
                                          "Kassensturz zeigt deshalb keine Daten.",
                  "Bestätige den Mac von einem Gerät aus, dem Tailnet Lock schon vertraut. Den nötigen Befehl zeigt "
                  "login.tailscale.com bei diesem Mac.",
                  details="Auf einem vertrauten Gerät den Befehl „tailscale lock sign …“ ausführen, den login.tailscale.com "
                          "zeigt. " + LOCK_DETAILS)
    waiver = _lock_waiver(env)
    if waiver:
        from .setup_mac import german_date

        state = "Tailnet Lock ist aus." if probe.state == "off" else "Ob Tailnet Lock an ist, ließ sich nicht prüfen."
        return _r("tailnet_lock", "warn", f"{state} Du hast am {german_date(waiver['since'])} bei der Einrichtung "
                                          "entschieden, ohne Tailnet Lock weiterzumachen. Schütze dein Tailscale-Konto mit "
                                          "Zwei-Faktor.",
                  "Wenn möglich: " + LOCK_FIX, details=LOCK_WORD + " " + LOCK_DETAILS)
    if probe.state == "off":
        return _r("tailnet_lock", "fail", "Tailnet Lock ist aus. " + LOCK_WORD + " Ohne zeigt Kassensturz keine Daten.",
                  LOCK_FIX + " Gibt es das in deinem Tarif nicht, kannst du bei der Einrichtung entscheiden, ohne "
                  "weiterzumachen.", SETUP_COMMAND, LOCK_DETAILS)
    return _unclear("tailnet_lock", "Ob Tailnet Lock an ist", probe,
                    "Öffne Tailscale und verbinde dich. Bleibt es unklar, führe die Einrichtung noch einmal aus.",
                    SETUP_COMMAND)


def check_node_key(env: Env) -> Result:
    probe = env.tailscale()
    if probe.state != "running":
        return _r("node_key", "unknown", "Ohne Tailscale lässt sich das nicht prüfen.", TAILSCALE_FIX)
    word = "Der Tailscale-Schlüssel ist die Anmeldung dieses Macs bei Tailscale."
    expiry = probe.data.self_node.key_expiry
    if not expiry:
        return _r("node_key", "warn", "Die Tailscale-Anmeldung dieses Macs läuft nie ab. Sicherer ist, wenn sie "
                                      "regelmäßig erneuert werden muss.",
                  "Schalte auf login.tailscale.com beim Mac den Schlüsselablauf wieder ein.",
                  details=word + " Der Schlüsselablauf (Key expiry) ist aus.")
    try:
        moment = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except ValueError:
        return _r("node_key", "unknown", "Wann die Tailscale-Anmeldung dieses Macs abläuft, ließ sich nicht lesen.",
                  details=word)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    left = moment - env.now()
    date_text = macos.parse_iso_date(expiry) or expiry[:10]
    if left <= timedelta(days=14):
        return _r("node_key", "warn", f"Die Tailscale-Anmeldung dieses Macs läuft am {date_text} ab. Danach erreicht dein "
                                      "iPhone Kassensturz nicht mehr.",
                  "Erneuere sie auf login.tailscale.com: Machines → dein Mac → „Renew key“.", details=word)
    return _r("node_key", "ok", f"Die Tailscale-Anmeldung dieses Macs gilt bis {date_text}.", details=word)


def check_local_users(env: Env) -> Result:
    findings, unknown = [], []
    users = env.tools.other_users(env.me or _current_user())
    if users.state == "others":
        findings.append(users.detail)
    elif users.unknown:
        unknown.append(users.detail)
    guest = env.tools.guest_account()
    if guest.state == "on":
        findings.append(guest.detail)
    elif guest.unknown:
        unknown.append(guest.detail)
    if env.terminal:
        result = env.tools.run([macos.PS, "-axo", "comm="])
        if result.ok:
            running = {os.path.basename(line.strip()).lower() for line in result.stdout.splitlines() if line.strip()}
            hits = sorted({name for name in running for vm in VM_PROCESSES if vm in name})
            if hits:
                findings.append("Docker oder eine virtuelle Maschine läuft: " + ", ".join(hits[:5]) + ".")
        else:
            unknown.append("Laufende Programme ließen sich nicht prüfen.")
    if findings:
        return _r("local_users", "warn", " ".join(findings) + " Deren Programme könnten Kassensturz ansprechen.",
                  "Entferne weitere Benutzer und den Gastzugang (Systemeinstellungen → Benutzer:innen & Gruppen) und "
                  "beende Docker und virtuelle Maschinen.")
    if unknown:
        return _r("local_users", "unknown", "Ob andere Benutzer oder Programme Kassensturz ansprechen könnten, ließ sich "
                                            "nicht ganz prüfen.", details=" ".join(unknown))
    return _r("local_users", "ok", "Du bist der einzige Benutzer; der Gastzugang ist aus.")


def check_connectors(env: Env) -> Result:
    from .sync import CONNECTORS

    if set(CONNECTORS) != {"enablebanking"}:
        return _r("connectors", "fail", "Diese Programmversion enthält einen Bankzugang, der mehr als lesen kann.",
                  "Installiere nur geprüfte Versionen über das Update am Mac.", "kassensturz update",
                  "Bankzugänge in dieser Version: " + ", ".join(sorted(CONNECTORS)))
    if env.db.security_migration_pending:
        return _r("connectors", "fail", "In der Datenbank gibt es noch das alte Feld für Bank-Passwörter.", SETUP,
                  SETUP_COMMAND)
    other = env.db.scalar("SELECT COUNT(*) FROM connections WHERE type NOT IN ('enablebanking', 'demo')") or 0
    if other:
        return _r("connectors", "fail", "In der Datenbank steht noch ein entfernter Bankzugang.", SETUP, SETUP_COMMAND)
    return _r("connectors", "ok", "Kassensturz kann bei deinen Banken nur lesen; es speichert kein Bank-Passwort.",
              details="Nur Enable Banking (Kontoinformationen, PSD2).")


def check_eb_consent(env: Env) -> Result:
    from .connectors.enablebanking import parse_time

    rows = env.db.all("SELECT name, config, consent_until FROM connections WHERE type='enablebanking' ORDER BY id")
    if not rows:
        # Not applicable yet: nothing to do here before `kassensturz bank` (shown as „–“).
        return _r("eb_consent", "ok", "Noch keine Bankverbindung eingerichtet.", neutral=True)
    now = env.now()
    notes, fixes, worst = [], [], "ok"
    for row in rows:
        until = parse_time(row["consent_until"])
        name = row["name"] or "Bank"
        try:
            bank = str((json.loads(row["config"] or "{}") or {}).get("bank") or "DKB")
        except (TypeError, ValueError, AttributeError):
            bank = "DKB"
        # The button the app shows (pages/verbindungen.js consentLabel): never granted → „Lesezugriff bei der Bank
        # erlauben“; a consent with a date (expired or ending soon) → „Lesezugriff erneuern“.
        if until is None:
            notes.append(f"{name}: noch keine Freigabe.")
            label = "Lesezugriff bei der Bank erlauben"
        elif until <= now:
            notes.append(f"{name}: Die Freigabe ist am {until.astimezone().strftime('%d.%m.%Y')} abgelaufen.")
            label = "Lesezugriff erneuern"
        elif until - now <= timedelta(days=14):
            notes.append(f"{name}: Die Freigabe läuft am {until.astimezone().strftime('%d.%m.%Y')} ab.")
            label = "Lesezugriff erneuern"
        else:
            notes.append(f"{name}: Freigabe bis {until.astimezone().strftime('%d.%m.%Y')}.")
            continue
        worst = "warn"
        fixes.append(f"Am iPhone: Konten › Bankverbindungen › {name} › „{label}“, dann in der {bank}-App bestätigen.")
    return _r("eb_consent", worst, " ".join(notes), " ".join(fixes))


def check_eb_app(env: Env) -> Result:
    rows = env.db.all("SELECT id, name FROM connections WHERE type='enablebanking' ORDER BY id")
    if not rows:
        return _r("eb_app", "ok", "Noch kein Bankzugang über Enable Banking eingerichtet.", neutral=True)
    if env.sync is None or env.security is None or not env.security.unlocked:
        return _r("eb_app", "unknown", "Um den Bankzugang zu prüfen, muss Kassensturz einmal entsperrt sein.",
                  "Melde dich einmal in der App an; die Prüfung läuft dann von selbst.")
    from .sync import eb_redirect_url

    try:
        expected = eb_redirect_url(env.db, mac_mode=env.config.mode == "mac", port=env.config.port)
    except ValueError:
        expected = None
    worst, notes, unreachable = "ok", [], False
    for row in rows:
        try:
            info = env.sync.application_info(row["id"])
        except Exception as exc:  # noqa: BLE001 - a network or key problem: cannot tell
            # The details go to the log file only; the row below says it in plain words (never a traceback).
            log.warning("Application-Prüfung fehlgeschlagen (%s)", type(exc).__name__, exc_info=True,
                        extra={FILE_ONLY: True})
            worst = "unknown" if worst == "ok" else worst
            if _unreachable(exc):
                unreachable = True
                notes.append(f"{row['name']}: Enable Banking war nicht erreichbar.")
            else:
                notes.append(f"{row['name']}: Enable Banking ließ sich nicht fragen.")
            continue
        verdict, text = judge_application(info, expected)
        notes.append(f"{row['name']}: {text}")
        if verdict == "fail" or (verdict == "unknown" and worst == "ok"):
            worst = verdict
    if worst == "unknown" and unreachable:
        return _r("eb_app", "unknown", EB_UNREACHABLE, "Prüf es später noch einmal.", CHECK_COMMAND, " ".join(notes))
    detail = {"ok": "Dein Bankzugang über Enable Banking kann nur Kontoinformationen lesen, keine Zahlungen.",
              "fail": "Dein Bankzugang über Enable Banking ist nicht so eingerichtet, wie Kassensturz es verlangt. "
                      "Kassensturz zeigt deshalb keine Daten.",
              "unknown": "Ob dein Bankzugang über Enable Banking nur lesen kann, ließ sich nicht prüfen."}[worst]
    fix = {"fail": "Lege im Control Panel von Enable Banking eine Application nur für Kontoinformationen an und "
                   "hinterlege sie am Mac neu.",
           "unknown": "Sieh im Control Panel von Enable Banking nach, dass die Application keine Zahlungen kann."}.get(worst, "")
    return _r("eb_app", worst, detail, fix, "kassensturz bank --neuer-schluessel" if worst == "fail" else None,
              " ".join(notes))


EB_UNREACHABLE = "Enable Banking war gerade nicht erreichbar. Hat dein Mac Internet?"


def _unreachable(exc: BaseException) -> bool:
    """A network problem (no internet, a timeout, the service down), not a problem of the key or the application."""
    from .net import NetError

    if isinstance(exc, NetError):
        return exc.kind in ("network", "timeout")
    return str(getattr(exc, "kind", "") or getattr(exc, "code", "")) in ("network", "timeout", "unreachable", "unavailable")


def judge_application(info: Any, expected_redirect: Optional[str]) -> tuple[str, str]:
    """GET /application (V17, unsure): production, our redirect URL, no payment service."""
    if not isinstance(info, dict):
        return "unknown", "Die Antwort von Enable Banking war unlesbar."
    environment = str(info.get("environment") or "").upper()
    if environment and environment != "PRODUCTION":
        return "fail", "Die Application läuft nicht in der Umgebung PRODUCTION."
    redirects = info.get("redirect_urls")
    if isinstance(redirects, list) and expected_redirect and expected_redirect not in redirects:
        return "fail", "Die Application hat eine unerwartete Redirect-URL."
    services = info.get("services")
    if isinstance(services, list):
        if any(str(s).upper() not in ("AIS",) for s in services):
            return "fail", "Die Application kann mehr als Kontoinformationen lesen (z. B. Zahlungen)."
    else:
        return "unknown", "Ob die Application Zahlungen anstoßen kann, sagt Enable Banking nicht."
    if not environment:
        return "unknown", "Die Umgebung der Application ist unbekannt."
    return "ok", "PRODUCTION, nur Kontoinformationen."


def check_vault(env: Env) -> Result:
    word = "Der Tresor ist der verschlüsselte Speicher für deinen Bankzugang."
    if (Path(env.config.data_dir) / ".vaultkey").exists() or (Path(env.config.data_dir) / ".vaultkey").is_symlink():
        return _r("vault", "fail", "Im Datenordner liegt eine Schlüsseldatei für den Tresor. So eine Datei darf es nicht "
                                   "geben: Mit ihr ließe sich der Tresor ohne dein Passwort öffnen.", SETUP, SETUP_COMMAND,
                  word + " Datei: .vaultkey im Datenordner.")
    from . import keychain as keychain_module

    try:
        info = keychain_module.status(env.db, env.keychain, probe=env.terminal)
        text, state = info.get("text") or "", info.get("state")
    except Exception:  # noqa: BLE001 - only an information line
        text, state = "", None
    if state in ("on", "unknown"):
        detail = "Der Tresor-Schlüssel liegt nur im Schlüsselbund deines Macs (für „automatisch weiter abrufen“)."
    elif state == "missing":
        return _r("vault", "ok", "Der Tresor-Schlüssel fehlt im Schlüsselbund deines Macs. Nach einem Neustart ruft "
                                 "Kassensturz darum erst wieder ab, wenn du dich einmal angemeldet hast.",
                  "Schalte „automatisch weiter abrufen“ am Mac noch einmal ein.", info.get("command") or None,
                  word + " Automatisch entsperren – " + text, info=True)
    else:
        detail = "Der Tresor-Schlüssel liegt nirgends auf dem Mac; den Tresor öffnet nur dein Passwort."
    return _r("vault", "ok", detail, details=(word + " Automatisch entsperren – " + text).strip() if text else word)


def _repair(path: Path, mode: int, label: str, repaired: list, problems: list) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError:
        problems.append(label)
        return
    if stat.S_ISLNK(info.st_mode):
        problems.append(f"{label} ist eine Verknüpfung")
        return
    if stat.S_IMODE(info.st_mode) & 0o077 == 0:
        return
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        problems.append(f"{label} gehört einem anderen Benutzer")
        return
    try:
        os.chmod(path, mode)
        repaired.append(label)
    except OSError:
        problems.append(label)


def check_files(env: Env) -> Result:
    data = Path(env.config.data_dir)
    repaired: list = []
    problems: list = []
    _repair(data, 0o700, "Datenordner", repaired, problems)
    for name in ("kassensturz.sqlite", "kassensturz.sqlite-wal", "kassensturz.sqlite-shm", "eb-zertifikat.pem"):
        _repair(data / name, 0o600, name, repaired, problems)
    for folder in ("logs", "run", "import", "tmp"):
        _repair(data / folder, 0o700, f"Ordner {folder}", repaired, problems)
    try:
        for path in sorted((data / "logs").glob("*")):
            _repair(path, 0o600, f"logs/{path.name}", repaired, problems)
    except OSError:
        pass
    backups = env.config.backups
    _repair(backups, 0o700, "Sicherungsordner", repaired, problems)
    try:
        for path in sorted(backups.glob("*.kbak")):
            _repair(path, 0o600, path.name, repaired, problems)
    except OSError:
        pass
    if problems:
        return _r("files", "warn", "Einige Dateien von Kassensturz lassen sich nicht so schützen, dass nur du sie lesen "
                                   "kannst.", SETUP, SETUP_COMMAND, "Betroffen: " + ", ".join(problems[:6]) + ".")
    if repaired:
        return _r("files", "warn", "Einige Dateien waren für andere Benutzer offen. Kassensturz hat das gerade korrigiert.",
                  details="Korrigiert: " + ", ".join(repaired[:6]) + ".")
    return _r("files", "ok", "Nur du kannst die Daten, Protokolle und Sicherungen lesen.")


# The neutral note while the Terminal has not checked it yet (the command itself stays out of the text).
TM_PENDING = "Ob die Time-Machine-Sicherungen verschlüsselt sind, wird am Mac in der Selbstprüfung im Terminal geprüft."


def _tm_encryption(env: Env) -> tuple:
    """(probe, „ (geprüft am … im Terminal)“ or ""). The sandboxed server may not start diskutil (security model §3.22):
    it shows what `kassensturz check` last saw in the Terminal, which stores its result in setup.json."""
    from .setup_mac import german_date, store_tm_encryption, stored_tm_encryption

    if env.terminal:
        probe = env.tools.tm_encryption()
        try:
            store_tm_encryption(probe, env.home)
        except OSError:
            pass
        return probe, ""
    probe = env.tools.tm_encryption(allow_diskutil=False)
    if probe.state != "unknown":
        return probe, ""
    stored = stored_tm_encryption(env.home)
    if stored is None:
        return macos.Probe("pending", TM_PENDING), ""
    return macos.Probe(stored["state"], stored["detail"]), f" (geprüft am {german_date(stored['checked_at'])} im Terminal)"


TM_TIP = "Richte Time Machine mit „Backup verschlüsseln“ ein (Systemeinstellungen → Allgemein → Time Machine)."


def check_timemachine(env: Env) -> Result:
    """Data folder excluded from Time Machine, its backups encrypted. No Time Machine at all is a tip (ok, not counted
    as „zum Ansehen“): the encrypted Kassensturz backups then stay on this Mac only. Included or unencrypted: warn."""
    notes, worst = [], "ok"
    included = tip = False
    excluded = env.tools.tm_is_excluded(env.config.data_dir)
    if excluded.state == "excluded":
        notes.append("Der Datenordner ist von Time Machine ausgenommen.")
    elif excluded.state == "included":
        notes.append("Der Datenordner landet unverschlüsselt in Time-Machine-Sicherungen.")
        worst, included = "warn", True
    else:
        notes.append("Ob der Datenordner in Time Machine landet, ließ sich nicht prüfen.")
        worst = "unknown"
    encryption, seen_at = _tm_encryption(env)
    if encryption.state == "pending":
        notes.append(encryption.detail)
    elif encryption.state == "encrypted":
        notes.append(encryption.detail + seen_at)
    elif encryption.state == "none":
        notes.append("Time Machine ist nicht eingerichtet; die verschlüsselten Sicherungen liegen nur auf diesem Mac.")
        tip = True
    elif encryption.state == "unencrypted":
        notes.append("Die Time-Machine-Sicherungen sind nicht verschlüsselt." + seen_at)
        worst = "warn"
    else:
        notes.append("Ob die Time-Machine-Sicherungen verschlüsselt sind, ließ sich nicht prüfen.")
        worst = worst if worst == "warn" else "unknown"
    if worst == "ok":
        return _r("timemachine", "ok", " ".join(notes), TM_TIP if tip else "", info=tip)
    if included:
        fix, command = "Führe die Einrichtung am Mac noch einmal aus; sie nimmt den Datenordner aus Time Machine aus.", \
            SETUP_COMMAND
    else:
        fix, command = TM_TIP, None
    return _r("timemachine", worst, " ".join(notes), fix, command, " ".join(
        p.detail for p in (excluded, encryption) if getattr(p, "detail", "")))


BACKUPS_ONLY_ON_MAC = "Sicherungen gibt es nur in deiner Mac-Installation."
BACKUP_COMMAND = "kassensturz sicherung"


def check_backup(env: Env) -> Result:
    from . import backup
    from .engine.text import format_moment_de

    if env.config.mode == "test-instance":
        # The public test copy keeps nothing worth backing up; there is nothing to do (api-contract §3.19).
        return _r("backup", "ok", BACKUPS_ONLY_ON_MAC, neutral=True)
    info = backup.status(env.db, env.config.backups)
    if not info["set_up"]:
        return _r("backup", "warn", "Die verschlüsselten Sicherungen sind noch nicht eingerichtet. Ohne sie wären deine "
                                    "Daten bei einem Defekt des Macs weg.", "Richte die Sicherungen einmal am Mac ein.",
                  BACKUP_COMMAND)
    notes, worst, details = [], "ok", []
    last = info["last_at"]
    try:
        moment = datetime.fromisoformat(last.replace("Z", "+00:00")) if last else None
    except ValueError:
        moment = None
    if moment is None:
        notes.append("Es gibt noch keine Sicherung mit dem jetzigen Schlüssel.")
        worst = "warn"
    elif env.now() - moment > timedelta(hours=48):
        notes.append(f"Die letzte Sicherung ist vom {format_moment_de(moment)} – älter als zwei Tage.")
        worst = "warn"
    else:
        notes.append(f"Letzte Sicherung: {format_moment_de(moment)}.")
    if info["old_key_files"]:
        count = len(info["old_key_files"])
        notes.append(f"{count} ältere Sicherung(en) lassen sich nur mit deinem früheren Passwort öffnen.")
        if env.terminal:
            details.append("Mit altem Passwort: " + ", ".join(info["old_key_files"][:5]) + ".")
        worst = "warn"
    if info["last_error"]:
        notes.append("Die letzte Sicherung ist fehlgeschlagen.")
        details.append(str(info["last_error"]))
        worst = "warn"
    if worst == "ok":
        return _r("backup", "ok", " ".join(notes))
    return _r("backup", worst, " ".join(notes), "Leg am Mac jetzt eine Sicherung an.", BACKUP_COMMAND, " ".join(details))


def check_macos(env: Env) -> Result:
    probes = [env.tools.firewall(), env.tools.auto_login(), env.tools.sip(), env.tools.screen_lock()]
    bad = {"firewall": ("off",), "auto_login": ("on",), "sip": ("off",), "screen_lock": ("off", "delayed")}
    findings, unknown = [], []
    for name, probe in zip(("firewall", "auto_login", "sip", "screen_lock"), probes):
        if probe.state in bad[name]:
            findings.append(probe.detail)
        elif probe.unknown:
            unknown.append(probe.detail)
    if findings:
        return _r("macos", "warn", " ".join(findings), "Ändere die genannten Einstellungen in den Systemeinstellungen.")
    if unknown:
        return _r("macos", "unknown", "Einige Mac-Einstellungen ließen sich nicht prüfen.",
                  "Prüf von Hand: Firewall an, keine automatische Anmeldung, Bildschirmsperre „Sofort“.",
                  details=" ".join(unknown))
    return _r("macos", "ok", "Firewall an, keine automatische Anmeldung, Systemschutz an, Bildschirmsperre sofort.")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# Dev and test-instance mode: the packages check reads every installed distribution, which takes long; its result
# only changes with uv.lock (the key: path, mtime, size), so it is kept for the lifetime of the process.
_PACKAGES_CACHE: dict[tuple, Result] = {}


def check_packages(env: Env, lock_path: Optional[Path] = None) -> Result:
    path = lock_path or PROJECT_DIR / "uv.lock"
    config = getattr(env, "config", None)
    if config is None or getattr(config, "mac", False):
        return _check_packages(path)
    try:
        info = os.stat(path)
        key = (str(path), info.st_mtime_ns, info.st_size)
    except OSError:
        return _check_packages(path)
    if key not in _PACKAGES_CACHE:
        _PACKAGES_CACHE.clear()
        _PACKAGES_CACHE[key] = _check_packages(path)
    return _PACKAGES_CACHE[key]


def _check_packages(path: Path) -> Result:
    try:
        with open(path, "rb") as handle:
            lock = tomllib.load(handle)
    except (OSError, ValueError):
        return _r("packages", "unknown", "Die Liste der geprüften Programmversionen fehlt oder ist unlesbar.",
                  "Aktualisiere Kassensturz einmal am Mac.", "kassensturz update",
                  f"{path.name} fehlt oder ist unlesbar.")
    wanted: dict = {}
    for package in lock.get("package") or []:
        if isinstance(package, dict) and isinstance(package.get("name"), str) and isinstance(package.get("version"), str):
            # A package can be locked in several versions, one per platform (cryptography for Intel Macs).
            wanted.setdefault(_canonical(package["name"]), set()).add(package["version"])
    differences = []
    for dist in importlib.metadata.distributions():
        name = _canonical(dist.metadata.get("Name") or "")
        if not name or name == "kassensturz" or name not in wanted:
            continue
        if dist.version not in wanted[name]:
            differences.append(f"{name} {dist.version} statt {' oder '.join(sorted(wanted[name]))}")
    if differences:
        return _r("packages", "warn", "Ein Programmteil hat nicht die geprüfte Version.",
                  "Aktualisiere Kassensturz einmal am Mac.", "kassensturz update",
                  "Abweichend: " + ", ".join(sorted(differences)[:6]) + f" (festgelegt in {path.name}).")
    return _r("packages", "ok", "Alle Programmteile haben die geprüfte Version.")


UPDATE_NUDGE_DAYS = 60
UPDATE_COMMAND = "kassensturz update"
UPDATE_TIP = "Schau am Mac nach einer neuen Version, am besten einmal im Monat."


def check_updates(env: Env) -> Result:
    """A time-based nudge without any network access: when the last look for a new version (install, `kassensturz
    update`, `update-pruefen`; stored in setup.json by the Terminal) is 60 days or more ago, a tip — never a warning.
    The sandboxed server only reads setup.json."""
    from .setup_mac import german_date, last_update_check

    last = last_update_check(env.home)
    try:
        moment = datetime.fromisoformat(str(last).replace("Z", "+00:00")) if last else None
    except ValueError:
        moment = None
    if moment is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if moment is None:
        return _r("updates", "ok", "Wann du zuletzt nach Updates geschaut hast, ist nicht vermerkt.", UPDATE_TIP,
                  UPDATE_COMMAND, info=True)
    days = (env.now() - moment).days
    if days >= UPDATE_NUDGE_DAYS:
        return _r("updates", "ok", f"Seit {days} Tagen nicht nach Updates geschaut.", UPDATE_TIP, UPDATE_COMMAND,
                  info=True)
    return _r("updates", "ok", f"Zuletzt nach Updates geschaut am {german_date(last)}.")


def check_push(env: Env) -> Result:
    from . import net, push

    devices = push.subscriptions(env.db)
    bad = [d for d in devices if not net.push_endpoint_allowed(str((d.get("subscription") or {}).get("endpoint") or ""))]
    if bad:
        return _r("push", "warn", f"{len(bad)} Gerät(e) für Mitteilungen mit einer unbekannten Adresse.",
                  "Entferne sie in der App unter Einstellungen › Sicherheit.")
    unconfirmed = sum(1 for d in devices if not d.get("confirmed"))
    if not devices:
        return _r("push", "ok", "Kein Gerät für Mitteilungen angemeldet.")
    text = f"{len(devices)} Gerät(e) für Mitteilungen angemeldet."
    if unconfirmed:
        text += f" {unconfirmed} davon noch nicht bestätigt (sie bekommen keine Beträge)."
    return _r("push", "ok", text)


def check_emergency(env: Env) -> Result:
    """Red while step 1 of the last Notfall-Sperre (ending the bank consent) is unfinished, also after the
    lock was lifted: until the consent is ended (in the app, the Terminal or the EB Control Panel)."""
    from . import emergency

    record = emergency.state(env.db) or {}
    pending = [i for i in record.get("bank_pending") or [] if isinstance(i, int) and not isinstance(i, bool)]
    if pending and not record.get("bank_finished_at"):
        marks = ",".join("?" for _ in pending)
        live = env.db.scalar(f"SELECT COUNT(*) FROM connections WHERE id IN ({marks}) AND consent_until IS NOT NULL",
                             pending) or 0
        if live or emergency.bank_pending(env.db):
            return _r("emergency", "fail", "Bei der Notfall-Sperre ließ sich die Bankfreigabe nicht beenden: Die Bank "
                                           "erlaubt Kassensturz noch das Lesen deiner Konten.",
                      "Gib in der App bei der Notfall-Sperre dein Passwort ein oder tippe „Freigabe beenden“. Oder lösch "
                      "die Application im Control Panel von Enable Banking.")
    return _r("emergency", "ok", "Keine offene Notfall-Sperre.")


def check_migration(env: Env) -> Result:
    from . import security_migration

    if security_migration.pending(env.db, mac_mode=env.config.mode == "mac"):
        return _r("migration", "fail", "Die Umstellung auf die Nur-Lesen-Version ist noch nicht gelaufen.", SETUP,
                  SETUP_COMMAND)
    items = security_migration.open_todos(env.db)
    if items:
        urgent = sum(1 for i in items if i.get("urgent"))
        detail = f"{len(items)} Punkt(e) deiner Umstiegs-Liste sind noch offen"
        detail += f", {urgent} davon dringend." if urgent else "."
        return _r("migration", "fail", detail, "Erledige die Punkte und hak sie dann am Mac ab.",
                  "kassensturz umstieg erledigt")
    if not security_migration.todos(env.db):
        # A fresh installation never had a list: not applicable („–“), not „abgehakt“.
        return _r("migration", "ok", "Keine Umstiegs-Liste (die gibt es nur nach einer älteren Kassensturz-Version).",
                  neutral=True)
    return _r("migration", "ok", "Die Umstiegs-Liste ist abgehakt.")


def check_old_copies(env: Env) -> Result:
    from .setup_mac import Paths, find_old_agents, find_old_copies

    paths = Paths(env.home)
    found, _unreadable = find_old_copies(env.home, exclude=[paths.program, paths.previous, paths.staging])
    agents = find_old_agents(paths)
    if found or agents:
        names = [str(p).replace(str(env.home), "~") for p in found[:5]] + [label for _p, label in agents[:3]]
        return _r("old_copies", "warn", "Auf deinem Mac liegen alte Kassensturz-Kopien. Starte sie nie wieder.",
                  "Leg sie am Mac in den Papierkorb.", "kassensturz alte-kopien", "Gefunden: " + ", ".join(names) + ".")
    return _r("old_copies", "ok", "Keine alten Kassensturz-Kopien gefunden.")


MAIL_SETUP_COMMAND = "kassensturz yahoo einrichten"
MAIL_STATUS_COMMAND = "kassensturz yahoo status"


def _mail_agent_problem(env: Env, declined: bool) -> Optional[str]:
    """Terminal only: what is wrong with the installed fetcher LaunchAgent, in plain words, or None. It must start
    the fetcher through /usr/bin/sandbox-exec with the installed profile and every parameter that profile needs,
    unless the owner declined the sandbox (a dated decision in yahoo.json)."""
    from .setup_mac import MAIL_PARAMS, Paths

    plist = env.home / "Library" / "LaunchAgents" / f"{MAIL_LABEL}.plist"
    try:
        data = plistlib.loads(plist.read_bytes())
        args = data.get("ProgramArguments") if isinstance(data, dict) else None
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError, plistlib.InvalidFileException):
        args = None
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        return "broken"
    if args[0] != macos.SANDBOX_EXEC:
        return None if declined else "unsandboxed"
    profile = os.fspath(Paths(env.home).mail_profile)
    if "-f" not in args or args.index("-f") + 1 >= len(args) or args[args.index("-f") + 1] != profile:
        return "unsandboxed"
    passed = {args[i + 1].split("=", 1)[0] for i, a in enumerate(args[:-1]) if a == "-D"}
    if not set(MAIL_PARAMS) <= passed:
        return "outdated"
    return None


def check_mail(env: Env) -> Result:
    """The Yahoo receipts fetcher (build-plan §4): yellow on an error, when it has not run for 2 hours, or when it
    runs without its sandbox; not set up is a neutral note (it is optional). Reads only its status files and, in the
    Terminal, its LaunchAgent — never mail or a password."""
    from . import mail_import

    if env.config.mode != "mac":
        return _r("mail", "ok", "Gibt es nur in der Installation auf deinem Mac.", neutral=True)
    info = mail_import.status(env.config.data_dir, home=env.home, now=env.now())
    if not info["configured"]:
        return _r("mail", "ok", "Nicht eingerichtet (freiwillig).", command=MAIL_SETUP_COMMAND, neutral=True)
    config = mail_import.read_config(env.home) or {}
    declined = bool(config.get("sandbox_declined_at"))
    notes = [info["text"]]
    status = "warn" if info["state"] == "warn" else "ok"
    fix = "Sieh dir das Belege-Programm am Mac genauer an."
    command = info["command"] if info["command"] in (MAIL_SETUP_COMMAND, MAIL_STATUS_COMMAND) else MAIL_STATUS_COMMAND
    if command == MAIL_SETUP_COMMAND:
        fix = mail_import.REDO_SETUP
    details = []
    if info["sandbox"] is False:
        notes.append("Das Belege-Programm läuft ohne Sandbox (die Abschirmung von deinen übrigen Dateien)"
                     + (" – deine Entscheidung bei der Einrichtung." if declined else "."))
        status = "warn"
        if not declined:
            fix, command = "Richte die E-Mail-Belege am Mac neu ein, damit das Programm abgeschirmt läuft.", MAIL_SETUP_COMMAND
    if env.terminal:
        from .setup_mac import Paths, mail_secret_missing

        problem = _mail_agent_problem(env, declined)
        if problem is not None:
            status = "warn"
            fix, command = mail_import.REDO_SETUP, MAIL_SETUP_COMMAND
            notes.append({
                "missing": "Sein Hintergrunddienst fehlt.",
                "broken": "Sein Hintergrunddienst ist beschädigt.",
                "unsandboxed": "Sein Hintergrunddienst startet es ohne Sandbox (die Abschirmung von deinen übrigen "
                               "Dateien), obwohl du das nicht so entschieden hast.",
                "outdated": "Sein Hintergrunddienst ist noch für eine ältere Version eingerichtet und startet nicht.",
            }[problem])
            details.append(f"~/Library/LaunchAgents/{MAIL_LABEL}.plist: erwartet /usr/bin/sandbox-exec mit "
                           f"{os.fspath(Paths(env.home).mail_profile)} und allen Parametern.")
        if mail_secret_missing(Paths(env.home)):
            status = "warn"
            fix, command = "Gib das App-Passwort von Yahoo am Mac einmal neu ein.", MAIL_SETUP_COMMAND
            notes.append("Das App-Passwort fehlt in seinem geschützten Ordner. (Ältere Versionen hatten es im "
                         "Schlüsselbund; dort liest das Belege-Programm es nicht mehr.)")
    return _r("mail", status, " ".join(notes), fix if status != "ok" else "", command if status != "ok" else None,
              " ".join(details))


CHECKS: dict[str, Callable[[Env], Result]] = {
    "mode": check_mode, "sandbox": check_sandbox, "filevault": check_filevault, "bind": check_bind,
    "tailscale": check_tailscale, "devices": check_devices, "serve": check_serve, "peers": check_peers,
    "tailnet_lock": check_tailnet_lock, "node_key": check_node_key, "local_users": check_local_users,
    "connectors": check_connectors, "eb_consent": check_eb_consent, "eb_app": check_eb_app, "vault": check_vault,
    "files": check_files, "timemachine": check_timemachine, "backup": check_backup, "macos": check_macos,
    "packages": check_packages, "updates": check_updates, "push": check_push, "mail": check_mail,
    "emergency": check_emergency,
    "migration": check_migration,
    "old_copies": check_old_copies,
}


def ids_for(mode: str, *, terminal: bool, fast: bool = False) -> list[str]:
    out = []
    for spec in SPECS:
        if spec.terminal_only and not terminal:
            continue
        if fast and not spec.fast:
            continue
        if mode != "mac" and spec.system:
            continue
        out.append(spec.id)
    return out


def run(env: Env, ids: list[str], *, whois: bool = False) -> list[Result]:
    """Run the named checks. A check that crashes is ``unknown`` (never ``ok``)."""
    results = []
    for check_id in ids:
        try:
            if check_id == "devices":
                result = check_devices(env, whois=whois)
            else:
                result = CHECKS[check_id](env)
        except Exception:  # noqa: BLE001 - fail closed, details in the log (the row says so; never in the Terminal)
            log.exception("Selbstprüfung %s ist abgebrochen", check_id, extra={FILE_ONLY: True})
            result = _r(check_id, "unknown", "Diese Prüfung ist mit einem Fehler abgebrochen.",
                        "Prüf es am Mac noch einmal.", CHECK_COMMAND, "Einzelheiten stehen im Protokoll.")
        results.append(result)
    return results


def _report_result(env: Env, check_id: str) -> Optional[Result]:
    report = env.report
    if not isinstance(report, dict):
        return None
    at = report.get("at")
    if not isinstance(at, (int, float)) or time.time() - at > REPORT_FRESH:
        return None
    if env.server_pid is not None and report.get("pid") != env.server_pid:
        return None
    for item in report.get("results") or []:
        if isinstance(item, dict) and item.get("id") == check_id and item.get("status") in STATUSES:
            command = item.get("command") if isinstance(item.get("command"), str) and COMMAND.fullmatch(item["command"]) \
                else None
            return Result(check_id, item["status"], str(item.get("detail") or "")[:400], str(item.get("fix") or "")[:200],
                          neutral=item.get("neutral") is True and item["status"] == "ok", command=command,
                          details=str(item.get("details") or "")[:600],
                          info=item.get("tip") is True and item["status"] == "ok")
    return None


def report_pending(env: Env) -> bool:
    """Terminal: the LaunchAgent runs (its PID is known) but its server has not written a report yet, or the
    report on disk is from an earlier server process (right after a start or restart). A report of this very
    process that is merely old is not pending: then the server stopped checking itself."""
    if env.server_pid is None:
        return False
    report = env.report
    if not isinstance(report, dict):
        return True
    return report.get("pid") != env.server_pid


def report_ready(data_dir: Path, pid: Optional[int]) -> bool:
    """A fresh report written by the server process `pid` (for `kassensturz setup`, which waits for it)."""
    report = read_report(data_dir)
    if not isinstance(report, dict) or pid is None or report.get("pid") != pid:
        return False
    at = report.get("at")
    return isinstance(at, (int, float)) and time.time() - at <= REPORT_FRESH


def read_report(data_dir: Path) -> Optional[dict]:
    path = Path(data_dir) / "run" / REPORT_NAME
    try:
        if path.is_symlink() or path.stat().st_size > 256 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_report(data_dir: Path, results: list[Result], pid: int) -> None:
    folder = Path(data_dir) / "run"
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / REPORT_NAME
        tmp = folder / f".{REPORT_NAME}.{pid}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": pid, "at": time.time(), "results": [r.as_dict() for r in results]}, handle, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        log.warning("Bericht der Selbstprüfung ließ sich nicht schreiben")


# -- the server's service ---------------------------------------------------------------------------------


class SelfCheckService:
    """Runs the checks in the server, keeps the latest results and decides the blocked mode."""

    def __init__(self, config: Config, db: Database, *, tools: Optional[macos.Tools] = None, security: Any = None,
                 sync: Any = None, keychain: Any = None, home: Optional[Path] = None,
                 clock: Callable[[], float] = time.monotonic, canary: Callable[[Path], str] = read_canary,
                 push_send: Optional[Callable[..., Any]] = None, me: Optional[str] = None):
        self.config = config
        self.db = db
        self.mac = config.mode == "mac"
        self.tools = tools or macos.Tools(tailscale=config.tailscale)
        self.security = security
        self.sync = sync
        self.keychain = keychain
        self.home = home or Path.home()
        self.clock = clock
        self.canary = canary
        self.push_send = push_send
        self.me = me if me is not None else _current_user()
        self.results: dict[str, Result] = {}
        self.serve_ok_at: Optional[float] = None
        self.last_full: Optional[float] = None
        self._eb_app_at: Optional[float] = None
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def env(self) -> Env:
        return Env(config=self.config, db=self.db, tools=self.tools, home=self.home, terminal=False,
                   server_pid=os.getpid(), security=self.security, sync=self.sync, keychain=self.keychain,
                   canary=self.canary, me=self.me)

    def _store(self, results: list[Result]) -> None:
        with self._lock:
            for result in results:
                self.results[result.id] = result
                if result.id == "serve" and result.status == "ok":
                    self.serve_ok_at = self.clock()

    def run_full(self) -> list[Result]:
        with self._run_lock:
            ids = ids_for(self.config.mode, terminal=False)
            previous = self.results.get("eb_app")
            if previous is not None and previous.status != "unknown" and self._eb_app_at is not None \
                    and self.clock() - self._eb_app_at < EB_APP_INTERVAL:
                ids.remove("eb_app")  # Enable Banking's API is asked at most every 6 hours
            results = run(self.env(), ids, whois=self.mac)
            if "eb_app" in ids:
                self._eb_app_at = self.clock()
            self._store(results)
            self.last_full = self.clock()
            results = [self.results[i] for i in ids_for(self.config.mode, terminal=False) if i in self.results]
        if self.mac:
            write_report(self.config.data_dir, results, os.getpid())
            self._notify()
        return results

    def run_fast(self) -> list[Result]:
        if not self.mac:
            return []
        with self._run_lock:
            results = run(self.env(), ids_for(self.config.mode, terminal=False, fast=True))
            self._store(results)
        self._notify()
        return results

    def serve_fresh(self) -> bool:
        with self._lock:
            return self.serve_ok_at is not None and self.clock() - self.serve_ok_at <= SERVE_FRESH

    def blocked(self) -> Optional[str]:
        """The id of the first blocking check, ``serve_unverified`` when the serve check is stale, else None."""
        if not self.mac:
            return None
        with self._lock:
            for spec in SPECS:
                result = self.results.get(spec.id)
                if result is not None and result.blocks:
                    return spec.id
        if not self.serve_fresh():
            return "serve_unverified"
        return None

    def explain(self, reason: str) -> str:
        if reason == "serve_unverified":
            return ("Kassensturz konnte die Tailscale-Freigabe seit über 2 Minuten nicht prüfen und zeigt deshalb keine "
                    "Daten. Läuft Tailscale am Mac?")
        with self._lock:
            result = self.results.get(reason)
        if result is None:
            return "Die Sicherheitsprüfung hat ein Problem gefunden. Am Mac im Terminal: kassensturz check"
        text = f"{result.title}: {result.detail}"
        if result.fix:
            text += f" Lösung: {result.fix}"
        if result.command:
            text += f" Am Mac im Terminal: {result.command}"
        return text

    def snapshot(self) -> list[dict]:
        """For the Sicherheit page: the latest results, in table order."""
        if not self.mac:
            return [r.as_dict() for r in run(self.env(), ids_for(self.config.mode, terminal=False))]
        with self._lock:
            known = dict(self.results)
        out = []
        for spec in SPECS:
            if spec.terminal_only:
                continue
            result = known.get(spec.id)
            out.append(result.as_dict() if result else _r(spec.id, "unknown", "Noch nicht geprüft.",
                                                          "Warte ein paar Minuten; die Prüfung läuft von selbst.").as_dict())
        return out

    def red(self) -> list[dict]:
        if not self.mac:
            return [r.as_dict() for r in run(self.env(), ["emergency", "migration"]) if r.red]
        with self._lock:
            return [r.as_dict() for r in self.results.values() if r.red]

    def _notify(self) -> None:
        """A content-free push „Sicherheitsprüfung braucht dich“: a block at most once a day per reason,
        a red result at most once a week. Nothing goes out while the vault is locked."""
        if self.push_send is None:
            return
        reason = self.blocked()
        red = any(r.red for r in list(self.results.values()))
        record = self.db.get_setting(PUSH_SETTING) or {}
        record = record if isinstance(record, dict) else {}
        now = time.time()
        due = False
        if reason and reason != "serve_unverified":
            last = record.get("block_at") if record.get("block_id") == reason else None
            if not isinstance(last, (int, float)) or now - last >= BLOCK_PUSH_HOURS * 3600:
                record.update({"block_at": now, "block_id": reason})
                due = True
        if red:
            last = record.get("red_at")
            if not isinstance(last, (int, float)) or now - last >= RED_PUSH_DAYS * 86400:
                record["red_at"] = now
                due = True
        if not due:
            return
        try:
            sent = self.push_send("security_check")
        except Exception:  # noqa: BLE001 - a push is optional
            log.exception("Mitteilung der Sicherheitsprüfung fehlgeschlagen")
            return
        if sent:
            self.db.set_setting(PUSH_SETTING, record)

    def start(self) -> None:
        if not self.mac or self._thread is not None:
            return

        def loop() -> None:
            try:
                self.run_full()
            except Exception:  # noqa: BLE001
                log.exception("Selbstprüfung fehlgeschlagen")
            while not self._stop.wait(FAST_INTERVAL):
                try:
                    if self.last_full is None or self.clock() - self.last_full >= FULL_INTERVAL:
                        self.run_full()
                    else:
                        self.run_fast()
                except Exception:  # noqa: BLE001
                    log.exception("Selbstprüfung fehlgeschlagen")

        self._thread = threading.Thread(target=loop, name="selfcheck", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


# -- `kassensturz check` ------------------------------------------------------------------------------------

SYMBOLS = {"ok": "✓", "warn": "!", "fail": "✗", "unknown": "?"}
PENDING_SYMBOL = "…"
NEUTRAL_SYMBOL = "–"
INFO_SYMBOL = "i"
ALL_COMMAND = "kassensturz check --alle"
NEUTRAL_LEAD = "Nicht eingerichtet oder nicht nötig:"


def symbol_for(result: Result) -> str:
    if result.pending:
        return PENDING_SYMBOL
    if result.status == "ok" and result.neutral:
        return NEUTRAL_SYMBOL
    if result.status == "ok" and result.info:
        return INFO_SYMBOL
    return SYMBOLS[result.status]


def folded_line(count: int) -> str:
    """The ✓ rows of a calm `kassensturz check`, folded into one line (as the app's Sicherheit page does)."""
    noun = "Prüfung" if count == 1 else "Prüfungen"
    return f" {SYMBOLS['ok']} {count} {noun} in Ordnung (alle zeigen: {ALL_COMMAND})"


def exit_code(results: list[Result]) -> int:
    if any(r.blocks for r in results):
        return 2
    if any(r.status != "ok" for r in results):
        return 1
    return 0


LOCK_WAIVER_ENDED = ("Tailnet Lock ist an: Deine frühere Entscheidung „ohne Tailnet Lock“ ist gelöscht – geht es "
                     "wieder aus, zeigt Kassensturz keine Daten, bis es wieder an ist.")
LOCK_WAIVER_KEPT = ("Tailnet Lock ist an, aber deine frühere Entscheidung „ohne Tailnet Lock“ ließ sich nicht löschen. "
                    "Am Mac: kassensturz setup")


def _end_lock_waiver(results: list[Result], home: Path) -> Optional[str]:
    """Terminal only (outside the sandbox): once Tailnet Lock is on, a stored „ohne Tailnet Lock“ ends, so that
    turning it off later is red again (security-model §8, V13). Returns the one German line to show, or None."""
    lock = next((r for r in results if r.id == "tailnet_lock"), None)
    if lock is None or lock.status != "ok":
        return None
    try:
        from .setup_mac import end_tailnet_lock_waiver

        return LOCK_WAIVER_ENDED if end_tailnet_lock_waiver(home) else None
    except Exception:  # noqa: BLE001 - setup.json not writable: the next `kassensturz setup` ends it
        log.warning("Die Entscheidung „ohne Tailnet Lock“ ließ sich nicht löschen", exc_info=True,
                    extra={FILE_ONLY: True})
        return LOCK_WAIVER_KEPT


def terminal(config: Config, *, say: Callable[[str], Any] = print, tools: Optional[macos.Tools] = None,
             home: Optional[Path] = None, db: Optional[Database] = None, me: Optional[str] = None,
             alle: bool = False) -> int:
    """`kassensturz check`: 0 everything fine, 1 warnings, 2 something blocks Kassensturz.

    Calm by default: every row that needs a look (✗ ? ! …) and every tip (i) on its own line, the not-applicable
    notes (–) named in one line, the ✓ rows folded into „21 Prüfungen in Ordnung“. `kassensturz check --alle` lists
    every row with its details. The exit code is the same either way."""
    if config.mode != "mac":
        say("Die Selbstprüfung gilt für die eingerichtete Installation am Mac. Hier läuft Kassensturz im Modus "
            f"„{config.mode}“; die Schutzmaßnahmen des Macs gelten nicht.")
        return 2
    own = db is None
    db = db or Database(config.db_path)
    tools = tools or macos.Tools(tailscale=config.tailscale)
    try:
        from . import keychain as keychain_module
        from .security import Security
        from .sync import SyncService
        from .jobs import JobManager

        chain = keychain_module.default(config)
        sec = Security(db, keychain=chain)
        try:
            sec.try_auto_unlock(force=True)
        except Exception:  # noqa: BLE001 - the eb_app check then says it needs the vault
            pass
        agent = tools.agent_state(LABEL)
        env = Env(config=config, db=db, tools=tools, home=home or Path.home(), terminal=True,
                  server_pid=agent.data if agent.state == "loaded" and isinstance(agent.data, int) else None,
                  security=sec, sync=SyncService(db, sec, JobManager(), config.data_dir), keychain=chain,
                  me=me if me is not None else _current_user(), report=read_report(config.data_dir))
        results = run(env, ids_for("mac", terminal=True), whois=True)
    finally:
        if own:
            db.close()
    say("Kassensturz – Selbstprüfung")
    folded, neutral = 0, []
    for result in results:
        if not alle and result.status == "ok" and not result.pending and not result.info:
            if result.neutral:
                neutral.append(result.title)
            else:
                folded += 1
            continue
        say(f" {symbol_for(result)} {result.title}: {result.detail}")
        if result.status != "ok" or result.info:
            if result.fix:
                say(f"     → {result.fix}")
            if result.command:
                say(f"     Befehl: {result.command}")
        if result.details and (alle or result.status != "ok"):
            say(f"     Details: {result.details}")
    if neutral:
        say(f" {NEUTRAL_SYMBOL} {NEUTRAL_LEAD} " + ", ".join(neutral))
    if folded:
        say(folded_line(folded))
    lock_note = _end_lock_waiver(results, home or Path.home())
    if lock_note:
        say(lock_note)
    code = exit_code(results)
    say({0: "Alles in Ordnung.", 1: "Kassensturz läuft; die Hinweise oben solltest du dir ansehen.",
         2: "Kassensturz zeigt keine Daten, bis die mit ✗ (oder ?) markierten Punkte erledigt sind."}[code])
    if code < 2 and any(r.pending for r in results):
        say("Ein Punkt wird noch geprüft (…). Schau in ein paar Minuten noch einmal nach: kassensturz check")
    return code
