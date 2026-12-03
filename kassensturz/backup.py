"""Encrypted backups on the Mac (security-model §3.13).

- **Key.** `kassensturz setup` creates an X25519 key pair. The public key is stored in clear
  (``settings.backup.public_key``), so the daily backup needs no secret. The private key is stored only
  wrapped by scrypt(app password) + AES-256-GCM. Neither the vault key nor the keychain is involved: a
  backup is exactly as strong as the app password.
- **Format** (``*.kbak``, mode 0600): ``MAGIC``, a 4-byte header length, a JSON header (format, version,
  created, key_id, the ephemeral X25519 public key, the password-wrapped private key with its scrypt
  parameters and salt, a 96-bit nonce), then AES-256-GCM ciphertext (the header is authenticated as
  associated data) under a key derived with HKDF-SHA256 from the X25519 shared secret. The plaintext is a
  zlib-compressed SQLite image made in memory (backup API into ``:memory:``, ``serialize()``): no
  plaintext touches the disk.
- **Excluded:** sessions, push devices, the VAPID key, the vault record and every ``connections.vault_blob``
  (bank key and consent), the password hash, the migration record, the Notfall-Sperre, the wallet link,
  the pinned Tailscale devices. After a restore: `kassensturz bank --neuer-schluessel` and a new consent.
- **Where and when:** ``~/Kassensturz-Sicherungen/kassensturz-YYYY-MM-DD.kbak`` (in Time Machine on
  purpose), daily at the first scheduler tick after 03:00 and on `kassensturz sicherung`. 14 daily and
  12 monthly are kept.
- **Password change:** a new key pair; every retained file is decrypted with the old password and
  re-encrypted to the new key (atomic replace); then a fresh backup. After `reset-password` the old
  password is unknown: old files stay, and `kassensturz check` lists them.
- **Restore** only in the Terminal: `kassensturz wiederherstellen <datei>`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import struct
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import security as security_module
from .config import default_backup_dir
from .db import SECURITY_VERSION, Database

log = logging.getLogger("kassensturz.backup")

FORMAT = "kassensturz-sicherung"
VERSION = 1
MAGIC = b"KSBAK\x01\n"
MAX_HEADER = 64 * 1024
MAX_FILE = 4 * 1024 * 1024 * 1024  # 4 GB: far above any household database
MAX_PLAIN = 8 * 1024 * 1024 * 1024
SETTING = "backup"  # {public_key, key_id, private: {...}, created}
STATE = "backup_state"  # {last_at, last_file, last_error, last_try, last_auto_day}
SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_N_RANGE = (2**14, 2**20)  # what a file may ask for (a crafted header cannot make us spend gigabytes)
KEEP_DAILY = 14
KEEP_MONTHLY = 12
DAILY_HOUR = 3
FILE_NAME = re.compile(r"^kassensturz-(\d{4}-\d{2}-\d{2})\.kbak$")
SUFFIX = ".kbak"
HKDF_INFO = b"kassensturz-sicherung v1"
KEY_AAD = b"kassensturz-sicherung-schluessel:"

# Never in a backup (security-model §3.13; B3: sessions, devices, VAPID, lock state, auth, vault).
EXCLUDED_SETTINGS = (
    "sessions", "push_subscriptions", "pushed_keys", "vapid", "vault", "auth", "auto_unlock", "remote_lock",
    "emergency", "emergency_log", "security_migration", "wallet_token", "wallet_token_hash", "tailnet", SETTING, STATE,
    "wallet_file_state", "security_check_push", "wallet_link_revoked_at",
)
# Security state that a restore takes over from the database it replaces (the backup has none of it).
CARRY_OVER = ("auth", "vault", "vapid", "auto_unlock", "tailnet", "security_migration", SETTING, "wallet_token_hash",
              "remote_lock", "emergency", "emergency_log", "wallet_link_revoked_at")

NOT_SET_UP = "Die verschlüsselten Sicherungen sind noch nicht eingerichtet. Am Mac: kassensturz setup (oder kassensturz sicherung)."
WRONG_PASSWORD = "Mit diesem Passwort lässt sich die Sicherung nicht öffnen."
NOT_A_BACKUP = "Das ist keine Kassensturz-Sicherung (oder die Datei ist beschädigt)."


class BackupError(Exception):
    """A German message for the owner."""


# -- small helpers ---------------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: Any) -> bytes:
    if not isinstance(text, str):
        raise BackupError(NOT_A_BACKUP)
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        raise BackupError(NOT_A_BACKUP) from None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _raw_public(key: X25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id_of(public: bytes) -> str:
    return hashlib.sha256(b"kassensturz-sicherung:" + public).hexdigest()[:16]


def _kek(password: str, salt: bytes, n: int) -> bytes:
    if not isinstance(password, str) or not password:
        raise BackupError(WRONG_PASSWORD)
    if not SCRYPT_N_RANGE[0] <= n <= SCRYPT_N_RANGE[1] or n & (n - 1):
        raise BackupError(NOT_A_BACKUP)
    return security_module._scrypt(password, salt, n)  # one hash at a time, 128 MB each


def backup_dir_for(data_dir: os.PathLike | str) -> Path:
    return default_backup_dir(Path(data_dir))


# -- the key pair -------------------------------------------------------------------------------------


def wrap_private(raw: bytes, password: str, key_id: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(12)
    kek = _kek(password, salt, SCRYPT_N)
    ciphertext = AESGCM(kek).encrypt(nonce, raw, KEY_AAD + key_id.encode("ascii"))
    return {"kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _b64(salt), "nonce": _b64(nonce),
            "ciphertext": _b64(ciphertext)}


def unwrap_private(wrapped: Any, password: str, key_id: str) -> bytes:
    if not isinstance(wrapped, dict) or wrapped.get("kdf") != "scrypt" or wrapped.get("r") != SCRYPT_R \
            or wrapped.get("p") != SCRYPT_P or not isinstance(wrapped.get("n"), int):
        raise BackupError(NOT_A_BACKUP)
    kek = _kek(password, _unb64(wrapped.get("salt")), wrapped["n"])
    try:
        raw = AESGCM(kek).decrypt(_unb64(wrapped.get("nonce")), _unb64(wrapped.get("ciphertext")),
                                  KEY_AAD + key_id.encode("ascii"))
    except InvalidTag:
        raise BackupError(WRONG_PASSWORD) from None
    if len(raw) != 32:
        raise BackupError(NOT_A_BACKUP)
    private = X25519PrivateKey.from_private_bytes(raw)
    if key_id_of(_raw_public(private.public_key())) != key_id:
        raise BackupError(NOT_A_BACKUP)
    return raw


def new_key_pair(password: str) -> dict:
    private = X25519PrivateKey.generate()
    public = _raw_public(private.public_key())
    key_id = key_id_of(public)
    raw = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    return {"public_key": _b64(public), "key_id": key_id, "private": wrap_private(raw, password, key_id),
            "created": _iso(_now())}


def key_record(db: Database) -> Optional[dict]:
    record = db.get_setting(SETTING)
    if not isinstance(record, dict) or not isinstance(record.get("public_key"), str) or \
            not isinstance(record.get("key_id"), str) or not isinstance(record.get("private"), dict):
        return None
    try:
        public = _unb64(record["public_key"])
    except BackupError:
        return None
    if len(public) != 32 or key_id_of(public) != record["key_id"]:
        return None
    return record


def is_set_up(db: Database) -> bool:
    return key_record(db) is not None


def password_opens(record: dict, password: str) -> bool:
    try:
        unwrap_private(record["private"], password, record["key_id"])
        return True
    except BackupError:
        return False


# -- encryption -----------------------------------------------------------------------------------------


def _derive(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=ephemeral + recipient, info=HKDF_INFO).derive(shared)


def encrypt(plaintext: bytes, record: dict, created: Optional[str] = None) -> bytes:
    """Encrypt to the record's public key. Needs no secret."""
    recipient = _unb64(record["public_key"])
    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = _raw_public(ephemeral.public_key())
    key = _derive(ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient)), ephemeral_public, recipient)
    nonce = os.urandom(12)
    header = {
        "format": FORMAT, "version": VERSION, "created": created or _iso(_now()), "key_id": record["key_id"],
        "cipher": "AES-256-GCM", "kdf": "X25519+HKDF-SHA256", "compression": "zlib",
        "ephemeral_public_key": _b64(ephemeral_public), "private_key": record["private"], "nonce": _b64(nonce),
    }
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    prefix = MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    return prefix + AESGCM(key).encrypt(nonce, zlib.compress(plaintext, 6), prefix)


