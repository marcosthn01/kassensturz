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

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kassensturz.sqlite"


def default_data_dir() -> Path:
    """Outside the program folder, so that a new version (new ZIP) finds the data again."""
    return Path.home() / "Kassensturz-Daten"


def load_config() -> Config:
    data_dir = Path(os.environ.get("KASSENSTURZ_DATA") or default_data_dir()).expanduser()
    return Config(
        data_dir=data_dir,
        host=os.environ.get("KASSENSTURZ_HOST", "127.0.0.1"),
        port=int(os.environ.get("KASSENSTURZ_PORT", "8484")),
    )
