"""Helpers for tests that need a password, a session or the vault (not collected by pytest)."""

from __future__ import annotations

import hashlib

from kassensturz import push, security

PASSWORD = "lang-genug-1"
ENDPOINT = "https://web.push.apple.com/abc"


def fast_scrypt(monkeypatch) -> None:
    """The real password hash takes 128 MB and most of a second; most tests are about other things."""
    monkeypatch.setattr(security, "_scrypt", lambda password, salt, n=None: hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**10, r=8, p=1, dklen=32))


def owner(db, monkeypatch, password: str = PASSWORD) -> tuple[security.Security, str]:
    """An unlocked vault and a live session: (Security, public session id)."""
    fast_scrypt(monkeypatch)
    sec = security.Security(db)
    if sec.is_set_up():
        sec.unlock(password)
    else:
        sec.set_password(password, policy=False)
    token = sec.new_session(label="Test")
    return sec, sec.session(token).id


def subscribe(db, monkeypatch, endpoint: str = ENDPOINT, label: str = "iPhone") -> security.Security:
    """A push device bound to a live session; returns the unlocked vault to send with."""
    sec, session_id = owner(db, monkeypatch)
    push.ensure_keys(db, sec)
    push.subscribe(db, {"endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}}, label, session_id=session_id)
    return sec