def split(data: bytes) -> tuple[dict, bytes, bytes]:
    """(header, authenticated prefix, ciphertext). Checks the frame only, not the password."""
    if len(data) < len(MAGIC) + 4 or not data.startswith(MAGIC):
        raise BackupError(NOT_A_BACKUP)
    (length,) = struct.unpack(">I", data[len(MAGIC):len(MAGIC) + 4])
    end = len(MAGIC) + 4 + length
    if not 0 < length <= MAX_HEADER or len(data) < end + 16:
        raise BackupError(NOT_A_BACKUP)
    try:
        header = json.loads(data[len(MAGIC) + 4:end].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BackupError(NOT_A_BACKUP) from None
    if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("version") != VERSION \
            or not isinstance(header.get("key_id"), str) or not re.fullmatch(r"[0-9a-f]{16}", header["key_id"]):
        raise BackupError(NOT_A_BACKUP)
    return header, data[:end], data[end:]


def read_header(path: Path) -> Optional[dict]:
    """The header of a file (no password needed), or None if it is not a readable backup."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(len(MAGIC) + 4 + MAX_HEADER)
        if len(head) < len(MAGIC) + 4 or not head.startswith(MAGIC):
            return None
        (length,) = struct.unpack(">I", head[len(MAGIC):len(MAGIC) + 4])
        if not 0 < length <= MAX_HEADER or len(head) < len(MAGIC) + 4 + length:
            return None
        header = json.loads(head[len(MAGIC) + 4:len(MAGIC) + 4 + length].decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError, struct.error):
        return None
    if not isinstance(header, dict) or header.get("format") != FORMAT or not isinstance(header.get("key_id"), str):
        return None
    return header


def decrypt_with_private(data: bytes, raw_private: bytes) -> tuple[dict, bytes]:
    header, prefix, ciphertext = split(data)
    private = X25519PrivateKey.from_private_bytes(raw_private)
    if key_id_of(_raw_public(private.public_key())) != header["key_id"]:
        raise BackupError(WRONG_PASSWORD)
    ephemeral = _unb64(header.get("ephemeral_public_key"))
    nonce = _unb64(header.get("nonce"))
    if len(ephemeral) != 32 or len(nonce) != 12:
        raise BackupError(NOT_A_BACKUP)
    recipient = _raw_public(private.public_key())
    key = _derive(private.exchange(X25519PublicKey.from_public_bytes(ephemeral)), ephemeral, recipient)
    try:
        packed = AESGCM(key).decrypt(nonce, ciphertext, prefix)
    except InvalidTag:
        raise BackupError(NOT_A_BACKUP) from None
    inflater = zlib.decompressobj()
    try:
        plain = inflater.decompress(packed, MAX_PLAIN)
    except zlib.error:
        raise BackupError(NOT_A_BACKUP) from None
    if inflater.unconsumed_tail:
        raise BackupError("Die Sicherung ist zu groß.")
    return header, plain


def decrypt(data: bytes, password: str) -> tuple[dict, bytes]:
    """Only the password that was valid when the backup was made opens it."""
    header, _prefix, _ciphertext = split(data)
    raw = unwrap_private(header.get("private_key"), password, header["key_id"])
    return decrypt_with_private(data, raw)


# -- the plaintext: a scrubbed in-memory copy of the database -------------------------------------------


def scrub(con: sqlite3.Connection) -> None:
    """Remove everything that must never be in a backup. `secure_delete` plus VACUUM afterwards make
    sure nothing lingers in free pages of the image."""
    con.execute("PRAGMA secure_delete=ON")
    columns = {row[1] for row in con.execute("PRAGMA table_info(connections)").fetchall()}
    if "secrets" in columns:
        raise BackupError("Vor der Umstellung auf die Nur-Lesen-Version gibt es keine Sicherung. Am Mac: kassensturz setup")
    marks = ",".join("?" for _ in EXCLUDED_SETTINGS)
    con.execute(f"DELETE FROM settings WHERE key IN ({marks})", EXCLUDED_SETTINGS)
    if "vault_blob" in columns:
        con.execute("UPDATE connections SET vault_blob=NULL")
    con.commit()
    con.execute("VACUUM")


def snapshot(db: Database) -> bytes:
    """A consistent copy of the live database, scrubbed, as bytes. Nothing is written to disk."""
    memory = sqlite3.connect(":memory:")
    try:
        db.conn().backup(memory)
        scrub(memory)
        return memory.serialize()
    finally:
        memory.close()


# -- files ------------------------------------------------------------------------------------------------


def ensure_dir(folder: Path) -> Path:
    """The backup folder: a real directory (not a link), 0700."""
    folder = Path(folder)
    if folder.is_symlink():
        raise BackupError(f"Der Sicherungsordner {folder} ist eine Verknüpfung. Bitte durch einen echten Ordner ersetzen.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise BackupError(f"{folder} ist kein Ordner.")
    if hasattr(os, "getuid") and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(folder, 0o700)
    return folder


def write_atomic(path: Path, data: bytes) -> None:
    """0600, written next to the target and moved into place (a reader never sees half a file)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".kbak-", suffix=".tmp")  # created 0600
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def backup_files(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in Path(folder).iterdir() if p.suffix == SUFFIX and p.is_file() and not p.is_symlink())
    except OSError:
        return []


