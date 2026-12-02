"""Runtime configuration, read once from the environment.

Modes (security-model §3.20):
- ``mac``: the real installation on the owner's Mac. Everything in the security model applies: the
  network gate, the self-check, the keychain, Terminal-only passwords. Picked when the LaunchAgent sets
  ``KASSENSTURZ_MODE=mac``, and on macOS whenever no test-instance flag is set.
- ``dev``: tests and development. Loopback only, no keychain, no FileVault gate. ``Config(...)`` built
  in code defaults to it.
- ``test-instance``: the public demo copy (Render, Docker). The only mode that may listen on a
  non-loopback address; it refuses real data. The guarantees of the security model do not apply to it.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from datetime import date
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PROJECT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent / "web"

MODES = ("mac", "dev", "test-instance")
MAC_PORT = 48484  # security-model §3.5: no old version, demo or Docker setup uses it
DEV_PORT = 8484
DEMO_PORT = 8585  # the Docker demo publishes this port on the computer (docker-compose.yml)
TRANSPORTS = ("socket", "tcp")


class ConfigError(ValueError):
    """A setting that cannot work; the message is German and says what to do."""


@dataclass
class Config:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = DEV_PORT
    # Addresses whose X-Forwarded-* headers uvicorn trusts. Only a test copy behind its hosting
    # service's proxy uses it; the Mac resolves the headers of `tailscale serve` itself (netgate.py).
    trusted_proxies: str = "127.0.0.1"
    # A test copy on the internet (e.g. Render): bank connections are switched off and a notice is shown.
    test_instance: bool = False
    mode: str = "dev"
    # Mac mode: "socket" (a Unix socket only the owner's macOS user can open) or "tcp" (127.0.0.1:48484).
    transport: str = "tcp"
    socket_path: Optional[Path] = None
    tailscale: Optional[str] = None  # absolute path of the Tailscale CLI, if the LaunchAgent names it
    backup_dir: Optional[Path] = None

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        if self.mode not in MODES:
            raise ConfigError(f"Unbekannter Modus „{self.mode}“. Erlaubt: mac, dev, test-instance.")
        if self.test_instance and self.mode == "dev":
            self.mode = "test-instance"
        if self.mode == "test-instance":
            self.test_instance = True
        if self.mode == "mac":
            self.test_instance = False  # the real installation is never a test copy (§3.20)
        if self.transport not in TRANSPORTS:
            raise ConfigError("KASSENSTURZ_TRANSPORT ist entweder socket oder tcp.")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kassensturz.sqlite"

    @property
    def mac(self) -> bool:
        return self.mode == "mac"

    @property
    def socket_file(self) -> Path:
        return Path(self.socket_path) if self.socket_path else self.data_dir / "run" / "ks.sock"

    @property
    def backups(self) -> Path:
        return Path(self.backup_dir) if self.backup_dir else default_backup_dir(self.data_dir)


def default_data_dir() -> Path:
    """Outside the program folder, so that a new version finds the data again."""
    return Path.home() / "Kassensturz-Daten"


def default_backup_dir(data_dir: Path) -> Path:
    """~/Kassensturz-Sicherungen next to ~/Kassensturz-Daten (in Time Machine on purpose, §3.13);
    elsewhere a folder inside the data folder."""
    override = os.environ.get("KASSENSTURZ_BACKUPS", "").strip()
    if override:
        return Path(override).expanduser()
    data_dir = Path(data_dir)
    if data_dir.name == "Kassensturz-Daten":
        return data_dir.parent / "Kassensturz-Sicherungen"
    return data_dir / "Sicherungen"


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "ja")


def pick_mode(platform: Optional[str] = None) -> str:
    """KASSENSTURZ_MODE if set; else test-instance with KASSENSTURZ_TEST_INSTANCE; else mac on macOS."""
    explicit = os.environ.get("KASSENSTURZ_MODE", "").strip().lower()
    if explicit:
        if explicit not in MODES:
            raise ConfigError(f"Unbekannter KASSENSTURZ_MODE „{explicit[:40]}“. Erlaubt: mac, dev, test-instance.")
        return explicit
    if _flag("KASSENSTURZ_TEST_INSTANCE"):
        return "test-instance"
    return "mac" if (platform or sys.platform) == "darwin" else "dev"


def load_config(platform: Optional[str] = None) -> Config:
    mode = pick_mode(platform)
    data_dir = Path(os.environ.get("KASSENSTURZ_DATA") or default_data_dir()).expanduser()
    port_text = (os.environ.get("KASSENSTURZ_PORT") or "").strip()
    try:
        port = int(port_text) if port_text else (MAC_PORT if mode == "mac" else DEV_PORT)
    except ValueError:
        raise ConfigError("KASSENSTURZ_PORT muss eine Zahl sein.") from None
    if not 1 <= port <= 65535:
        raise ConfigError("KASSENSTURZ_PORT muss zwischen 1 und 65535 liegen.")
    transport = (os.environ.get("KASSENSTURZ_TRANSPORT") or ("socket" if mode == "mac" else "tcp")).strip().lower()
    socket_text = (os.environ.get("KASSENSTURZ_SOCKET") or "").strip()
    tailscale = (os.environ.get("KASSENSTURZ_TAILSCALE") or "").strip() or None
    if tailscale and not os.path.isabs(tailscale):
        tailscale = None  # tools are called by absolute path only
    return Config(
        data_dir=data_dir,
        host=os.environ.get("KASSENSTURZ_HOST", "127.0.0.1"),
        port=port,
        trusted_proxies=os.environ.get("KASSENSTURZ_TRUSTED_PROXIES", "127.0.0.1"),
        test_instance=mode == "test-instance",
        mode=mode,
        transport=transport,
        socket_path=Path(socket_text).expanduser() if socket_text else None,
        tailscale=tailscale,
        backup_dir=default_backup_dir(data_dir),
    )


def is_loopback(host: str) -> bool:
    text = (host or "").strip().lower().strip("[]")
    if text == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def host_refusal(config: Config, host: str) -> Optional[str]:
    """Only a test copy may listen on a network address (security-model §3.5, §3.20)."""
    if config.mode == "test-instance" or is_loopback(host):
        return None
    return (f"Kassensturz nimmt Verbindungen nur auf diesem Computer an (nicht auf „{host[:60]}“). "
            "Vom iPhone erreichst du es über Tailscale (kassensturz setup). Den WLAN-Zugang gibt es nicht mehr.")


def is_real_data_dir(data_dir: Path | str) -> bool:
    """True when `data_dir` is the Mac installation's data folder (~/Kassensturz-Daten), also through a link,
    or when its database file is a link into it. Unresolvable counts as yes (fail closed)."""
    try:
        real = default_data_dir().resolve()
        folder = Path(data_dir).expanduser()
        return folder.resolve() == real or (folder / "kassensturz.sqlite").resolve().parent == real
    except (OSError, RuntimeError):
        return True


def dev_refusal(config: Config, platform: Optional[str] = None) -> Optional[str]:
    """Why a development copy must not run here, or None (security-model §3.20, §8). On a Mac the development
    mode has no network gate, no FileVault check and no keychain, so it never opens the real data folder."""
    if config.mode != "dev" or (platform or sys.platform) != "darwin":
        return None
    if is_real_data_dir(config.data_dir):
        return ("Der Entwicklungsmodus startet nicht mit deinem echten Datenordner (~/Kassensturz-Daten). Für die "
                "Entwicklung einen eigenen Ordner angeben: KASSENSTURZ_DATA. Deine Konten öffnest du mit dem "
                "eingerichteten Kassensturz am Mac.")
    return None


def test_instance_refusal(config: Config, db, platform: Optional[str] = None) -> Optional[str]:
    """Why a test copy must not start here, or None (security-model §3.20). A test copy never holds
    real data, never runs on the Mac's data folder and never takes the Mac's port."""
    if config.mode != "test-instance":
        return None
    if (platform or sys.platform) == "darwin":
        if is_real_data_dir(config.data_dir):
            return ("Die Testversion startet nicht mit deinem echten Datenordner (~/Kassensturz-Daten). "
                    "Deine Konten öffnest du mit dem eingerichteten Kassensturz am Mac.")
    if int(config.port) == MAC_PORT:
        return f"Die Testversion darf den Anschluss {MAC_PORT} nicht benutzen; er gehört dem echten Kassensturz am Mac."
    if db is not None:
        if db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1") or \
                db.scalar("SELECT 1 FROM connections WHERE type<>'demo' LIMIT 1"):
            return ("Die Testversion startet nicht: Diese Datenbank enthält echte Konten. Eine Testversion zeigt nur "
                    "Beispieldaten; echte Konten gehören in das eingerichtete Kassensturz am Mac.")
    return None


def prepare_hosted(config: Config) -> list[str]:
    """First start of a test or development copy: set the password from KASSENSTURZ_INITIAL_PASSWORD and
    load the demo household when KASSENSTURZ_DEMO is set. Never on the Mac (security-model §3.6, §3.20)."""
    password = os.environ.get("KASSENSTURZ_INITIAL_PASSWORD", "")
    demo = _flag("KASSENSTURZ_DEMO")
    if config.mode == "mac":
        return ["KASSENSTURZ_DEMO wird auf dem Mac nicht beachtet."] if demo else []
    if not password and not demo:
        return []
    from .db import Database
    from .engine.taxonomy import seed_categories
    from .security import Security

    done = []
    config.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(config.db_path)
    try:
        seed_categories(db)
        security = Security(db)
        if password and not security.is_set_up():
            security.set_password(password, policy=False)
            done.append("Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt")
        if demo and config.test_instance and not db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1"):
            # A test copy starts every time with the plain sample household: nothing a visitor planted stays.
            from .demo import reset_test_instance

            reset_test_instance(db)
            db.set_setting("demo_reset_day", date.today().isoformat())
            done.append("Beispieldaten geladen")
        elif demo and not db.scalar("SELECT 1 FROM accounts LIMIT 1"):
            from .demo import load_demo

            load_demo(db)
            done.append("Beispieldaten geladen")
    finally:
        db.close()
    return done
