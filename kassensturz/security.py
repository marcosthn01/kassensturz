"""Password login, session cookies and the encrypted vault for connector credentials.

The vault key is random. It is stored only in wrapped form, encrypted with a key derived from
the app password, and lives in memory while the server runs and somebody has logged in since
the last start. Without the password, bank credentials in the database file are unreadable.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

from .db import Database

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SESSION_TTL = 30 * 24 * 3600
MIN_PASSWORD_LENGTH = 8


class AuthError(Exception):
    pass


class VaultLocked(Exception):
    pass


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=128 * 1024 * 1024, dklen=32
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


class Security:
    """Login sessions survive restarts (stored as hashes); the vault key only lives in memory,
    unless the user switched on automatic unlocking (then it sits in a private key file)."""

    def __init__(self, db: Database, keyfile: Optional[Path] = None):
        self.db = db
        self.keyfile = keyfile
        self._vault_key: Optional[bytes] = None
        self._lock = threading.Lock()
        self._failures = 0
        self._blocked_until = 0.0
        if keyfile is not None and keyfile.exists():
            try:
                key = keyfile.read_bytes().strip()
                Fernet(key)
                self._vault_key = key
            except (OSError, ValueError):
                self._vault_key = None

    # -- setup and login ---------------------------------------------------------------------

    def is_set_up(self) -> bool:
        return self.db.get_setting("auth") is not None

    def set_up(self, password: str) -> str:
        if self.is_set_up():
            raise AuthError("Es ist bereits ein Passwort gesetzt.")
        self._check_password_strength(password)
        vault_key = Fernet.generate_key()
        self._store_password(password, vault_key)
        self._vault_key = vault_key
        if self.db.get_setting("vault_check") is None:
            self.db.set_setting("vault_check", True)
        return self._new_session()

    def login(self, password: str) -> str:
        auth = self.db.get_setting("auth")
        if auth is None:
            raise AuthError("Noch kein Passwort gesetzt.")
        with self._lock:
            wait = self._blocked_until - time.time()
            if wait > 0:
                raise AuthError(f"Zu viele Fehlversuche. Bitte {int(wait) + 1} Sekunden warten.")
        digest = _scrypt(password, _unb64(auth["salt"]))
        if not hmac.compare_digest(digest, _unb64(auth["hash"])):
            with self._lock:
                self._failures += 1
                if self._failures >= 5:
                    self._blocked_until = time.time() + min(30 * 2 ** (self._failures - 5), 900)
            raise AuthError("Falsches Passwort.")
        with self._lock:
            self._failures = 0
        self._vault_key = self._unwrap_vault_key(password)
        self._write_keyfile()
        return self._new_session()

    def change_password(self, old: str, new: str) -> None:
        auth = self.db.get_setting("auth")
        if auth is None or not hmac.compare_digest(_scrypt(old, _unb64(auth["salt"])), _unb64(auth["hash"])):
            raise AuthError("Das alte Passwort stimmt nicht.")
        self._check_password_strength(new)
        vault_key = self._unwrap_vault_key(old)
        self._store_password(new, vault_key)
        self._vault_key = vault_key

    def logout(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            sessions = self.db.get_setting("sessions", {}) or {}
            sessions.pop(_hash(token), None)
            self.db.set_setting("sessions", sessions)

    def check_session(self, token: Optional[str]) -> bool:
        if not token:
            return False
        with self._lock:
            sessions = self.db.get_setting("sessions", {}) or {}
            key = _hash(token)
            expires = sessions.get(key)
            if expires is None:
                return False
            now = time.time()
            if expires < now:
                sessions.pop(key, None)
                self.db.set_setting("sessions", sessions)
                return False
            if expires - now < SESSION_TTL - 3600:
                sessions[key] = now + SESSION_TTL
                self.db.set_setting("sessions", sessions)
            return True

    # -- automatic unlocking ----------------------------------------------------------------

    @property
    def auto_unlock(self) -> bool:
        return bool(self.db.get_setting("auto_unlock", False))

    def set_auto_unlock(self, enabled: bool) -> None:
        self.db.set_setting("auto_unlock", bool(enabled))
        if enabled:
            self._write_keyfile()
        elif self.keyfile is not None and self.keyfile.exists():
            self.keyfile.unlink()

    def _write_keyfile(self) -> None:
        if self.keyfile is None or self._vault_key is None or not self.auto_unlock:
            return
        self.keyfile.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.keyfile), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(self._vault_key)

    def reset(self) -> None:
        """Forget the password. Stored bank credentials become useless and are deleted."""
        with self.db.transaction():
            self.db.execute("DELETE FROM settings WHERE key IN ('auth', 'vault', 'sessions')")
            self.db.execute("UPDATE connections SET secrets=NULL, state=NULL, status='new'")
        self._vault_key = None
        if self.keyfile is not None and self.keyfile.exists():
            self.keyfile.unlink()

    # -- vault -------------------------------------------------------------------------------

    @property
    def unlocked(self) -> bool:
        return self._vault_key is not None

    def encrypt(self, value: Any) -> bytes:
        if self._vault_key is None:
            raise VaultLocked("Bitte zuerst anmelden.")
        return Fernet(self._vault_key).encrypt(json.dumps(value).encode("utf-8"))

    def decrypt(self, blob: Optional[bytes], default: Any = None) -> Any:
        if blob is None:
            return default
        if self._vault_key is None:
            raise VaultLocked("Bitte zuerst anmelden.")
        try:
            return json.loads(Fernet(self._vault_key).decrypt(bytes(blob)).decode("utf-8"))
        except InvalidToken as exc:
            raise VaultLocked("Die gespeicherten Zugangsdaten lassen sich nicht entschlüsseln.") from exc

    # -- internals ---------------------------------------------------------------------------

    @staticmethod
    def _check_password_strength(password: str) -> None:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise AuthError(f"Das Passwort braucht mindestens {MIN_PASSWORD_LENGTH} Zeichen.")

    def _store_password(self, password: str, vault_key: bytes) -> None:
        salt = os.urandom(16)
        vault_salt = os.urandom(16)
        wrapping_key = base64.urlsafe_b64encode(_scrypt(password, vault_salt))
        with self.db.transaction():
            self.db.set_setting("auth", {"salt": _b64(salt), "hash": _b64(_scrypt(password, salt))})
            self.db.set_setting(
                "vault", {"salt": _b64(vault_salt), "wrapped": _b64(Fernet(wrapping_key).encrypt(vault_key))}
            )

    def _unwrap_vault_key(self, password: str) -> bytes:
        vault = self.db.get_setting("vault")
        wrapping_key = base64.urlsafe_b64encode(_scrypt(password, _unb64(vault["salt"])))
        return Fernet(wrapping_key).decrypt(_unb64(vault["wrapped"]))

    def _new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = time.time()
            sessions = {k: exp for k, exp in (self.db.get_setting("sessions", {}) or {}).items() if exp > now}
            sessions[_hash(token)] = now + SESSION_TTL
            self.db.set_setting("sessions", sessions)
        return token


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
