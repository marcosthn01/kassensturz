"""Self-check of the Mac installation (security-model §4.7): `kassensturz check`, the server's blocked
mode and the list on Einstellungen › Sicherheit (`GET /api/security/status`).

Every tool runs through :mod:`kassensturz.macos` (absolute path, 10-second timeout, defensive parsers:
an answer that does not look as expected is ``unknown``, never ``ok``). Each result is
``{id, status: ok|warn|fail|unknown, title, detail, fix, effect}`` in German.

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
SETUP = "Am Mac im Terminal: kassensturz setup"
DEVICES_FIX = "Am Mac im Terminal: kassensturz geraete"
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
                "effect": self.effect, "neutral": bool(self.neutral and self.status == "ok")}


def _r(check_id: str, status: str, detail: str, fix: str = "") -> Result:
    assert status in STATUSES
    return Result(check_id, status, detail, fix)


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
        return _r("mode", "warn", "Das ist eine Testversion. Die Schutzmaßnahmen des Macs gelten hier nicht; gib hier nie "
                                  "echte Daten oder dein echtes Passwort ein.")
    return _r("mode", "warn", "Entwicklungsmodus: Die Schutzmaßnahmen des Macs gelten hier nicht.",
              "Für deine echten Konten Kassensturz am Mac einrichten: install-mac.command")


def _waiver(env: Env) -> Optional[dict]:
    try:
        from .setup_mac import sandbox_waiver

        return sandbox_waiver(env.home)
    except Exception:  # noqa: BLE001 - no recorded decision
        return None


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
            return _r("sandbox", "unknown", "Der Hintergrunddienst ist nicht eingerichtet; ob die Sandbox wirkt, lässt sich nicht "
                                            "prüfen.", SETUP)
        if args[0] != macos.SANDBOX_EXEC:
            if waiver:
                return _r("sandbox", "warn", "Kassensturz läuft ohne Sandbox; das hast du bei der Einrichtung so entschieden. "
                                             "Es könnte dann deine übrigen Dateien lesen.", SETUP)
            return _r("sandbox", "fail", "Der Hintergrunddienst startet Kassensturz ohne Sandbox.", SETUP)
        server = _report_result(env, "sandbox")
        if server is None:
            if report_pending(env):
                return Result("sandbox", "unknown", "Wird noch geprüft: Kassensturz ist gerade gestartet und hat sich noch "
                                                    "nicht selbst geprüft.",
                              "In ein paar Minuten noch einmal: kassensturz check", pending=True)
            return _r("sandbox", "unknown", "Der Hintergrunddienst hat sich noch nicht selbst geprüft (läuft er?).",
                      "Ein paar Minuten warten und erneut prüfen; sonst: kassensturz setup")
        return server
    state = env.canary(canary)
    if state == "denied":
        return _r("sandbox", "ok", "Die Sandbox ist aktiv: Kassensturz kommt nicht an deine übrigen Dateien.")
    if waiver:
        return _r("sandbox", "warn", "Kassensturz läuft ohne Sandbox; das hast du bei der Einrichtung so entschieden. "
                                     "Es könnte dann deine übrigen Dateien lesen.", SETUP)
    if state == "readable":
        return _r("sandbox", "fail", "Kassensturz läuft ohne Sandbox: Es kann Dateien außerhalb seiner Ordner lesen.", SETUP)
    if state == "missing":
        return _r("sandbox", "unknown", "Die Prüfdatei ~/.kassensturz-canary fehlt; ob die Sandbox wirkt, lässt sich nicht "
                                        "sehen.", SETUP)
    return _r("sandbox", "unknown", "Ob die Sandbox wirkt, ließ sich nicht prüfen.", SETUP)


def check_filevault(env: Env) -> Result:
    probe = env.tools.filevault()
    if probe.state == "on":
        return _r("filevault", "ok", probe.detail)
    if probe.state == "off":
        return _r("filevault", "fail", probe.detail + " Ohne FileVault zeigt Kassensturz keine Daten.",
                  "Systemeinstellungen → Datenschutz & Sicherheit → FileVault → Einschalten")
    return _r("filevault", "unknown", probe.detail, "Am Mac im Terminal: kassensturz check")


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
            return _r("bind", "fail", "Der laufende Dienst und die Einrichtung passen nicht zusammen (Datei-Verbindung oder "
                                      "Anschluss).", SETUP)
    pid = env.server_pid
    if env.terminal and pid is None:
        return _r("bind", "unknown", "Der Kassensturz-Hintergrunddienst läuft nicht.",
                  "Am Mac: launchctl kickstart -k gui/$(id -u)/de.kassensturz.server oder kassensturz setup")
    if transport == "socket":
        problem = _private_dir_problem(socket_path.parent)
        if problem:
            return _r("bind", "fail", problem, SETUP)
        try:
            info = os.lstat(socket_path)
        except OSError:
            return _r("bind", "fail", "Die Datei-Verbindung von Kassensturz fehlt.", SETUP)
        if not stat.S_ISSOCK(info.st_mode):
            return _r("bind", "fail", "An der Stelle der Datei-Verbindung liegt etwas anderes.", SETUP)
        if (hasattr(os, "getuid") and info.st_uid != os.getuid()) or stat.S_IMODE(info.st_mode) & 0o077:
            return _r("bind", "fail", "Die Datei-Verbindung ist für andere Benutzer offen.", SETUP)
        listeners = env.tools.listeners()
        if listeners is not None and pid is not None and any(item.pid == pid for item in listeners):
            return _r("bind", "fail", "Kassensturz hört zusätzlich auf einem Netzwerk-Anschluss.", SETUP)
        return _r("bind", "ok", "Kassensturz ist nur über eine Datei-Verbindung erreichbar, die nur dein Benutzer öffnen kann.")
    listeners = env.tools.listeners(port)
    if listeners is None:
        return _r("bind", "unknown", f"Wer auf dem Anschluss {port} hört, ließ sich nicht prüfen.", "Am Mac: kassensturz check")
    if not listeners:
        return _r("bind", "unknown", f"Auf dem Anschluss {port} hört gerade niemand.", "Am Mac: kassensturz check")
    for item in listeners:
        host = item.address.rsplit(":", 1)[0].strip("[]")
        if item.pid != pid:
            return _r("bind", "fail", f"Ein anderes Programm ({item.command or 'unbekannt'}) hört auf dem Anschluss {port} "
                                      "von Kassensturz.", "Das Programm beenden, dann: kassensturz setup")
        if host not in ("127.0.0.1", "::1", "localhost"):
            return _r("bind", "fail", f"Kassensturz hört auf {item.address} statt nur auf diesem Mac.", SETUP)
    return _r("bind", "ok", f"Kassensturz hört nur auf diesem Mac (Anschluss {port}).")


def check_tailscale(env: Env) -> Result:
    pins = env.pins()
    probe = env.tailscale()
    if probe.state == "running":
        status: macos.TailnetStatus = probe.data
        if pins is None:
            return _r("tailscale", "fail", "Kassensturz ist noch nicht mit Tailscale eingerichtet.", SETUP)
        if status.host != pins.host or status.owner_login.casefold() != pins.owner_login.casefold() or \
                (pins.self_stable_id and status.self_node.stable_id != pins.self_stable_id):
            return _r("tailscale", "fail", "Tailscale meldet einen anderen Mac-Namen, ein anderes Konto oder ein neues Gerät "
                                           "als bei der Einrichtung.", SETUP)
        return _r("tailscale", "ok", f"Tailscale läuft; angemeldet als {status.owner_login}.")
    if probe.state in ("stopped", "missing"):
        return _r("tailscale", "fail", probe.detail, "Tailscale öffnen und verbinden")
    return _r("tailscale", "unknown", probe.detail, "Tailscale öffnen und verbinden")


def check_devices(env: Env, *, whois: bool = False) -> Result:
    pins = env.pins()
    if pins is None:
        return _r("devices", "fail", "Es ist noch kein Gerät freigegeben.", SETUP)
    probe = env.tailscale()
    if probe.state != "running":
        return _r("devices", "unknown", "Ohne Tailscale lassen sich die freigegebenen Geräte nicht prüfen.",
                  "Tailscale öffnen und verbinden")
    report = tailnet.device_report(pins, probe.data)
    problems = list(report.problems)
    if whois and not problems:
        extra = tailnet.whois_problems(env.tools, pins)
        if extra:
            problems += extra
    if problems:
        return _r("devices", "fail", " ".join(problems), SETUP if report.setup_needed else DEVICES_FIX)
    names = ", ".join(d.name or d.stable_id for d in pins.devices) or "kein Gerät"
    if report.new_nodes:
        new = ", ".join(n.name for n in report.new_nodes)
        return _r("devices", "warn", f"Neues Gerät in deinem Tailscale: {new}. Es kommt nicht an Kassensturz heran, "
                                     f"solange du es nicht freigibst. Freigegeben: {names}.",
                  "Wenn du es kennst und möchtest: kassensturz geraete hinzufuegen. Sonst in login.tailscale.com entfernen.")
    return _r("devices", "ok", f"Freigegeben: {names}.")


def check_serve(env: Env) -> Result:
    pins = env.pins()
    if pins is None:
        return _r("serve", "fail", "Kassensturz ist noch nicht in Tailscale freigegeben.", SETUP)
    if env.terminal:
        target = pins.serve_target or ""
        socket_path = pins.socket
        port = pins.port or env.config.port
    else:
        target = tailnet.serve_target(env.config)
        socket_path = str(env.config.socket_file)
        port = env.config.port
        if pins.serve_target and pins.serve_target.rstrip("/") != target.rstrip("/"):
            return _r("serve", "fail", "Die Tailscale-Freigabe zeigt nicht auf diesen Dienst.", SETUP)
    if not target:
        return _r("serve", "fail", "Kassensturz ist noch nicht in Tailscale freigegeben.", SETUP)
    probe = env.tools.serve_status(pins.host, target, port, socket_path)
    if probe.state == "ok":
        return _r("serve", "ok", probe.detail)
    if probe.state == "fail":
        return _r("serve", "fail", probe.detail, "Andere Freigaben entfernen (tailscale serve reset), dann: kassensturz setup")
    return _r("serve", "unknown", probe.detail, "Tailscale öffnen und verbinden; sonst: kassensturz setup")


def check_peers(env: Env) -> Result:
    probe = env.tailscale()
    if probe.state != "running":
        return _r("peers", "unknown", "Ohne Tailscale lässt sich das nicht prüfen.")
    foreign = probe.data.foreign_nodes()
    if foreign:
        names = ", ".join(n.name for n in foreign[:8])
        return _r("peers", "warn", f"In deinem Tailscale-Netz sind Geräte anderer Nutzer oder geteilte Geräte: {names}.",
                  "In login.tailscale.com prüfen und entfernen, was du nicht kennst.")
    return _r("peers", "ok", "Im Tailscale-Netz sind nur deine eigenen Geräte.")


def _lock_waiver(env: Env) -> Optional[dict]:
    try:
        from .setup_mac import tailnet_lock_waiver

        return tailnet_lock_waiver(env.home)
    except Exception:  # noqa: BLE001 - no recorded decision
        return None


LOCK_FIX = "login.tailscale.com → Settings → Device management → Tailnet lock (Anleitung: tailscale.com/kb/1226)"


def check_tailnet_lock(env: Env) -> Result:
    """Tailnet Lock on (security-model §4.2). Off or unreadable blocks, unless the owner decided in
    `kassensturz setup` to run without it (V13; stored in setup.json like the sandbox decision): then
    yellow. A Mac that is locked out (lock on, Mac not signed) stays red either way."""
    probe = env.tools.lock_status()
    if probe.state == "on":
        return _r("tailnet_lock", "ok", probe.detail)
    if probe.state == "locked_out":
        return _r("tailnet_lock", "fail", probe.detail,
                  "Den Befehl „tailscale lock sign …“, den login.tailscale.com bei diesem Mac zeigt, auf einem Gerät "
                  "ausführen, dem Tailnet Lock schon vertraut (Anleitung: tailscale.com/kb/1226)")
    waiver = _lock_waiver(env)
    if waiver:
        from .setup_mac import german_date

        state = "Tailnet Lock ist aus." if probe.state == "off" else "Ob Tailnet Lock an ist, ließ sich nicht prüfen."
        return _r("tailnet_lock", "warn", f"{state} Du hast am {german_date(waiver['since'])} bei der Einrichtung "
                                          "entschieden, ohne Tailnet Lock weiterzumachen. Schütze dein Tailscale-Konto mit "
                                          "Zwei-Faktor.",
                  "Wenn möglich einschalten: " + LOCK_FIX)
    if probe.state == "off":
        return _r("tailnet_lock", "fail", probe.detail,
                  f"Einschalten: {LOCK_FIX}. Gibt es das in deinem Tarif nicht: kassensturz setup (fragt, ob du ohne "
                  "weitermachen möchtest)")
    return _r("tailnet_lock", "unknown", probe.detail,
              "Tailscale öffnen und verbinden; lässt es sich weiterhin nicht prüfen: kassensturz setup")


def check_node_key(env: Env) -> Result:
    probe = env.tailscale()
    if probe.state != "running":
        return _r("node_key", "unknown", "Ohne Tailscale lässt sich das nicht prüfen.")
    expiry = probe.data.self_node.key_expiry
    if not expiry:
        return _r("node_key", "warn", "Der Tailscale-Schlüssel dieses Macs läuft nie ab (Schlüsselablauf ist aus).",
                  "In login.tailscale.com beim Mac den Schlüsselablauf wieder einschalten.")
    try:
        moment = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except ValueError:
        return _r("node_key", "unknown", "Das Ablaufdatum des Tailscale-Schlüssels ist unlesbar.")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    left = moment - env.now()
    date_text = macos.parse_iso_date(expiry) or expiry[:10]
    if left <= timedelta(days=14):
        return _r("node_key", "warn", f"Der Tailscale-Schlüssel dieses Macs läuft am {date_text} ab.",
                  "In login.tailscale.com → Machines → dein Mac → „Renew key“ / neu anmelden.")
    return _r("node_key", "ok", f"Der Tailscale-Schlüssel dieses Macs gilt bis {date_text}.")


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
                  "Weitere Benutzer und den Gastzugang entfernen (Systemeinstellungen → Benutzer:innen & Gruppen); "
                  "Docker und virtuelle Maschinen beenden.")
    if unknown:
        return _r("local_users", "unknown", " ".join(unknown))
    return _r("local_users", "ok", "Du bist der einzige Benutzer; der Gastzugang ist aus.")


def check_connectors(env: Env) -> Result:
    from .sync import CONNECTORS

    if set(CONNECTORS) != {"enablebanking"}:
        return _r("connectors", "fail", "Diese Programmversion enthält einen Bankzugang, der mehr als lesen kann.",
                  "Nur Versionen über update-mac.command installieren.")
    if env.db.security_migration_pending:
        return _r("connectors", "fail", "Die Datenbank hat noch das alte Feld für Bank-Passwörter.", SETUP)
    other = env.db.scalar("SELECT COUNT(*) FROM connections WHERE type NOT IN ('enablebanking', 'demo')") or 0
    if other:
        return _r("connectors", "fail", "In der Datenbank steht noch ein entfernter Bankzugang.", SETUP)
    return _r("connectors", "ok", "Nur lesende Bankzugänge (Enable Banking); kein Feld für Bank-Passwörter.")


def check_eb_consent(env: Env) -> Result:
    from .connectors.enablebanking import parse_time

    rows = env.db.all("SELECT name, consent_until FROM connections WHERE type='enablebanking' ORDER BY id")
    if not rows:
        return _r("eb_consent", "ok", "Keine Bankverbindung eingerichtet.")
    now = env.now()
    notes, worst = [], "ok"
    for row in rows:
        until = parse_time(row["consent_until"])
        name = row["name"] or "Bank"
        if until is None or until <= now:
            notes.append(f"{name}: keine gültige Freigabe.")
            worst = "warn"
        elif until - now <= timedelta(days=14):
            notes.append(f"{name}: Freigabe läuft am {until.astimezone().strftime('%d.%m.%Y')} ab.")
            worst = "warn"
        else:
            notes.append(f"{name}: Freigabe bis {until.astimezone().strftime('%d.%m.%Y')}.")
    fix = "In der App: Konten → Bankverbindung → „Erneuern“ (nur in den letzten 14 Tagen)." if worst == "warn" else ""
    return _r("eb_consent", worst, " ".join(notes), fix)


def check_eb_app(env: Env) -> Result:
    rows = env.db.all("SELECT id, name FROM connections WHERE type='enablebanking' ORDER BY id")
    if not rows:
        return _r("eb_app", "ok", "Keine Enable-Banking-Application eingerichtet.")
    if env.sync is None or env.security is None or not env.security.unlocked:
        return _r("eb_app", "unknown", "Zum Prüfen der Application braucht Kassensturz den entsperrten Tresor.",
                  "In der App einmal anmelden; die Prüfung läuft dann von selbst.")
    from .sync import eb_redirect_url

    try:
        expected = eb_redirect_url(env.db, mac_mode=env.config.mode == "mac", port=env.config.port)
    except ValueError:
        expected = None
    worst, notes = "ok", []
    for row in rows:
        try:
            info = env.sync.application_info(row["id"])
        except Exception:  # noqa: BLE001 - a network or key problem: cannot tell
            log.warning("Application-Prüfung fehlgeschlagen", exc_info=True)
            worst = "unknown" if worst == "ok" else worst
            notes.append(f"{row['name']}: Enable Banking ließ sich nicht fragen.")
            continue
        verdict, text = judge_application(info, expected)
        notes.append(f"{row['name']}: {text}")
        if verdict == "fail" or (verdict == "unknown" and worst == "ok"):
            worst = verdict
    fix = {"fail": "Im Enable-Banking-Kontrollzentrum eine PRODUCTION-Application nur für Kontoinformationen anlegen, dann: "
                   "kassensturz bank --neuer-schluessel",
           "unknown": "Im Enable-Banking-Kontrollzentrum nachsehen, dass die Application keine Zahlungen kann."}.get(worst, "")
    return _r("eb_app", worst, " ".join(notes), fix)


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
    if (Path(env.config.data_dir) / ".vaultkey").exists() or (Path(env.config.data_dir) / ".vaultkey").is_symlink():
        return _r("vault", "fail", "Im Datenordner liegt eine Schlüsseldatei (.vaultkey). So eine Datei darf es nicht geben.",
                  SETUP)
    from . import keychain as keychain_module

    try:
        info = keychain_module.status(env.db, env.keychain, probe=env.terminal)
        text = info.get("text") or ""
    except Exception:  # noqa: BLE001 - only an information line
        text = ""
    return _r("vault", "ok", ("Keine Schlüsseldatei. " + text).strip())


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
        return _r("files", "warn", "Diese Dateien lassen sich nicht schützen: " + ", ".join(problems[:6]) + ".",
                  "Am Mac: kassensturz check (oder kassensturz setup)")
    if repaired:
        return _r("files", "warn", "Die Rechte waren zu offen und sind jetzt korrigiert: " + ", ".join(repaired[:6]) + ".")
    return _r("files", "ok", "Nur du kannst die Daten, Protokolle und Sicherungen lesen.")


def check_timemachine(env: Env) -> Result:
    notes, worst = [], "ok"
    excluded = env.tools.tm_is_excluded(env.config.data_dir)
    if excluded.state == "excluded":
        notes.append("Der Datenordner ist von Time Machine ausgenommen.")
    elif excluded.state == "included":
        notes.append("Der Datenordner landet in Time-Machine-Sicherungen.")
        worst = "warn"
    else:
        notes.append(excluded.detail)
        worst = "unknown"
    encryption = env.tools.tm_encryption()
    if encryption.state == "encrypted":
        notes.append(encryption.detail)
    elif encryption.state == "none":
        notes.append("Time Machine ist nicht eingerichtet; die verschlüsselten Sicherungen liegen nur auf diesem Mac.")
        worst = "warn"
    elif encryption.state == "unencrypted":
        notes.append(encryption.detail)
        worst = "warn"
    else:
        notes.append(encryption.detail)
        worst = worst if worst == "warn" else "unknown"
    fix = "Am Mac: kassensturz setup (Ausnahme) · Time Machine mit „Backup verschlüsseln“ einrichten" if worst != "ok" else ""
    return _r("timemachine", worst, " ".join(notes), fix)


def check_backup(env: Env) -> Result:
    from . import backup

    info = backup.status(env.db, env.config.backups)
    if not info["set_up"]:
        return _r("backup", "warn", "Die verschlüsselten Sicherungen sind noch nicht eingerichtet.", "Am Mac: kassensturz sicherung")
    notes, worst = [], "ok"
    last = info["last_at"]
    try:
        moment = datetime.fromisoformat(last.replace("Z", "+00:00")) if last else None
    except ValueError:
        moment = None
    if moment is None:
        notes.append("Es gibt noch keine Sicherung mit dem jetzigen Schlüssel.")
        worst = "warn"
    elif env.now() - moment > timedelta(hours=48):
        notes.append(f"Die letzte Sicherung ist vom {moment.astimezone().strftime('%d.%m.%Y')} (älter als 48 Stunden).")
        worst = "warn"
    else:
        notes.append(f"Letzte Sicherung: {moment.astimezone().strftime('%d.%m.%Y, %H:%M')} Uhr.")
    if info["old_key_files"]:
        count = len(info["old_key_files"])
        listed = (": " + ", ".join(info["old_key_files"][:5])) if env.terminal else ""
        notes.append(f"{count} Sicherung(en) mit altem Passwort{listed}.")
        worst = "warn"
    if info["last_error"]:
        notes.append(info["last_error"])
        worst = "warn"
    fix = "Am Mac: kassensturz sicherung" if worst != "ok" else ""
    return _r("backup", worst, " ".join(notes), fix)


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
        return _r("macos", "warn", " ".join(findings), "Die genannten Einstellungen ändern (Systemeinstellungen).")
    if unknown:
        return _r("macos", "unknown", " ".join(unknown), "Von Hand prüfen: Firewall an, keine automatische Anmeldung, "
                                                         "Bildschirmsperre „Sofort“.")
    return _r("macos", "ok", "Firewall an, keine automatische Anmeldung, Systemschutz an, Bildschirmsperre sofort.")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def check_packages(env: Env, lock_path: Optional[Path] = None) -> Result:
    path = lock_path or PROJECT_DIR / "uv.lock"
    try:
        with open(path, "rb") as handle:
            lock = tomllib.load(handle)
    except (OSError, ValueError):
        return _r("packages", "unknown", "Die Liste der festgelegten Versionen (uv.lock) fehlt oder ist unlesbar.")
    wanted = {}
    for package in lock.get("package") or []:
        if isinstance(package, dict) and isinstance(package.get("name"), str) and isinstance(package.get("version"), str):
            wanted[_canonical(package["name"])] = package["version"]
    differences = []
    for dist in importlib.metadata.distributions():
        name = _canonical(dist.metadata.get("Name") or "")
        if not name or name == "kassensturz" or name not in wanted:
            continue
        if dist.version != wanted[name]:
            differences.append(f"{name} {dist.version} statt {wanted[name]}")
    if differences:
        return _r("packages", "warn", "Installierte Versionen weichen von uv.lock ab: " + ", ".join(sorted(differences)[:6]) + ".",
                  "Am Mac: update-mac.command (installiert genau die festgelegten Versionen).")
    return _r("packages", "ok", "Die installierten Programmteile entsprechen genau uv.lock.")


def check_push(env: Env) -> Result:
    from . import net, push

    devices = push.subscriptions(env.db)
    bad = [d for d in devices if not net.push_endpoint_allowed(str((d.get("subscription") or {}).get("endpoint") or ""))]
    if bad:
        return _r("push", "warn", f"{len(bad)} Mitteilungs-Gerät(e) mit einer unbekannten Adresse.",
                  "In der App unter Sicherheit entfernen.")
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
            return _r("emergency", "fail", "Bei der Notfall-Sperre ließ sich die Bankfreigabe nicht beenden.",
                      "In der App das Passwort eingeben (Notfall-Sperre) oder „Freigabe beenden“, oder im "
                      "Enable-Banking-Kontrollzentrum die Application löschen.")
    return _r("emergency", "ok", "Keine offene Notfall-Sperre.")


def check_migration(env: Env) -> Result:
    from . import security_migration

    if security_migration.pending(env.db, mac_mode=env.config.mode == "mac"):
        return _r("migration", "fail", "Die Umstellung auf die Nur-Lesen-Version ist noch nicht gelaufen.", SETUP)
    items = security_migration.open_todos(env.db)
    if items:
        urgent = sum(1 for i in items if i.get("urgent"))
        detail = f"{len(items)} Punkt(e) deiner Umstiegs-Liste sind noch offen"
        detail += f", {urgent} davon dringend." if urgent else "."
        return _r("migration", "fail", detail, "Am Mac im Terminal: kassensturz umstieg erledigt")
    return _r("migration", "ok", "Die Umstiegs-Liste ist abgehakt.")


def check_old_copies(env: Env) -> Result:
    from .setup_mac import Paths, find_old_agents, find_old_copies

    paths = Paths(env.home)
    found, _unreadable = find_old_copies(env.home, exclude=[paths.program, paths.previous, paths.staging])
    agents = find_old_agents(paths)
    if found or agents:
        names = [str(p).replace(str(env.home), "~") for p in found[:5]] + [label for _p, label in agents[:3]]
        return _r("old_copies", "warn", "Alte Kassensturz-Kopien gefunden: " + ", ".join(names) + ". Starte sie nie wieder.",
                  "Am Mac: kassensturz alte-kopien")
    return _r("old_copies", "ok", "Keine alten Kassensturz-Kopien gefunden.")


def check_mail(env: Env) -> Result:
    """The Yahoo receipts fetcher (build-plan §4): yellow on an error or when it has not run for 2 hours;
    not set up is a neutral note (it is optional). Reads only its status files, never mail or a password."""
    from . import mail_import

    if env.config.mode != "mac":
        return Result("mail", "ok", "Gibt es nur in der Installation auf deinem Mac.", neutral=True)
    info = mail_import.status(env.config.data_dir, home=env.home, now=env.now())
    if not info["configured"]:
        return Result("mail", "ok", "Nicht eingerichtet (freiwillig). Einrichten am Mac: kassensturz yahoo einrichten",
                      neutral=True)
    notes = [info["text"]]
    status = "warn" if info["state"] == "warn" else "ok"
    fix = "Am Mac: " + (info["command"] or mail_import.STATUS_COMMAND)
    if info["sandbox"] is False:
        notes.append("Der Abholer läuft ohne Sandbox (deine Entscheidung bei der Einrichtung).")
        status = "warn"
    if env.terminal and not (env.home / "Library" / "LaunchAgents" / f"{MAIL_LABEL}.plist").is_file():
        notes.append("Sein Hintergrunddienst fehlt.")
        status = "warn"
        fix = "Am Mac: " + mail_import.SETUP_COMMAND
    return _r("mail", status, " ".join(notes), fix if status != "ok" else "")


CHECKS: dict[str, Callable[[Env], Result]] = {
    "mode": check_mode, "sandbox": check_sandbox, "filevault": check_filevault, "bind": check_bind,
    "tailscale": check_tailscale, "devices": check_devices, "serve": check_serve, "peers": check_peers,
    "tailnet_lock": check_tailnet_lock, "node_key": check_node_key, "local_users": check_local_users,
    "connectors": check_connectors, "eb_consent": check_eb_consent, "eb_app": check_eb_app, "vault": check_vault,
    "files": check_files, "timemachine": check_timemachine, "backup": check_backup, "macos": check_macos,
    "packages": check_packages, "push": check_push, "mail": check_mail, "emergency": check_emergency,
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
        except Exception:  # noqa: BLE001 - fail closed, details in the log
            log.exception("Selbstprüfung %s ist abgebrochen", check_id)
            result = _r(check_id, "unknown", "Diese Prüfung ist mit einem Fehler abgebrochen (Einzelheiten im Protokoll).")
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
            return Result(check_id, item["status"], str(item.get("detail") or "")[:400], str(item.get("fix") or "")[:200],
                          neutral=item.get("neutral") is True and item["status"] == "ok")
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
            return "Die Sicherheitsprüfung hat ein Problem gefunden. Am Mac: kassensturz check"
        text = f"{result.title}: {result.detail}"
        return f"{text} Lösung: {result.fix}" if result.fix else text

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
            out.append(result.as_dict() if result else _r(spec.id, "unknown", "Noch nicht geprüft.").as_dict())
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
        log.warning("Die Entscheidung „ohne Tailnet Lock“ ließ sich nicht löschen")
        return LOCK_WAIVER_KEPT


def terminal(config: Config, *, say: Callable[[str], Any] = print, tools: Optional[macos.Tools] = None,
             home: Optional[Path] = None, db: Optional[Database] = None, me: Optional[str] = None) -> int:
    """`kassensturz check`: 0 everything fine, 1 warnings, 2 something blocks Kassensturz."""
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
    for result in results:
        symbol = PENDING_SYMBOL if result.pending else NEUTRAL_SYMBOL if result.neutral else SYMBOLS[result.status]
        say(f" {symbol} {result.title}: {result.detail}")
        if result.fix and result.status != "ok":
            say(f"     → {result.fix}")
    lock_note = _end_lock_waiver(results, home or Path.home())
    if lock_note:
        say(lock_note)
    code = exit_code(results)
    say({0: "Alles in Ordnung.", 1: "Kassensturz läuft; die Hinweise oben solltest du dir ansehen.",
         2: "Kassensturz zeigt keine Daten, bis die mit ✗ (oder ?) markierten Punkte erledigt sind."}[code])
    if code < 2 and any(r.pending for r in results):
        say("Ein Punkt wird noch geprüft (…). Schau in ein paar Minuten noch einmal nach: kassensturz check")
    return code