def prune(folder: Path) -> list[str]:
    """Keep the 14 newest daily files and the newest file of each of the 12 newest months."""
    dated = []
    for path in backup_files(folder):
        match = FILE_NAME.match(path.name)
        if match:
            dated.append((match.group(1), path))
    dated.sort(reverse=True)
    keep = {path for _day, path in dated[:KEEP_DAILY]}
    months: dict[str, Path] = {}
    for day, path in dated:
        months.setdefault(day[:7], path)  # newest of each month (the list is newest first)
    for month in sorted(months, reverse=True)[:KEEP_MONTHLY]:
        keep.add(months[month])
    removed = []
    for _day, path in dated:
        if path not in keep:
            try:
                path.unlink()
                removed.append(path.name)
            except OSError:
                log.warning("Alte Sicherung ließ sich nicht löschen")
    return removed


def write_backup(db: Database, folder: Path, *, now: Optional[datetime] = None, name: Optional[str] = None) -> Path:
    """Encrypt the current state to the public key and keep the folder tidy. Needs no password."""
    record = key_record(db)
    if record is None:
        raise BackupError(NOT_SET_UP)
    moment = now or _now()
    folder = ensure_dir(folder)
    target = folder / (name or f"kassensturz-{moment.astimezone().date().isoformat()}{SUFFIX}")
    if target.is_symlink():
        raise BackupError("Die Sicherungsdatei ist eine Verknüpfung; sie wird nicht überschrieben.")
    write_atomic(target, encrypt(snapshot(db), record, _iso(moment)))
    if name is None:
        prune(folder)
    state = db.get_setting(STATE) or {}
    state = state if isinstance(state, dict) else {}
    state.update({"last_at": _iso(moment), "last_file": target.name, "last_error": None})
    db.set_setting(STATE, state)
    return target


