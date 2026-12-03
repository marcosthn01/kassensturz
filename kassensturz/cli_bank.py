"""`kassensturz bank`: set up the read-only Enable Banking access on the Mac (security-model §3.3).

    kassensturz bank                     first connection: make the key pair, then the application id
    kassensturz bank --weitere           another DKB connection with the same key and application
    kassensturz bank --neuer-schluessel  replace the key pair (after a rotation or a restore)

The key pair is made here, in the Terminal. The private key goes straight into the encrypted vault
and never exists as a file, so it cannot linger in Downloads, iCloud's "Zuletzt gelöscht", Time
Machine or snapshots. Only the public certificate is written (`eb-zertifikat.pem` in the data
folder), for the upload in the Enable Banking Control Panel. Then the command asks for the
application id and makes one test call (`GET /aspsps`).

Fallback, only if Enable Banking insists on keys made in the browser (V16): put the downloaded
`.pem` into `~/Kassensturz-Daten/import/`; this command reads it from there, overwrites and deletes it.

Nothing in this module can be reached over the network.
"""

from __future__ import annotations

import getpass
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from . import security_migration
from .connectors.enablebanking import APP_ID, EBClient, EBError
from .db import Database, utcnow
from .net import NetError
from .security import AuthError, Security, VaultLocked
from .sync import eb_redirect_url

CERT_NAME = "eb-zertifikat.pem"
IMPORT_DIR = "import"
KEY_SIZE = 4096
MAX_IMPORT_BYTES = 64 * 1024
DEFAULT_BANK = "DKB"
DEFAULT_COUNTRY = "DE"
# The Terminal says „Control Panel“ like the guide and the website (enablebanking.MESSAGES["bad_app_id"] is the app's).
BAD_APP_ID = "Die Application-ID sieht nicht richtig aus. Sie steht im Control Panel bei deiner Application."


