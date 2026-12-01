"""The spool folder ~/Kassensturz-Daten/mail-spool/: the only place the fetcher may write (build-plan §4.4).

- one JSON file per receipt, ``beleg-<32 hex>.json``, mode 0600, written atomically (a private temporary
  file in the same folder, fsync, rename); raw mails are never written anywhere;
- ``status.json``: last run, result code and counts, never mail text (kassensturz/mail_import.py reads it);
- ``state.json``: where the next run continues (UIDVALIDITY, last UID, the SINCE date).

The folder must be a real folder of this user (no link), mode 0700; otherwise nothing is written. The
server imports receipt files and deletes them; while it cannot (blocked mode), at most ``MAX_PENDING``
files wait here and the fetcher pauses.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import time
from pathlib import Path
from typing import Any, Optional

SPOOL_NAME = "mail-spool"
RECEIPT_NAME = re.compile(r"beleg-[0-9a-f]{32}\.json\Z")
TMP_PREFIX = ".tmp-"
STATUS_NAME = "status.json"
STATE_NAME = "state.json"
MAX_JSON = 16 * 1024
MAX_PENDING = 500
STALE_TMP_SECONDS = 3600


class SpoolError(Exception):
    """The folder is not safe to write to (a link, someone else's, not a folder)."""


def default_spool() -> Path:
    return Path.home() / "Kassensturz-Daten" / SPOOL_NAME


def _own(info: os.stat_result) -> bool:
    return not hasattr(os, "getuid") or info.st_uid == os.getuid()


def prepare(spool: Path) -> None:
    """Create the folder (0700) if needed and make sure it is our own real folder."""
    spool = Path(spool)
    try:
        os.mkdir(spool, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise SpoolError("mkdir") from exc
    try:
        info = os.lstat(spool)
    except OSError as exc:
        raise SpoolError("lstat") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or not _own(info):
        raise SpoolError("unsafe")
    if stat.S_IMODE(info.st_mode) != 0o700:
        try:
            os.chmod(spool, 0o700)
        except OSError as exc:
            raise SpoolError("chmod") from exc


def pending(spool: Path) -> int:
    try:
        with os.scandir(spool) as entries:
            return sum(1 for entry in entries if RECEIPT_NAME.fullmatch(entry.name))
    except OSError:
        return 0


def remove_stale_tmp(spool: Path, now: Optional[float] = None) -> None:
    """Leftovers of a run that was stopped while writing (its own hard time limit)."""
    now = time.time() if now is None else now
    try:
        with os.scandir(spool) as entries:
            for entry in entries:
                if entry.name.startswith(TMP_PREFIX):
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if now - info.st_mtime > STALE_TMP_SECONDS or stat.S_ISLNK(info.st_mode):
                            os.unlink(entry.path)
                    except OSError:
                        continue
    except OSError:
        return


def write_json(spool: Path, name: str, data: Any) -> None:
    """Atomically (re)place ``name`` with ``data`` as JSON, mode 0600. Never follows a link."""
    if "/" in name or name.startswith("."):
        raise SpoolError("name")
    payload = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(payload) > MAX_JSON:
        raise SpoolError("size")
    spool = Path(spool)
    tmp = spool / f"{TMP_PREFIX}{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, spool / name)  # a rename: replaces a link itself, never writes through it
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(spool, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def write_receipt(spool: Path, data: dict) -> bool:
    """Write one receipt. False when a file for this receipt is still waiting (nothing written)."""
    name = f"beleg-{data['id']}.json"
    if not RECEIPT_NAME.fullmatch(name):
        raise SpoolError("name")
    if os.path.lexists(Path(spool) / name):
        return False
    write_json(spool, name, data)
    return True


def read_json(spool: Path, name: str) -> Optional[dict]:
    """A small JSON object from the folder; None for a missing, linked, oversized or broken file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(Path(spool) / name, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON:
            return None
        data = os.read(fd, MAX_JSON + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None