def maybe_daily(db: Database, folder: Path, now: Optional[datetime] = None) -> Optional[Path]:
    """The daily backup at the first scheduler tick after 03:00 (local time). Failures are retried hourly."""
    if key_record(db) is None:
        return None
    local = (now or _now()).astimezone()
    if local.hour < DAILY_HOUR:
        return None
    state = db.get_setting(STATE) or {}
    state = state if isinstance(state, dict) else {}
    today = local.date().isoformat()
    if state.get("last_auto_day") == today:
        return None
    last_try = state.get("last_try")
    if isinstance(last_try, (int, float)) and local.timestamp() - last_try < 3600:
        return None
    try:
        path = write_backup(db, folder, now=now)
    except Exception as exc:  # noqa: BLE001 - recorded with a fixed text; details in the log
        log.exception("Tägliche Sicherung fehlgeschlagen")
        state = db.get_setting(STATE) or {}
        state = state if isinstance(state, dict) else {}
        state.update({"last_try": local.timestamp(),
                      "last_error": str(exc) if isinstance(exc, BackupError) else "Die Sicherung ist fehlgeschlagen."})
        db.set_setting(STATE, state)
        return None
    state = db.get_setting(STATE) or {}
    state.update({"last_auto_day": today, "last_try": local.timestamp()})
    db.set_setting(STATE, state)
    return path


