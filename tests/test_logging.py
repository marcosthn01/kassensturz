"""Logging with redaction on every handler (security-model §3.14)."""

from __future__ import annotations

import io
import logging
import os
import secrets
import stat
import sys
import threading
import warnings

import pytest
from cryptography.fernet import Fernet

from kassensturz import logsetup
from kassensturz.logsetup import redact

IBAN = "DE89370400440532013000"


@pytest.fixture
def logs(tmp_path):
    """The real setup, writing to tmp_path and a captured stderr; everything restored afterwards."""
    root = logging.getLogger()
    saved = (root.handlers[:], root.level, sys.excepthook, threading.excepthook)
    access = logging.getLogger("uvicorn.access")
    access_state = (access.disabled, access.propagate)
    stream = io.StringIO()
    handlers = logsetup.setup(tmp_path, stream=stream)
    yield tmp_path / "logs" / "kassensturz.log", stream, handlers
    for handler in handlers:
        root.removeHandler(handler)
        handler.close()
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    sys.excepthook, threading.excepthook = saved[2], saved[3]
    access.disabled, access.propagate = access_state
    logging.captureWarnings(False)


def flush(handlers):
    for handler in handlers:
        handler.flush()


def test_child_loggers_and_uvicorn_are_redacted_in_file_and_stderr(logs):
    path, stream, handlers = logs
    logging.getLogger("kassensturz.sync").warning("Abruf für %s fehlgeschlagen", IBAN)
    logging.getLogger("uvicorn.error").error("Fehler bei Konto %s", IBAN)
    logging.getLogger("kassensturz.sync").info("info wird nicht geschrieben %s", IBAN)  # level WARNING
    flush(handlers)
    for text in (path.read_text(encoding="utf-8"), stream.getvalue()):
        assert IBAN not in text and "DE…3000" in text
        assert "kassensturz.sync" in text and "uvicorn.error" in text
        assert "info wird nicht" not in text


def test_tracebacks_are_redacted_too(logs):
    path, stream, handlers = logs
    token = secrets.token_urlsafe(32)
    try:
        raise ValueError(f"Antwort mit {IBAN} und Token {token}")
    except ValueError:
        logging.getLogger("kassensturz.jobs").exception("Vorgang fehlgeschlagen")
    flush(handlers)
    for text in (path.read_text(encoding="utf-8"), stream.getvalue()):
        assert "Traceback" in text and "ValueError" in text
        assert IBAN not in text and token not in text and "[entfernt]" in text


def test_the_log_file_is_private_and_rotates(logs):
    path, _stream, handlers = logs
    logging.getLogger("kassensturz").warning("x")
    flush(handlers)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    file_handler = next(h for h in handlers if isinstance(h, logsetup.PrivateRotatingFileHandler))
    assert file_handler.maxBytes == 1_000_000 and file_handler.backupCount == 3
    file_handler.doRollover()
    assert stat.S_IMODE(os.stat(f"{path}.1").st_mode) == 0o600
    assert all(any(isinstance(f, logsetup.RedactingFilter) for f in h.filters) for h in handlers)
    assert logging.getLogger().level == logging.WARNING


def test_uncaught_errors_and_warnings_go_through_logging(logs):
    path, stream, handlers = logs
    assert sys.excepthook is logsetup._excepthook and threading.excepthook is logsetup._thread_excepthook
    try:
        raise RuntimeError(f"Absturz bei {IBAN}")
    except RuntimeError:
        logsetup._excepthook(*sys.exc_info())
    try:
        raise RuntimeError(f"Thread {IBAN}")
    except RuntimeError:
        exc_type, exc, tb = sys.exc_info()
        logsetup._thread_excepthook(threading.ExceptHookArgs((exc_type, exc, tb, threading.current_thread())))
    # pytest manages warnings per test phase, so the capture is switched on here again for the check.
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        logging.captureWarnings(True)
        warnings.warn(f"Warnung {IBAN}", UserWarning)
        logging.captureWarnings(False)
    flush(handlers)
    text = stream.getvalue()
    assert "Absturz bei DE…3000" in text and "Thread DE…3000" in text and "Warnung DE…3000" in text
    assert "im Hintergrund" in text
    assert IBAN not in text and IBAN not in path.read_text(encoding="utf-8")


