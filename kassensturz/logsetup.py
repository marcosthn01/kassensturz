"""Logging with redaction (security-model §3.14).

- ``data_dir/logs/kassensturz.log``, rotating 1 MB × 3, mode 0600, level WARNING, plus stderr (which
  launchd writes to ``logs/launchd.log``). The Terminal commands use the same redacting handlers
  (``setup_terminal``): their own ``logs/terminal.log`` and the plain message on the owner's Terminal.
  The owner's Terminal never shows a traceback or a stack (``TerminalFormatter``: the message and, for an
  exception, only its type); the full traceback stays in the log file. A record logged with
  ``extra={FILE_ONLY: True}`` goes only to the file (for problems the command already says in its own words).
- The redaction filter sits on **every handler**, not on the root logger: a filter on a logger is
  skipped for records that child loggers such as ``kassensturz.sync`` propagate up. uvicorn runs with
  ``log_config=None`` so its loggers propagate into these handlers; there is no access log.
- ``sys.excepthook`` and ``threading.excepthook`` log through ``logging``; warnings are captured.
- Redacted: IBANs → ``DE…1234``; everything after ``/api/hooks/wallet/``; push endpoints → host only;
  Enable Banking account uids, session ids and continuation keys in URLs; ``Bearer`` tokens; cookie
  values; password and token fields; PEM blocks; and any run of 20 or more base64url characters that
  does not look like a word or an identifier → ``[entfernt]``. Tracebacks are redacted the same way.
- Request bodies are never logged (no code does), and job tracebacks go only here, never to the API.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import stat
import sys
import threading
from pathlib import Path
from typing import Any, Optional, TextIO

LOG_FILE = "kassensturz.log"
MAX_BYTES = 1_000_000
BACKUPS = 3
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
REMOVED = "[entfernt]"
_MARK = "_kassensturz_handler"
# extra={FILE_ONLY: True}: the record goes to the log file only, never to the owner's Terminal.
FILE_ONLY = "kassensturz_file_only"

_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]{1,64}-----[\s\S]*?(?:-----END [A-Z0-9 ]{1,64}-----|\Z)")
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_COOKIE_HEADER = re.compile(r"(?i)\b(set-cookie|cookie)(\s*[:=]\s*)[^\r\n]*")
_SESSION_COOKIE = re.compile(r"(?i)\b((?:__Host-)?ks_session)=[^;\s,\"']*")
_SECRET_FIELD = re.compile(
    r"(?i)([\"']?\b(?:password|passwort|token|secret|private_key|auth_state|code|app_id|session_id)\b[\"']?"
    r"\s*[:=]\s*)(\[entfernt\]|\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)")
_WALLET = re.compile(r"(/api/hooks/wallet/)[^\s\"'<>]*")
_PUSH_URL = re.compile(
    r"(?i)\bhttps?://(web\.push\.apple\.com|fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|"
    r"[a-z0-9.-]+\.notify\.windows\.com)(?::\d+)?(?:/[^\s\"'<>]*)?")
_EB_PATH = re.compile(r"(/(?:accounts|sessions)/)[^/\s\"'?#<>]+")
_QUERY_SECRET = re.compile(r"(?i)([?&](?:continuation_key|state|code|session_id|account_id|token)=)[^&\s\"'#<>]*")
_IBAN = re.compile(r"\b([A-Z]{2})\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_RUN = re.compile(r"[A-Za-z0-9_-]{20,}={0,2}")
# Long runs that are ordinary words or code identifiers stay readable (tracebacks, German compounds).
_WORDY = re.compile(r"_*[A-Za-z]?[a-z]+[0-9]{0,4}(?:[-_]+[A-Za-z]?[a-z]+[0-9]{0,4})*_*")
_CAMEL = re.compile(r"_*(?:[A-Z]{0,3}[A-Z][a-z]{2,}[0-9]{0,4})+_*")


def _mask_iban(match: re.Match) -> str:
    compact = match.group(0).replace(" ", "")
    return f"{match.group(1)}…{compact[-4:]}"


def _run(match: re.Match) -> str:
    text = match.group(0).rstrip("=")
    if _WORDY.fullmatch(text) or _CAMEL.fullmatch(text):
        return match.group(0)
    return REMOVED


def redact(text: Any) -> str:
    """The text with everything secret or identifying replaced. Safe to call twice."""
    if not isinstance(text, str):
        text = str(text)
    text = _PEM.sub(REMOVED, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REMOVED}", text)
    text = _COOKIE_HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}{REMOVED}", text)
    text = _SESSION_COOKIE.sub(lambda m: f"{m.group(1)}={REMOVED}", text)
    text = _WALLET.sub(r"\1…", text)
    text = _PUSH_URL.sub(lambda m: f"https://{m.group(1)}/…", text)
    text = _EB_PATH.sub(r"\1…", text)
    text = _QUERY_SECRET.sub(r"\1…", text)
    text = _SECRET_FIELD.sub(lambda m: m.group(1) + (REMOVED if m.group(2) != REMOVED else m.group(2)), text)
    text = _IBAN.sub(_mask_iban, text)
    return _RUN.sub(_run, text)


class RedactingFilter(logging.Filter):
    """Rewrites a record in place: message (with its arguments), traceback and stack are redacted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_kassensturz_redacted", False):
            return True
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a broken format string must not lose the record
            message = f"{record.msg!r} {record.args!r}"
        record.msg = redact(message)
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        record._kassensturz_redacted = True
        return True


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Rotating file handler whose files are always 0600."""

    def _open(self):
        stream = super()._open()
        try:
            os.chmod(self.baseFilename, 0o600)
        except OSError:
            pass
        return stream

    def doRollover(self) -> None:
        super().doRollover()
        for index in range(1, self.backupCount + 1):
            try:
                os.chmod(f"{self.baseFilename}.{index}", 0o600)
            except OSError:
                pass


class TerminalFormatter(logging.Formatter):
    """The owner's Terminal: the plain message, never a traceback or a stack (they stay in the log file). For an
    exception only its type is added, e.g. „Abruf fehlgeschlagen (NetError)“."""

    def format(self, record: logging.LogRecord) -> str:
        record.message = record.getMessage()
        text = self.formatMessage(record)
        exc_type = record.exc_info[0] if isinstance(record.exc_info, tuple) and record.exc_info else None
        if exc_type is not None:
            text += f" ({exc_type.__name__})"
        return text


class TerminalOnlyFilter(logging.Filter):
    """Keeps records marked ``FILE_ONLY`` out of the owner's Terminal."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not getattr(record, FILE_ONLY, False)