def status(db: Database, folder: Path) -> dict:
    """For `kassensturz check`, the self-check and the app („Letzte: <Datum>“). No file names leave the Mac
    except in the Terminal."""
    record = key_record(db)
    current = record["key_id"] if record else None
    files, old_key, latest = [], [], None
    for path in backup_files(folder):
        header = read_header(path)
        if header is None:
            continue
        files.append(path.name)
        if header.get("key_id") != current:
            old_key.append(path.name)
        created = header.get("created") if isinstance(header.get("created"), str) else None
        if created and header.get("key_id") == current and (latest is None or created > latest):
            latest = created
    state = db.get_setting(STATE) or {}
    state = state if isinstance(state, dict) else {}
    return {"set_up": record is not None, "last_at": latest, "count": len(files), "old_key_files": old_key,
            "last_error": state.get("last_error") if isinstance(state.get("last_error"), str) else None}


def reencrypt_folder(folder: Path, old_password: str, new_record: dict) -> dict:
    """Every retained file that the old password opens is re-encrypted to the new key (atomic replace)."""
    result = {"reencrypted": 0, "kept_old": 0, "failed": 0}
    for path in backup_files(folder):
        try:
            data = path.read_bytes()
            header, plain = decrypt(data, old_password)
        except BackupError:
            result["kept_old"] += 1
            continue
        except OSError:
            result["failed"] += 1
            continue
        created = header.get("created") if isinstance(header.get("created"), str) else None
        try:
            write_atomic(path, encrypt(plain, new_record, created))
            result["reencrypted"] += 1
        except OSError:
            log.exception("Sicherung ließ sich nicht neu verschlüsseln")
            result["failed"] += 1
    return result


# -- hooks called by other lanes ------------------------------------------------------------------------