class Abort(Exception):
    """Stop with a German message and an exit code."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


# -- keys and the certificate -------------------------------------------------------------------


def generate_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)


def private_pem(key: rsa.RSAPrivateKey) -> str:
    """The private key as PEM text, in memory only (it goes into the vault, never into a file)."""
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")


def certificate_pem(key: rsa.RSAPrivateKey, now: Optional[datetime] = None) -> bytes:
    """Self-signed X.509 certificate with the public key, for the Enable Banking Control Panel."""
    now = now or datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kassensturz")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM)


def write_certificate(data_dir: Path, pem: bytes) -> Path:
    """Write only the certificate (public, harmless), atomically, readable only by the owner."""
    if b"PRIVATE KEY" in pem:
        raise ValueError("refusing to write a private key")
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = data_dir / CERT_NAME
    temporary = data_dir / f".{CERT_NAME}.neu"
    try:
        temporary.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(pem)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)
    return target


def import_candidates(data_dir: Path) -> list[Path]:
    folder = data_dir / IMPORT_DIR
    if not folder.is_dir() or folder.is_symlink():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() == ".pem" and not p.name.startswith("."))


def read_and_wipe(path: Path) -> str:
    """Read a downloaded private key, then overwrite and delete the file. Returns PKCS8 PEM text."""
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise Abort("Die Datei im Ordner import lässt sich nicht öffnen (nur echte Dateien, keine Verknüpfungen).") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_IMPORT_BYTES:
            raise Abort("Die Datei im Ordner import ist kein Schlüssel von Enable Banking.")
        data = b""
        while len(data) < info.st_size:
            chunk = os.read(fd, info.st_size - len(data))
            if not chunk:
                break
            data += chunk
        try:
            key = serialization.load_pem_private_key(data, password=None)
        except TypeError as exc:
            raise Abort("Der Schlüssel ist mit einem Passwort geschützt. Bitte ohne Passwort herunterladen.") from exc
        except ValueError as exc:
            raise Abort("Die Datei im Ordner import enthält keinen privaten Schlüssel.") from exc
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise Abort("Der Schlüssel ist kein RSA-Schlüssel mit mindestens 2048 Bit.")
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, b"\0" * max(len(data), info.st_size))
        os.fsync(fd)
    finally:
        os.close(fd)
    path.unlink()
    return private_pem(key)


# -- the command --------------------------------------------------------------------------------


def run(config: Any, *, weitere: bool = False, neuer_schluessel: bool = False, db: Optional[Database] = None,
        ask: Optional[Callable[[str], str]] = None, ask_line: Optional[Callable[[str], str]] = None,
        say: Callable[[str], Any] = print, client_factory: Callable[..., EBClient] = EBClient) -> int:
    """`kassensturz bank`. Returns the exit code."""
    ask, ask_line = ask or getpass.getpass, ask_line or input
    own_db = db is None
    db = db or Database(config.db_path)
    if getattr(config, "mode", None) == "mac":
        db.no_sample_data = True  # the first real account removes sample data of an older version (OWN-01)
    try:
        return _Setup(config, db, ask, ask_line, say, client_factory).main(weitere, neuer_schluessel)
    except Abort as exc:
        say(str(exc))
        return exc.code
    except KeyboardInterrupt:
        say("\nAbgebrochen.")
        return 1
    finally:
        if own_db:
            db.close()


class _Setup:
    def __init__(self, config: Any, db: Database, ask, ask_line, say, client_factory):
        self.config = config
        self.db = db
        self.ask = ask
        self.ask_line = ask_line
        self.say = say
        self.client_factory = client_factory
        self.data_dir = Path(config.data_dir)
        self.mac_mode = getattr(config, "mode", None) == "mac"
        self.security = Security(db)

    # -- flow --------------------------------------------------------------------------------

    def main(self, weitere: bool, neuer_schluessel: bool) -> int:
        if weitere and neuer_schluessel:
            raise Abort("Bitte nur --weitere oder --neuer-schluessel angeben, nicht beides.", 2)
        if security_migration.pending(self.db, mac_mode=self.mac_mode):
            raise Abort("Bitte zuerst die Einrichtung abschließen: kassensturz setup", 2)
        if not self.security.is_set_up():
            raise Abort("Es ist noch kein Kassensturz-Passwort festgelegt. Am Mac: kassensturz setup", 2)
        try:
            self.redirect = eb_redirect_url(self.db, mac_mode=self.mac_mode, port=getattr(self.config, "port", 8484))
        except ValueError as exc:
            raise Abort(str(exc), 2) from None
        self.unlock()
        rows = self.rows()
        if neuer_schluessel:
            return self.new_key(rows)
        if weitere:
            return self.another(rows)
        unfinished = [r for r in rows if not r["config"].get("checked_at")]
        if unfinished:
            self.say("Die Enable-Banking-Einrichtung ist noch nicht fertig. Der Schlüssel ist schon erzeugt.")
            self.instructions(self.data_dir / CERT_NAME if (self.data_dir / CERT_NAME).exists() else None)
            return self.app_id_and_test([r["id"] for r in unfinished])
        if rows:
            names = ", ".join(r["name"] for r in rows)
            self.say(f"Enable Banking ist schon eingerichtet ({names}).")
            self.say("Für eine weitere DKB-Verbindung: kassensturz bank --weitere")
            self.say("Für einen neuen Schlüssel: kassensturz bank --neuer-schluessel")
            return 0
        pem, certificate = self.obtain_key()
        connection_id = self.insert(DEFAULT_BANK, {"bank": DEFAULT_BANK, "country": DEFAULT_COUNTRY}, pem)
        self.instructions(certificate)
        return self.app_id_and_test([connection_id])

    def unlock(self) -> None:
        """Open the vault in this process through the public API (`Security.unlock`: one password check,
        then the key in memory, only for the moment of storing the bank key)."""
        for _attempt in range(3):
            password = self.ask("Kassensturz-Passwort: ")
            try:
                self.security.unlock(password, "terminal")
                return
            except (AuthError, VaultLocked) as exc:
                self.say(str(exc))
        raise Abort("Abgebrochen.")

    def rows(self) -> list[dict]:
        rows = self.db.all("SELECT id, name, config, vault_blob, status FROM connections WHERE type='enablebanking' ORDER BY id")
        for row in rows:
            try:
                row["config"] = json.loads(row["config"] or "{}")
            except ValueError:
                row["config"] = {}
        return rows

    def vault(self, row: dict) -> tuple[dict, dict]:
        try:
            data = self.security.decrypt(row["vault_blob"], {}) or {}
        except VaultLocked:
            return {}, {}
        return dict(data.get("secrets") or {}), dict(data.get("state") or {})

    def obtain_key(self) -> tuple[str, Optional[Path]]:
        """A new key pair (and its certificate file), or the key from the import folder."""
        found = import_candidates(self.data_dir)
        if len(found) > 1:
            raise Abort("Im Ordner import liegen mehrere .pem-Dateien. Lass dort nur die eine von Enable Banking liegen.")
        if found:
            answer = (self.ask_line(f"Im Ordner import liegt „{found[0].name}“. Diesen Schlüssel von Enable Banking "
                                    "übernehmen? (ja/nein) ") or "").strip().lower()
            if answer in ("ja", "j"):
                pem = read_and_wipe(found[0])
                self.say("Schlüssel übernommen. Die Datei ist überschrieben und gelöscht.")
                return pem, None
        self.say(f"Erzeuge einen neuen Schlüssel (RSA, {KEY_SIZE} Bit) …")
        key = generate_key()
        certificate = write_certificate(self.data_dir, certificate_pem(key))
        self.say("Der private Schlüssel liegt nur verschlüsselt im Tresor von Kassensturz, nie als Datei.")
        return private_pem(key), certificate

    def insert(self, name: str, config: dict, pem: str) -> int:
        blob = self.security.encrypt({"secrets": {"private_key": pem}, "state": {}})
        return self.db.execute(
            """INSERT INTO connections(type, name, config, vault_blob, status, auto_sync, created_at)
               VALUES('enablebanking', ?, ?, ?, 'new', 1, ?)""",
            (name, json.dumps(config), blob, utcnow()),
        ).lastrowid

    def instructions(self, certificate: Optional[Path]) -> None:
        self.say("")
        # Same words as the guide and the website: „Control Panel (Kontrollzentrum)“ once, then „Control Panel“.
        self.say("So geht es weiter auf enablebanking.com im Control Panel (Kontrollzentrum):")
        self.say("  1. Neue Application anlegen, Umgebung PRODUCTION (nie Sandbox), mit einem neutralen Namen.")
        if certificate is not None:
            self.say(f"  2. Das Zertifikat hochladen (nur der öffentliche Teil, harmlos): {certificate}")
        else:
            self.say("  2. Der Schlüssel dieser Application ist schon übernommen.")
        self.say(f"  3. Redirect-URL genau so eintragen: {self.redirect}")
        self.say("  4. Prüfen, dass die Application nur Kontoinformationen lesen kann (AIS), keine Zahlungen.")
        self.say("  5. „Activate by linking accounts“: dein DKB-Girokonto verknüpfen. In der DKB-App steht dabei nur ein")
        self.say("     Zugriff auf Kontoinformationen, nie ein Betrag – so sieht es bei Kassensturz immer aus.")
        self.say("")

    def app_id_and_test(self, connection_ids: list[int]) -> int:
        for _attempt in range(3):
            app_id = (self.ask_line("Application-ID aus dem Control Panel (Enter = später): ") or "").strip()
            if not app_id:
                self.say("Später weitermachen mit: kassensturz bank")
                return 0
            if APP_ID.fullmatch(app_id):
                break
            self.say(BAD_APP_ID)
        else:
            raise Abort("Abgebrochen. Später weitermachen mit: kassensturz bank")
        rows = {r["id"]: r for r in self.rows()}
        pem = ""
        country = DEFAULT_COUNTRY
        for connection_id in connection_ids:
            row = rows[connection_id]
            row["config"]["app_id"] = app_id
            row["config"].pop("checked_at", None)
            self.db.execute("UPDATE connections SET config=? WHERE id=?", (json.dumps(row["config"]), connection_id))
            pem = pem or self.vault(row)[0].get("private_key", "")
            country = row["config"].get("country") or country
        if not pem:
            raise Abort("Der Schlüssel fehlt im Tresor. Bitte: kassensturz bank --neuer-schluessel")
        self.say("Test-Abruf bei Enable Banking …")
        try:
            self.client_factory(app_id, pem).banks(country)
        except (EBError, NetError) as exc:
            self.say(str(exc))
            self.say("Prüfe die Application-ID und ob das Zertifikat hochgeladen ist. Danach noch einmal: kassensturz bank")
            return 1
        checked = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for connection_id in connection_ids:
            row = rows[connection_id]
            row["config"]["checked_at"] = checked
            self.db.execute("UPDATE connections SET config=?, last_error=NULL WHERE id=?", (json.dumps(row["config"]), connection_id))
        self.say("Der Test-Abruf hat geklappt. Enable Banking ist eingerichtet.")
        self.say("Nächster Schritt am iPhone (in der Anleitung ab Schritt 12): Kassensturz öffnen, dann Konten → Bankverbindungen")
        self.say("→ DKB → „Lesezugriff bei der Bank erlauben“ und in der DKB-App bestätigen. Dort steht nur ein Zugriff auf")
        self.say("Kontoinformationen, nie ein Betrag.")
        return 0

    def another(self, rows: list[dict]) -> int:
        source = next((r for r in rows if r["config"].get("checked_at") and self.vault(r)[0].get("private_key")), None)
        if source is None:
            raise Abort("Es gibt noch keine fertig eingerichtete Enable-Banking-Verbindung. Erst: kassensturz bank")
        default = f"{DEFAULT_BANK} {len(rows) + 1}"
        name = (self.ask_line(f"Name der neuen Verbindung [{default}]: ") or "").strip()[:60] or default
        config = {k: source["config"][k] for k in ("app_id", "bank", "country", "checked_at") if k in source["config"]}
        self.insert(name, config, self.vault(source)[0]["private_key"])
        self.say(f"„{name}“ ist angelegt, mit demselben Schlüssel und derselben Application.")
        self.say(f"Nächster Schritt in Kassensturz auf dem iPhone: Konten → Bankverbindungen → {name} → „Lesezugriff bei der "
                 "Bank erlauben“.")
        return 0

    def new_key(self, rows: list[dict]) -> int:
        if rows:
            answer = (self.ask_line("Neuer Schlüssel: Die bisherigen Freigaben enden, du brauchst eine neue Application und "
                                    "eine neue Freigabe in der DKB-App. Weiter? (ja/nein) ") or "").strip().lower()
            if answer not in ("ja", "j"):
                raise Abort("Abgebrochen. Es wurde nichts verändert.", 1)
        for row in rows:  # end the old consents while the old key still works (best effort)
            secrets_, state = self.vault(row)
            if state.get("session_id") and secrets_.get("private_key") and row["config"].get("app_id"):
                try:
                    self.client_factory(row["config"]["app_id"], secrets_["private_key"]).delete_session(state["session_id"])
                except Exception:  # noqa: BLE001 - the old application may be gone already
                    self.say(f"Die alte Freigabe von „{row['name']}“ ließ sich nicht beenden. Lösch die alte Application "
                             "im Control Panel von Enable Banking, dann ist sie wertlos.")
        pem, certificate = self.obtain_key()
        ids = []
        for row in rows:
            config = {k: v for k, v in row["config"].items() if k not in ("app_id", "checked_at", "redirect_url")}
            blob = self.security.encrypt({"secrets": {"private_key": pem}, "state": {}})
            self.db.execute("UPDATE connections SET config=?, vault_blob=?, consent_until=NULL, status='new', last_error=NULL WHERE id=?",
                            (json.dumps(config), blob, row["id"]))
            ids.append(row["id"])
        if not ids:
            ids.append(self.insert(DEFAULT_BANK, {"bank": DEFAULT_BANK, "country": DEFAULT_COUNTRY}, pem))
        self.instructions(certificate)
        return self.app_id_and_test(ids)
