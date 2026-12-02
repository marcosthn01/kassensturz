"""Reading the Yahoo app password. Only the fetcher does this (build-plan §4.2, security-model §3.24).

`kassensturz yahoo einrichten` wrote it into one file, ``app-passwort`` (0600), in the fetcher's own folder
``~/Library/Application Support/Kassensturz-Abholer`` (0700); the LaunchAgent passes that folder as
``KASSENSTURZ_MAIL_SECRET_DIR``. The fetcher's sandbox profile allows reading only this folder besides its
program and spool, and denies the login keychains and ``/usr/bin/security``; the server's profile denies this
folder. So neither process holds both the vault key and the app password.

The file is opened without following a link (``O_NOFOLLOW``, relative to the opened folder), and both the
folder and the file must belong to this user and be closed to everyone else. The password never appears in
a process list, an argument or a log.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Optional

from .imap import ADDRESS, APP_PASSWORD, MailError

SECRET_DIR_NAME = "Kassensturz-Abholer"
SECRET_NAME = "app-passwort"
MAX_BYTES = 256
ENV = "KASSENSTURZ_MAIL_SECRET_DIR"


def secret_folder() -> Path:
    """The folder from the LaunchAgent, else the default in the user's Library."""
    value = os.environ.get(ENV, "").strip()
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / "Library" / "Application Support" / SECRET_DIR_NAME


def _private(info: os.stat_result) -> bool:
    own = not hasattr(os, "getuid") or info.st_uid == os.getuid()
    return own and stat.S_IMODE(info.st_mode) & 0o077 == 0


def read_password(address: str, folder: Optional[Path] = None) -> str:
    """The app password. ``not_configured`` when it is not there, ``secret`` when the file or folder is not
    exactly what `kassensturz yahoo einrichten` made (a link, someone else's, readable by others, too long)."""
    if not ADDRESS.fullmatch(address or ""):
        raise MailError("not_configured")
    folder = Path(folder) if folder is not None else secret_folder()
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    try:
        dir_fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow | cloexec)
    except FileNotFoundError:
        raise MailError("not_configured") from None
    except OSError as exc:  # a link (ELOOP), not a folder, no permission
        raise MailError("secret") from exc
    try:
        info = os.fstat(dir_fd)
        if not stat.S_ISDIR(info.st_mode) or not _private(info):
            raise MailError("secret")
        try:
            fd = os.open(SECRET_NAME, os.O_RDONLY | nofollow | cloexec, dir_fd=dir_fd)
        except FileNotFoundError:
            raise MailError("not_configured") from None
        except OSError as exc:  # a link in place of the file
            raise MailError("secret") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not _private(info) or info.st_size > MAX_BYTES:
                raise MailError("secret")
            data = os.read(fd, MAX_BYTES + 1)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)
    try:
        password = data.decode("ascii").strip()
    except UnicodeDecodeError:
        raise MailError("secret") from None
    if not APP_PASSWORD.fullmatch(password):
        raise MailError("secret")
    return password