def setup_interactive(db: Database, data_dir: Any = None, *, password: Optional[str] = None,
                      ask: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print) -> int:
    """`kassensturz setup`: create the key pair (if the current one does not open with the password) and
    write the first backup. Called by kassensturz/setup_mac.py after the password step."""
    from .security import AuthError, Security

    folder = backup_dir_for(data_dir) if data_dir is not None else default_backup_dir(Path(db.path).parent)
    sec = Security(db)
    if not sec.is_set_up():
        say("Es gibt noch kein Kassensturz-Passwort. Die Sicherungen richtet kassensturz setup danach ein.")
        return 2
    if password is not None:
        try:
            sec.verify_password(password, "terminal")
        except AuthError:
            password = None
    tries = 0
    while password is None and tries < 3 and ask is not None:
        tries += 1
        candidate = ask("Kassensturz-Passwort (für die verschlüsselten Sicherungen): ")
        try:
            sec.verify_password(candidate, "terminal")
            password = candidate
        except AuthError as exc:
            say(str(exc))
    if password is None:
        say("Ohne Passwort lassen sich die Sicherungen nicht einrichten. Später: kassensturz sicherung")
        return 1
    record = key_record(db)
    if record is None or not password_opens(record, password):
        if record is not None:
            say("Die bisherigen Sicherungen bleiben mit dem damaligen Passwort verschlüsselt.")
        db.set_setting(SETTING, new_key_pair(password))
    try:
        earlier = folder.is_dir() and any(folder.glob("*.kbak"))
    except OSError:
        earlier = False
    try:
        path = write_backup(db, folder)
    except (BackupError, OSError) as exc:
        say(str(exc) if isinstance(exc, BackupError) else "Die erste Sicherung ließ sich nicht schreiben.")
        return 1
    first = "" if earlier else f" (erste: {path.name})"  # a re-run of the setup adds one more; it is not the first
    say(f"Verschlüsselte Sicherungen: jeden Tag in {folder}{first}. Öffnen kann sie nur dein Kassensturz-Passwort.")
    return 0


def on_password_change(*, db: Database, data_dir: Any, old_password: str, new_password: str,
                       say: Callable[[str], Any] = print) -> int:
    """`kassensturz passwort`: new key pair, retained files re-encrypted, then a fresh backup."""
    folder = backup_dir_for(data_dir)
    had = key_record(db) is not None
    record = new_key_pair(new_password)
    db.set_setting(SETTING, record)  # first: every file carries its own wrapped key, so nothing is lost on a crash
    result = reencrypt_folder(folder, old_password, record) if folder.is_dir() else {"reencrypted": 0, "kept_old": 0, "failed": 0}
    code = 0
    try:
        write_backup(db, folder)
    except (BackupError, OSError):
        log.exception("Sicherung nach dem Passwortwechsel fehlgeschlagen")
        code = 1
    if result["reencrypted"]:
        say(f"{result['reencrypted']} Sicherung(en) sind jetzt mit dem neuen Passwort verschlüsselt.")
    if result["kept_old"]:
        say(f"{result['kept_old']} ältere Sicherung(en) ließen sich mit dem bisherigen Passwort nicht öffnen; sie bleiben, "
            "wie sie sind (kassensturz check listet sie).")
    if result["failed"]:
        code = 1
    if not had:
        say("Verschlüsselte Sicherungen sind jetzt eingerichtet.")
    say("Kopien in Time Machine oder iCloud von früher öffnet weiterhin das alte Passwort.")
    return code


def on_password_reset(*, db: Database, data_dir: Any, new_password: str, say: Callable[[str], Any] = print) -> int:
    """`kassensturz reset-password`: the old password is unknown, so old files stay under it."""
    folder = backup_dir_for(data_dir)
    db.set_setting(SETTING, new_key_pair(new_password))
    old = len(backup_files(folder)) if folder.is_dir() else 0
    try:
        write_backup(db, folder)
    except (BackupError, OSError):
        log.exception("Sicherung nach dem Zurücksetzen fehlgeschlagen")
        return 1
    if old:
        say(f"{old} ältere Sicherung(en) bleiben mit dem alten Passwort verschlüsselt (kassensturz check listet sie).")
    return 0


# -- Terminal commands ----------------------------------------------------------------------------------


