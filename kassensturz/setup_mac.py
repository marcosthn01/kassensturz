"""The Mac installation: `kassensturz setup`, device pinning, updates, rollback and removal.

Security model §4.5 (what the installer does), §4.6 (LaunchAgent), §3.22 (sandbox), §3.17 (program
folder, updates, old copies), §3.5 (pinned values, serve target) and build plan §1.1–§1.3 (no release
signing; the installed version scans a new one before any of its code runs; sandbox fallback).

`install-mac.command` installs uv, fetches the program and runs ``python -m kassensturz.cli_setup setup``;
everything after that lives here, so it can be tested on Linux with recorded tool outputs. Every macOS
and Tailscale call goes through :mod:`kassensturz.macos`.

The account part of the setup (switch to the read-only version, new password, vault) belongs to
``kassensturz.security_migration``; optional extra steps of other lanes are listed in ``ACCOUNT_STEPS``.
"""

from __future__ import annotations

import getpass
import hashlib
import http.client
import importlib
import importlib.util
import inspect
import json
import os
import plistlib
import secrets
import re
import shlex
import shutil
import socket
import sys
import tarfile
import tempfile
import time
import tomllib
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from stat import S_ISDIR, S_ISLNK, S_ISREG
from typing import Any, Callable, Optional, Sequence

from . import macos, update_scan
from .db import Database

LABEL = "de.kassensturz.server"
REPO_URL = "https://github.com/marcosthn01/kassensturz.git"
REPO_API_TAGS = "https://api.github.com/repos/marcosthn01/kassensturz/tags?per_page=100"
REPO_ARCHIVE = "https://codeload.github.com/marcosthn01/kassensturz/tar.gz/refs/tags/{tag}"
PORT = 48484  # security model §3.5: no old version, demo or Docker setup uses it
OLD_PORTS = (8484, 8585, PORT)
TCP_TARGET = f"http://127.0.0.1:{PORT}"
MIN_MACOS = (12, 0)
UV_SYNC = ("sync", "--locked", "--no-dev", "--no-install-project", "--python", "3.12")
UV_ENV = {"UV_PYTHON_PREFERENCE": "only-managed", "UV_NO_PROGRESS": "1"}
MACOS_DIR = Path(__file__).resolve().parent.parent / "macos"
PROFILE_NAME = "kassensturz.sb"
PLIST_TEMPLATE = "de.kassensturz.server.plist"
# The Yahoo receipts fetcher (build plan §4): its own LaunchAgent, sandbox profile and keychain item.
MAIL_LABEL = "de.kassensturz.mail"
MAIL_PROFILE_NAME = "kassensturz-mail.sb"
MAIL_PLIST_TEMPLATE = "de.kassensturz.mail.plist"
MAIL_SERVICE = "kassensturz-yahoo"
MAIL_SPOOL_NAME = "mail-spool"
MAIL_CONFIG_NAME = "yahoo.json"
MAIL_PARAMS = ("PROGRAM", "SPOOL", "DATA", "MAIL_SECRET", "KEYCHAIN_FOLDER", "PYTHON", "PYTHON_PREFIX", "VENV_PYTHON")
# The fetcher's app password (security-model §3.24): one 0600 file in a 0700 folder that lies outside every folder
# the server's sandbox may read (program, data, backups, ~/.config/kassensturz, ~/Library/Keychains). The server's
# profile denies the folder explicitly by its name (a regex, so no new -D parameter: an update never leaves the
# installed server LaunchAgent without one); the fetcher's profile allows reading only it, its program and its spool.
MAIL_SECRET_DIR_NAME = "Kassensturz-Abholer"
MAIL_SECRET_NAME = "app-passwort"
# How the LaunchAgent and the login test start the fetcher: isolated (-I), no bytecode files (-B), the
# program folder as the only extra import path. kassensturz/ itself never imports kassensturz_mail.
MAIL_START = ("import sys; sys.path.insert(0, sys.argv[1]); "
              "from kassensturz_mail.__main__ import entry; sys.exit(entry(sys.argv[2:]))")
MAIL_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}\Z")
WRAPPER_MARKER = "# kassensturz-wrapper (von kassensturz setup erzeugt)"
ZPROFILE_BEGIN = "# >>> kassensturz >>>"
ZPROFILE_END = "# <<< kassensturz <<<"
CANARY_TEXT = "Kassensturz-Testdatei. Kassensturz darf sie in seiner Sandbox nicht lesen können. Bitte nicht löschen.\n"
STATE_VERSION = 1
# The update screen (build-plan §1.1: the residual risk is said honestly, as one short line, not a warning block).
UPDATE_VERDICT = "Die Prüfung hat nichts Verbotenes gefunden. Hast du dieses Update erwartet? Dann tippe ja."
UPDATE_VERDICT_LOOK = ("Die Prüfung hat nichts Verbotenes gefunden; sieh dir die Stellen oben genau an. Hast du dieses "
                       "Update erwartet? Dann tippe ja.")
RESIDUAL_RISK = ("Kam es unerwartet, tippe nein: Ein Update kann auch vorbereiten, wer dein GitHub-Konto übernommen "
                 "hat. Aktiv wird es nur mit deinem ja.")
CHANGES_NAME = "CHANGES.txt"
# The update author's own text is framed as foreign and shown before the scan's report and verdict (SEC4-05): every
# line behind „  │ “, so nothing in it can pose as the tool's own verdict.
CHANGES_LEAD = "Text des Update-Autors zu {target} (nicht geprüft):"
CHANGES_FRAME = "  │"
CHANGES_LINES = 15
CHANGES_WIDTH = 120
# A framed piece is at most 76 display columns: „  │ “ + 76 = 80, the default Terminal width, so the Terminal never
# wraps a note line and shows its rest unframed at the start of a row (SEC4-05).
CHANGES_COLUMNS = 76
CHANGES_MAX_BYTES = 16 * 1024
LAST_UPDATE_CHECK = "last_update_check"
MAC_WARNING = (
    "Achtung: Am Mac können Browser-Erweiterungen mitlesen, was Kassensturz anzeigt. Wenn du den Mac freigibst, "
    "öffne Kassensturz nur als Safari-Web-App (Safari → Ablage → „Zum Dock hinzufügen“), nicht in einem normalen Browserfenster."
)
CLOUD_FOLDERS = ("Library/Mobile Documents", "Library/CloudStorage", "Dropbox", "Google Drive", "OneDrive")

# Extra account steps of other lanes, called after the password is set if the module provides them.
# Each is called as func(db, data_dir, password=..., ask=..., ask_line=..., say=...) with only the
# keyword arguments its signature accepts, and returns an exit code (0 = fine).
ACCOUNT_STEPS = (
    ("Verschlüsselte Sicherungen", "kassensturz.backup", "setup_interactive"),
    ("Automatisch weiter abrufen", "kassensturz.keychain", "setup_interactive"),
)


class SetupError(Exception):
    """A step failed; the message is German and tells the owner what to do."""


# ---------------------------------------------------------------------------------------------
# Paths, state, terminal
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def program(self) -> Path:
        return self.home / "Kassensturz-Programm"

    @property
    def previous(self) -> Path:
        return self.home / ".Kassensturz-Programm-vorher"

    @property
    def staging(self) -> Path:
        return self.home / ".Kassensturz-Programm-neu"

    @property
    def data(self) -> Path:
        return self.home / "Kassensturz-Daten"

    @property
    def run_dir(self) -> Path:
        return self.data / "run"

    @property
    def socket(self) -> Path:
        return self.run_dir / "ks.sock"

    @property
    def backups(self) -> Path:
        return self.home / "Kassensturz-Sicherungen"

    @property
    def config(self) -> Path:
        return self.home / ".config" / "kassensturz"

    @property
    def state_file(self) -> Path:
        return self.config / "setup.json"

    @property
    def manifest_file(self) -> Path:
        return self.config / "programm-dateien.json"

    @property
    def canary(self) -> Path:
        return self.home / ".kassensturz-canary"

    @property
    def plist(self) -> Path:
        return self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    @property
    def keychains(self) -> Path:
        return self.home / "Library" / "Keychains"

    @property
    def bin_dir(self) -> Path:
        return self.home / ".local" / "bin"

    @property
    def wrapper(self) -> Path:
        return self.bin_dir / "kassensturz"

    @property
    def uv(self) -> Path:
        return self.bin_dir / "uv"

    @property
    def zprofile(self) -> Path:
        return self.home / ".zprofile"

    @property
    def trash(self) -> Path:
        return self.home / ".Trash"

    @property
    def venv_python(self) -> Path:
        return self.program / ".venv" / "bin" / "python"

    @property
    def profile(self) -> Path:
        return self.program / "macos" / PROFILE_NAME

    @property
    def spool(self) -> Path:
        return self.data / MAIL_SPOOL_NAME

    @property
    def mail_plist(self) -> Path:
        return self.home / "Library" / "LaunchAgents" / f"{MAIL_LABEL}.plist"

    @property
    def mail_profile(self) -> Path:
        return self.program / "macos" / MAIL_PROFILE_NAME

    @property
    def mail_config(self) -> Path:
        return self.config / MAIL_CONFIG_NAME

    @property
    def mail_secret_dir(self) -> Path:
        return self.home / "Library" / "Application Support" / MAIL_SECRET_DIR_NAME

    @property
    def mail_secret(self) -> Path:
        return self.mail_secret_dir / MAIL_SECRET_NAME

    @property
    def private_dirs(self) -> tuple:
        data = self.data
        return (data, self.run_dir, data / "import", data / "logs", data / "tmp", self.backups, self.config)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def german_date(iso: Any) -> str:
    """'2026-12-01T10:00:00+00:00' → '01.12.2026' (unreadable values as they are, at most 10 characters)."""
    text = str(iso or "")[:10]
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    return f"{match.group(3)}.{match.group(2)}.{match.group(1)}" if match else text


def load_state(paths: Paths) -> dict:
    try:
        with open(paths.state_file, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"version": STATE_VERSION}
    return data if isinstance(data, dict) else {"version": STATE_VERSION}


def write_private_json(path: Path, data: Any) -> None:
    """Atomic write, file 0600 in a 0700 folder."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def save_state(paths: Paths, state: dict) -> None:
    state = dict(state)
    state["version"] = STATE_VERSION
    state["updated_at"] = now_iso()
    write_private_json(paths.state_file, state)


def sandbox_waiver(home: Optional[Path] = None) -> Optional[dict]:
    """For the self-check: the owner's stored decision to run without the sandbox (build plan §1.3).

    Returns ``{"since": iso, "reason": text}`` when the owner accepted running without it, else None.
    The file lives in ~/.config/kassensturz, which the sandboxed server can read but not change.
    """
    state = load_state(Paths(home or Path.home()))
    sandbox = state.get("sandbox") if isinstance(state.get("sandbox"), dict) else {}
    since = sandbox.get("owner_accepted_without")
    if sandbox.get("active") is False and isinstance(since, str) and since:
        return {"since": since, "reason": str(sandbox.get("reason") or "")}
    return None


def tailnet_lock_waiver(home: Optional[Path] = None) -> Optional[dict]:
    """For the self-check: the owner's stored decision to run without Tailnet Lock (security model §6 V13;
    the same pattern as the sandbox fallback of build plan §1.3).

    Returns ``{"since": iso, "reason": text}`` when the owner accepted it in `kassensturz setup`, else None.
    Like the sandbox decision it lives in ~/.config/kassensturz/setup.json, which the sandboxed server can
    read but not change; a value in the database does not count.
    """
    state = load_state(Paths(home or Path.home()))
    lock = state.get("tailnet_lock") if isinstance(state.get("tailnet_lock"), dict) else {}
    since = lock.get("owner_accepted_without")
    if isinstance(since, str) and since:
        return {"since": since, "reason": str(lock.get("reason") or "")}
    return None


def note_update_check(state: dict) -> None:
    """Remember that the owner just looked for a new version (install, `kassensturz update`, `update-pruefen`). The
    self-check's `updates` row reads it (setup.json, read-only for the sandboxed server)."""
    state[LAST_UPDATE_CHECK] = now_iso()


def last_update_check(home: Optional[Path] = None) -> Optional[str]:
    """For the self-check: when the owner last looked for a new version (ISO), or None. An installation from before
    this field counts its last update or its first setup."""
    state = load_state(Paths(home or Path.home()))
    for key in (LAST_UPDATE_CHECK, "updated_at_version", "first_setup_done"):
        value = state.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def changes_preview(root: Path) -> list:
    """„Neu in vX.Y.Z“: the first lines of CHANGES.txt in the scanned (not yet trusted) version, as plain data. Never
    executed or interpreted; a link, a special file or anything larger than 16 KB is ignored; every character that
    is not printable (escape sequences, control and direction characters) is dropped; at most 15 lines of at most
    120 characters."""
    path = Path(root) / CHANGES_NAME
    try:
        info = os.lstat(path)
        if not S_ISREG(info.st_mode) or info.st_size > CHANGES_MAX_BYTES:
            return []
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(CHANGES_MAX_BYTES)
    except OSError:
        return []
    lines = []
    for line in raw.decode("utf-8", "replace").splitlines():
        clean = "".join(ch for ch in line.replace("\t", " ") if ch.isprintable()).rstrip()
        if not clean and not lines:
            continue  # leading blank lines
        lines.append(clean[:CHANGES_WIDTH])
        if len(lines) >= CHANGES_LINES:
            break
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _columns(ch: str) -> int:
    """The Terminal columns of one character: 2 for fullwidth/wide, 0 for a combining mark, else 1."""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def wrap_columns(line: str, width: int = CHANGES_COLUMNS) -> list:
    """A line in pieces of at most `width` display columns (a combining mark stays with its letter). Never empty."""
    pieces: list = []
    piece, used = "", 0
    for ch in line:
        cols = _columns(ch)
        if piece and used + cols > width:
            pieces.append(piece)
            piece, used = "", 0
        piece += ch
        used += cols
    pieces.append(piece)
    return pieces


def end_tailnet_lock_waiver(home: Optional[Path] = None) -> bool:
    """`kassensturz check` in the Terminal, once Tailnet Lock is on: the stored „ohne Tailnet Lock“ ends, as at the
    next `kassensturz setup`, so turning Tailnet Lock off later blocks again instead of showing yellow. The server
    never calls this (its sandbox cannot write setup.json). True when there was a decision to end."""
    paths = Paths(home or Path.home())
    state = load_state(paths)
    lock = state.get("tailnet_lock") if isinstance(state.get("tailnet_lock"), dict) else {}
    since = lock.get("owner_accepted_without")
    if not (isinstance(since, str) and since):
        return False
    state["tailnet_lock"] = {"on_since": lock.get("on_since") or now_iso(), "checked_at": now_iso()}
    save_state(paths, state)
    return True


class TerminalUI:
    """Questions and answers in the Terminal, in German."""

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def heading(self, text: str) -> None:
        print(f"\n== {text} ==", flush=True)

    def question(self, prompt: str, default: str = "") -> str:
        try:
            answer = input(prompt)
        except EOFError:
            return default
        return answer.strip() or default

    def confirm(self, prompt: str, default: bool = False) -> bool:
        hint = "(ja/nein, Enter = ja)" if default else "(ja/nein)"
        for _ in range(5):
            answer = self.question(f"{prompt} {hint} ", "ja" if default else "").lower()
            if answer in ("ja", "j"):
                return True
            if answer in ("nein", "n", ""):
                return False
            self.say("Bitte „ja“ oder „nein“ eingeben.")
        return False

    def typed(self, prompt: str, word: str) -> bool:
        """True only if the owner types exactly ``word`` (e.g. „ja“ or „löschen“)."""
        return self.question(prompt).strip().lower() == word

    def secret(self, prompt: str) -> str:
        return getpass.getpass(prompt)


