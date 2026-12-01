"""Reading the Yahoo app password from the login keychain. Only the fetcher does this (build-plan §4.2).

`kassensturz yahoo einrichten` stored it (service ``kassensturz-yahoo``, account = the Yahoo address)
through ``/usr/bin/security -i`` with the password on stdin. Here ``security find-generic-password … -w``
prints it to a pipe of this process; it never appears in a process list, a file or a log.
"""

from __future__ import annotations

import subprocess
from typing import Callable

from .imap import ADDRESS, APP_PASSWORD, MailError

SECURITY = "/usr/bin/security"
SERVICE = "kassensturz-yahoo"
NOT_FOUND = 44  # security's exit code for "The specified item could not be found in the keychain."


def read_password(address: str, run: Callable = subprocess.run) -> str:
    if not ADDRESS.fullmatch(address or ""):
        raise MailError("not_configured")
    try:
        result = run([SECURITY, "find-generic-password", "-s", SERVICE, "-a", address, "-w"],
                     stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                     env={"PATH": "/usr/bin:/bin"}, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MailError("keychain") from exc
    if result.returncode == NOT_FOUND:
        raise MailError("not_configured")
    password = (result.stdout or "").strip()
    if result.returncode != 0 or not APP_PASSWORD.fullmatch(password):
        raise MailError("keychain")
    return password