def command_backup(config: Any, *, ask: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print,
                   db: Optional[Database] = None) -> int:
    """`kassensturz sicherung`: write a backup now (0 ok, 1 failed, 2 not possible)."""
    from . import security_migration

    own = db is None
    db = db or Database(config.db_path)
    try:
        if security_migration.pending(db, mac_mode=getattr(config, "mode", None) == "mac"):
            say("Bitte zuerst die Umstellung abschließen: kassensturz setup")
            return 2
        if key_record(db) is None:
            if ask is None:
                say(NOT_SET_UP)
                return 2
            say("Die verschlüsselten Sicherungen sind noch nicht eingerichtet; das geht jetzt mit deinem Passwort.")
            code = setup_interactive(db, config.data_dir, ask=ask, say=say)
            return code
        try:
            path = write_backup(db, config.backups)
        except (BackupError, OSError) as exc:
            say(str(exc) if isinstance(exc, BackupError) else "Die Sicherung ließ sich nicht schreiben.")
            return 1
        say(f"Sicherung geschrieben: {path} (verschlüsselt; öffnen kann sie nur dein Kassensturz-Passwort).")
        return 0
    finally:
        if own:
            db.close()


def _replace_database(target: Path, plain: bytes, carry: dict, password_for_new: Optional[str],
                      header: dict) -> None:
    """Write the restored database next to the target, take over the security state, move it into place."""
    from .security import Security

    folder = target.parent
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".wiederherstellung-", suffix=".sqlite")
    os.close(fd)
    os.chmod(tmp, 0o600)
    try:
        memory = sqlite3.connect(":memory:")
        try:
            try:
                memory.deserialize(plain)
                check = memory.execute("PRAGMA integrity_check").fetchone()
                version = memory.execute("PRAGMA user_version").fetchone()[0]
                columns = {row[1] for row in memory.execute("PRAGMA table_info(connections)").fetchall()}
            except sqlite3.DatabaseError:
                raise BackupError(NOT_A_BACKUP) from None
            if not check or check[0] != "ok" or version < SECURITY_VERSION or "secrets" in columns:
                raise BackupError(NOT_A_BACKUP)
            disk = sqlite3.connect(tmp)
            try:
                memory.backup(disk)
            finally:
                disk.close()
        finally:
            memory.close()
        restored = Database(tmp)
        try:
            with restored.transaction():
                restored.execute("DELETE FROM settings WHERE key IN (" + ",".join("?" for _ in EXCLUDED_SETTINGS) + ")",
                                 EXCLUDED_SETTINGS)
                for key, value in carry.items():
                    restored.set_setting(key, value)
                if "vault_blob" in restored.columns("connections"):
                    restored.execute("UPDATE connections SET vault_blob=NULL, consent_until=NULL, status='new' "
                                     "WHERE type<>'demo'")
            fresh = "auth" not in carry
            if fresh and password_for_new:
                Security(restored).set_password(password_for_new, policy=False)
            if fresh and password_for_new and isinstance(header.get("private_key"), dict):
                # A new Mac: the backup's own key pair continues (it opens with the same password).
                raw = unwrap_private(header["private_key"], password_for_new, header["key_id"])
                public = _raw_public(X25519PrivateKey.from_private_bytes(raw).public_key())
                restored.set_setting(SETTING, {"public_key": _b64(public), "key_id": header["key_id"],
                                               "private": header["private_key"], "created": _iso(_now())})
            if "security_migration" not in carry:
                restored.set_setting("security_migration", {
                    "date": _iso(_now()), "removed": [], "had_secrets": False, "had_keyfile": False, "todos": [],
                    "cleanup_done": True, "completed": True, "password_changed": True, "restored": True})
            restored.vacuum()
        finally:
            restored.close()
        for suffix in ("-wal", "-shm"):
            for base in (target, Path(tmp)):
                leftover = Path(str(base) + suffix)
                if leftover.exists():
                    leftover.unlink()
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    finally:
        for leftover in (tmp, tmp + "-wal", tmp + "-shm", tmp + "-journal"):
            if os.path.exists(leftover):
                os.unlink(leftover)