def _excepthook(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    logging.getLogger("kassensturz").critical("Unbehandelter Fehler", exc_info=(exc_type, exc, tb))


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else "?"
    logging.getLogger("kassensturz").error("Unbehandelter Fehler im Hintergrund (%s)", name,
                                           exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def setup(data_dir: Optional[Path | str] = None, *, level: int = logging.WARNING,
          stream: Optional[TextIO] = None, log_file: str = LOG_FILE, stream_format: str = FORMAT,
          terminal: bool = False) -> list[logging.Handler]:
    """Install the handlers (file when `data_dir` is given, and stderr). Idempotent: a second call
    replaces the handlers of the first. With ``terminal`` the stream is the owner's Terminal: no tracebacks
    (``TerminalFormatter``) and no ``FILE_ONLY`` records there."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            handler.close()
    handlers: list[logging.Handler] = []
    if data_dir is not None:
        folder = Path(data_dir) / "logs"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        file_handler = PrivateRotatingFileHandler(folder / log_file, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                  encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(FORMAT))
        handlers.append(file_handler)
    stream_handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    stream_handler.setFormatter(TerminalFormatter(stream_format) if terminal else logging.Formatter(stream_format))
    if terminal:
        stream_handler.addFilter(TerminalOnlyFilter())
    handlers.append(stream_handler)
    for handler in handlers:
        handler.setLevel(level)
        handler.addFilter(RedactingFilter())
        setattr(handler, _MARK, True)
        root.addHandler(handler)
    root.setLevel(level)
    # uvicorn's loggers bring no handlers of their own (log_config=None) and propagate to ours.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        logger.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True  # no access log: URLs carry ids and the hook link
    logging.captureWarnings(True)
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    return handlers


TERMINAL_LOG_FILE = "terminal.log"
TERMINAL_FORMAT = "%(message)s"


def _own_folder(path: Path) -> bool:
    """An existing, real folder of this user (never a link): only then may a Terminal command write into it."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and (not hasattr(os, "getuid") or info.st_uid == os.getuid())


def setup_terminal(data_dir: Optional[Path | str] = None, *, stream: Optional[TextIO] = None) -> list[logging.Handler]:
    """The Terminal commands (everything but `serve`, security-model §3.14): the same redacting handlers.

    The owner's Terminal gets the plain (redacted) message; the file `logs/terminal.log` (rotating, 0600, next
    to the server's own log, so two processes never rotate the same file) only when the data folder already
    exists as the owner's own folder: a command never creates it and never writes through a link. Called only
    from the real program entry (`kassensturz.__main__.entry`, `kassensturz.cli_setup.entry`), never inside a
    test process, because it replaces the global hooks of the interpreter."""
    folder = Path(data_dir) if data_dir is not None and _own_folder(Path(data_dir)) else None
    if folder is not None and (folder / "logs").exists() and not _own_folder(folder / "logs"):
        folder = None
    return setup(folder, stream=stream, log_file=TERMINAL_LOG_FILE, stream_format=TERMINAL_FORMAT, terminal=True)
