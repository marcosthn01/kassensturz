"""The read-only IMAP client: the only place in Kassensturz that talks to a mail server (build-plan §4.3).

Read-only by construction:
- TLS with certificate and host name verification, only to ``imap.mail.yahoo.com:993``
  (imaplib's own default context would not verify; we always pass ours);
- the mailbox is opened with ``EXAMINE`` and the server must confirm ``[READ-ONLY]``, otherwise the
  run stops; there is no other way to open a mailbox in this package;
- ``UID SEARCH`` only with ``SINCE`` and one ``FROM`` of the sender allowlist;
- ``UID FETCH`` only for ``RFC822.SIZE`` and ``BODY.PEEK[]`` (at most 2 MB), which never marks a mail as
  read;
- every command goes through :meth:`ReadOnlyMailbox._send`, which knows exactly these commands.

tests/test_mail_guard.py (and the update scan) refuse any write command in this package.
"""

from __future__ import annotations

import imaplib
import re
import socket
import ssl
from datetime import date
from typing import Callable, Optional

HOST = "imap.mail.yahoo.com"
PORT = 993
MAILBOX = "INBOX"
TIMEOUT = 20.0  # seconds per network step; the whole run has its own limit (fetch.MAX_SECONDS)
MAX_MAIL_BYTES = 2 * 1024 * 1024
SIZE_ITEMS = "(UID RFC822.SIZE)"
BODY_ITEMS = f"(UID BODY.PEEK[]<0.{MAX_MAIL_BYTES}>)"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
SENDER = re.compile(r"[a-z0-9.-]{4,100}\Z")
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}\Z")
APP_PASSWORD = re.compile(r"[A-Za-z0-9]{12,64}\Z")
UID_SET = re.compile(r"[0-9]{1,10}(?:,[0-9]{1,10}){0,199}\Z")
# What _send lets through: (command, sub-command or None).
ALLOWED = {("EXAMINE", None), ("UID", "SEARCH"), ("UID", "FETCH")}
ALLOWED_FETCH_ITEMS = (SIZE_ITEMS, BODY_ITEMS)


class MailError(Exception):
    """A run stopped. ``code`` is one of the fixed status codes of :mod:`kassensturz_mail.fetch`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def ca_file() -> Optional[str]:
    """The certificate bundle the server uses too (certifi from the program's own packages), if present."""
    try:
        import certifi  # in the program's .venv; pinned in uv.lock

        return certifi.where()
    except ImportError:
        return None


def tls_context(cafile: Optional[str] = None) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=cafile if cafile is not None else ca_file())
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def imap_date(day: date) -> str:
    return f"{day.day:02d}-{MONTHS[day.month - 1]}-{day.year:04d}"


def network_code(exc: BaseException) -> str:
    if isinstance(exc, (ssl.SSLCertVerificationError, ssl.CertificateError)):
        return "tls"
    if isinstance(exc, ssl.SSLError):
        return "tls"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    return "network"