def test_setup_routes_warnings_and_uncaught_errors(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(logging, "captureWarnings", lambda on: calls.append(on))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    handlers = logsetup.setup(tmp_path, stream=io.StringIO())
    try:
        assert calls == [True]
        assert sys.excepthook is logsetup._excepthook and threading.excepthook is logsetup._thread_excepthook
        assert logging.getLogger("uvicorn.error").propagate and not logging.getLogger("uvicorn.error").handlers
    finally:
        for handler in handlers:
            logging.getLogger().removeHandler(handler)
            handler.close()


def test_there_is_no_access_log(logs):
    _path, stream, handlers = logs
    logging.getLogger("uvicorn.access").warning('127.0.0.1 - "POST /api/hooks/wallet/geheim HTTP/1.1" 200')
    flush(handlers)
    assert "hooks" not in stream.getvalue()


def test_setup_is_idempotent(logs, tmp_path):
    path, _stream, handlers = logs
    second = logsetup.setup(tmp_path, stream=io.StringIO())
    marked = [h for h in logging.getLogger().handlers if getattr(h, logsetup._MARK, False)]
    assert len(marked) == 2 and all(h in second for h in marked)
    for handler in second:
        logging.getLogger().removeHandler(handler)
        handler.close()


@pytest.mark.parametrize("text, gone, kept", [
    ("Konto DE89 3704 0044 0532 0130 00 abgerufen", "3704 0044", "DE…3000"),
    ("POST /api/hooks/wallet/AbCdEf123456_-xyz fehlgeschlagen", "AbCdEf123456", "/api/hooks/wallet/…"),
    ("an https://web.push.apple.com/QGF1aB2c3d4e5f6/abc gesendet", "QGF1aB2c3d4e5f6", "https://web.push.apple.com/…"),
    ("an https://wns2-par02p.notify.windows.com/w/?token=AAAA gesendet", "token=AAAA", "notify.windows.com/…"),
    ("GET /accounts/3fa85f64-5717-4562-b3fc-2c963f66afa6/transactions", "3fa85f64", "/accounts/…/transactions"),
    ("transactions?continuation_key=abc123&date_from=2026-01-01", "abc123", "continuation_key=…"),
    ("DELETE /sessions/0a1b2c3d-4e5f ok", "0a1b2c3d", "/sessions/…"),
    ("Authorization: Bearer eyJhbGciOi.eyJzdWIi.c2ln", "eyJhbGciOi", "Bearer [entfernt]"),
    ("Cookie: ks_session=abcdef; theme=dark", "abcdef", "Cookie: [entfernt]"),
    ("Set-Cookie: __Host-ks_session=abcdef; Path=/", "abcdef", "[entfernt]"),
    ("__Host-ks_session=abcdefgh", "abcdefgh", "__Host-ks_session=[entfernt]"),
    ('{"password": "mein geheimes passwort"}', "geheimes", '"password": [entfernt]'),
    ("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----", "MIIEvQ", "[entfernt]"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEvQIBADANBgkqhk abgeschnitten", "MIIEvQ", "[entfernt]"),
    ("Callback ?state=Zm9vYmFyYmF6&code=abc", "Zm9vYmFyYmF6", "state=…"),
])
def test_redaction_rules(text, gone, kept):
    out = redact(text)
    assert gone not in out and kept in out
    assert redact(out) == out  # idempotent


def test_long_secrets_go_but_words_and_code_stay():
    token, key, hexed = secrets.token_urlsafe(32), Fernet.generate_key().decode(), secrets.token_hex(16)
    out = redact(f"token {token} key {key} id {hexed}")
    assert token not in out and key not in out and hexed not in out and out.count("[entfernt]") == 3
    readable = ('File "/x/site-packages/starlette/middleware/base.py", line 3, in complete_authorization\n'
                "RequestValidationError: Kontoinformationsdienst im Control Panel von Enable Banking (Code 44)")
    assert redact(readable) == readable
