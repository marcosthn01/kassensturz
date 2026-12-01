"""Runtime configuration, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent / "web"


@dataclass
class Config:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = 8484
    # Addresses whose X-Forwarded-* headers are trusted (a reverse proxy in front of Kassensturz).
    trusted_proxies: str = "127.0.0.1"
    # A test copy on the internet (e.g. Render): bank connections are switched off and a notice is shown.
    test_instance: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kassensturz.sqlite"


def default_data_dir() -> Path:
    """Outside the program folder, so that a new version (new ZIP) finds the data again."""
    return Path.home() / "Kassensturz-Daten"


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "ja")


def load_config() -> Config:
    data_dir = Path(os.environ.get("KASSENSTURZ_DATA") or default_data_dir()).expanduser()
    return Config(
        data_dir=data_dir,
        host=os.environ.get("KASSENSTURZ_HOST", "127.0.0.1"),
        port=int(os.environ.get("KASSENSTURZ_PORT") or "8484"),
        trusted_proxies=os.environ.get("KASSENSTURZ_TRUSTED_PROXIES", "127.0.0.1"),
        test_instance=_flag("KASSENSTURZ_TEST_INSTANCE"),
    )


def prepare_hosted(config: Config) -> list[str]:
    """First start of a hosted copy: set the password from KASSENSTURZ_INITIAL_PASSWORD and load
    the demo household when KASSENSTURZ_DEMO is set. Does nothing on a normal installation."""
    password = os.environ.get("KASSENSTURZ_INITIAL_PASSWORD", "")
    demo = _flag("KASSENSTURZ_DEMO")
    if not password and not demo:
        return []
    from .db import Database
    from .engine.taxonomy import seed_categories
    from .security import Security

    done = []
    config.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(config.db_path)
    seed_categories(db)
    security = Security(db)
    if password and not security.is_set_up():
        security.set_up(password)
        done.append("Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt")
    elif not security.is_set_up() and _flag("KASSENSTURZ_TEST_INSTANCE"):
        done.append("Achtung: kein KASSENSTURZ_INITIAL_PASSWORD – wer die Adresse zuerst öffnet, legt das Passwort fest")
    if demo and not db.scalar("SELECT 1 FROM accounts LIMIT 1"):
        from .demo import load_demo

        load_demo(db)
        done.append("Beispieldaten geladen")
    return done