class ReadOnlyMailbox:
    """One connection to the Yahoo mailbox, opened read-only. Use :meth:`open`, then the read methods,
    then :meth:`close`. ``factory`` is ``imaplib.IMAP4_SSL`` (tests pass a fake with the same API)."""

    def __init__(self, factory: Callable = imaplib.IMAP4_SSL, *, context: Optional[ssl.SSLContext] = None,
                 timeout: float = TIMEOUT):
        self.factory = factory
        self.context = context
        self.timeout = timeout
        self.uidvalidity: Optional[int] = None
        self._conn = None

    # -- the only way commands leave this program ------------------------------------------

    def _send(self, command: str, *args: str):
        sub = args[0] if command == "UID" and args else None
        if (command, sub) not in ALLOWED:
            raise MailError("internal")
        conn = self._conn
        if conn is None:
            raise MailError("internal")
        try:
            if command == "EXAMINE":
                return conn._simple_command("EXAMINE", *args)
            if sub == "SEARCH":
                return conn.uid("SEARCH", *args[1:])
            message_set, items = args[1:]
            if items not in ALLOWED_FETCH_ITEMS or not UID_SET.fullmatch(message_set):
                raise MailError("internal")
            return conn.uid("FETCH", message_set, items)
        except MailError:
            raise
        except imaplib.IMAP4.abort as exc:
            raise MailError("server") from exc
        except imaplib.IMAP4.error as exc:
            raise MailError("server") from exc
        except (OSError, ssl.SSLError) as exc:
            raise MailError(network_code(exc)) from exc

    # -- steps ------------------------------------------------------------------------------

    def open(self, address: str, password: str) -> None:
        if not ADDRESS.fullmatch(address or "") or not APP_PASSWORD.fullmatch(password or ""):
            raise MailError("not_configured")
        context = self.context or tls_context()
        try:
            self._conn = self.factory(HOST, PORT, ssl_context=context, timeout=self.timeout)
        except (OSError, ssl.SSLError) as exc:
            raise MailError(network_code(exc)) from exc
        except imaplib.IMAP4.error as exc:
            raise MailError("server") from exc
        try:
            self._conn.login(address, password)
        except imaplib.IMAP4.abort as exc:
            raise MailError("server") from exc
        except imaplib.IMAP4.error as exc:
            raise MailError("login_failed") from exc
        except (OSError, ssl.SSLError) as exc:
            raise MailError(network_code(exc)) from exc
        self._examine()

    def _examine(self) -> None:
        conn = self._conn
        conn.is_readonly = True  # imaplib then refuses to go on if the box were not read-only
        conn.untagged_responses = {}
        typ, _data = self._send("EXAMINE", MAILBOX)
        if typ != "OK":
            raise MailError("server")
        responses = conn.untagged_responses
        if "READ-ONLY" not in responses:
            raise MailError("not_read_only")
        try:
            raw = responses.get("UIDVALIDITY", [None])[-1]
            self.uidvalidity = int(raw.decode("ascii") if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError, IndexError, AttributeError):
            self.uidvalidity = None
        # imaplib allows UID commands only once it has opened a box itself; we opened it with EXAMINE.
        conn.state = "SELECTED"

    def search(self, since: date, sender: str) -> list:
        """UIDs of mails since ``since`` whose From header contains ``sender`` (a listed domain)."""
        if not SENDER.fullmatch(sender):
            raise MailError("senders")
        typ, data = self._send("UID", "SEARCH", "SINCE", imap_date(since), "FROM", f'"{sender}"')
        if typ != "OK":
            raise MailError("server")
        numbers: set = set()
        for item in data or []:
            if isinstance(item, bytes):
                numbers.update(int(n) for n in item.split() if n.isdigit() and len(n) <= 10)
        return sorted(numbers)

    def sizes(self, uids: list) -> dict:
        """{uid: size in bytes} for the given UIDs (at most 200 at once)."""
        if not uids:
            return {}
        typ, data = self._send("UID", "FETCH", ",".join(str(int(u)) for u in uids[:200]), SIZE_ITEMS)
        if typ != "OK":
            raise MailError("server")
        out = {}
        for item in data or []:
            line = item[0] if isinstance(item, tuple) else item
            if not isinstance(line, bytes):
                continue
            uid = re.search(rb"\bUID (\d{1,10})\b", line)
            size = re.search(rb"\bRFC822\.SIZE (\d{1,12})\b", line)
            if uid and size:
                out[int(uid.group(1))] = int(size.group(1))
        return out

    def body(self, uid: int) -> Optional[bytes]:
        """The raw mail (at most 2 MB), read without marking it as read; None when the server sent none."""
        typ, data = self._send("UID", "FETCH", str(int(uid)), BODY_ITEMS)
        if typ != "OK":
            raise MailError("server")
        literals = [item for item in data or [] if isinstance(item, tuple) and len(item) == 2
                    and isinstance(item[0], bytes) and isinstance(item[1], bytes)]
        for header, payload in literals:
            if re.search(rb"\bUID %d\b" % int(uid), header):
                return payload[:MAX_MAIL_BYTES]
        if len(literals) == 1:
            return literals[0][1][:MAX_MAIL_BYTES]
        return None

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:  # noqa: BLE001 - leaving anyway
            pass
