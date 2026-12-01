"""Start Kassensturz in the container; a test copy on the internet first fetches the newest version.

On Render's free plan the service sleeps after about 15 idle minutes and starts a new container on the
next visit. With auto-update on, that start loads the current code from GitHub, so the test copy is
always up to date without anyone pressing "Deploy". Any problem (no network, broken download, failed
install) falls back to the version built into the image.

Auto-update is on for a test copy (KASSENSTURZ_TEST_INSTANCE=1) unless KASSENSTURZ_AUTO_UPDATE=0,
and on wherever KASSENSTURZ_AUTO_UPDATE=1 – but never on real data (security-model §3.17):
- ``KASSENSTURZ_MODE=mac`` ignores KASSENSTURZ_AUTO_UPDATE entirely;
- a database that holds any non-demo account or connection (or that cannot be read) is never started
  with downloaded code.
The real installation on the Mac never updates itself; it takes new versions only through
update-mac.command, after the installed version has checked them.
"""

from __future__ import annotations

import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://codeload.github.com/marcosthn01/kassensturz/tar.gz/refs/heads/main"
BUILT_IN = Path(__file__).resolve().parent
TARGET = Path(os.environ.get("KASSENSTURZ_UPDATE_DIR", "/tmp/kassensturz-latest"))
MAX_BYTES = 30 * 1024 * 1024


def log(message: str) -> None:
    print(f"[start] {message}", flush=True)


def flag(name: str) -> str:
    return os.environ.get(name, "").strip().lower()


def wanted() -> bool:
    if flag("KASSENSTURZ_MODE") == "mac":
        return False  # the real installation never updates itself, whatever KASSENSTURZ_AUTO_UPDATE says
    setting = flag("KASSENSTURZ_AUTO_UPDATE")
    if setting in ("0", "false", "no", "nein"):
        return False
    return setting in ("1", "true", "yes", "ja") or flag("KASSENSTURZ_TEST_INSTANCE") in ("1", "true", "yes", "ja")


def holds_real_data(data_dir: Path) -> bool:
    """True when the database holds a non-demo account or connection. Unreadable counts as real (fail closed)."""
    path = data_dir / "kassensturz.sqlite"
    if not path.exists():
        return False
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "accounts" in tables and con.execute("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1").fetchone():
                return True
            if "connections" in tables and con.execute("SELECT 1 FROM connections WHERE type<>'demo' LIMIT 1").fetchone():
                return True
        finally:
            con.close()
    except sqlite3.Error:
        return True
    return False


def data_dir() -> Path:
    return Path(os.environ.get("KASSENSTURZ_DATA") or "/data")


def dependencies(project_dir: Path) -> list[str]:
    with open(project_dir / "pyproject.toml", "rb") as handle:
        return sorted(tomllib.load(handle)["project"]["dependencies"])


def fetch(url: str) -> Path:
    """Download and unpack the source archive; returns the folder that holds pyproject.toml."""
    request = urllib.request.Request(url, headers={"User-Agent": "kassensturz-auto-update"})
    with urllib.request.urlopen(request, timeout=25) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Archiv zu groß")
    shutil.rmtree(TARGET, ignore_errors=True)
    TARGET.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(TARGET, filter="data")
    roots = [p for p in TARGET.iterdir() if (p / "pyproject.toml").is_file() and (p / "kassensturz" / "__main__.py").is_file()]
    if len(roots) != 1:
        raise ValueError("Archiv enthält kein Kassensturz")
    return roots[0]


def start(code_dir: Path) -> None:
    os.chdir(code_dir)  # python -m puts this folder first on the import path, ahead of the built-in package
    os.execv(sys.executable, [sys.executable, "-m", "kassensturz", "serve"])


def main() -> None:
    if not wanted():
        start(BUILT_IN)
    if holds_real_data(data_dir()):
        log("Keine Aktualisierung: Diese Datenbank enthält echte Konten (oder ist nicht lesbar). Starte die eingebaute Version.")
        start(BUILT_IN)
    url = os.environ.get("KASSENSTURZ_UPDATE_URL", DEFAULT_URL)
    try:
        latest = fetch(url)
        if dependencies(latest) != dependencies(BUILT_IN):
            log("Neue Abhängigkeiten, installiere …")
            subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--quiet", str(latest)], check=True, timeout=600)
        log(f"Neueste Version geladen ({url})")
        start(latest)
    except Exception as error:  # any failure: run what the image contains
        log(f"Aktualisierung übersprungen ({error.__class__.__name__}: {error}), starte eingebaute Version")
        start(BUILT_IN)


if __name__ == "__main__":
    main()
