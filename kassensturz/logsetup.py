"""Logging with redaction (security-model §3.14).

- ``data_dir/logs/kassensturz.log``, rotating 1 MB × 3, mode 0600, level WARNING, plus stderr (which
  launchd writes to ``logs/launchd.log``).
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
          stream: Optional[TextIO] = None) -> list[logging.Handler]:
    """Install the handlers (file when `data_dir` is given, and stderr). Idempotent: a second call
    replaces the handlers of the first."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            handler.close()
    formatter = logging.Formatter(FORMAT)
    handlers: list[logging.Handler] = []
    if data_dir is not None:
        folder = Path(data_dir) / "logs"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        handlers.append(PrivateRotatingFileHandler(folder / LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                   encoding="utf-8"))
    handlers.append(logging.StreamHandler(stream if stream is not None else sys.stderr))
    for handler in handlers:
        handler.setLevel(level)
        handler.setFormatter(formatter)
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
