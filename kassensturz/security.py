"""App password, login sessions (idle lock, step-up) and the encrypted vault.

Security model §3.6, §3.7, §3.9, §3.10, §3.18:

- **Password policy**: 12 to 1024 characters, not one of the 10,000 most common passwords
  (``kassensturz/data/common-passwords.txt``, SecLists, MIT; case-insensitive) and never containing
  "kassensturz". Setting, changing and resetting the password happens only in the Terminal
  (``kassensturz setup``, ``kassensturz passwort``, ``kassensturz reset-password``). The only
  exceptions are the first password of a development copy and the demo password of a test copy.
- **Sessions** are stored under the SHA-256 hash of their token as
  ``{id, created, seen, last_auth, step_up_at, label, device, push}``. A session ends 30 days after
  its login. It is *locked* after 5 minutes (setting ``idle_lock_minutes``, 1–15) in which no
  user-initiated request arrived: only :meth:`Security.touch` moves ``seen``, and the API calls it
  only for requests that carry the activity header. Step-up means a password entry that is at most
  120 seconds old.
- Every change of the session table is a single SQL statement (``json_set`` / ``json_remove``), so a
  Terminal command that ends all sessions while the server runs can never be undone by the server
  writing back an older copy.
- **The vault key** is random. It is stored wrapped by scrypt(password) and lives in memory while the
  server runs. Its fingerprint (``vault.check``) lets every process notice that the Terminal rotated
  it, and a Notfall-Sperre (``settings.remote_lock``) drops it at once. There is never a key file. For
  unattended syncing after a restart the key can sit in the login keychain (``keychain.py``), which
  only the Terminal switches on or off.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from cryptography.fernet import Fernet, InvalidToken

from .db import Database

log = logging.getLogger("kassensturz.security")

SCRYPT_N = 2**17
LEGACY_SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024
FAILURE_WINDOW = 15 * 60
GLOBAL_FAILURE_CAP = 60  # failed attempts per 15 minutes over all devices
# Each client counts with at most this many failures towards the global cap: one visitor alone cannot lock out the
# others (he is blocked himself after 5).
GLOBAL_SHARE_PER_CLIENT = 5
FAILURE_ALERT = 10  # this many within 15 minutes: the push "failed_logins" (once per window)
SESSION_MAX = 30 * 24 * 3600  # then a full login
IDLE_LOCK_MINUTES = 5
IDLE_LOCK_RANGE = (1, 15)
STEP_UP_SECONDS = 120
SEEN_WRITE_INTERVAL = 5.0  # `seen` is written at most this often per session (memory keeps the exact value)
MAX_SESSIONS = 20
CLOCK_SKEW = 300  # a record "from the future" by more than this is not trusted
AUTO_UNLOCK_RETRY = 600  # seconds between two keychain reads after a failed one

DEMO_PASSWORD = "kassensturz-demo"  # public, printed on the login page of a test copy (build-plan §1.4)
COMMON_PASSWORDS = Path(__file__).resolve().parent / "data" / "common-passwords.txt"
SESSIONS = "sessions"  # settings key
# Settings that hold a value encrypted with the vault key: (setting, field). Rotated with the key.
VAULT_SETTING_FIELDS = (("vapid", "private_blob"),)
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SESSION_ID = re.compile(r"[0-9a-f]{16}")

WRONG_PASSWORD = "Falsches Passwort."
NO_PASSWORD = "Noch kein Passwort gesetzt."
TOO_LONG = f"Das Passwort ist zu lang (höchstens {MAX_PASSWORD_LENGTH} Zeichen)."
LIST_MISSING = ("Die Liste der häufigsten Passwörter fehlt in dieser Programmversion. Ohne sie legt Kassensturz kein "
                "neues Passwort fest. Bitte installiere Kassensturz neu.")
SAME_AS_OLD = "Das neue Passwort muss sich vom bisherigen unterscheiden."
KEY_LOST = "Der Bankschlüssel ließ sich nicht übernehmen. Am Mac: kassensturz bank --neuer-schluessel"


class AuthError(Exception):
    """Wrong password, throttled, or no password set. The text is German and can be shown."""


class PasswordPolicyError(AuthError):
    """A new password does not meet the policy (security-model §3.6)."""


class VaultLocked(Exception):
    pass


# -- helpers --------------------------------------------------------------------------------------

# Each hash needs 128 MB of memory: several at once could exhaust a small server (a NAS, a free cloud plan).
_HASH_LOCK = threading.Lock()


def _scrypt(password: str, salt: bytes, n: int = SCRYPT_N) -> bytes:
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AuthError(TOO_LONG)
    with _HASH_LOCK:
        return hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=SCRYPT_R, p=SCRYPT_P, maxmem=256 * 1024 * 1024, dklen=32
        )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def key_check(key: bytes) -> str:
    """Fingerprint of a vault key: tells whether a key in memory or in the keychain is the current one."""
    return hashlib.sha256(b"kassensturz-tresor:" + bytes(key)).hexdigest()[:32]


def iso(ts: Any) -> Optional[str]:
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _path(key: str) -> str:
    """JSON path of a session record. `key` is a SHA-256 hex digest, so it needs no escaping."""
    if not _HEX64.fullmatch(key):
        raise ValueError("invalid session key")
    return f'$."{key}"'


# -- password policy -------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def common_passwords() -> Optional[frozenset]:
    """The bundled list, lower-cased; None when the file is missing or obviously cut short."""
    try:
        text = COMMON_PASSWORDS.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    words = frozenset(line.strip().casefold() for line in text.splitlines() if line.strip())
    return words if len(words) >= 9000 else None


def password_problem(password: Any, *, require_list: bool = True) -> Optional[str]:
    """Why `password` may not become the Kassensturz password (German), or None.

    With ``require_list`` (setting a new password) a missing list is itself a problem: fail closed.
    Without it (judging an existing password at login) the list is used when it is there.
    """
    if not isinstance(password, str) or not password:
        return "Bitte ein Passwort eingeben."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Das Passwort braucht mindestens {MIN_PASSWORD_LENGTH} Zeichen."
    if len(password) > MAX_PASSWORD_LENGTH:
        return TOO_LONG
    if "kassensturz" in password.casefold():
        return "Das Passwort darf „kassensturz“ nicht enthalten."
    common = common_passwords()
    if common is None:
        return LIST_MISSING if require_list else None
    if password.casefold() in common or password.strip().casefold() in common:
        return "Dieses Passwort gehört zu den häufigsten Passwörtern. Bitte wähle ein anderes."
    return None


def check_password_policy(password: Any) -> None:
    problem = password_problem(password)
    if problem:
        raise PasswordPolicyError(problem)


def test_instance_password() -> tuple[str, bool]:
    """The password of a test copy on the internet (build-plan §1.4): KASSENSTURZ_INITIAL_PASSWORD when set
    (the owner's Render copy), else the public demo password shown on its login page. (password, is_demo)"""
    initial = os.environ.get("KASSENSTURZ_INITIAL_PASSWORD", "")
    if initial and len(initial) <= MAX_PASSWORD_LENGTH:
        return initial, initial == DEMO_PASSWORD
    return DEMO_PASSWORD, True


# -- devices ----------------------------------------------------------------------------------------


def device_label(user_agent: Optional[str]) -> str:
    """A coarse, harmless name for the session list („iPhone · Home-Bildschirm“). The raw
    User-Agent is never stored."""
    ua = user_agent or ""
    if "iPhone" in ua:
        system = "iPhone"
    elif "iPad" in ua:
        system = "iPad"
    elif "Android" in ua:
        system = "Android"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        system = "Mac"
    elif "Windows" in ua:
        system = "Windows"
    elif "Linux" in ua:
        system = "Linux"
    else:
        return "Gerät"
    if "Edg" in ua:
        browser = "Edge"
    elif "Firefox" in ua or "FxiOS" in ua:
        browser = "Firefox"
    elif "Chrome" in ua or "CriOS" in ua:
        browser = "Chrome"
    elif "Safari" in ua:
        browser = "Safari"
    elif system in ("iPhone", "iPad"):
        browser = "Home-Bildschirm"  # a web app opened from the home screen has no "Safari" token
    else:
        browser = ""
    return f"{system} · {browser}" if browser else system


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


# -- sessions as data -------------------------------------------------------------------------------


def _valid_record(record: Any, now: float) -> bool:
    if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not _SESSION_ID.fullmatch(record["id"]):
        return False
    for field in ("created", "seen", "last_auth", "step_up_at"):
        value = record.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
    return -CLOCK_SKEW <= now - record["created"] < SESSION_MAX


def _locked_by_hand(record: dict) -> bool:
    """The session was locked on purpose (`POST /api/auth/lock`). Any value but a plain 0/false/absent counts
    as locked (fail closed); only `mark_auth` (the password) clears it."""
    value = record.get("locked", 0)
    return value not in (0, False, None)


def _sessions(db: Database) -> dict:
    value = db.get_setting(SESSIONS, {})
    return value if isinstance(value, dict) else {}


def live_session_ids(db: Database, now: Optional[float] = None) -> set:
    """Public ids of the sessions that exist and have not reached their 30 days."""
    now = time.time() if now is None else now
    return {r["id"] for r in _sessions(db).values() if _valid_record(r, now)}


def idle_seconds(db: Database) -> int:
    value = db.get_setting("idle_lock_minutes", IDLE_LOCK_MINUTES)
    if isinstance(value, bool) or not isinstance(value, int) or not IDLE_LOCK_RANGE[0] <= value <= IDLE_LOCK_RANGE[1]:
        value = IDLE_LOCK_MINUTES
    return value * 60


@dataclass
class SessionInfo:
    key: str  # SHA-256 of the token: the storage key, never shown
    id: str  # public id (session list, push binding)
    record: dict
    locked: bool  # idle lock: only unlock and logout are possible

    @property
    def step_up_at(self) -> float:
        return float(self.record.get("step_up_at") or 0)


# -- throttle ----------------------------------------------------------------------------------------


class Throttle:
    """Failed password attempts per client (a pinned device), forgotten after 15 quiet minutes,
    plus a global cap of 60 failures per 15 minutes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[str, dict] = {}
        self._global: list[float] = []
        self._attempts: list[float] = []  # failed and refused attempts, for the alert
        self._alerted_at = 0.0

    def check(self, client: str) -> None:
        now = time.time()
        with self._lock:
            self._global = [t for t in self._global if now - t < FAILURE_WINDOW]
            if len(self._global) >= GLOBAL_FAILURE_CAP:
                raise AuthError("Zu viele Fehlversuche. Bitte ein paar Minuten warten.")
            entry = self._clients.get(client)
            if entry and now - entry["last"] > FAILURE_WINDOW:
                del self._clients[client]
                entry = None
            if entry and entry["blocked_until"] > now:
                raise AuthError(f"Zu viele Fehlversuche. Bitte {int(entry['blocked_until'] - now) + 1} Sekunden warten.")

    def failed(self, client: str) -> bool:
        """Count a failure. True when the "many failed logins" alert is due (once per 15 minutes)."""
        now = time.time()
        with self._lock:
            self._global = [t for t in self._global if now - t < FAILURE_WINDOW]
            entry = self._clients.setdefault(client, {"count": 0, "last": now, "blocked_until": 0.0})
            entry["count"] += 1
            if entry["count"] <= GLOBAL_SHARE_PER_CLIENT:
                self._global.append(now)
            entry["last"] = now
            if entry["count"] >= 5:
                entry["blocked_until"] = now + min(30 * 2 ** (entry["count"] - 5), 900)
            return self._note(now)

    def refused(self) -> bool:
        """An attempt the throttle refused (while blocked): counts for the alert, not for the caps."""
        with self._lock:
            return self._note(time.time())

    def _note(self, now: float) -> bool:
        self._attempts = [t for t in self._attempts if now - t < FAILURE_WINDOW]
        self._attempts.append(now)
        if len(self._attempts) >= FAILURE_ALERT and now - self._alerted_at > FAILURE_WINDOW:
            self._alerted_at = now
            return True
        return False

    def succeeded(self, client: str) -> None:
        with self._lock:
            self._clients.pop(client, None)


# -- the security object -----------------------------------------------------------------------------


class Security:
    """Password, sessions and the vault of one database.

    ``keychain`` is a :class:`kassensturz.keychain.Keychain` in mac mode and None elsewhere
    (dev mode keeps the vault key in memory only, security-model §3.10).
    """

    def __init__(self, db: Database, *, keychain: Any = None):
        self.db = db
        self.keychain = keychain
        self._vault_key: Optional[bytes] = None
        self._lock = threading.RLock()
        self._local = threading.local()
        self._seen: dict[str, float] = {}  # exact last activity per session (memory)
        self._seen_written: dict[str, float] = {}
        self._auto_unlock_tried = 0.0
        self.throttle = Throttle()
        # Called (in the hashing thread) when many logins failed; the API sends a content-free push.
        self.on_failed_logins: Optional[Callable[[], None]] = None

    # -- password ------------------------------------------------------------------------------

    def is_set_up(self) -> bool:
        return isinstance(self.db.get_setting("auth"), dict)

    def set_password(self, password: str, *, policy: bool = True, demo: bool = False) -> None:
        """The first password and a new vault. Refuses when a password exists."""
        if policy:
            check_password_policy(password)
        elif not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
            raise PasswordPolicyError("Bitte ein Passwort mit höchstens 1024 Zeichen eingeben.")
        if self.is_set_up():
            raise AuthError("Es ist bereits ein Passwort gesetzt.")
        vault_key = Fernet.generate_key()
        self._store_password(password, vault_key, first=True, demo=demo)
        with self._lock:
            self._vault_key = vault_key

    def set_up(self, password: str, *, policy: bool = True, demo: bool = False, label: str = "",
               device: Optional[str] = None) -> str:
        """First password, logged in at once. Returns the session token."""
        self.set_password(password, policy=policy, demo=demo)
        return self.new_session(label=label, device=device)

    def verify_password(self, password: str, client: str = "local") -> None:
        """Raise AuthError unless the password is right. Every attempt counts against the throttle."""
        auth = self.db.get_setting("auth")
        if not isinstance(auth, dict):
            raise AuthError(NO_PASSWORD)
        try:
            self.throttle.check(client)
        except AuthError:
            self._alert(self.throttle.refused())
            raise
        if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
            self._failed(client)
            raise AuthError(TOO_LONG if isinstance(password, str) and password else WRONG_PASSWORD)
        n = int(auth.get("n", LEGACY_SCRYPT_N))
        digest = _scrypt(password, _unb64(auth["salt"]), n)
        if not hmac.compare_digest(digest, _unb64(auth["hash"])):
            self._failed(client)
            raise AuthError(WRONG_PASSWORD)
        self.throttle.succeeded(client)
        weak = password_problem(password, require_list=False) is not None
        if bool(auth.get("weak")) != weak:
            # Only if the password did not change meanwhile (a Terminal command may have set a new one).
            self.db.execute("UPDATE settings SET value=json_set(value, '$.weak', json(?)) "
                            "WHERE key='auth' AND json_valid(value) AND json_extract(value, '$.hash')=?",
                            (json.dumps(weak), auth["hash"]))
        if n != SCRYPT_N:
            # Stored with weaker parameters: store again with the current ones.
            self._store_password(password, self._unwrap_vault_key(password), expect_hash=auth["hash"])

    def _failed(self, client: str) -> None:
        self._alert(self.throttle.failed(client))

    def _alert(self, due: bool) -> None:
        if due and self.on_failed_logins is not None:
            try:
                self.on_failed_logins()
            except Exception:  # noqa: BLE001 - an alert must never break the login answer
                log.exception("Warnung zu Fehlversuchen nicht gesendet")

    def password_change_needed(self) -> bool:
        """The stored password does not meet today's policy (judged at its last entry)."""
        auth = self.db.get_setting("auth")
        return isinstance(auth, dict) and auth.get("weak") is True

    def is_demo_password(self) -> bool:
        auth = self.db.get_setting("auth")
        return isinstance(auth, dict) and auth.get("demo") is True

    def change_password(self, old: str, new: str, client: str = "terminal") -> dict:
        """Terminal only (`kassensturz passwort`): new password, new vault key, every device signed out."""
        self.verify_password(old, client)
        check_password_policy(new)
        if hmac.compare_digest(old.encode("utf-8"), new.encode("utf-8")):
            raise PasswordPolicyError(SAME_AS_OLD)
        old_key = self.unwrap_vault_key(old)
        result = self._rotate(old_key, new)
        self.end_all_sessions()
        return result

    def rotate_vault_key(self, password: str, client: str = "terminal") -> dict:
        """A new vault key under the same password (auto-unlock off, `kassensturz entsperren`)."""
        self.verify_password(password, client)
        return self._rotate(self.unwrap_vault_key(password), password)

    def reset(self) -> None:
        """Forget the password and everything only it could open: the vault (bank keys and consents,
        the push key), every session and push device, the keychain item."""
        with self.db.transaction():
            self.db.execute("DELETE FROM settings WHERE key IN ('auth', 'vault', 'sessions', 'auto_unlock', 'vapid', "
                            "'push_subscriptions')")
            columns = self.db.columns("connections")
            if "vault_blob" in columns:
                self.db.execute("UPDATE connections SET vault_blob=NULL, consent_until=NULL, status='new' WHERE type<>'demo'")
            if "secrets" in columns:
                self.db.execute("UPDATE connections SET secrets=NULL, state=NULL, status='new'")
        self.lock()
        self.forget_keychain()

    # -- vault --------------------------------------------------------------------------------------

    @property
    def unlocked(self) -> bool:
        return self._key() is not None

    def lock(self) -> None:
        with self._lock:
            self._vault_key = None

    def unwrap_vault_key(self, password: str) -> bytes:
        try:
            return self._unwrap_vault_key(password)
        except (InvalidToken, KeyError, TypeError, ValueError) as exc:
            raise VaultLocked("Der Tresor lässt sich mit diesem Passwort nicht öffnen.") from exc

    def unlock(self, password: str, client: str = "local") -> None:
        """Check the password and keep the vault key in memory (for syncing and pushes)."""
        self.verify_password(password, client)
        key = self.unwrap_vault_key(password)
        vault = self.db.get_setting("vault") or {}
        if isinstance(vault, dict) and not vault.get("check"):
            self.db.execute("UPDATE settings SET value=json_set(value, '$.check', ?) WHERE key='vault' AND json_valid(value)",
                            (key_check(key),))
        with self._lock:
            self._vault_key = key

    def current_key(self) -> Optional[bytes]:
        return self._key()

    @contextmanager
    def temporary_key(self, key: bytes) -> Iterator[None]:
        """Use `key` in this thread only, even while the Notfall-Sperre holds (`/api/emergency/bank`),
        then forget it again."""
        previous = getattr(self._local, "key", None)
        self._local.key = key
        try:
            yield
        finally:
            self._local.key = previous

    def encrypt(self, value: Any) -> bytes:
        key = self._key()
        if key is None:
            raise VaultLocked("Bitte zuerst anmelden.")
        return Fernet(key).encrypt(json.dumps(value).encode("utf-8"))

    def decrypt(self, blob: Optional[bytes], default: Any = None) -> Any:
        if blob is None:
            return default
        key = self._key()
        if key is None:
            raise VaultLocked("Bitte zuerst anmelden.")
        try:
            return json.loads(Fernet(key).decrypt(bytes(blob)).decode("utf-8"))
        except InvalidToken as exc:
            raise VaultLocked("Die gespeicherten Zugangsdaten lassen sich nicht entschlüsseln.") from exc

    def remote_lock(self) -> Optional[dict]:
        value = self.db.get_setting("remote_lock")
        return value if isinstance(value, dict) else None

    def _key(self) -> Optional[bytes]:
        override = getattr(self._local, "key", None)
        if override is not None:
            return override
        key = self._vault_key
        if key is None:
            return None
        if self.remote_lock() is not None or not self._key_is_current(key):
            # Notfall-Sperre, a reset, or the Terminal rotated the key: this one is gone for good.
            with self._lock:
                if self._vault_key == key:
                    self._vault_key = None
                    self._auto_unlock_tried = 0.0  # a rotated key may be waiting in the keychain: look at once
            return None
        return key

    def _key_is_current(self, key: bytes) -> bool:
        vault = self.db.get_setting("vault")
        if not isinstance(vault, dict):
            return False
        check = vault.get("check")
        return not isinstance(check, str) or hmac.compare_digest(check, key_check(key))

    # -- auto-unlock (login keychain, mac mode) --------------------------------------------------

    @property
    def auto_unlock(self) -> bool:
        return self.db.get_setting("auto_unlock", False) is True

    def try_auto_unlock(self, force: bool = False) -> bool:
        """After a restart (or a key rotation in the Terminal): take the vault key from the login
        keychain, if auto-unlock is on. Never raises."""
        if self._key() is not None:
            return True
        if self.keychain is None or not self.auto_unlock or self.remote_lock() is not None:
            return False
        now = time.time()
        if not force and now - self._auto_unlock_tried < AUTO_UNLOCK_RETRY:
            return False
        self._auto_unlock_tried = now
        try:
            key = self.keychain.read()
        except Exception:  # noqa: BLE001 - the keychain is optional; logged without details
            log.warning("Tresor-Schlüssel aus dem Schlüsselbund nicht lesbar")
            return False
        if not key:
            return False
        vault = self.db.get_setting("vault")
        if not isinstance(vault, dict) or not isinstance(vault.get("check"), str) or not hmac.compare_digest(
                vault["check"], key_check(key)):
            log.warning("Der Schlüssel im Schlüsselbund passt nicht zum Tresor")
            return False
        with self._lock:
            self._vault_key = key
        return True

    def write_keychain(self, key: Optional[bytes] = None) -> str:
        """Store the (current) vault key in the keychain: stored / unavailable / failed."""
        key = key or self._key()
        if key is None:
            return "failed"
        if self.keychain is None or not self.keychain.available():
            return "unavailable"
        try:
            return "stored" if self.keychain.store(key) else "failed"
        except Exception:  # noqa: BLE001
            log.warning("Tresor-Schlüssel nicht in den Schlüsselbund geschrieben")
            return "failed"

    def forget_keychain(self) -> str:
        """Delete the keychain item: deleted / absent / unavailable / failed."""
        if self.keychain is None or not self.keychain.available():
            return "unavailable"
        try:
            return self.keychain.delete()
        except Exception:  # noqa: BLE001
            log.warning("Tresor-Schlüssel nicht aus dem Schlüsselbund gelöscht")
            return "failed"

    # -- sessions ------------------------------------------------------------------------------------

    def new_session(self, *, label: str = "", device: Optional[str] = None) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        record = {"id": secrets.token_hex(8), "created": now, "seen": now, "last_auth": now, "step_up_at": now,
                  "label": _clean(label, 40), "device": _clean(device, 60) or None, "push": None}
        key = _hash(token)
        self.prune_sessions(now, keep_slots=1)
        payload = json.dumps(record)
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, json_object(?, json(?))) ON CONFLICT(key) DO UPDATE SET "
            "value=json_set(CASE WHEN json_valid(value) AND json_type(value)='object' THEN value ELSE '{}' END, ?, json(?))",
            (SESSIONS, key, payload, _path(key), payload),
        )
        with self._lock:
            self._seen[key] = now
            self._seen_written[key] = now
        return token

    def login(self, password: str, client: str = "local", *, label: str = "", device: Optional[str] = None) -> str:
        self.unlock(password, client)
        return self.new_session(label=label, device=device)

    def session(self, token: Optional[str]) -> Optional[SessionInfo]:
        """The session of a cookie value, with its idle-lock state; None when there is none (any more)."""
        if not isinstance(token, str) or not token or len(token) > 256:
            return None
        key = _hash(token)
        record = _sessions(self.db).get(key)
        now = time.time()
        if record is None:
            self._forget_memory([key])
            return None
        if not _valid_record(record, now):
            self._remove([key])
            return None
        seen = max(float(record["seen"]), self._seen.get(key, 0.0))
        return SessionInfo(key=key, id=record["id"], record=record,
                           locked=_locked_by_hand(record) or now - seen > idle_seconds(self.db))

    def touch(self, info: SessionInfo) -> None:
        """A user-initiated request (activity header): the idle timer starts again. Never for a
        locked session: only the password unlocks it."""
        if info.locked:
            return
        now = time.time()
        with self._lock:
            self._seen[info.key] = now
            due = now - self._seen_written.get(info.key, 0.0) >= SEEN_WRITE_INTERVAL
            if due:
                self._seen_written[info.key] = now
        if due:
            self._set(info.key, seen=now)

    def mark_auth(self, info: SessionInfo) -> None:
        """The password was just entered in this session (unlock or step-up confirmation)."""
        now = time.time()
        with self._lock:
            self._seen[info.key] = now
            self._seen_written[info.key] = now
        self._set(info.key, seen=now, last_auth=now, step_up_at=now, locked=0)
        info.record.update(seen=now, last_auth=now, step_up_at=now, locked=0)
        info.locked = False

    def lock_session(self, info: SessionInfo) -> None:
        """Lock this one session at once, as if it had been idle (`POST /api/auth/lock`, the client's own idle
        wipe). Only the password opens it again (`unlock`); a later activity header changes nothing, and a
        step-up confirmation given before the lock does not count any more. Idempotent; the session stays."""
        self._set(info.key, locked=1, step_up_at=0)
        info.record.update(locked=1, step_up_at=0)
        info.locked = True

    def step_up_ok(self, info: Optional[SessionInfo]) -> bool:
        if info is None or info.locked:
            return False
        age = time.time() - info.step_up_at
        return -CLOCK_SKEW <= age <= STEP_UP_SECONDS

    def set_session_push(self, info: SessionInfo, device_id: Optional[str]) -> None:
        self._set(info.key, push=device_id)

    def end_session(self, token: Optional[str]) -> None:
        if isinstance(token, str) and token:
            self._remove([_hash(token)])

    def end_session_id(self, session_id: str) -> bool:
        keys = [k for k, r in _sessions(self.db).items() if isinstance(r, dict) and r.get("id") == session_id]
        self._remove(keys)
        return bool(keys)

    def end_all_sessions(self) -> None:
        """Every session and every push device (they are bound to the sessions)."""
        with self.db.transaction():
            self.db.set_setting(SESSIONS, {})
            self.db.set_setting("push_subscriptions", [])
        with self._lock:
            self._seen.clear()
            self._seen_written.clear()

    def list_sessions(self, current: Optional[SessionInfo] = None) -> list[dict]:
        now = time.time()
        idle = idle_seconds(self.db)
        items = []
        for key, record in _sessions(self.db).items():
            if not _valid_record(record, now):
                continue
            seen = max(float(record["seen"]), self._seen.get(key, 0.0))
            items.append({
                "id": record["id"],
                "label": _clean(record.get("label"), 40) or "Gerät",
                "device": record.get("device") if isinstance(record.get("device"), str) else None,
                "created": iso(record["created"]),
                "last_used": iso(seen),
                "locked": _locked_by_hand(record) or now - seen > idle,
                "current": current is not None and key == current.key,
                "_seen": seen,
            })
        items.sort(key=lambda i: -i["_seen"])
        for item in items:
            item.pop("_seen")
        return items

    def prune_sessions(self, now: Optional[float] = None, keep_slots: int = 0) -> None:
        """Remove ended sessions (and keep at most MAX_SESSIONS, dropping the least recently used)."""
        now = time.time() if now is None else now
        sessions = _sessions(self.db)
        dead = [k for k, r in sessions.items() if not _HEX64.fullmatch(str(k)) or not _valid_record(r, now)]
        alive = sorted(((float(r["seen"]), k) for k, r in sessions.items() if k not in dead))
        excess = len(alive) + keep_slots - MAX_SESSIONS
        if excess > 0:
            dead += [k for _seen, k in alive[:excess]]
        if dead:
            self._remove(dead)

    def _set(self, key: str, **fields: Any) -> None:
        path = _path(key)
        args: list[Any] = []
        for name, value in fields.items():
            args += [f"{path}.{name}", value]
        placeholders = ", ".join("?, ?" for _ in fields)
        # Only an existing record is changed: a session ended meanwhile stays ended.
        self.db.execute(f"UPDATE settings SET value=json_set(value, {placeholders}) WHERE key=? AND json_valid(value) "
                        f"AND json_type(value, ?)='object'", (*args, SESSIONS, path))

    def _remove(self, keys: list) -> None:
        keys = [k for k in keys if isinstance(k, str)]
        if not keys:
            return
        for key in keys:
            if _HEX64.fullmatch(key):
                self.db.execute("UPDATE settings SET value=json_remove(value, ?) WHERE key=? AND json_valid(value)",
                                (_path(key), SESSIONS))
            else:  # a malformed entry (old program version): rebuild without it
                sessions = _sessions(self.db)
                sessions.pop(key, None)
                self.db.set_setting(SESSIONS, sessions)
        self._forget_memory(keys)
        from . import push  # late import: push uses this module

        push.prune(self.db, live_session_ids(self.db))

    def _forget_memory(self, keys: list) -> None:
        with self._lock:
            for key in keys:
                self._seen.pop(key, None)
                self._seen_written.pop(key, None)

    # -- internals ----------------------------------------------------------------------------------

    def _store_password(self, password: str, vault_key: bytes, *, first: bool = False, demo: bool = False,
                        expect_hash: Optional[str] = None) -> None:
        """Write the password hash and the wrapped vault key together (one transaction)."""
        salt = os.urandom(16)
        vault_salt = os.urandom(16)
        wrapping_key = base64.urlsafe_b64encode(_scrypt(password, vault_salt))
        auth = {"salt": _b64(salt), "hash": _b64(_scrypt(password, salt)), "n": SCRYPT_N,
                "weak": password_problem(password, require_list=False) is not None, "demo": bool(demo),
                "set_at": iso(time.time())}
        vault = {"salt": _b64(vault_salt), "n": SCRYPT_N, "wrapped": _b64(Fernet(wrapping_key).encrypt(vault_key)),
                 "check": key_check(vault_key)}
        with self.db.transaction():
            if first:
                try:
                    self.db.execute("INSERT INTO settings(key, value) VALUES('auth', ?)", (json.dumps(auth),))
                except sqlite3.IntegrityError as exc:  # the key exists: someone else set a password just now
                    raise AuthError("Es ist bereits ein Passwort gesetzt.") from exc
            else:
                if expect_hash is not None:
                    current = self.db.get_setting("auth") or {}
                    if not isinstance(current, dict) or current.get("hash") != expect_hash:
                        return  # changed meanwhile: leave the newer password alone
                self.db.set_setting("auth", auth)
            self.db.set_setting("vault", vault)

    def _unwrap_vault_key(self, password: str) -> bytes:
        """Raw unwrap (raises InvalidToken/KeyError on a wrong password or a broken record)."""
        vault = self.db.get_setting("vault")
        if not isinstance(vault, dict):
            raise KeyError("vault")
        wrapping_key = base64.urlsafe_b64encode(_scrypt(password, _unb64(vault["salt"]), int(vault.get("n", LEGACY_SCRYPT_N))))
        return Fernet(wrapping_key).decrypt(_unb64(vault["wrapped"]))

    def _rotate(self, old_key: bytes, password: str) -> dict:
        """New vault key: re-encrypt every vault blob and vault setting in one transaction, wrap it with
        `password`, update the keychain item if auto-unlock is on. The old key decrypts nothing new."""
        new_key = Fernet.generate_key()
        old, new = Fernet(old_key), Fernet(new_key)
        result = {"reencrypted": 0, "lost": 0, "keychain": "off"}
        with self.db.transaction():
            if "vault_blob" in self.db.columns("connections"):
                for row in self.db.all("SELECT id, vault_blob FROM connections WHERE vault_blob IS NOT NULL"):
                    try:
                        plain = old.decrypt(bytes(row["vault_blob"]))
                    except InvalidToken:
                        self.db.execute("UPDATE connections SET vault_blob=NULL, consent_until=NULL, status='new', "
                                        "last_error=? WHERE id=?", (KEY_LOST, row["id"]))
                        result["lost"] += 1
                        continue
                    self.db.execute("UPDATE connections SET vault_blob=? WHERE id=?", (new.encrypt(plain), row["id"]))
                    result["reencrypted"] += 1
            for setting, field in VAULT_SETTING_FIELDS:
                value = self.db.get_setting(setting)
                if not isinstance(value, dict) or not isinstance(value.get(field), str):
                    continue
                try:
                    value[field] = new.encrypt(old.decrypt(value[field].encode("ascii"))).decode("ascii")
                except (InvalidToken, UnicodeEncodeError):
                    self.db.execute("DELETE FROM settings WHERE key=?", (setting,))
                    if setting == "vapid":
                        self.db.set_setting("push_subscriptions", [])  # devices of the old key cannot be reached
                    result["lost"] += 1
                    continue
                self.db.set_setting(setting, value)
                result["reencrypted"] += 1
            self._store_password(password, new_key)
        with self._lock:
            self._vault_key = new_key
        if self.auto_unlock:
            result["keychain"] = self.write_keychain(new_key)
            if result["keychain"] != "stored":
                self.forget_keychain()  # an old key there would only open old copies
        else:
            self.forget_keychain()
        return result