@dataclass
class Context:
    paths: Paths
    tools: macos.Tools
    ui: Any
    user: str
    sleep: Callable[[float], None] = time.sleep
    open_db: Callable[[Path], Database] = Database
    health: Optional[Callable[["Context", str], bool]] = None
    platform: str = sys.platform
    check_command: Optional[Sequence[str]] = None
    clock: Callable[[], float] = time.time
    notes: list = field(default_factory=list)
    repo_url: str = REPO_URL
    tags_url: str = REPO_API_TAGS
    archive_url: str = REPO_ARCHIVE
    is_root: Callable[[], bool] = lambda: hasattr(os, "geteuid") and os.geteuid() == 0


def default_context() -> Context:
    from .keychain import current_user  # the account the vault key is stored under (keychain.Keychain)

    home = Path.home()
    return Context(paths=Paths(home), tools=macos.Tools(), ui=TerminalUI(), user=current_user() or getpass.getuser())


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------


def _is_ancestor_or_same(candidate: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(candidate.resolve())
        return True
    except ValueError:
        return False


def in_cloud_folder(path: Path, home: Path) -> bool:
    """Data in iCloud Drive or another sync folder would leave the Mac (and FileVault)."""
    real = os.path.realpath(path)
    home_real = os.path.realpath(home)
    if not real.startswith(home_real + os.sep):
        return False
    rel = real[len(home_real) + 1:]
    return any(rel == c or rel.startswith(c + os.sep) for c in CLOUD_FOLDERS)


def ensure_private_dir(path: Path) -> bool:
    """Create with 0700 or repair the mode. True if something was repaired."""
    if path.is_symlink():
        raise SetupError(f"{path} ist eine Verknüpfung. Kassensturz braucht dort einen echten Ordner.")
    existed = path.exists()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777
    if mode != 0o700:
        os.chmod(path, 0o700)
        return existed
    return False


def move_to_trash(path: Path, paths: Paths, stamp: Optional[str] = None) -> Path:
    """Move a file or folder into the owner's Trash with a recognisable name."""
    paths.trash.mkdir(exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y-%m-%d %H-%M-%S")
    name = path.name.lstrip(".") or path.name  # no hidden names in the Trash (.Kassensturz-Programm-vorher)
    target = paths.trash / f"{name} (Kassensturz alt {stamp})"
    counter = 1
    while target.exists():
        counter += 1
        target = paths.trash / f"{name} (Kassensturz alt {stamp} {counter})"
    shutil.move(os.fspath(path), os.fspath(target))
    return target


def _read_pyproject_name(path: Path) -> Optional[str]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace")[:200_000])
    except (OSError, ValueError):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            return None
        match = re.search(r'^\s*name\s*=\s*"([^"]+)"', text, re.M)
        return match.group(1) if match else None
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    name = project.get("name")
    return name if isinstance(name, str) else None


# ---------------------------------------------------------------------------------------------
# Old copies (security model §3.17, T22)
# ---------------------------------------------------------------------------------------------

SKIP_DIR_NAMES = {"Library", "node_modules", ".Trash", "__pycache__", ".venv", ".git"}


def find_old_copies(home: Path, exclude: Sequence[Path] = (), max_depth: int = 4) -> tuple:
    """Folders below ``home`` (depth ≤ max_depth) with a pyproject.toml named kassensturz.

    Skips ~/Library, the Trash, hidden folders, symlinks and the ``exclude`` folders. Returns
    (found, unreadable): folders that could not be listed (macOS privacy prompts) are reported.
    """
    found: list = []
    unreadable: list = []
    excluded = {os.path.realpath(p) for p in exclude}
    stack = [(home, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except PermissionError:
            unreadable.append(folder)
            continue
        except OSError:
            continue
        names = {e.name for e in entries}
        if folder != home and "pyproject.toml" in names and os.path.realpath(folder) not in excluded:
            if _read_pyproject_name(folder / "pyproject.toml") == "kassensturz":
                found.append(folder)
                continue
        if depth >= max_depth:
            continue
        for entry in reversed(entries):
            if entry.name.startswith(".") or entry.name in SKIP_DIR_NAMES:
                continue
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            path = Path(entry.path)
            if os.path.realpath(path) in excluded:
                continue
            stack.append((path, depth + 1))
    return found, unreadable


def find_old_agents(paths: Paths) -> list:
    """LaunchAgents (other than ours) that start some Kassensturz: [(plist path, label)]."""
    folder = paths.home / "Library" / "LaunchAgents"
    result = []
    try:
        files = sorted(folder.glob("*.plist"))
    except OSError:
        return result
    for plist_path in files:
        if plist_path.name == f"{LABEL}.plist":
            continue
        try:
            data = plistlib.loads(plist_path.read_bytes())
        except Exception:  # noqa: BLE001 - unreadable plists are not ours to judge
            continue
        if not isinstance(data, dict):
            continue
        text = json.dumps(
            [data.get("Label"), data.get("Program"), data.get("ProgramArguments"), data.get("WorkingDirectory")],
            default=str,
        ).lower()
        if "kassensturz" in text:
            result.append((plist_path, str(data.get("Label", plist_path.stem))))
    return result


def find_old_servers(tools: macos.Tools, exclude_pids: Sequence[int] = ()) -> Optional[list]:
    """Running processes listening on Kassensturz's old ports whose command mentions kassensturz (not
    ``exclude_pids``: our own running agent)."""
    listeners = tools.listeners()
    if listeners is None:
        return None
    result = []
    seen = set(exclude_pids)
    for listener in listeners:
        if listener.port not in OLD_PORTS or listener.pid in seen:
            continue
        command = tools.process_command(listener.pid) or listener.command
        if "kassensturz" in command.lower() or "uvicorn" in command.lower():
            seen.add(listener.pid)
            result.append((listener, command))
    return result


def cleanup_old(ctx: Context, *, include_home_scan: bool = True) -> None:
    ui, tools, paths = ctx.ui, ctx.tools, ctx.paths
    ui.heading("Alte Kassensturz-Kopien")
    # Our own agent keeps running: it stops only right before its new LaunchAgent is loaded (_start_agent), so a
    # setup that ends early never leaves Kassensturz stopped.
    own = agent_pid(ctx)
    servers = find_old_servers(tools, exclude_pids=(own,) if own else ())
    if servers is None:
        ui.say("Ob noch ein altes Kassensturz läuft, ließ sich nicht prüfen.")
    for listener, command in servers or []:
        ui.say(f"Ein altes Kassensturz läuft noch (Prozess {listener.pid}, {listener.address}).")
        if ui.confirm("Beenden?", default=True):
            try:
                os.kill(listener.pid, 15)
            except OSError:
                ui.say("Ließ sich nicht beenden. Schließe das Terminal-Fenster, in dem es läuft.")
    for plist_path, label in find_old_agents(paths):
        ui.say(f"Alter Hintergrunddienst gefunden: {label}")
        if ui.confirm("Anhalten und in den Papierkorb legen?", default=True):
            tools.agent_bootout(label)
            where = move_to_trash(plist_path, paths)
            ui.say(f"Erledigt (im Papierkorb: {where.name}).")
    containers = tools.docker_containers()
    if containers.state == "found":
        for item in containers.data:
            ui.say(f"Docker-Container mit Kassensturz: {item['name']} ({item['image']}, {item['status']})")
            if ui.confirm("Entfernen? (Er enthält nur die Testversion.)", default=True):
                tools.docker_remove(item["id"])
    elif containers.state == "unknown":
        ui.say(containers.detail)
    # "not_running": Docker is installed but not started; there is nothing to look at and nothing to say.
    items = tools.login_items()
    if items.state == "ok":
        for name in items.data:
            if "kassensturz" in name.lower():
                ui.say(f"Anmeldeobjekt „{name}“ startet ein altes Kassensturz. Entferne es in Systemeinstellungen → "
                       "Allgemein → Anmeldeobjekte.")
    if not include_home_scan:
        return
    ui.say("Ich suche in deinem Benutzerordner nach alten Kassensturz-Ordnern. macOS fragt dich dabei vielleicht, "
           "ob das Terminal auf Dokumente, Schreibtisch oder Downloads zugreifen darf: bitte erlauben.")
    found, unreadable = find_old_copies(paths.home, exclude=(paths.program, paths.previous, paths.staging))
    for folder in found:
        ui.say(f"Alte Kopie gefunden: {folder}")
        ui.say("Eine alte Version könnte wieder nach Bank-PINs fragen oder im WLAN erreichbar sein.")
        if ui.confirm("In den Papierkorb legen?", default=True):
            where = move_to_trash(folder, paths)
            ui.say(f"Erledigt (im Papierkorb: {where.name}). Leere den Papierkorb, wenn alles läuft.")
    for folder in unreadable:
        ui.say(f"Nicht durchsucht (kein Zugriff): {folder}")
    if not found:
        ui.say("Keine alten Kopien gefunden.")


# ---------------------------------------------------------------------------------------------
# Preflight and Tailscale
# ---------------------------------------------------------------------------------------------


def preflight(ctx: Context) -> bool:
    ui, tools, paths = ctx.ui, ctx.tools, ctx.paths
    if ctx.platform != "darwin":
        ui.say("Die Einrichtung läuft nur auf dem Mac.")
        return False
    if ctx.is_root():
        ui.say("Bitte nicht mit sudo oder als Administrator starten, sondern als du selbst.")
        return False
    env_data = os.environ.get("KASSENSTURZ_DATA")
    if env_data and os.path.realpath(os.path.expanduser(env_data)) != os.path.realpath(paths.data):
        ui.say(f"KASSENSTURZ_DATA zeigt auf {env_data}. Die Mac-Installation nutzt immer {paths.data}. "
               "Entferne die Einstellung aus deiner Shell (z. B. ~/.zprofile) und starte neu.")
        return False
    version = tools.macos_version()
    if version.state == "ok" and version.data[:2] < MIN_MACOS:
        ui.say(f"Dein macOS ist zu alt ({version.detail}). Kassensturz braucht macOS 12 oder neuer.")
        return False
    vault = tools.filevault()
    if vault.state != "on":
        ui.say(vault.detail)
        ui.say("Ohne FileVault zeigt Kassensturz keine Daten. Schalte es ein und starte die Einrichtung danach erneut.")
        return False
    for folder in (paths.data, paths.backups):
        if folder.exists() and in_cloud_folder(folder, paths.home):
            ui.say(f"{folder} liegt in einem Cloud-Ordner. Deine Finanzdaten dürfen den Mac nicht verlassen.")
            return False
    return True


def tailscale_ready(ctx: Context) -> Optional[macos.TailnetStatus]:
    ui, tools = ctx.ui, ctx.tools
    ui.heading("Tailscale")
    probe = tools.tailscale_status()
    if probe.state != "running":
        ui.say(probe.detail)
        if probe.state in ("stopped", "missing"):
            ui.say("Danach die Einrichtung erneut starten.")
        else:
            ui.say("Öffne die App Tailscale, prüfe, dass du angemeldet bist, und starte die Einrichtung danach erneut.")
        return None
    status: macos.TailnetStatus = probe.data
    problems = macos.tailnet_problems(status)
    for problem in problems:
        ui.say(problem)
    if problems:
        ui.say("Danach die Einrichtung erneut starten.")
        return None
    ui.say(f"Dein Mac heißt im Tailscale-Netz: {status.host}")
    ui.say(f"Tailscale-Konto: {status.owner_login}")
    hint = macos.host_name_hint(status.host)
    if hint:
        ui.say(hint)
    foreign = status.foreign_nodes()
    if foreign:
        ui.say("In deinem Tailscale-Netz sind auch Geräte anderer Personen oder geteilte Geräte: "
               + ", ".join(n.label() for n in foreign) + ". Sie kommen nicht an Kassensturz heran; "
               "die Selbstprüfung warnt aber davor.")
    return status


def mac_settings(ctx: Context) -> None:
    """The owner's checklist (security model §4.1); hints only, the self-check does the rest."""
    ui, tools = ctx.ui, ctx.tools
    ui.heading("Einstellungen deines Macs")
    probes = [
        (tools.firewall(), ("on",)),
        (tools.screen_lock(), ("immediate",)),
        (tools.auto_login(), ("off",)),
        (tools.guest_account(), ("off",)),
        (tools.other_users(ctx.user), ("alone",)),
        (tools.sip(), ("on",)),
        (tools.ac_sleep(), ("never",)),
    ]
    for probe, good in probes:
        marker = "[ok]     " if probe.state in good else "[?]      " if probe.unknown else "[ändern] "
        ui.say(f"  {marker}{probe.detail}")
    ui.say("([ändern] = bitte in den Systemeinstellungen ändern; [?] = ließ sich nicht prüfen, bitte selbst nachsehen.)")


# ---------------------------------------------------------------------------------------------
# Devices (security model §3.5)
# ---------------------------------------------------------------------------------------------


def candidate_nodes(status: macos.TailnetStatus) -> list:
    """The owner's own devices, the Mac last."""
    others = [n for n in status.owner_nodes(include_self=False)]
    return others + [status.self_node]


def default_choice(nodes: Sequence[macos.Node]) -> list:
    """Suggested devices: the owner's iPhones (never the Mac itself)."""
    return [i for i, n in enumerate(nodes) if not n.is_self and n.os.lower() == "ios"
            and "ipad" not in (n.host_name + n.name).lower()]


def parse_choice(text: str, count: int) -> Optional[list]:
    """"1, 3" → [0, 2]. Invalid input → None. "keins" → []."""
    text = (text or "").strip().lower()
    if text in ("keins", "keine", "0"):
        return []
    picked = []
    for part in re.split(r"[\s,;]+", text):
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= count:
            return None
        if int(part) - 1 not in picked:
            picked.append(int(part) - 1)
    return picked or None


def device_entry(node: macos.Node) -> dict:
    return {"stable_id": node.stable_id, "name": node.name, "label": node.label(), "os": node.os, "ips": list(node.ips)}


def base_pins(status: macos.TailnetStatus, devices: Sequence[dict], previous: Optional[dict] = None) -> dict:
    """The ``settings.tailnet`` record (security model §3.5) plus a few additive keys."""
    pins = dict(previous or {})
    pins.update({
        "host": status.host,
        "owner_login": status.owner_login,
        "owner_user_id": status.owner_user_id,
        "self_stable_id": status.self_node.stable_id,
        "self_ips": list(status.self_node.ips),
        "devices": list(devices),
        "pinned_at": now_iso(),
    })
    pins["mac_pinned"] = any(d.get("stable_id") == status.self_node.stable_id for d in devices)
    return pins


def choose_devices(ctx: Context, status: macos.TailnetStatus, already: Sequence[str] = ()) -> list:
    ui = ctx.ui
    nodes = [n for n in candidate_nodes(status) if n.stable_id not in set(already)]
    if not nodes:
        ui.say("Es gibt keine weiteren Geräte in deinem Tailscale-Konto.")
        return []
    ui.say(f"Diese Geräte gehören zu deinem Tailscale-Konto ({status.owner_login}):")
    for index, node in enumerate(nodes, 1):
        online = "" if node.online is None else (", online" if node.online else ", gerade offline")
        mac = " – dieser Mac" if node.is_self else ""
        ui.say(f"  {index}) {node.name}: {node.label()}{mac}{online}")
    suggestion = default_choice(nodes)
    hint = ", ".join(str(i + 1) for i in suggestion) if suggestion else "keins"
    if not suggestion:
        ui.say("Kein iPhone gefunden. Melde dich am iPhone in der Tailscale-App mit demselben Konto an; "
               "danach: kassensturz geraete hinzufuegen")
    chosen = None
    for _ in range(5):
        answer = ui.question(f"Welche Geräte dürfen Kassensturz öffnen? Nummern mit Komma, „keins“ oder Enter für {hint}: ")
        chosen = suggestion if not answer else parse_choice(answer, len(nodes))
        if chosen is not None:
            break
        ui.say("Das habe ich nicht verstanden. Beispiel: 1 oder 1, 2")
    if chosen is None:
        raise SetupError("Keine gültige Auswahl. Die Einrichtung ist abgebrochen.")
    picked = [nodes[i] for i in chosen]
    if any(n.is_self for n in picked):
        ui.say(MAC_WARNING)
        if not ui.confirm("Den Mac trotzdem freigeben?"):
            picked = [n for n in picked if not n.is_self]
    return [device_entry(n) for n in picked]


def device_report(pins: dict, status: macos.TailnetStatus) -> dict:
    """Compare the pinned devices with Tailscale now (the self-check's `devices` logic, for the Terminal)."""
    problems: list = []
    updates: dict = {}
    missing: list = []
    if pins.get("host") != status.host:
        problems.append(f"Dein Mac heißt in Tailscale jetzt {status.host} (vorher {pins.get('host')}). "
                        "Das ändert die Adresse von Kassensturz: kassensturz setup erneut ausführen.")
    if pins.get("owner_login") != status.owner_login:
        problems.append(f"Tailscale ist mit einem anderen Konto angemeldet ({status.owner_login}). "
                        "kassensturz setup erneut ausführen.")
    owner_of_ip: dict = {}
    for node in (status.self_node, *status.peers):
        for ip in node.ips:
            owner_of_ip[ip] = node
    pinned_ids = set()
    for device in pins.get("devices") or []:
        stable_id = device.get("stable_id")
        pinned_ids.add(stable_id)
        node = status.by_stable_id(stable_id)
        if node is None:
            problems.append(f"Das freigegebene Gerät „{device.get('name')}“ gibt es in Tailscale nicht mehr.")
            missing.append(stable_id)
            continue
        if sorted(node.ips) != sorted(device.get("ips") or []):
            problems.append(f"„{device.get('name')}“ hat neue Tailscale-Adressen: {', '.join(node.ips)}.")
            updates[stable_id] = node
        if node.user_id != status.owner_user_id or node.tagged or node.shared:
            problems.append(f"„{device.get('name')}“ gehört nicht mehr zu deinem Konto.")
            missing.append(stable_id)
        for ip in device.get("ips") or []:
            other = owner_of_ip.get(ip)
            if other is not None and other.stable_id != stable_id:
                problems.append(f"Die Adresse {ip} von „{device.get('name')}“ gehört jetzt dem Gerät „{other.name}“.")
    new_nodes = [n for n in status.owner_nodes(include_self=False) if n.stable_id not in pinned_ids]
    return {"problems": list(dict.fromkeys(problems)), "updates": updates, "missing": missing, "new_nodes": new_nodes}


def read_pins(ctx: Context) -> Optional[dict]:
    db = ctx.open_db(ctx.paths.data / "kassensturz.sqlite")
    try:
        pins = db.get_setting("tailnet")
    finally:
        db.close()
    return pins if isinstance(pins, dict) else None


def write_pins(ctx: Context, pins: dict) -> None:
    db = ctx.open_db(ctx.paths.data / "kassensturz.sqlite")
    try:
        db.set_setting("tailnet", pins)
    finally:
        db.close()


def pin_tailnet(ctx: Context, status: macos.TailnetStatus) -> dict:
    ui = ctx.ui
    ui.heading("Geräte, die Kassensturz öffnen dürfen")
    previous = read_pins(ctx) or {}
    devices = []
    if previous.get("devices") and previous.get("owner_login") == status.owner_login:
        report = device_report(previous, status)
        ui.say("Bisher freigegeben: " + ", ".join(d.get("name", "?") for d in previous["devices"]))
        if not report["problems"] and ui.confirm("So lassen?", default=True):
            devices = list(previous["devices"])
        else:
            for problem in report["problems"]:
                ui.say(problem)
            devices = choose_devices(ctx, status)
    else:
        devices = choose_devices(ctx, status)
    pins = base_pins(status, devices, previous if previous.get("owner_login") == status.owner_login else None)
    write_pins(ctx, pins)
    ui.say("Freigegeben: " + (", ".join(d["name"] for d in devices) if devices else "noch kein Gerät"))
    return pins


def devices_command(ctx: Context, action: Optional[str] = None, name: Optional[str] = None) -> int:
    """`kassensturz geraete [hinzufuegen | entfernen <name>]` (Terminal only)."""
    ui, tools = ctx.ui, ctx.tools
    if ctx.platform != "darwin":
        ui.say("Geräte verwaltest du am Mac.")
        return 2
    pins = read_pins(ctx)
    if not pins:
        ui.say("Kassensturz ist noch nicht eingerichtet: kassensturz setup")
        return 2
    devices = list(pins.get("devices") or [])
    if action == "entfernen":
        # Removing only narrows access: it works without Tailscale, e.g. right after a phone was lost.
        wanted = (name or "").strip().lower()
        keep = [d for d in devices if wanted not in (str(d.get("name", "")).lower(), str(d.get("stable_id", "")).lower())]
        if not wanted or len(keep) == len(devices):
            ui.say(f"Kein freigegebenes Gerät heißt „{name or ''}“. Freigegeben: "
                   + (", ".join(d.get("name", "?") for d in devices) or "keins"))
            return 1
        if not ui.confirm(f"„{name}“ entfernen? Es kommt danach nicht mehr an Kassensturz heran.", default=True):
            return 1
        pins = dict(pins)
        pins["devices"] = keep
        pins["mac_pinned"] = any(d.get("stable_id") == pins.get("self_stable_id") for d in keep)
        pins["pinned_at"] = now_iso()
        write_pins(ctx, pins)
        ui.say("Entfernt. Freigegeben: " + (", ".join(d.get("name", "?") for d in keep) or "kein Gerät"))
        ui.say("Entferne das Gerät auch in login.tailscale.com, wenn es verloren ist.")
        return 0
    probe = tools.tailscale_status()
    if probe.state != "running":
        ui.say(probe.detail)
        return 2
    status: macos.TailnetStatus = probe.data
    report = device_report(pins, status)
    if any("kassensturz setup" in p for p in report["problems"]):
        for problem in report["problems"]:
            ui.say(problem)
        return 2
    if action == "hinzufuegen":
        added = choose_devices(ctx, status, already=[d.get("stable_id") for d in devices])
        if not added:
            return 0
        devices += added
    else:
        ui.say("Freigegebene Geräte:")
        for device in devices:
            ui.say(f"  - {device.get('name')}: {device.get('label', '')} {', '.join(device.get('ips') or [])}")
        if not devices:
            ui.say("  (keins)")
        for node in report["new_nodes"]:
            ui.say(f"Neues Gerät in deinem Tailscale, nicht freigegeben: {node.name} ({node.label()}). "
                   "Freigeben mit: kassensturz geraete hinzufuegen")
        if not report["problems"]:
            return 0
        for problem in report["problems"]:
            ui.say(problem)
        if any("kassensturz setup" in p for p in report["problems"]):
            return 2
        if not ui.confirm("Den jetzigen Stand aus Tailscale übernehmen? Nur wenn du die Änderung kennst.", default=False):
            ui.say("Nichts geändert. Kassensturz bleibt gesperrt, bis die Geräte stimmen.")
            return 2
        devices = [device_entry(report["updates"][d["stable_id"]]) if d.get("stable_id") in report["updates"] else d
                   for d in devices if d.get("stable_id") not in report["missing"]]
    write_pins(ctx, base_pins(status, devices, pins))
    ui.say("Gespeichert. Freigegeben: " + (", ".join(d["name"] for d in devices) if devices else "kein Gerät"))
    return 0


# ---------------------------------------------------------------------------------------------
# Account (other lanes), wrapper, folders, Time Machine
# ---------------------------------------------------------------------------------------------


class _CapturingSecret:
    """Passes through to the real prompt and remembers the answers, so that the new password typed for
    the migration can be handed to the following account steps instead of asking for it again."""

    def __init__(self, ask: Callable[[str], str]):
        self.ask = ask
        self.answers: list = []

    def __call__(self, prompt: str) -> str:
        answer = self.ask(prompt)
        self.answers.append(answer)
        return answer

    def confirmed_password(self) -> Optional[str]:
        if len(self.answers) >= 2 and self.answers[-1] == self.answers[-2] and self.answers[-1]:
            return self.answers[-1]
        return None


def _call_step(func: Callable, db: Database, data_dir: Path, **kwargs) -> int:
    accepted = inspect.signature(func).parameters
    passed = {k: v for k, v in kwargs.items() if k in accepted}
    result = func(db, data_dir, **passed)
    return int(result or 0)


def _migration_pending(db: Database) -> bool:
    """The switch to the read-only version still has work (security_migration.pending); unknown counts as yes."""
    try:
        from . import security_migration
    except ImportError:
        return True
    try:
        return bool(security_migration.pending(db, mac_mode=True))
    except Exception:  # noqa: BLE001 - an unreadable state is treated like an open migration
        return True


def migration_found_old_data(db: Database) -> bool:
    """The migration found what Time Machine may still hold: old secrets, a key file or an older installation
    (settings.security_migration; an older record without ``old_install`` counts by its removed types and items)."""
    record = db.get_setting("security_migration")
    if not isinstance(record, dict):
        return False
    todos = record.get("todos") if isinstance(record.get("todos"), list) else []
    return bool(record.get("had_secrets") or record.get("had_keyfile") or record.get("old_install")
                or record.get("removed") or any(isinstance(t, dict) and t.get("id") == "alte_sicherungen" for t in todos))


def _current_password(ctx: Context, db: Database) -> Optional[str]:
    """A re-run: the Kassensturz password, asked once and checked, for every following account step."""
    from .security import AuthError, Security

    security = Security(db)
    if not security.is_set_up():
        return None
    ctx.ui.say("Für die Sicherungen und das automatische Abrufen brauche ich einmal dein Kassensturz-Passwort.")
    for _ in range(3):
        candidate = ctx.ui.secret("Dein Kassensturz-Passwort: ")
        try:
            security.verify_password(candidate, "terminal")
        except AuthError as exc:
            ctx.ui.say(str(exc))
            continue
        return candidate
    return None


def run_account(ctx: Context, migration: Optional[Callable] = None, steps: Sequence = ACCOUNT_STEPS) -> int:
    """Switch to the read-only version and set the new password (security_migration), then the
    optional steps of other lanes (backup key pair, auto-unlock)."""
    ui = ctx.ui
    ui.heading("Kassensturz-Passwort")
    if migration is None:
        try:
            module = importlib.import_module("kassensturz.security_migration")
            migration = getattr(module, "run_interactive")
        except (ImportError, AttributeError):
            ui.say("In dieser Programmversion fehlt der Teil „Passwort und Umstieg“. Die Einrichtung bricht ab, "
                   "damit kein Kassensturz ohne neues Passwort erreichbar wird.")
            return 2
    capture = _CapturingSecret(ui.secret)
    db = ctx.open_db(ctx.paths.data / "kassensturz.sqlite")
    try:
        if _migration_pending(db) and ctx.tools.agent_state(LABEL).state == "loaded":
            # The switch rewrites the database and the vault key: no older server may run meanwhile (§3.2 step 1).
            ctx.tools.agent_bootout(LABEL)
            ui.say("Der laufende Kassensturz-Dienst ist für die Umstellung kurz angehalten.")
        code = _call_step(migration, db, ctx.paths.data, ask=capture, say=ui.say, tempdir=None)
        if code:
            ui.say("Die Einrichtung bricht hier ab. Starte sie danach erneut: kassensturz setup")
            return code
        password = capture.confirmed_password()
        if password is None and steps:
            password = _current_password(ctx, db)
            if password is None:
                ui.say("Das Passwort stimmt nicht. Es wurde nichts verändert.")
                return 1
        for title, module_name, func_name in steps:
            try:
                module = importlib.import_module(module_name)
                func = getattr(module, func_name)
            except (ImportError, AttributeError):
                ctx.notes.append(f"{title}: in dieser Programmversion noch nicht enthalten.")
                continue
            ui.heading(title)
            code = _call_step(func, db, ctx.paths.data, password=password, ask=ui.secret, ask_line=ui.question,
                              confirm=ui.confirm, say=ui.say)
            if code:
                ui.say(f"„{title}“ hat nicht geklappt. Die Einrichtung bricht ab; starte sie danach erneut.")
                return code
    finally:
        db.close()
        capture.answers.clear()
    return 0


def wrapper_text(paths: Paths) -> str:
    """~/.local/bin/kassensturz: the installed interpreter, isolated (-I), with the program folder as
    the only extra import path. The owner's current folder never lands on sys.path."""
    # `entry` routes the command's logging through the redacting handlers; a kept older version
    # (`kassensturz update --zurueck`) without it still starts through `main`.
    code = ("import sys; sys.path.insert(0, " + repr(os.fspath(paths.program)) + "); "
            'import kassensturz.__main__ as m; sys.exit(getattr(m, "entry", m.main)(sys.argv[1:]))')
    return (
        "#!/bin/sh\n"
        f"{WRAPPER_MARKER}\n"
        "# Startet die installierte Kassensturz-Version. Nicht von Hand ändern.\n"
        f"exec {shlex.quote(os.fspath(paths.venv_python))} -I -c {shlex.quote(code)} \"$@\"\n"
    )


def write_wrapper(ctx: Context) -> bool:
    """Write ~/.local/bin/kassensturz and the PATH block in ~/.zprofile. True when ~/.zprofile did not exist before
    (the removal deletes it again once it is empty)."""
    paths = ctx.paths
    paths.bin_dir.mkdir(parents=True, exist_ok=True)
    if paths.wrapper.exists() or paths.wrapper.is_symlink():
        try:
            current = paths.wrapper.read_text(encoding="utf-8", errors="replace")
        except OSError:
            current = ""
        if WRAPPER_MARKER not in current:
            moved = move_to_trash(paths.wrapper, paths)
            ctx.ui.say(f"Ein älterer Befehl „kassensturz“ lag in {paths.bin_dir}; er ist jetzt im Papierkorb ({moved.name}).")
    fd, tmp = tempfile.mkstemp(dir=paths.bin_dir, prefix=".kassensturz-")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(wrapper_text(paths))
    os.chmod(tmp, 0o755)
    os.replace(tmp, paths.wrapper)
    block = f'{ZPROFILE_BEGIN}\nexport PATH="$HOME/.local/bin:$PATH"\n{ZPROFILE_END}\n'
    created = not paths.zprofile.exists()
    try:
        existing = paths.zprofile.read_text(encoding="utf-8")
    except FileNotFoundError:
        existing = ""
    if ZPROFILE_BEGIN not in existing:
        with open(paths.zprofile, "a", encoding="utf-8") as handle:
            handle.write(("\n" if existing and not existing.endswith("\n") else "") + block)
    return created


def remove_zprofile_block(paths: Paths) -> bool:
    try:
        text = paths.zprofile.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    pattern = re.compile(rf"\n?{re.escape(ZPROFILE_BEGIN)}\n.*?{re.escape(ZPROFILE_END)}\n?", re.S)
    new = pattern.sub("\n", text)
    if new == text:
        return False
    paths.zprofile.write_text(new.lstrip("\n") if not text.startswith("\n") else new, encoding="utf-8")
    return True


def prepare_folders(ctx: Context) -> None:
    ui, paths = ctx.ui, ctx.paths
    ui.heading("Ordner")
    repaired = []
    for folder in paths.private_dirs:
        if ensure_private_dir(folder):
            repaired.append(folder)
    for folder in repaired:
        ui.say(f"Zugriffsrechte repariert: {folder} (nur du darfst hinein).")
    if not paths.canary.exists():
        fd = os.open(paths.canary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(CANARY_TEXT)
    ui.say(f"Daten: {paths.data}   Sicherungen: {paths.backups}")


def time_machine(ctx: Context, state: dict, offer_snapshots: bool) -> None:
    ui, tools, paths = ctx.ui, ctx.tools, ctx.paths
    ui.heading("Time Machine")
    tools.tm_add_exclusion(paths.data)
    excluded = tools.tm_is_excluded(paths.data)
    if excluded.state == "excluded":
        ui.say(f"{paths.data} ist von Time Machine ausgenommen (die verschlüsselten Sicherungen in {paths.backups} nicht).")
    else:
        ui.say(excluded.detail)
        ui.say("Der Datenordner sollte nicht in Time Machine landen. Die Selbstprüfung erinnert dich daran.")
    if offer_snapshots and not (state.get("snapshots_deleted") or state.get("snapshots_asked")):
        state["snapshots_asked"] = now_iso()  # asked once; a „nein“ is remembered
        ui.say("Lokale Time-Machine-Schnappschüsse können alte Kassensturz-Daten mit Bank-Zugängen enthalten.")
        if ui.confirm("Lokale Schnappschüsse jetzt löschen? (empfohlen; braucht einmal dein Mac-Passwort)", default=True):
            result = tools.tm_delete_local_snapshots()
            if result.ok:
                state["snapshots_deleted"] = now_iso()
                ui.say("Lokale Schnappschüsse gelöscht.")
            else:
                ui.say("Das hat nicht geklappt. Du kannst es später im Terminal tun: sudo tmutil deletelocalsnapshots /")
        ui.say("Time-Machine-Sicherungen von vor der Umstellung enthalten alte Zugangsdaten: lösche sie, "
               "oder ändere zuerst alle Zugangsdaten auf deiner Umstiegs-Liste.")
    encryption = tools.tm_encryption()
    remember_tm_encryption(state, encryption)
    if encryption.state != "none":
        ui.say(encryption.detail)


TM_STATES = ("encrypted", "unencrypted", "none")


def remember_tm_encryption(state: dict, probe: macos.Probe) -> bool:
    """Store the Time Machine encryption result in setup.json's ``state`` (the sandboxed server cannot run diskutil;
    its self-check shows this result with its date). Only known results are stored. True if stored."""
    if probe.state not in TM_STATES:
        return False
    state["timemachine"] = {"state": probe.state, "detail": probe.detail, "checked_at": now_iso()}
    return True


def store_tm_encryption(probe: macos.Probe, home: Optional[Path] = None) -> bool:
    """`kassensturz check` in the Terminal: remember a known Time Machine result in setup.json."""
    paths = Paths(home or Path.home())
    if probe.state not in TM_STATES or not paths.config.is_dir():
        return False
    state = load_state(paths)
    remember_tm_encryption(state, probe)
    save_state(paths, state)
    return True


def stored_tm_encryption(home: Optional[Path] = None) -> Optional[dict]:
    """For the server's self-check: ``{"state", "detail", "checked_at"}`` as the Terminal last saw it, or None."""
    state = load_state(Paths(home or Path.home()))
    record = state.get("timemachine")
    if (isinstance(record, dict) and record.get("state") in TM_STATES and isinstance(record.get("detail"), str)
            and isinstance(record.get("checked_at"), str)):
        return {"state": record["state"], "detail": record["detail"], "checked_at": record["checked_at"]}
    return None


# ---------------------------------------------------------------------------------------------
# Sandbox (security model §3.22, build plan §1.3)
# ---------------------------------------------------------------------------------------------

SANDBOX_PROBE = r'''
import json, os, subprocess, sys
p = json.loads(sys.argv[1])
r = {}
def read(name, path):
    try:
        with open(path, "rb") as handle:
            handle.read(1)
        r[name] = "readable"
    except PermissionError:
        r[name] = "denied"
    except FileNotFoundError:
        r[name] = "missing"
    except OSError as exc:
        r[name] = "error-%s" % exc.errno
read("canary", p["canary"])
try:
    os.listdir(p["ssh"])
    r["ssh"] = "readable"
except PermissionError:
    r["ssh"] = "denied"
except FileNotFoundError:
    r["ssh"] = "missing"
except OSError as exc:
    r["ssh"] = "error-%s" % exc.errno
try:
    target = os.path.join(p["tmp"], "sandbox-probe")
    with open(target, "w") as handle:
        handle.write("x")
    os.unlink(target)
    r["data_write"] = "ok"
except OSError as exc:
    r["data_write"] = "error-%s" % exc.errno
try:
    import kassensturz, uvicorn, fastapi
    from cryptography.fernet import Fernet
    r["import"] = "ok"
except Exception as exc:
    r["import"] = type(exc).__name__
def tool(name, argv, ok):
    try:
        done = subprocess.run(argv, capture_output=True, timeout=15)
        r[name] = "ok" if done.returncode in ok else "exit-%d" % done.returncode
    except Exception as exc:
        r[name] = type(exc).__name__
tool("fdesetup", ["/usr/bin/fdesetup", "status"], (0,))
if p.get("tailscale"):
    tool("tailscale", [p["tailscale"], "status", "--json"], (0,))
else:
    r["tailscale"] = "skipped"
tool("security", ["/usr/bin/security", "find-generic-password", "-s", p["service"], "-a", p["user"]], (0, 44))
print(json.dumps(r))
'''


def resolved_python(paths: Paths) -> tuple:
    """(real interpreter, its installation prefix). The prefix must never contain the home folder."""
    real = Path(os.path.realpath(paths.venv_python))
    prefix = real.parent.parent if real.parent.name == "bin" else real.parent
    if str(prefix) in ("/", "") or _is_ancestor_or_same(prefix, paths.home):
        raise SetupError(f"Die Python-Installation liegt an einer ungewöhnlichen Stelle ({real}). "
                         "Installiere Kassensturz neu mit install-mac.command.")
    return real, prefix


def tailscale_root(cli: str) -> str:
    """The folder the Tailscale CLI may read inside the sandbox: its app bundle or its own folder."""
    path = Path(cli)
    for parent in path.parents:
        if parent.suffix == ".app":
            return os.fspath(parent)
    return os.fspath(path.parent)


def sandbox_params(paths: Paths, tailscale_cli: str) -> dict:
    """The -D parameters of the profile. All absolute and resolved; none may contain the home folder."""
    if not tailscale_cli or not os.path.isabs(tailscale_cli):
        raise SetupError("Tailscale wurde nicht gefunden. Installiere die Standalone-Version von tailscale.com/download.")
    python, prefix = resolved_python(paths)
    params = {
        "PROGRAM": os.path.realpath(paths.program),
        "DATA": os.path.realpath(paths.data),
        "BACKUPS": os.path.realpath(paths.backups),
        "CONFIG": os.path.realpath(paths.config),
        "KEYCHAINS": os.path.realpath(paths.keychains),
        "SOCKET": os.path.join(os.path.realpath(paths.run_dir), paths.socket.name),
        "PYTHON": os.fspath(python),
        "PYTHON_PREFIX": os.fspath(prefix),
        "VENV_PYTHON": os.fspath(paths.venv_python),
        "TAILSCALE": os.path.realpath(tailscale_cli),
        "TAILSCALE_ROOT": tailscale_root(os.path.realpath(tailscale_cli)),
    }
    home = Path(os.path.realpath(paths.home))
    for key, value in params.items():
        if not os.path.isabs(value) or "\n" in value or "\0" in value:
            raise SetupError(f"Ungültiger Pfad für die Sandbox ({key}).")
        if key not in ("PYTHON", "VENV_PYTHON", "TAILSCALE", "SOCKET") and _is_ancestor_or_same(Path(value), home):
            raise SetupError(f"Die Sandbox würde deinen ganzen Benutzerordner freigeben ({key}). Abgebrochen.")
    # The Yahoo fetcher's app password must lie outside everything the server may read (security-model §3.24); the
    # profile also denies its folder by name, so this holds even if a folder above were ever widened.
    secret = Path(os.path.realpath(paths.mail_secret_dir))
    for key in ("PROGRAM", "DATA", "BACKUPS", "CONFIG", "KEYCHAINS", "PYTHON_PREFIX", "TAILSCALE_ROOT"):
        if _is_ancestor_or_same(Path(params[key]), secret):
            raise SetupError(f"Der Ordner des Yahoo-App-Passworts läge in einem Ordner, den Kassensturz lesen darf ({key}). "
                             "Abgebrochen.")
    return params


def profile_params(profile_text: str) -> set:
    return set(re.findall(r'\(param\s+"([A-Z_]+)"\)', profile_text))


def check_sandbox(ctx: Context, params: dict) -> macos.Probe:
    paths = ctx.paths
    probe_args = json.dumps({
        "canary": os.fspath(paths.canary), "ssh": os.fspath(paths.home / ".ssh"),
        "tmp": os.fspath(paths.data / "tmp"), "tailscale": params["TAILSCALE"],
        "service": macos.KEYCHAIN_SERVICE, "user": ctx.user,
    })
    return ctx.tools.sandbox_probe(paths.profile, params, paths.venv_python, SANDBOX_PROBE, paths.program, [probe_args])


SANDBOX_CAUSES = (  # (probe key, plain cause) in the order they are looked at
    ("tailscale", "Tailscale lässt sich in der Sandbox nicht starten. Hast du die App-Store-Version? Kassensturz braucht "
                  "die Version von tailscale.com/download."),
    ("fdesetup", "Die FileVault-Prüfung von macOS lässt sich in der Sandbox nicht starten."),
    ("security", "Der Schlüsselbund lässt sich in der Sandbox nicht öffnen."),
    ("import", "In der Sandbox findet Python nicht alle Programmteile von Kassensturz."),
    ("data_write", "In der Sandbox darf Kassensturz nicht in seinen Datenordner schreiben."),
)


def sandbox_cause(probe: macos.Probe) -> str:
    """The sandbox self-test's failure as a plain German cause (the probe's own text when none fits)."""
    data = probe.data if isinstance(probe.data, dict) else {}
    if probe.state == "broken":
        for key, text in SANDBOX_CAUSES:
            if key in data and data.get(key) not in ("ok", "skipped"):
                return text
    return probe.detail


def sandbox_decision(ctx: Context, state: dict, params: dict) -> Optional[bool]:
    """True: run in the sandbox. False: the owner accepted running without it (asked once, stored).
    None: stop the setup."""
    ui = ctx.ui
    ui.heading("Sandbox")
    probe = check_sandbox(ctx, params)
    sandbox = state.get("sandbox") if isinstance(state.get("sandbox"), dict) else {}
    if probe.state == "active":
        state["sandbox"] = {"active": True, "checked_at": now_iso()}
        ui.say(probe.detail)
        return True
    reason = sandbox_cause(probe)
    ui.say(reason)
    ui.say("Die Sandbox schützt deine übrigen Dateien (Browser-Anmeldungen, SSH-Schlüssel, Downloads) vor einem "
           "gekaperten Kassensturz. Ohne sie läuft Kassensturz trotzdem; die Selbstprüfung zeigt das gelb an.")
    if sandbox.get("owner_accepted_without"):
        ui.say(f"Du hattest am {sandbox['owner_accepted_without'][:10]} entschieden, ohne Sandbox weiterzumachen.")
        state["sandbox"] = {**sandbox, "active": False, "reason": reason, "checked_at": now_iso()}
        return False
    ui.say("Mit „nein“ bleibt alles, wie es ist: Du wartest auf eine korrigierte Version (update-mac.command) und "
           "versuchst es danach noch einmal. Mit „ja“ kannst du Kassensturz sofort nutzen; die Selbstprüfung zeigt das "
           "gelb an, und eine spätere Einrichtung (kassensturz setup) schaltet die Sandbox wieder ein, sobald sie klappt.")
    if ui.confirm("Ohne Sandbox weitermachen?", default=False):
        state["sandbox"] = {"active": False, "owner_accepted_without": now_iso(), "reason": reason, "checked_at": now_iso()}
        return False
    ui.say("Gut, ohne Sandbox geht es nicht weiter. Sobald es eine korrigierte Version gibt: update-mac.command, danach "
           "install-mac.command noch einmal öffnen.")
    return None


# ---------------------------------------------------------------------------------------------
# LaunchAgent (security model §4.6)
# ---------------------------------------------------------------------------------------------


def load_template(path: Optional[Path] = None) -> dict:
    data = plistlib.loads((path or MACOS_DIR / PLIST_TEMPLATE).read_bytes())
    if not isinstance(data, dict):
        raise SetupError("Die Vorlage für den Hintergrunddienst ist kaputt.")
    return data


def _fill(value: Any, values: dict) -> Any:
    if isinstance(value, str):
        def sub(match: re.Match) -> str:
            key = match.group(1)
            if key not in values:
                raise SetupError(f"Unbekannter Platzhalter {{{key}}} in der Vorlage.")
            return values[key]
        return re.sub(r"\{([A-Z_]+)\}", sub, value)
    if isinstance(value, list):
        return [_fill(v, values) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, values) for k, v in value.items()}
    return value


def build_plist(paths: Paths, params: dict, transport: str, sandbox: bool, template: Optional[dict] = None) -> dict:
    """The LaunchAgent as a dict: absolute paths, no shell, sandbox-exec first unless the owner
    accepted running without the sandbox."""
    if transport not in ("socket", "tcp"):
        raise SetupError("Unbekannte Verbindungsart.")
    values = dict(params)
    values.update({
        "PROGRAM_DIR": os.fspath(paths.program),
        "PROFILE": os.fspath(paths.profile),
        "DATA_DIR": os.fspath(paths.data),
        "LOG": os.fspath(paths.data / "logs" / "launchd.log"),
        "TMP": os.fspath(paths.data / "tmp"),
        "TRANSPORT": transport,
        "PORT": str(PORT),
        "LABEL": LABEL,
    })
    for key, value in values.items():
        if "\n" in value or "\0" in value:
            raise SetupError(f"Ungültiger Wert für {key}.")
    plist = _fill(template if template is not None else load_template(), values)
    args = plist.get("ProgramArguments")
    if not isinstance(args, list) or args[0] != macos.SANDBOX_EXEC or values["VENV_PYTHON"] not in args:
        raise SetupError("Die Vorlage für den Hintergrunddienst ist kaputt.")
    if not sandbox:
        plist["ProgramArguments"] = args[args.index(values["VENV_PYTHON"]):]
    env = plist.setdefault("EnvironmentVariables", {})
    if transport == "socket":
        env.pop("KASSENSTURZ_PORT", None)
    else:
        env.pop("KASSENSTURZ_SOCKET", None)
    return plist


def write_agent(ctx: Context, plist: dict, path: Optional[Path] = None) -> None:
    path = path or ctx.paths.plist
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".kassensturz-", suffix=".plist")
    with os.fdopen(fd, "wb") as handle:
        plistlib.dump(plist, handle)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def load_agent(ctx: Context) -> bool:
    tools = ctx.tools
    tools.agent_bootout(LABEL)
    result = tools.agent_bootstrap(ctx.paths.plist)
    state = tools.agent_state(LABEL)
    if not result.ok and state.state != "loaded":
        ctx.ui.say("Der Hintergrunddienst ließ sich nicht starten. " + (result.stderr or "").strip()[:200])
        return False
    return True


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.unix_path)
        self.sock = sock


def health_once(ctx: Context, transport: str) -> bool:
    """GET /api/health directly (no forwarding headers) → {"ok": true}."""
    if ctx.health is not None:
        return ctx.health(ctx, transport)
    try:
        if transport == "socket":
            conn: http.client.HTTPConnection = _UnixHTTPConnection(os.fspath(ctx.paths.socket), 2.0)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2.0)
        conn.request("GET", "/api/health", headers={"Host": "localhost"})
        response = conn.getresponse()
        body = response.read(1024)
        conn.close()
        data = json.loads(body or b"{}")
        return response.status == 200 and isinstance(data, dict) and data.get("ok") is True
    except (OSError, ValueError, http.client.HTTPException):
        return False


def wait_for_health(ctx: Context, transport: str, seconds: int = 45) -> bool:
    deadline = ctx.clock() + seconds
    while True:
        if health_once(ctx, transport):
            return True
        if ctx.clock() >= deadline:
            return False
        ctx.sleep(1.0)


# ---------------------------------------------------------------------------------------------
# tailscale serve (security model §3.5) and Tailnet Lock
# ---------------------------------------------------------------------------------------------


def socket_target(paths: Paths) -> str:
    return "unix:" + os.path.join(os.path.realpath(paths.run_dir), paths.socket.name)


def target_for(paths: Paths, transport: str) -> str:
    return socket_target(paths) if transport == "socket" else TCP_TARGET


def without_ours(config: dict, host: str, targets: Sequence[str]) -> dict:
    """A copy of a serve config without our own handler (``<host>:443`` ``/`` → one of ``targets``)."""
    copy = json.loads(json.dumps(config))
    wanted = {t.rstrip("/") for t in targets}
    web = copy.get("Web") if isinstance(copy.get("Web"), dict) else None
    for hostport in list(web or {}):
        name, _, port = hostport.rpartition(":")
        entry = web[hostport]
        handlers = entry.get("Handlers") if isinstance(entry, dict) else None
        if name.rstrip(".").lower() != host or port != str(macos.SERVE_PORT) or not isinstance(handlers, dict):
            continue
        handler = handlers.get("/")
        if (isinstance(handler, dict) and {k for k, v in handler.items() if v not in (None, "", False)} == {"Proxy"}
                and str(handler["Proxy"]).rstrip("/") in wanted):
            del handlers["/"]
            if not handlers:
                del web[hostport]
    if web is not None and not web:
        copy.pop("Web")
    tcp = copy.get("TCP")
    port_key = str(macos.SERVE_PORT)
    if "Web" not in copy and isinstance(tcp, dict) and tcp.get(port_key) == {"HTTPS": True}:
        del tcp[port_key]
        if not tcp:
            copy.pop("TCP")
    return copy


def foreign_serve(config: dict, host: str, paths: Paths) -> list:
    """Everything published on this Mac that is not Kassensturz's own handler (German problem texts)."""
    stripped = without_ours(config, host, (socket_target(paths), TCP_TARGET))
    verdict = macos.evaluate_serve_config(stripped, host, socket_target(paths), PORT, os.fspath(paths.socket))
    return [p for p in verdict.problems if p != macos.SERVE_MISSING]


def publish(ctx: Context, status: macos.TailnetStatus, state: dict, force_tcp: bool) -> Optional[str]:
    """Publish Kassensturz with `tailscale serve`. Returns the transport ("socket" or "tcp") or None."""
    ui, tools, paths = ctx.ui, ctx.tools, ctx.paths
    ui.heading("Freigabe in Tailscale")
    sock = os.fspath(paths.socket)
    raw = tools.serve_raw()
    if raw.state != "ok":
        ui.say(raw.detail)
        return None
    transports = ["tcp"] if force_tcp or state.get("socket_unusable") else ["socket", "tcp"]
    for transport in transports:
        if macos.evaluate_serve_config(raw.data, status.host, target_for(paths, transport), PORT, sock).ok:
            ui.say("Kassensturz ist schon richtig freigegeben.")
            return transport
    foreign = foreign_serve(raw.data, status.host, paths)
    if foreign:
        ui.say("In Tailscale ist auf diesem Mac noch etwas anderes freigegeben:")
        for problem in foreign:
            ui.say(f"  - {problem}")
        ui.say("Solange das so ist, bleibt Kassensturz gesperrt.")
        if not ui.confirm("Alle Tailscale-Freigaben auf diesem Mac zurücksetzen?", default=False):
            return None
        if not tools.serve_reset().ok:
            ui.say("Das Zurücksetzen hat nicht geklappt. Im Terminal: tailscale serve reset")
            return None
    elif without_ours(raw.data, status.host, (socket_target(paths), TCP_TARGET)) != raw.data:
        tools.serve_off()  # our handler with the other transport
    for transport in transports:
        result = tools.serve_publish(target_for(paths, transport))
        if not result.ok:
            if transport == "socket":
                ui.say("Diese Tailscale-Version kann nicht direkt an Kassensturz weiterleiten; "
                       f"ich nehme stattdessen den Anschluss {PORT} nur auf diesem Mac.")
            continue
        check = tools.serve_status(status.host, target_for(paths, transport), PORT, sock)
        if check.state == "ok":
            ui.say(f"Freigegeben: https://{status.host}")
            return transport
        ui.say(check.detail)
        tools.serve_off()
    ui.say("Die Freigabe in Tailscale hat nicht geklappt.")
    return None


TAILNET_LOCK_WHY = (
    "Tailnet Lock sorgt dafür, dass nur Geräte in dein Tailscale-Netz kommen, die du selbst unterschrieben hast – "
    "auch dann, wenn jemand bei Tailscale selbst etwas verändert. Ohne Tailnet Lock müsstest du Tailscale dabei "
    "vertrauen. Dein Kassensturz-Passwort und die Geräte-Freigabe am Mac schützen weiterhin."
)


def _tailnet_lock_steps(ui: Any, key: Optional[str]) -> None:
    ui.say("So schaltest du es ein (einmalig, Anleitung: tailscale.com/kb/1226):")
    ui.say("  1. login.tailscale.com → Settings → Device management → Tailnet lock.")
    ui.say("  2. Den Mac (und, wenn angeboten, dein iPhone) als vertrauenswürdige Geräte wählen.")
    ui.say("  3. Die „Disablement Secrets“ ausdrucken oder im Passwort-Manager ablegen – nicht auf dem Mac.")
    if key:
        ui.say(f"  Der Tailnet-Lock-Schlüssel dieses Macs: {key}")


def tailnet_lock(ctx: Context, state: Optional[dict] = None) -> str:
    """Tailnet Lock (security model §4.2 step 5, §6 V13). If it is off or cannot be read, setup explains it
    and asks once whether to continue without it; the answer is stored in setup.json (like the sandbox
    decision, build plan §1.3) and the self-check then shows `tailnet_lock` in yellow instead of blocking.
    Once Tailnet Lock is on, a stored "without" ends: if it goes off again later, Kassensturz blocks.
    Returns "on", "accepted" (the owner's stored „ohne“), "declined" (off; Kassensturz waits for it) or "locked_out"."""
    ui = ctx.ui
    state = state if state is not None else {}
    ui.heading("Tailnet Lock")
    probe = ctx.tools.lock_status()
    previous = state.get("tailnet_lock") if isinstance(state.get("tailnet_lock"), dict) else {}
    accepted = previous.get("owner_accepted_without") if isinstance(previous.get("owner_accepted_without"), str) else None
    if probe.state == "on":
        ui.say(probe.detail)
        state["tailnet_lock"] = {"on_since": previous.get("on_since") or now_iso(), "checked_at": now_iso()}
        if accepted:
            ui.say("Deine frühere Entscheidung „ohne Tailnet Lock“ ist damit erledigt. Geht Tailnet Lock später "
                   "wieder aus, zeigt Kassensturz keine Daten, bis du es wieder einschaltest oder hier neu entscheidest.")
        return "on"
    ui.say(probe.detail)
    if probe.state == "locked_out":
        # Tailnet Lock is on, but this Mac is not signed: the iPhone cannot reach it anyway. The fix is the signature.
        ui.say("In login.tailscale.com steht bei diesem Mac ein Befehl, der mit „tailscale lock sign“ beginnt. Führe ihn "
               "auf einem Gerät aus, dem Tailnet Lock schon vertraut (Anleitung: tailscale.com/kb/1226). Danach musst du "
               "hier nichts weiter tun.")
        return "locked_out"
    ui.say(TAILNET_LOCK_WHY)
    _tailnet_lock_steps(ui, probe.data if isinstance(probe.data, str) else None)
    reason = probe.detail
    if accepted:
        ui.say(f"Du hattest am {german_date(accepted)} entschieden, ohne Tailnet Lock weiterzumachen. Die Selbstprüfung zeigt das "
               "gelb an. Schaltest du es ein, wird sie von selbst grün.")
        state["tailnet_lock"] = {**previous, "reason": reason, "checked_at": now_iso()}
        return "accepted"
    ui.say("Gibt es Tailnet Lock in deinem Tailscale-Tarif nicht, oder möchtest du es später einschalten, kannst du "
           "ohne weitermachen. Die Selbstprüfung zeigt das dann gelb an, und ich frage nicht noch einmal.")
    if ui.confirm("Ohne Tailnet Lock weitermachen?", default=False):
        state["tailnet_lock"] = {"owner_accepted_without": now_iso(), "reason": reason, "checked_at": now_iso()}
        ui.say("Gespeichert: Kassensturz läuft ohne Tailnet Lock. Schaltest du es später ein, ist alles grün.")
        return "accepted"
    state["tailnet_lock"] = {"checked_at": now_iso(), "reason": reason}
    ui.say("Gut. Kassensturz zeigt keine Daten, bis Tailnet Lock an ist. Danach musst du nichts weiter tun "
           "(prüfen: kassensturz check). Doch ohne? Dann: kassensturz setup")
    return "declined"


REACH_WAIT = 90  # seconds: Tailscale fetches the HTTPS certificate on the first request (security model §6 V15)
REACH_POLL = 5.0


def probe_through_tailscale(ctx: Context, host: str, seconds: float = REACH_WAIT) -> Optional[bool]:
    """V15: does `tailscale serve` reach our socket? True / False (Tailscale answered 502/504) / None (no answer
    within ``seconds``; the first request waits for the certificate)."""
    deadline = ctx.clock() + seconds
    told = False
    for _ in range(int(seconds / REACH_POLL) + 1):  # bounded even with a clock that does not move
        code = ctx.tools.curl_status(f"https://{host}/api/health")
        if code is not None:
            return code not in (502, 504)
        if ctx.clock() >= deadline:
            break
        if not told:
            ctx.ui.say("Tailscale holt gerade das Zertifikat für die Adresse (beim ersten Mal bis zu anderthalb Minuten) …")
            told = True
        ctx.sleep(REACH_POLL)
    return None


REPORT_WAIT = 60  # seconds: the server checks itself right after its start (security model §4.7)
REPORT_POLL = 2.0


def agent_pid(ctx: Context) -> Optional[int]:
    probe = ctx.tools.agent_state(LABEL)
    return probe.data if probe.state == "loaded" and isinstance(probe.data, int) and not isinstance(probe.data, bool) else None


def wait_for_first_report(ctx: Context, seconds: float = REPORT_WAIT) -> bool:
    """Right after the agent starts, its server runs the whole self-check once and writes
    ``run/selfcheck.json``. Wait for that report (bounded, about a minute), so the `kassensturz check` at the
    end of the setup shows the server's real results instead of „noch nicht geprüft“. False on timeout."""
    try:
        from .selfcheck import report_ready
    except ImportError:  # a program version without the self-check: nothing to wait for
        return False
    ui = ctx.ui
    ui.say("Kassensturz prüft sich jetzt selbst (bis zu einer Minute) …")
    deadline = ctx.clock() + seconds
    for _ in range(int(seconds / REPORT_POLL) + 1):  # bounded even with a clock that does not move
        if report_ready(ctx.paths.data, agent_pid(ctx)):
            return True
        if ctx.clock() >= deadline:
            break
        ctx.sleep(REPORT_POLL)
    ui.say("Die erste Selbstprüfung läuft noch. Was du unten mit „…“ siehst, wird noch geprüft; schau in ein paar "
           "Minuten mit kassensturz check nach.")
    return False


def run_check(ctx: Context) -> Optional[int]:
    """`kassensturz check` of the installed version (self-check lane)."""
    ui, paths = ctx.ui, ctx.paths
    ui.heading("Selbstprüfung")
    command = ctx.check_command
    if command is None:
        if importlib.util.find_spec("kassensturz.selfcheck") is None:
            ui.say("Die Selbstprüfung ist in dieser Programmversion noch nicht enthalten.")
            return None
        command = [os.fspath(paths.venv_python), "-E", "-s", "-m", "kassensturz", "check"]
    result = ctx.tools.run(command, cwd=paths.program, interactive=True, timeout=180,
                           env={"KASSENSTURZ_MODE": "mac", "KASSENSTURZ_DATA": os.fspath(paths.data)})
    return result.returncode


# ---------------------------------------------------------------------------------------------
# kassensturz setup
# ---------------------------------------------------------------------------------------------


def program_manifest(root: Path) -> dict:
    entries = update_scan.walk(root, installed=True)
    return {rel: e.digest or ("link:" + e.link) for rel, e in entries.items()}


def record_source(ctx: Context, state: dict, source: Optional[dict]) -> None:
    paths = ctx.paths
    if source:
        state.pop("program_changed", None)  # install-mac.command has just installed this folder afresh
        note_update_check(state)  # it has just fetched the newest released version
        state["source"] = source.get("source", state.get("source"))
        for key in ("tag", "commit", "sha256"):
            if source.get(key):
                state["installed_" + key] = source[key]
    if (paths.program / ".git").is_dir():
        state["source"] = "git"
        head = ctx.tools.git(["rev-parse", "HEAD"], cwd=paths.program, timeout=30)
        if head.ok and re.fullmatch(r"[0-9a-f]{40,64}", head.stdout.strip()):
            state["installed_commit"] = head.stdout.strip()
        tag = ctx.tools.git(["describe", "--tags", "--exact-match", "HEAD"], cwd=paths.program, timeout=30)
        if tag.ok and update_scan.parse_version(tag.stdout.strip()):
            state["installed_tag"] = tag.stdout.strip()
    elif state.get("source") == "archiv" and source:
        write_private_json(paths.manifest_file, program_manifest(paths.program))


SETUP_DONE = 0
SETUP_FAILED = 1
SETUP_STOPPED = 2
SETUP_WAITING = 3  # set up, but Kassensturz waits for a step only the owner can do (Tailnet Lock, a ✗ in the check)
STILL_RUNNING = "Kassensturz läuft weiter wie bisher."
NOT_RUNNING = "Kassensturz läuft gerade nicht – öffne install-mac.command noch einmal."


def run_setup(ctx: Context, *, force_tcp: bool = False, source: Optional[dict] = None,
              migration: Optional[Callable] = None, account_steps: Sequence = ACCOUNT_STEPS) -> int:
    """`kassensturz setup` (security model §4.5 steps 1–3 and 7–13; uv and the program folder are
    the installer's part). Idempotent: run it again whenever something changed.

    Exit codes: 0 done, 3 done but waiting for a step of the owner, 1 failed (a re-run may help), 2 stopped early,
    130 interrupted. A Kassensturz that ran at the start runs again after every early end, an error or Ctrl-C."""
    ui, paths = ctx.ui, ctx.paths
    ui.heading("Kassensturz einrichten")
    if not preflight(ctx):
        return SETUP_STOPPED
    if not paths.venv_python.exists():
        ui.say("Kassensturz ist nicht vollständig installiert. Starte install-mac.command.")
        return SETUP_STOPPED
    was_running = paths.plist.exists() and ctx.tools.agent_state(LABEL).state == "loaded"
    finished = False
    try:
        code, finished = _setup_steps(ctx, force_tcp=force_tcp, source=source, migration=migration,
                                      account_steps=account_steps)
        return code
    except KeyboardInterrupt:
        ui.say("")
        ui.say("Abgebrochen.")
        return 130
    finally:
        if not finished:
            _keep_running(ctx, was_running)


def _keep_running(ctx: Context, was_running: bool) -> None:
    """After a setup that ended early: the agent that ran at the start runs again (its LaunchAgent as it is)."""
    tools, paths = ctx.tools, ctx.paths
    try:
        if was_running and paths.plist.exists() and tools.agent_state(LABEL).state != "loaded":
            tools.agent_bootstrap(paths.plist)
        running = paths.plist.exists() and tools.agent_state(LABEL).state == "loaded"
    except Exception:  # noqa: BLE001 - the last line must still be said
        running = False
    ctx.ui.say(STILL_RUNNING if was_running and running else NOT_RUNNING)


def _setup_steps(ctx: Context, *, force_tcp: bool, source: Optional[dict], migration: Optional[Callable],
                 account_steps: Sequence) -> tuple:
    """The steps of run_setup. Returns (exit code, reached the end)."""
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    state = load_state(paths)
    record_source(ctx, state, source)
    if "db_before_setup" not in state:
        # Data from before the first setup may sit in Time Machine snapshots (offered once below).
        state["db_before_setup"] = ((paths.data / "kassensturz.sqlite").exists()
                                    and not (state.get("first_setup_done") or state.get("url")))
    save_state(paths, state)  # an early end must not make the next run treat its own program folder as foreign
    try:
        status = tailscale_ready(ctx)
        if status is None:
            return SETUP_STOPPED, False
        mac_settings(ctx)
        cleanup_old(ctx)
        prepare_folders(ctx)
        pins = pin_tailnet(ctx, status)
        code = run_account(ctx, migration, account_steps)
        if code:
            save_state(paths, state)
            return code, False
        if write_wrapper(ctx):
            state["zprofile_created"] = True
        db = ctx.open_db(paths.data / "kassensturz.sqlite")
        try:
            old_data = migration_found_old_data(db)
        finally:
            db.close()
        time_machine(ctx, state, offer_snapshots=old_data or bool(state.get("db_before_setup")))
        cli = tools.find_tailscale() or ""
        params = sandbox_params(paths, cli)
        missing = profile_params(paths.profile.read_text(encoding="utf-8")) - set(params)
        if missing:
            raise SetupError("Die Sandbox-Regeln passen nicht zu dieser Einrichtung (" + ", ".join(sorted(missing)) + ").")
        use_sandbox = sandbox_decision(ctx, state, params)
        if use_sandbox is None:
            save_state(paths, state)
            return SETUP_STOPPED, False
        transport = publish(ctx, status, state, force_tcp)
        if transport is None:
            save_state(paths, state)
            return SETUP_STOPPED, False
        lock = tailnet_lock(ctx, state)
        save_state(paths, state)  # the decision counts even if a later step fails
        ui.heading("Hintergrunddienst")
        healthy = _start_agent(ctx, params, transport, use_sandbox)
        reached: Optional[bool] = True
        if healthy and transport == "socket":
            reached = probe_through_tailscale(ctx, status.host)
            if reached is False:
                ui.say("Tailscale erreicht Kassensturz über die Datei-Verbindung nicht. Ich stelle auf den "
                       f"Anschluss {PORT} nur auf diesem Mac um.")
                state["socket_unusable"] = now_iso()
                tools.serve_off()
                transport = publish(ctx, status, state, True) or ""
                if not transport:
                    save_state(paths, state)
                    ui.say("Kassensturz ist vom iPhone aus gerade nicht erreichbar – öffne install-mac.command noch einmal.")
                    return SETUP_FAILED, True
                healthy = _start_agent(ctx, params, transport, use_sandbox)
                reached = True
            elif reached is None:
                ui.say("Ob Tailscale Kassensturz erreicht, ließ sich vom Mac aus nicht prüfen.")
        refresh_mail_agent(ctx)
        pins.update({"transport": transport, "serve_target": target_for(paths, transport),
                     "socket": os.fspath(paths.socket) if transport == "socket" else None,
                     "port": PORT if transport == "tcp" else None})
        write_pins(ctx, pins)
        state.update({"transport": transport, "tailscale_cli": cli, "url": f"https://{status.host}",
                      "host": status.host, "program_dir": os.fspath(paths.program), "data_dir": os.fspath(paths.data)})
        save_state(paths, state)
        if healthy:
            wait_for_first_report(ctx)
        check = run_check(ctx) if healthy else None
        for note in ctx.notes:
            ui.say(f"Hinweis: {note}")
        code = _finish(ctx, status, healthy=healthy, check=check, lock=lock, reached=reached)
        if code in (SETUP_DONE, SETUP_WAITING):
            state.setdefault("first_setup_done", now_iso())
        save_state(paths, state)
        return code, True
    except SetupError as exc:
        ui.say(str(exc))
        save_state(paths, state)
        return SETUP_STOPPED, False


def _finish(ctx: Context, status: macos.TailnetStatus, *, healthy: bool, check: Optional[int], lock: str,
            reached: Optional[bool]) -> int:
    """„== Fertig ==“ only when the server answers and the check shows no ✗; otherwise „== Fast fertig ==“ with
    the one thing that is still missing. Returns the exit code."""
    ui, paths = ctx.ui, ctx.paths
    if healthy and check in (None, 0, 1):
        code = SETUP_DONE
        ui.heading("Fertig")
    elif not healthy:
        code = SETUP_FAILED
        ui.heading("Fast fertig")
        ui.say(f"Kassensturz antwortet noch nicht. Was schiefging, steht in {paths.data / 'logs' / 'launchd.log'}. "
               "Warte ein paar Minuten und prüfe mit kassensturz check; hilft das nicht, öffne install-mac.command "
               "noch einmal.")
    else:
        code = SETUP_WAITING
        ui.heading("Fast fertig")
        if lock == "declined":
            ui.say("Kassensturz ist eingerichtet und zeigt Daten, sobald Tailnet Lock an ist (Schritt 5).")
        elif lock == "locked_out":
            ui.say("Kassensturz ist eingerichtet und zeigt Daten, sobald Tailnet Lock diesem Mac vertraut (siehe oben: "
                   "„tailscale lock sign“).")
        else:
            ui.say("Kassensturz ist eingerichtet. Was noch zu tun ist, steht oben in der Selbstprüfung bei ✗ "
                   "(nach dem Pfeil →).")
    # The guide's order (docs/mac-einrichtung.md): the bank at the Mac first, then the iPhone shows real numbers at once.
    ui.say("In einem neuen Terminal-Fenster (⌘ + N): kassensturz bank (Bankzugang), kassensturz geraete (Geräte), "
           "kassensturz check (Prüfen).")
    ui.say(f"Danach am iPhone: in Safari https://{status.host} öffnen → Teilen → „Zum Home-Bildschirm“. Ist die Bank "
           "vorher eingerichtet, siehst du dort gleich deine echten Zahlen.")
    if reached is None:
        ui.say("Ob das iPhone Kassensturz über Tailscale erreicht, ließ sich vom Mac aus nicht prüfen. Lädt die Seite "
               "am iPhone nicht: kassensturz setup --tcp")
    return code


def _start_agent(ctx: Context, params: dict, transport: str, sandbox: bool) -> bool:
    plist = build_plist(ctx.paths, params, transport, sandbox)
    # Only now does the running Kassensturz stop: right before its new LaunchAgent is written and loaded.
    ctx.tools.agent_bootout(LABEL)
    write_agent(ctx, plist)
    if not load_agent(ctx):
        return False
    healthy = wait_for_health(ctx, transport)
    ctx.ui.say("Kassensturz läuft." if healthy else "Kassensturz ist gestartet, antwortet aber noch nicht.")
    return healthy


# ---------------------------------------------------------------------------------------------
# The Yahoo receipts fetcher (build plan §4, security model §3.24): LaunchAgent and removal.
# `kassensturz yahoo …` (kassensturz/cli_yahoo.py) drives it; setup, update and removal keep it in step.
# ---------------------------------------------------------------------------------------------


def mail_sandbox_params(paths: Paths) -> dict:
    """The -D parameters of macos/kassensturz-mail.sb: absolute, resolved, none containing the home folder.
    DATA and KEYCHAIN_FOLDER are only ever denied in that profile (the spool inside DATA is allowed after the deny);
    MAIL_SECRET is the one folder it may read besides its program and runtime."""
    python, prefix = resolved_python(paths)
    params = {
        "PROGRAM": os.path.realpath(paths.program),
        "SPOOL": os.path.join(os.path.realpath(paths.data), MAIL_SPOOL_NAME),
        "DATA": os.path.realpath(paths.data),
        "MAIL_SECRET": os.path.realpath(paths.mail_secret_dir),
        "KEYCHAIN_FOLDER": os.path.realpath(paths.keychains),
        "PYTHON": os.fspath(python),
        "PYTHON_PREFIX": os.fspath(prefix),
        "VENV_PYTHON": os.fspath(paths.venv_python),
    }
    home = Path(os.path.realpath(paths.home))
    for key, value in params.items():
        if not os.path.isabs(value) or "\n" in value or "\0" in value:
            raise SetupError(f"Ungültiger Pfad für die Sandbox des Belege-Programms ({key}).")
        if key not in ("PYTHON", "VENV_PYTHON") and _is_ancestor_or_same(Path(value), home):
            raise SetupError(f"Die Sandbox des Belege-Programms würde deinen ganzen Benutzerordner freigeben ({key}). Abgebrochen.")
    return params


def mail_argv(paths: Paths, params: dict, sandbox: bool, action: str) -> list:
    """How the fetcher is started for ``action`` (abholen | pruefen), with or without its sandbox."""
    if action not in ("abholen", "pruefen"):
        raise SetupError("Unbekannte Aktion des Belege-Programms.")
    tail = [os.fspath(paths.venv_python), "-I", "-B", "-c", MAIL_START, os.fspath(paths.program), action]
    if not sandbox:
        return tail
    head = [macos.SANDBOX_EXEC]
    for key in MAIL_PARAMS:
        head += ["-D", f"{key}={params[key]}"]
    return head + ["-f", os.fspath(paths.mail_profile)] + tail


def build_mail_plist(paths: Paths, params: dict, address: str, sandbox: bool, template: Optional[dict] = None) -> dict:
    """The fetcher's LaunchAgent as a dict: every 30 minutes, sandbox-exec first unless the owner accepted
    running the fetcher without its sandbox. The address is the only personal value in it."""
    if not MAIL_ADDRESS.fullmatch(address or ""):
        raise SetupError("Das sieht nicht nach einer E-Mail-Adresse aus.")
    values = dict(params)
    values.update({
        "PROGRAM_DIR": os.fspath(paths.program),
        "PROFILE": os.fspath(paths.mail_profile),
        "LOG": os.fspath(paths.data / "logs" / "yahoo.log"),
        "LABEL": MAIL_LABEL,
        "ADDRESS": address,
        "START": MAIL_START,
    })
    for key, value in values.items():
        if "\n" in value or "\0" in value:
            raise SetupError(f"Ungültiger Wert für {key}.")
    plist = _fill(template if template is not None else load_template(MACOS_DIR / MAIL_PLIST_TEMPLATE), values)
    args = plist.get("ProgramArguments")
    if not isinstance(args, list) or args[0] != macos.SANDBOX_EXEC or values["VENV_PYTHON"] not in args \
            or args[-1] != "abholen":
        raise SetupError("Die Vorlage für das Belege-Programm ist kaputt.")
    if not sandbox:
        plist["ProgramArguments"] = args[args.index(values["VENV_PYTHON"]):]
    return plist


def install_mail_agent(ctx: Context, address: str, sandbox: bool) -> bool:
    """Write and (re)load the fetcher's LaunchAgent. True when launchd has it."""
    paths, tools = ctx.paths, ctx.tools
    plist = build_mail_plist(paths, mail_sandbox_params(paths), address, sandbox)
    (paths.data / "logs").mkdir(mode=0o700, parents=True, exist_ok=True)
    write_agent(ctx, plist, paths.mail_plist)
    tools.agent_bootout(MAIL_LABEL)
    result = tools.agent_bootstrap(paths.mail_plist)
    if not result.ok and tools.agent_state(MAIL_LABEL).state != "loaded":
        ctx.ui.say("Der Hintergrunddienst des Belege-Programms ließ sich nicht starten. " + (result.stderr or "").strip()[:200])
        return False
    return True


def mail_agent_address(paths: Paths) -> Optional[str]:
    """The Yahoo address in the installed LaunchAgent, if there is one."""
    try:
        data = plistlib.loads(paths.mail_plist.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    env = data.get("EnvironmentVariables") if isinstance(data, dict) else None
    address = env.get("KASSENSTURZ_YAHOO_ADDRESS") if isinstance(env, dict) else None
    return address if isinstance(address, str) and MAIL_ADDRESS.fullmatch(address) else None


def mail_settings(paths: Paths) -> Optional[dict]:
    """~/.config/kassensturz/yahoo.json (written by `kassensturz yahoo einrichten`), or None."""
    try:
        with open(paths.mail_config, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("format") == "kassensturz-yahoo" else None


MAIL_SECRET_MOVED = ("E-Mail-Belege: Das App-Passwort liegt jetzt in einem eigenen Ordner, den nur das "
                     "Belege-Programm lesen kann – nicht mehr im Schlüsselbund. Gib es dafür bitte einmal neu ein: "
                     "kassensturz yahoo einrichten")


def mail_secret_missing(paths: Paths) -> bool:
    """The fetcher is set up, but its app password file is missing (an installation from before the app password
    moved out of the login keychain, security-model §3.24). The owner enters it once more; the old keychain item is
    never read for this (the fetcher has no keychain access any more)."""
    return mail_settings(paths) is not None and not mail_secret_present(paths)


def refresh_mail_agent(ctx: Context) -> None:
    """`kassensturz setup` and updates: rewrite the fetcher's LaunchAgent with the current paths (a new
    Python runtime changes them), if the fetcher is set up. Nothing happens when it is not."""
    settings = mail_settings(ctx.paths)
    address = mail_agent_address(ctx.paths)
    if settings is None or address is None:
        return
    try:
        if install_mail_agent(ctx, address, settings.get("sandbox") is not False):
            ctx.ui.say("E-Mail-Belege: Hintergrunddienst des Belege-Programms aktualisiert.")
    except SetupError as exc:
        ctx.ui.say(f"E-Mail-Belege: {exc}")
    if mail_secret_missing(ctx.paths):
        ctx.ui.say(MAIL_SECRET_MOVED)


class SecretError(Exception):
    """The fetcher's secret folder or file is not what Kassensturz made (a link, someone else's, not a folder)."""


def _secret_folder(paths: Paths) -> Path:
    """The fetcher's 0700 secret folder, made if missing. Refuses a link, a non-folder and another owner."""
    folder = paths.mail_secret_dir
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(folder)
    if S_ISLNK(info.st_mode) or not S_ISDIR(info.st_mode):
        raise SecretError("not a folder")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise SecretError("foreign owner")
    os.chmod(folder, 0o700)  # checked above: a real folder of this user, not a link
    return folder


def write_mail_secret(paths: Paths, password: str) -> bool:
    """Store the Yahoo app password for the fetcher (security-model §3.24): written atomically into a new 0600
    file (O_CREAT|O_EXCL|O_NOFOLLOW) inside the fetcher's 0700 folder, then renamed over ``app-passwort``. A link
    in place of the folder or the file is refused, never followed. Only `kassensturz yahoo einrichten` calls this;
    the fetcher alone reads the file, and the server's sandbox denies the whole folder."""
    from .cli_yahoo import APP_PASSWORD

    if not isinstance(password, str) or not APP_PASSWORD.fullmatch(password):
        return False
    try:
        folder = _secret_folder(paths)
        target = folder / MAIL_SECRET_NAME
        if os.path.islink(target) or (os.path.lexists(target) and not target.is_file()):
            raise SecretError("not a file")
        temp = folder / f".{MAIL_SECRET_NAME}-{secrets.token_hex(6)}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(temp, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (password + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, target)
    except (OSError, SecretError):
        for leftover in paths.mail_secret_dir.glob(f".{MAIL_SECRET_NAME}-*") if paths.mail_secret_dir.is_dir() else ():
            try:
                leftover.unlink()
            except OSError:
                pass
        return False
    return mail_secret_present(paths)


def mail_secret_present(paths: Paths) -> bool:
    """The app password file is there: a regular 0600 file of this user in the 0700 folder (never followed)."""
    try:
        folder = os.lstat(paths.mail_secret_dir)
        info = os.lstat(paths.mail_secret)
    except OSError:
        return False
    own = (lambda st: not hasattr(os, "getuid") or st.st_uid == os.getuid())
    return (S_ISDIR(folder.st_mode) and not S_ISLNK(folder.st_mode) and own(folder) and folder.st_mode & 0o077 == 0
            and S_ISREG(info.st_mode) and own(info) and info.st_mode & 0o077 == 0)


def remove_mail_secret_file(paths: Paths) -> str:
    """Delete the fetcher's app password file and its folder (a link is removed itself, never followed).
    deleted / absent / unknown."""
    folder = paths.mail_secret_dir
    try:
        info = os.lstat(folder)
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unknown"
    try:
        if S_ISDIR(info.st_mode) and not S_ISLNK(info.st_mode):
            shutil.rmtree(folder)
        else:
            os.unlink(folder)
    except OSError:
        return "unknown"
    return "unknown" if os.path.lexists(folder) else "deleted"


def delete_mail_secret(tools: macos.Tools, address: Optional[str] = None) -> str:
    """Delete an app password of an older installation from the login keychain (every matching item; since the
    app password lives in the fetcher's own file this only cleans up). deleted / absent / unknown."""
    deleted = False
    for _ in range(10):
        argv = [macos.SECURITY, "delete-generic-password", "-s", MAIL_SERVICE]
        if address:
            argv += ["-a", address]
        result = tools.run(argv)
        if result.ok:
            deleted = True
            continue
        if result.returncode == 44 or "could not be found" in (result.stderr or ""):
            return "deleted" if deleted else "absent"
        return "unknown"
    return "unknown"


def remove_spool(paths: Paths) -> bool:
    """Delete the spool folder (waiting receipts, status). Never follows a link. True when it is gone."""
    spool = paths.spool
    try:
        mode = os.lstat(spool).st_mode
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if S_ISDIR(mode):  # lstat: a link to a folder is not a folder here, it is removed itself
            shutil.rmtree(spool)
        else:
            spool.unlink()
    except OSError:
        return False
    return not os.path.lexists(spool)


def remove_mail(ctx: Context, *, quiet: bool = False) -> list:
    """Remove the fetcher: LaunchAgent, its app password file (and a keychain item of an older installation),
    spool folder, yahoo.json. Returns German lines; with ``quiet`` (Kassensturz is being removed) only lines
    about something that was there or failed."""
    paths, tools = ctx.paths, ctx.tools
    lines = []
    address = mail_agent_address(paths)
    tools.agent_bootout(MAIL_LABEL)
    if paths.mail_plist.exists() or paths.mail_plist.is_symlink():
        paths.mail_plist.unlink()
        lines.append("Hintergrunddienst des Belege-Programms für Yahoo entfernt.")
    secret_state = remove_mail_secret_file(paths)
    if secret_state == "deleted":
        lines.append("Das Yahoo-App-Passwort ist gelöscht.")
    elif secret_state == "unknown":
        lines.append(f"Das Yahoo-App-Passwort ließ sich nicht löschen. Lege den Ordner {paths.mail_secret_dir} von Hand "
                     "in den Papierkorb und leere ihn.")
    # An app password of an older installation in the login keychain: nothing may linger.
    state = delete_mail_secret(tools, address)
    if state == "absent" and address:
        state = delete_mail_secret(tools)
    if state == "deleted":
        lines.append("Ein älteres Yahoo-App-Passwort ist aus dem Schlüsselbund gelöscht.")
    elif state == "absent":
        if not quiet and secret_state == "absent":
            lines.append("Es lag kein App-Passwort für Yahoo auf diesem Mac.")
    else:
        lines.append(f"Ein älteres Yahoo-App-Passwort ließ sich nicht aus dem Schlüsselbund löschen. Öffne "
                     f"„Schlüsselbundverwaltung“ und lösche „{MAIL_SERVICE}“ von Hand.")
    had_spool = os.path.lexists(paths.spool)
    if not remove_spool(paths):
        lines.append(f"Der Ordner {paths.spool} ließ sich nicht löschen. Bitte von Hand in den Papierkorb legen.")
    elif had_spool:
        lines.append("Wartende Belege und der Status des Belege-Programms sind gelöscht.")
    try:
        paths.mail_config.unlink()
    except FileNotFoundError:
        pass
    return lines


# ---------------------------------------------------------------------------------------------
# Updates (build plan §1.1, security model §3.17) and rollback
# ---------------------------------------------------------------------------------------------


class UpdateError(Exception):
    pass


def _git_ok(ctx: Context, args: Sequence[str], cwd: Path, what: str, timeout: float = 120) -> str:
    result = ctx.tools.git(args, cwd=cwd, timeout=timeout)
    if not result.ok:
        detail = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or [""]
        raise UpdateError(f"{what} hat nicht geklappt. {detail[0][:200]}".strip())
    return result.stdout.strip()


REINSTALL_QUESTION = "Programm neu laden (deine Daten bleiben)?"


def git_changes(ctx: Context) -> list:
    """Paths `git status` reports as changed or new in the program folder, without Finder's own files (.DS_Store,
    ._*, Icon<CR>, .localized: Finder writes them into every folder the owner opens; they are never code)."""
    result = ctx.tools.git(["status", "--porcelain", "-z", "--untracked-files=all"], cwd=ctx.paths.program, timeout=120)
    if not result.ok:
        detail = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or [""]
        raise UpdateError(f"Die Prüfung des Programmordners hat nicht geklappt. {detail[0][:200]}".strip())
    records = (result.stdout or "").split("\0")
    changes: list = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4:
            continue
        status, path = record[:2], record[3:]
        if status[0] in "RC":
            index += 1  # -z: the original path of a rename or copy follows as its own record
        name = path.rstrip("/").rsplit("/", 1)[-1]
        # The runner reads text with universal newlines, so Finder's "Icon\r" arrives as "Icon\n".
        if not (update_scan.is_finder_file(name) or update_scan.is_finder_file(name.replace("\n", "\r"))):
            changes.append(path)
    return changes


def _program_changed(ctx: Context, state: dict, example: str) -> UpdateError:
    """Remember the refusal (install-mac.command then offers to load the installed version afresh) and explain it."""
    state["program_changed"] = now_iso()
    save_state(ctx.paths, state)
    tag = state.get("installed_tag") if update_scan.parse_version(state.get("installed_tag")) else None
    return UpdateError(
        f"Im Programmordner wurde etwas verändert ({example[:120]}). So installiere ich kein Update. Öffne "
        f"install-mac.command noch einmal und antworte bei „{REINSTALL_QUESTION}“ mit Enter (= ja): Es legt den "
        f"Programmordner in den Papierkorb und lädt {tag or 'deine installierte Version'} neu. Danach geht das Update.")


def installed_version(ctx: Context, state: dict) -> tuple:
    """(source, tag) of the installed program. Refuses a modified ("dirty") program folder."""
    paths = ctx.paths
    if (paths.program / ".git").is_dir():
        changes = git_changes(ctx)
        if changes:
            raise _program_changed(ctx, state, changes[0] + (f" und {len(changes) - 1} weitere" if len(changes) > 1 else ""))
        tag = ctx.tools.git(["describe", "--tags", "--exact-match", "HEAD"], cwd=paths.program, timeout=30)
        if not tag.ok or not update_scan.parse_version(tag.stdout.strip()):
            raise UpdateError("Die installierte Version ist keine freigegebene Version. Installiere neu mit install-mac.command.")
        return "git", tag.stdout.strip()
    if state.get("source") == "archiv" and update_scan.parse_version(state.get("installed_tag")):
        try:
            recorded = json.loads(paths.manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise UpdateError("Die Liste der installierten Dateien fehlt. Installiere neu mit install-mac.command.")
        now = program_manifest(paths.program)
        if now != recorded:
            differ = sorted(k for k in set(now) | set(recorded if isinstance(recorded, dict) else {})
                            if not isinstance(recorded, dict) or now.get(k) != recorded.get(k))
            raise _program_changed(ctx, state, differ[0] if differ else "Dateiliste")
        return "archiv", state["installed_tag"]
    raise UpdateError("Der Programmordner ist kein Git-Ordner. Ein Update entpacke ich nie über einen Ordner; "
                      "installiere neu mit install-mac.command.")


def fetch_git_tags(ctx: Context) -> list:
    paths = ctx.paths
    # Without "+" in the refspec git refuses to move a tag it already has ("would clobber existing tag").
    args = ["fetch", "--no-tags", ctx.repo_url, "refs/tags/*:refs/tags/*"]
    result = ctx.tools.git(args, cwd=paths.program, timeout=300)
    if not result.ok and re.search(r"Username|Authentication|could not read", result.stderr or "", re.I):
        result = ctx.tools.git(args, cwd=paths.program, timeout=600, interactive=True)
    if not result.ok:
        if "clobber" in (result.stderr or "") or "rejected" in (result.stderr or ""):
            raise UpdateError("Eine Version, die du schon kennst, wurde auf GitHub nachträglich verändert. Das ist "
                              "verdächtig: Ich installiere nichts. Prüfe dein GitHub-Konto.")
        raise UpdateError("Neue Versionen ließen sich nicht abrufen. Bist du mit dem Internet verbunden?")
    listing = _git_ok(ctx, ["tag", "-l", "v*"], paths.program, "Das Lesen der Versionen")
    return [t for t in listing.split() if update_scan.parse_version(t)]


def stage_git(ctx: Context, tag: str) -> Path:
    paths = ctx.paths
    if paths.staging.exists():
        shutil.rmtree(paths.staging)
    _git_ok(ctx, ["clone", "--quiet", "--no-hardlinks", "--no-checkout", os.fspath(paths.program),
                  os.fspath(paths.staging)], paths.home, "Das Vorbereiten der neuen Version", timeout=600)
    _git_ok(ctx, ["checkout", "--quiet", "--detach", f"refs/tags/{tag}"], paths.staging, "Das Auspacken der neuen Version")
    _git_ok(ctx, ["remote", "set-url", "origin", ctx.repo_url], paths.staging, "Das Einstellen der Quelle")
    expected = _git_ok(ctx, ["rev-parse", f"refs/tags/{tag}^{{commit}}"], paths.program, "Das Lesen der Version")
    actual = _git_ok(ctx, ["rev-parse", "HEAD"], paths.staging, "Das Lesen der Version")
    if expected != actual:
        raise UpdateError("Die vorbereitete Version stimmt nicht mit der abgerufenen überein. Abgebrochen.")
    return paths.staging


def fetch_archive_tags(ctx: Context, workdir: Path) -> dict:
    """{tag: commit} from GitHub's API (archive installs without git)."""
    target = workdir / "tags.json"
    result = ctx.tools.download(ctx.tags_url, target, timeout=60)
    if not result.ok:
        raise UpdateError("Neue Versionen ließen sich nicht abrufen. Bist du mit dem Internet verbunden?")
    try:
        items = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UpdateError("Die Versionsliste von GitHub ließ sich nicht lesen.")
    tags = {}
    for item in items if isinstance(items, list) else []:
        name = item.get("name") if isinstance(item, dict) else None
        sha = (item.get("commit") or {}).get("sha") if isinstance(item, dict) else None
        if update_scan.parse_version(name) and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
            tags[name] = sha
    return tags


def extract_archive(archive: Path, dest: Path, expected_commit: Optional[str]) -> str:
    """Safely unpack a GitHub tag archive into ``dest``. Checks the commit id git archive embeds
    (pax header) against the tag's commit, refuses absolute paths, ``..``, links out of the tree and
    special files. Returns the sha256 of the archive."""
    if not hasattr(tarfile, "data_filter"):
        raise UpdateError("Diese Python-Version kann Archive nicht sicher auspacken.")
    try:
        return _extract_archive(archive, dest, expected_commit)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise UpdateError(f"Das Archiv ist nicht in Ordnung ({type(exc).__name__}). Ich installiere nichts davon.") from exc


def _extract_archive(archive: Path, dest: Path, expected_commit: Optional[str]) -> str:
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with tarfile.open(archive, "r:gz") as tar:
        comment = (tar.pax_headers or {}).get("comment", "")
        if expected_commit and comment != expected_commit:
            raise UpdateError("Das heruntergeladene Archiv gehört nicht zur erwarteten Version. Abgebrochen.")
        members = tar.getmembers()
        tops = {m.name.split("/")[0] for m in members}
        if len(tops) != 1 or not members:
            raise UpdateError("Das Archiv ist nicht wie erwartet aufgebaut.")
        for member in members:
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                raise UpdateError("Das Archiv enthält gefährliche Pfade. Abgebrochen.")
            if not (member.isfile() or member.isdir() or member.issym()):
                raise UpdateError("Das Archiv enthält Spezialdateien. Abgebrochen.")
        workdir = Path(tempfile.mkdtemp(dir=dest.parent, prefix=".kassensturz-auspacken-"))
        try:
            tar.extractall(workdir, filter="data")
            top = workdir / tops.pop()
            if dest.exists():
                shutil.rmtree(dest)
            os.rename(top, dest)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    return digest


def stage_archive(ctx: Context, tag: str, commit: str, workdir: Path) -> tuple:
    archive = workdir / "kassensturz.tar.gz"
    result = ctx.tools.download(ctx.archive_url.format(tag=tag), archive)
    if not result.ok:
        raise UpdateError("Die neue Version ließ sich nicht herunterladen.")
    digest = extract_archive(archive, ctx.paths.staging, commit)
    return ctx.paths.staging, digest


def held_previous(paths: Paths) -> Path:
    """Where the version kept by the last update waits while a new one is installed."""
    return paths.home / ".Kassensturz-Programm-vorher-alt"


def swap_in(paths: Paths) -> None:
    """Old program → .Kassensturz-Programm-vorher, staged version → Kassensturz-Programm. The version kept before
    waits in held_previous() until the new one's packages are installed (drop_held or undo_swap_in)."""
    hold = held_previous(paths)
    if hold.exists():
        shutil.rmtree(hold)
    if paths.previous.exists():
        os.rename(paths.previous, hold)
    try:
        os.rename(paths.program, paths.previous)
    except OSError:
        if hold.exists():
            os.rename(hold, paths.previous)
        raise
    try:
        os.rename(paths.staging, paths.program)
    except OSError:
        os.rename(paths.previous, paths.program)
        if hold.exists():
            os.rename(hold, paths.previous)
        raise


def undo_swap_in(paths: Paths) -> None:
    """The new version's packages failed: it goes; the installed version and the one kept before come back."""
    failed = paths.home / ".Kassensturz-Programm-fehlgeschlagen"
    if failed.exists():
        shutil.rmtree(failed, ignore_errors=True)
    os.rename(paths.program, failed)
    os.rename(paths.previous, paths.program)
    hold = held_previous(paths)
    if hold.exists():
        os.rename(hold, paths.previous)
    shutil.rmtree(failed, ignore_errors=True)


def drop_held(paths: Paths) -> None:
    shutil.rmtree(held_previous(paths), ignore_errors=True)


def previous_runs(paths: Paths) -> bool:
    """A kept version that can start: its own .venv with Python (a tree whose packages failed has none)."""
    return (paths.previous / "pyproject.toml").is_file() and os.path.exists(paths.previous / ".venv" / "bin" / "python")


def swap_back(paths: Paths) -> None:
    """Exchange the program and the previous version (rollback; a second rollback goes forward again)."""
    holding = paths.home / ".Kassensturz-Programm-tausch"
    if holding.exists():
        shutil.rmtree(holding)
    os.rename(paths.program, holding)
    try:
        os.rename(paths.previous, paths.program)
    except OSError:
        os.rename(holding, paths.program)
        raise
    os.rename(holding, paths.previous)


def uv_sync(ctx: Context) -> bool:
    paths = ctx.paths
    # --quiet: no „Resolved … Installed …“ lines on the update screen; uv still prints its errors.
    result = ctx.tools.run([os.fspath(paths.uv), *UV_SYNC, "--quiet"], cwd=paths.program, timeout=1800,
                           interactive=True, env=UV_ENV)
    return result.ok


def _restart(ctx: Context, state: dict) -> bool:
    if ctx.paths.mail_plist.exists():  # the Yahoo fetcher (build plan §4) restarts with the new program too
        ctx.tools.agent_bootout(MAIL_LABEL)
        ctx.tools.agent_bootstrap(ctx.paths.mail_plist)
    if not ctx.paths.plist.exists():
        return True
    ctx.tools.agent_bootout(LABEL)
    if not ctx.tools.agent_bootstrap(ctx.paths.plist).ok and ctx.tools.agent_state(LABEL).state != "loaded":
        return False
    return wait_for_health(ctx, state.get("transport", "socket"), seconds=60)


def run_update(ctx: Context, *, version: Optional[str] = None) -> int:
    """`update-mac.command`: fetch, scan with the installed scanner, ask, install, restart, check."""
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    ui.heading("Kassensturz aktualisieren")
    if ctx.platform != "darwin":
        ui.say("Updates installierst du am Mac.")
        return 2
    state = load_state(paths)
    workdir = Path(tempfile.mkdtemp(prefix="kassensturz-update-"))
    try:
        source, current = installed_version(ctx, state)
        ui.say(f"Installiert: {current}")
        if source == "git":
            tags = fetch_git_tags(ctx)
            commits = {}
        else:
            commits = fetch_archive_tags(ctx, workdir)
            tags = list(commits)
        note_update_check(state)  # looked at GitHub: the self-check's 60-day tip starts again
        save_state(paths, state)
        if version is not None:
            if version not in tags:
                raise UpdateError(f"Die Version {version} gibt es nicht.")
            target = version
        else:
            target = update_scan.newest(t for t in tags if update_scan.is_newer(t, current))
        if target is None:
            ui.say("Du hast schon die neueste Version.")
            if paths.previous.exists():
                ui.say("Zur vorherigen Version zurück geht es mit: kassensturz update --zurueck")
            return 0
        if not update_scan.is_newer(target, current):
            raise UpdateError(f"Version {target} ist nicht neuer als {current}. Ältere Versionen installiere ich nie.")
        ui.say(f"Neue Version: {target}. Ich lade sie und lasse sie von deiner installierten Version prüfen.")
        sha256 = None
        if source == "git":
            stage = stage_git(ctx, target)
        else:
            stage, sha256 = stage_archive(ctx, target, commits[target], workdir)
        report = update_scan.scan(stage, paths.program, target, current)
        update_scan.add_installed_guard_rails(report, paths.program, stage)
        ui.say("")
        # The author's notes first, framed as foreign text; the report, the verdict and the question stay the last
        # lines, so the notes can never stand between the report and the verdict (SEC4-05). A refused update: no notes.
        notes = [] if report.refused else changes_preview(stage)
        if notes:
            ui.say(CHANGES_LEAD.format(target=target))
            for line in notes:
                if not line:
                    ui.say(CHANGES_FRAME)
                    continue
                # Every piece framed and at most 80 columns wide: the Terminal's wrapping never shows text unframed.
                for piece in wrap_columns(line):
                    ui.say(f"{CHANGES_FRAME} {piece}")
            ui.say("")
        ui.say(report.summary(verdict=False))
        if report.refused:
            shutil.rmtree(stage, ignore_errors=True)
            ui.say("Das Update ist abgelehnt. Deine installierte Version bleibt unverändert.")
            ui.say("Wenn du dieses Update nicht selbst veranlasst hast: prüfe dein GitHub-Konto.")
            return 2
        ui.say(UPDATE_VERDICT_LOOK if report.needs_attention else UPDATE_VERDICT)
        ui.say(RESIDUAL_RISK)
        if not ui.typed(f"Tippe ja, um {target} zu installieren (alles andere bricht ab): ", "ja"):
            shutil.rmtree(stage, ignore_errors=True)
            ui.say("Abgebrochen. Nichts verändert.")
            return 1
        tools.agent_bootout(LABEL)
        try:
            swap_in(paths)
        except OSError as exc:
            _restart(ctx, state)
            raise UpdateError(f"Die neue Version ließ sich nicht an ihren Platz legen ({exc.strerror or exc}). "
                              "Deine installierte Version bleibt unverändert.") from exc
        if not uv_sync(ctx):
            ui.say("Die Pakete der neuen Version ließen sich nicht installieren. Ich stelle die bisherige Version wieder her.")
            ui.say("Braucht die neue Version ein neueres Installationsprogramm, lade install-mac.command neu und öffne es.")
            undo_swap_in(paths)
            ui.say(f"Jetzt läuft wieder {current}." if _restart(ctx, state) else
                   f"{current} ist wieder an seinem Platz, antwortet aber noch nicht. Prüfe es mit kassensturz check.")
            return 1
        drop_held(paths)
        _keep_previous_record(state)
        state.update({"previous_tag": current, "installed_tag": target, "source": source,
                      "updated_to": target, "updated_at_version": now_iso()})
        state.pop("installed_sha256", None)
        if source == "git":
            state["installed_commit"] = _git_ok(ctx, ["rev-parse", "HEAD"], paths.program, "Das Lesen der Version")
        else:
            state["installed_commit"] = commits[target]
            state["installed_sha256"] = sha256
            write_private_json(paths.manifest_file, program_manifest(paths.program))
        save_state(paths, state)
        healthy = _restart(ctx, state)
        if healthy:
            wait_for_first_report(ctx)
        check = run_check(ctx) if healthy else 2
        if any(f.code == "setup_file" for f in report.findings):
            ui.say("Die Einrichtung hat sich geändert. Führe zum Übernehmen aus: kassensturz setup")
        if healthy and check in (None, 0, 1):
            ui.say(f"Fertig: Kassensturz {target} läuft. Die vorherige Version {current} bleibt für den Notfall aufbewahrt.")
            return 0
        ui.say("Mit der neuen Version stimmt etwas nicht." if healthy else "Die neue Version startet nicht.")
        if ui.confirm(f"Zurück zu {current}?", default=True):
            return _do_rollback(ctx, state)
        return 1
    except UpdateError as exc:
        ui.say(str(exc))
        return 2
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        if paths.staging.exists():
            shutil.rmtree(paths.staging, ignore_errors=True)


VERSION_KEYS = ("tag", "commit", "sha256")


def _keep_previous_record(state: dict) -> None:
    """Before an update: the installed version's tag, commit and checksum become the kept version's."""
    for key in VERSION_KEYS:
        value = state.get("installed_" + key)
        if value:
            state["previous_" + key] = value
        else:
            state.pop("previous_" + key, None)


def _swap_records(state: dict) -> None:
    """Rollback: installed and kept version exchange tag, commit and archive checksum together."""
    for key in VERSION_KEYS:
        installed, previous = state.get("installed_" + key), state.get("previous_" + key)
        for name, value in (("installed_" + key, previous), ("previous_" + key, installed)):
            if value:
                state[name] = value
            else:
                state.pop(name, None)


def _do_rollback(ctx: Context, state: dict) -> int:
    ui, paths = ctx.ui, ctx.paths
    ctx.tools.agent_bootout(LABEL)
    swap_back(paths)
    _swap_records(state)
    if state.get("source") == "archiv":
        write_private_json(paths.manifest_file, program_manifest(paths.program))
    save_state(paths, state)
    healthy = _restart(ctx, state)
    version = state.get("installed_tag") or "die vorherige Version"
    if not healthy:
        ui.say(f"Zurück auf {version}. Kassensturz antwortet aber noch nicht; schau in die Selbstprüfung: kassensturz check")
        return 1
    wait_for_first_report(ctx)
    run_check(ctx)
    ui.say(f"Jetzt läuft wieder {version}.")
    return 0


def run_rollback(ctx: Context) -> int:
    """`kassensturz update --zurueck`: back to the version kept by the last update."""
    ui, paths = ctx.ui, ctx.paths
    if ctx.platform != "darwin":
        ui.say("Das geht nur am Mac.")
        return 2
    state = load_state(paths)
    if not previous_runs(paths):
        ui.say("Es gibt keine aufbewahrte vorherige Version, die starten kann.")
        return 1
    ui.say(f"Installiert: {state.get('installed_tag') or '?'}   Aufbewahrt: {state.get('previous_tag') or '?'}")
    ui.say("Hat die neuere Version die Datenbank schon umgebaut, startet die ältere vielleicht gesperrt.")
    if not ui.typed("Tippe ja, um zur aufbewahrten Version zu wechseln: ", "ja"):
        ui.say("Abgebrochen. Nichts verändert.")
        return 1
    return _do_rollback(ctx, state)


def scan_command(ui: Any, new: Path, installed: Optional[Path], as_json: bool = False) -> int:
    """`kassensturz update-pruefen <ordner>`: only the scan, nothing is installed."""
    report = update_scan.scan(new, installed)
    if installed is not None:
        update_scan.add_installed_guard_rails(report, installed, new)
    ui.say(report.to_json() if as_json else report.summary())
    return report.exit_code


# ---------------------------------------------------------------------------------------------
# Removal (security model §4.5, last paragraph)
# ---------------------------------------------------------------------------------------------


def run_uninstall(ctx: Context) -> int:
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    ui.heading("Kassensturz von diesem Mac entfernen")
    if ctx.platform != "darwin":
        ui.say("Das geht nur am Mac.")
        return 2
    if not ui.typed("Tippe ja, um Kassensturz zu entfernen: ", "ja"):
        ui.say("Abgebrochen. Nichts verändert.")
        return 1
    state = load_state(paths)
    uv_ours = uv_from_installer(paths)  # read before ~/.config/kassensturz (with its marker) goes
    tools.agent_bootout(LABEL)
    if paths.plist.exists():
        paths.plist.unlink()
    ui.say("Hintergrunddienst entfernt.")
    host = state.get("host")
    if host:
        raw = tools.serve_raw()
        if raw.state == "ok":
            ours = any(macos.evaluate_serve_config(raw.data, host, target_for(paths, t), PORT, os.fspath(paths.socket)).ours
                       for t in ("socket", "tcp"))
            if ours:
                result = tools.serve_off()
                ui.say("Freigabe in Tailscale entfernt." if result.ok else
                       "Die Freigabe in Tailscale ließ sich nicht entfernen. Im Terminal: tailscale serve --https=443 off")
        else:
            ui.say("Ob die Freigabe in Tailscale noch besteht, ließ sich nicht prüfen. Im Terminal: tailscale serve status")
    keychain = tools.keychain_delete(ctx.user)
    ui.say(keychain.detail)
    for line in remove_mail(ctx, quiet=True):  # the Yahoo fetcher: agent, app password, spool (build plan §4)
        ui.say(line)
    if paths.wrapper.exists():
        try:
            if WRAPPER_MARKER in paths.wrapper.read_text(encoding="utf-8", errors="replace"):
                paths.wrapper.unlink()
        except OSError:
            pass
    remove_zprofile_block(paths)
    if state.get("zprofile_created") is True:
        try:
            if not paths.zprofile.read_text(encoding="utf-8").strip():
                paths.zprofile.unlink()
        except OSError:
            pass
    if paths.canary.exists():
        paths.canary.unlink()
    for folder in (paths.program, paths.previous, paths.staging, held_previous(paths)):
        if folder.exists():
            where = move_to_trash(folder, paths)
            ui.say(f"Programm in den Papierkorb gelegt: {where.name}")
    if paths.config.exists():
        shutil.rmtree(paths.config)
    ui.say(f"Deine Daten bleiben in {paths.data}, die verschlüsselten Sicherungen in {paths.backups}.")
    if paths.data.exists() and ui.typed(
            "Tippe löschen, wenn auch deine Kassensturz-Daten endgültig gelöscht werden sollen (sonst Enter): ", "löschen"):
        shutil.rmtree(paths.data)
        ui.say("Daten gelöscht.")
    if paths.backups.exists() and ui.typed(
            "Tippe löschen, wenn auch die verschlüsselten Sicherungen gelöscht werden sollen (sonst Enter): ", "löschen"):
        shutil.rmtree(paths.backups)
        ui.say("Sicherungen gelöscht.")
    # Last: the Python running this removal comes from uv's folder; nothing is imported after this.
    if uv_ours and ui.confirm("Auch das Hilfsprogramm uv und seinen Zwischenspeicher entfernen?", default=True):
        ui.say("uv und sein Zwischenspeicher sind entfernt." if remove_uv(paths) else
               "uv ließ sich nicht ganz entfernen. Lege ~/.local/share/uv und ~/.cache/uv von Hand in den Papierkorb.")
    ui.say("Fertig. In login.tailscale.com kannst du den Mac und das iPhone entfernen, wenn du sie nicht mehr brauchst. "
           "Die Enable-Banking-Application löschst du im Control Panel von Enable Banking.")
    return 0


def uv_from_installer(paths: Paths) -> bool:
    """~/.local/bin/uv is the one install-mac.command put there (its checksum matches the installer's marker)."""
    marker = paths.config / "uv.sha256"
    try:
        expected = marker.read_text(encoding="utf-8").strip()
        actual = hashlib.sha256(paths.uv.read_bytes()).hexdigest()
    except OSError:
        return False
    return bool(re.fullmatch(r"[0-9a-f]{64}", expected)) and actual == expected


def remove_uv(paths: Paths) -> bool:
    """uv, uvx, uv's Python installations (~/.local/share/uv) and its cache (~/.cache/uv). True when all are gone."""
    targets = (paths.uv, paths.bin_dir / "uvx", paths.home / ".local" / "share" / "uv", paths.home / ".cache" / "uv")
    for target in targets:
        try:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
        except OSError:
            pass
    return not any(t.exists() or t.is_symlink() for t in targets)