def command_restore(config: Any, file: str, *, ask: Optional[Callable[[str], str]] = None,
                    ask_line: Optional[Callable[[str], str]] = None, say: Callable[[str], Any] = print,
                    tools: Any = None) -> int:
    """`kassensturz wiederherstellen <datei>`: asks for the password valid when the backup was made,
    verifies, stops the background service, replaces the database atomically, starts it again."""
    import getpass

    ask = ask or getpass.getpass
    ask_line = ask_line or input
    path = Path(file).expanduser()
    try:
        if path.is_symlink() or not path.is_file():
            say(f"Die Datei {path} gibt es nicht (oder sie ist eine Verknüpfung).")
            return 2
        if path.stat().st_size > MAX_FILE:
            say("Die Datei ist zu groß für eine Kassensturz-Sicherung.")
            return 2
        data = path.read_bytes()
        header, _prefix, _ct = split(data)
    except (OSError, BackupError) as exc:
        say(str(exc) if isinstance(exc, BackupError) else f"Die Datei {path} lässt sich nicht lesen.")
        return 2
    password, plain = None, None
    for _attempt in range(3):
        candidate = ask("Kassensturz-Passwort, das galt, als die Sicherung entstand: ")
        try:
            _header, plain = decrypt(data, candidate)
            password = candidate
            break
        except BackupError as exc:
            say(str(exc))
            if str(exc) == NOT_A_BACKUP:
                return 2
    if plain is None or password is None:
        say("Abgebrochen. Es wurde nichts verändert.")
        return 1
    created = str(header.get("created") or "?")[:20]
    say(f"Die Sicherung ist in Ordnung (Stand {created}). Sie ersetzt alle jetzigen Daten in Kassensturz. "
        "Danach meldest du dich auf deinen Geräten neu an und richtest den Bankzugang neu ein.")
    if (ask_line("Wiederherstellen? Zum Bestätigen „ja“ tippen: ") or "").strip().lower() != "ja":
        say("Abgebrochen. Es wurde nichts verändert.")
        return 1
    target = Path(config.db_path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    carry: dict = {}
    if target.exists():
        current = Database(target)
        try:
            for key in CARRY_OVER:
                value = current.get_setting(key)
                if value is not None:
                    carry[key] = value
            if key_record(current) is not None:
                try:
                    stamp = _now().astimezone().strftime("%Y-%m-%d-%H%M%S")
                    kept = write_backup(current, config.backups, name=f"kassensturz-vor-wiederherstellung-{stamp}{SUFFIX}")
                    say(f"Der bisherige Stand ist verschlüsselt gesichert: {kept.name}")
                except (BackupError, OSError):
                    say("Der bisherige Stand ließ sich nicht sichern. Abgebrochen; es wurde nichts verändert.")
                    return 1
        finally:
            current.close()
    mac = getattr(config, "mode", None) == "mac"
    agent = None
    if mac:
        from . import macos
        from .setup_mac import LABEL, Paths

        tools = tools or macos.Tools()
        agent = Paths(Path.home()).plist
        tools.agent_bootout(LABEL)
    else:
        say("Beende Kassensturz, falls es gerade läuft, bevor du weitermachst.")
    try:
        _replace_database(target, plain, carry, password if "auth" not in carry else None, header)
    except BackupError as exc:
        say(str(exc))
        return 2
    finally:
        if mac and agent is not None and agent.exists():
            tools.agent_bootstrap(agent)
    say("Wiederhergestellt. Melde dich auf deinen Geräten neu an. Den Bankzugang richtest du mit "
        "„kassensturz bank --neuer-schluessel“ neu ein und erteilst die Freigabe in der App neu.")
    if "auth" in carry:
        say("Es gilt weiter dein jetziges Kassensturz-Passwort.")
    return 0
