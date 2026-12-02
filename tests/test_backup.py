"""Encrypted backups (security-model §3.13): restore without the vault key with the password only; no
`vault_blob` in the plaintext; the old key cannot open the files after a password change."""

from __future__ import annotations

import json
import re
import os
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kassensturz import backup, cli_auth
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.engine.importer import ensure_account, set_balance, upsert_transactions
from kassensturz.security import Security

from .auth_helpers import fast_scrypt

PASSWORD = "ein-ganz-neues-passwort"
NEW_PASSWORD = "noch-ein-neues-passwort-7"
MARKER = "MARKER-BAECKEREI-4711"
KEY_MARKER = b"-----BEGIN PRIVATE KEY-----GEHEIMER-EB-SCHLUESSEL"
H = {"X-Kassensturz": "1"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    monkeypatch.delenv("KASSENSTURZ_BACKUPS", raising=False)
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    return tmp_path


def make_household(data: Path) -> Database:
    """A real-looking database: an account with bookings, a bank connection with a key in the vault,
    a session, a push device, a wallet link and the Notfall-Sperre record."""
    db = Database(data / "kassensturz.sqlite")
    from kassensturz.engine.taxonomy import seed_categories

    seed_categories(db)
    sec = Security(db)
    sec.set_password(PASSWORD)
    account = ensure_account(db, connection_id=None, external_id="g", name="Girokonto", institution="DKB", type="giro",
                             iban="DE02120300000012345678")
    upsert_transactions(db, account, [{"uid": "1", "booking_date": "2026-11-02", "amount_cents": -420,
                                       "counterparty": MARKER, "purpose": "Brötchen"}], "csv")
    set_balance(db, account, 123456, "2026-11-30")
    blob = sec.encrypt({"secrets": {"private_key": KEY_MARKER.decode()}, "state": {"session_id": "sess-1"}})
    db.execute("INSERT INTO connections(type, name, config, status, created_at, vault_blob, consent_until) "
               "VALUES('enablebanking', 'DKB', '{}', 'ok', '2026-01-01', ?, '2027-04-01T00:00:00+00:00')", (blob,))
    sec.new_session(label="iPhone")
    db.set_setting("push_subscriptions", [{"id": "abcdef012345", "subscription": {"endpoint": "https://web.push.apple.com/x"}}])
    db.set_setting("wallet_token_hash", "f" * 64)
    db.set_setting("tailnet", {"host": "mbp-7f3a.tail1234.ts.net", "owner_login": "max@example.com", "devices": []})
    db.set_setting("security_migration", {"completed": True, "todos": []})
    db.set_setting("owner_name", "Max")
    return db


def plaintext_db(plain: bytes) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.deserialize(plain)
    return con


def test_a_backup_holds_the_data_but_no_secret(home):
    data, folder = home / "Kassensturz-Daten", home / "Kassensturz-Sicherungen"
    db = make_household(data)
    assert backup.backup_dir_for(data) == folder
    assert backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None) == 0
    files = backup.backup_files(folder)
    assert len(files) == 1 and backup.FILE_NAME.match(files[0].name)
    assert stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    raw = files[0].read_bytes()
    assert MARKER.encode() not in raw and b"Girokonto" not in raw  # encrypted
    header, plain = backup.decrypt(raw, PASSWORD)
    assert header["format"] == "kassensturz-sicherung" and len(backup._unb64(header["nonce"])) == 12
    assert {"created", "key_id", "ephemeral_public_key", "private_key", "nonce"} <= set(header)
    assert {"salt", "n", "r", "p"} <= set(header["private_key"])
    con = plaintext_db(plain)
    assert con.execute("SELECT counterparty FROM transactions").fetchone()[0] == MARKER
    assert con.execute("SELECT iban FROM accounts").fetchone()[0] == "DE02120300000012345678"
    assert con.execute("SELECT COUNT(*) FROM connections WHERE vault_blob IS NOT NULL").fetchone()[0] == 0
    keys = {row[0] for row in con.execute("SELECT key FROM settings")}
    for secret in ("auth", "vault", "sessions", "push_subscriptions", "vapid", "wallet_token_hash", "tailnet",
                   "security_migration", "remote_lock", "emergency", "backup"):
        assert secret not in keys, secret
    assert "owner_name" in keys
    blob = db.scalar("SELECT vault_blob FROM connections")
    assert bytes(blob) not in plain and KEY_MARKER not in plain  # not even in free pages
    with pytest.raises(backup.BackupError, match="Passwort"):
        backup.decrypt(raw, "falsches-passwort-1")
    db.close()


def test_restore_needs_only_the_password_not_the_vault_key(home, tmp_path):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    file = backup.backup_files(home / "Kassensturz-Sicherungen")[0]
    db.close()
    # A new Mac: no database, no keychain, no vault key – only the file and the password.
    fresh = tmp_path / "neu" / "Kassensturz-Daten"
    config = Config(data_dir=fresh, backup_dir=tmp_path / "neu" / "Kassensturz-Sicherungen")
    answers = iter(["falsch-falsch-1", PASSWORD])
    lines = []
    code = backup.command_restore(config, str(file), ask=lambda _p: next(answers), ask_line=lambda _p: "ja", say=lines.append)
    assert code == 0, lines
    restored = Database(config.db_path)
    assert restored.scalar("SELECT counterparty FROM transactions") == MARKER
    assert restored.scalar("SELECT balance_cents FROM accounts") == 123456
    assert restored.scalar("SELECT COUNT(*) FROM connections WHERE vault_blob IS NOT NULL") == 0
    assert restored.scalar("SELECT consent_until FROM connections") is None
    Security(restored).verify_password(PASSWORD)  # the password of the backup is the app password now
    assert restored.get_setting("sessions") in (None, {})
    assert restored.get_setting("security_migration")["completed"] is True
    assert backup.is_set_up(restored)  # the backups continue with the same key
    assert backup.write_backup(restored, config.backups).exists()
    assert stat.S_IMODE(os.stat(config.db_path).st_mode) == 0o600
    assert "kassensturz bank --neuer-schluessel" in "\n".join(lines)
    restored.close()


def test_restore_keeps_the_current_password_and_pins(home):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    file = backup.backup_files(home / "Kassensturz-Sicherungen")[0]
    db.execute("DELETE FROM transactions")
    db.set_setting("tailnet", {"host": "neu.tail1234.ts.net", "owner_login": "max@example.com", "devices": []})
    db.close()
    config = Config(data_dir=data, backup_dir=home / "Kassensturz-Sicherungen")
    lines = []
    assert backup.command_restore(config, str(file), ask=lambda _p: PASSWORD, ask_line=lambda _p: "ja", say=lines.append) == 0
    restored = Database(config.db_path)
    assert restored.scalar("SELECT COUNT(*) FROM transactions") == 1
    assert restored.get_setting("tailnet")["host"] == "neu.tail1234.ts.net"  # never an old (maybe lost) device list
    assert restored.get_setting("sessions") in (None, {}) and restored.get_setting("push_subscriptions") is None
    assert restored.get_setting("wallet_token_hash") == "f" * 64
    Security(restored).verify_password(PASSWORD)
    # The state before was kept as an encrypted backup first.
    names = [p.name for p in backup.backup_files(home / "Kassensturz-Sicherungen")]
    assert any(n.startswith("kassensturz-vor-wiederherstellung-") for n in names)
    assert not any(p.name.startswith(".wiederherstellung") for p in data.iterdir())
    restored.close()


def test_restore_refuses_without_ja_and_with_a_wrong_file(home, tmp_path):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    file = backup.backup_files(home / "Kassensturz-Sicherungen")[0]
    db.close()
    config = Config(data_dir=tmp_path / "x")
    assert backup.command_restore(config, str(file), ask=lambda _p: PASSWORD, ask_line=lambda _p: "nein",
                                  say=lambda _t: None) == 1
    assert not config.db_path.exists()
    bogus = tmp_path / "bogus.kbak"
    bogus.write_bytes(b"keine sicherung")
    assert backup.command_restore(config, str(bogus), ask=lambda _p: PASSWORD, say=lambda _t: None) == 2
    link = tmp_path / "link.kbak"
    link.symlink_to(file)
    assert backup.command_restore(config, str(link), ask=lambda _p: PASSWORD, say=lambda _t: None) == 2


def test_tampering_is_detected(home):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    raw = backup.backup_files(home / "Kassensturz-Sicherungen")[0].read_bytes()
    header, prefix, _ct = backup.split(raw)
    flipped = bytearray(raw)
    flipped[-5] ^= 1
    with pytest.raises(backup.BackupError):
        backup.decrypt(bytes(flipped), PASSWORD)
    # A changed header (here the creation date) is authenticated too.
    changed = raw.replace(header["created"].encode(), b"2000-01-01T00:00:00Z", 1)
    with pytest.raises(backup.BackupError):
        backup.decrypt(changed, PASSWORD)
    # A crafted scrypt cost is refused before any work.
    evil = dict(header)
    evil["private_key"] = {**header["private_key"], "n": 2**30}
    body = json.dumps(evil, sort_keys=True, separators=(",", ":")).encode()
    crafted = backup.MAGIC + len(body).to_bytes(4, "big") + body + raw[len(prefix):]
    with pytest.raises(backup.BackupError):
        backup.decrypt(crafted, PASSWORD)
    db.close()


def test_a_password_change_reencrypts_every_backup(home, monkeypatch):
    data = home / "Kassensturz-Daten"
    folder = home / "Kassensturz-Sicherungen"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    # A file from an even older password stays as it is.
    ancient = backup.new_key_pair("uraltes-passwort-99")
    (folder / "kassensturz-2025-12-31.kbak").write_bytes(backup.encrypt(b"alt", ancient))
    old_key = backup.key_record(db)["key_id"]
    answers = iter([PASSWORD, NEW_PASSWORD, NEW_PASSWORD])
    lines = []
    config = Config(data_dir=data, backup_dir=folder)
    assert cli_auth.passwort(config, ask=lambda _p: next(answers), say=lines.append, security=Security(db)) == 0
    record = backup.key_record(db)
    assert record["key_id"] != old_key
    current = [p for p in backup.backup_files(folder) if p.name != "kassensturz-2025-12-31.kbak"]
    assert current
    for path in current:
        raw = path.read_bytes()
        with pytest.raises(backup.BackupError):
            backup.decrypt(raw, PASSWORD)  # the old password (and so the old key) opens nothing any more
        backup.decrypt(raw, NEW_PASSWORD)
        assert backup.split(raw)[0]["key_id"] == record["key_id"]
    info = backup.status(db, folder)
    assert info["old_key_files"] == ["kassensturz-2025-12-31.kbak"]
    assert any("alten Passwort" in line or "bisherigen Passwort" in line for line in lines)
    db.close()


def test_after_reset_password_old_files_stay_under_the_old_password(home, monkeypatch):
    data = home / "Kassensturz-Daten"
    folder = home / "Kassensturz-Sicherungen"
    db = make_household(data)
    backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
    first = backup.backup_files(folder)[0]
    os.rename(first, folder / "kassensturz-2026-11-01.kbak")
    config = Config(data_dir=data, backup_dir=folder)
    answers = iter([NEW_PASSWORD, NEW_PASSWORD])
    lines = []
    assert cli_auth.reset_password(config, ask=lambda _p: next(answers), ask_line=lambda _p: "ja", say=lines.append,
                                   security=Security(db)) == 0
    info = backup.status(db, folder)
    assert info["old_key_files"] == ["kassensturz-2026-11-01.kbak"] and info["last_at"]
    backup.decrypt((folder / "kassensturz-2026-11-01.kbak").read_bytes(), PASSWORD)
    db.close()


def test_the_daily_backup_and_retention(home):
    data, folder = home / "Kassensturz-Daten", home / "Kassensturz-Sicherungen"
    db = make_household(data)
    assert backup.maybe_daily(db, folder) is None  # not set up: nothing, no error
    db.set_setting(backup.SETTING, backup.new_key_pair(PASSWORD))
    local = datetime.now().astimezone()
    early = local.replace(hour=2, minute=59)
    assert backup.maybe_daily(db, folder, early) is None
    late = local.replace(hour=3, minute=1)
    assert backup.maybe_daily(db, folder, late) is not None
    assert backup.maybe_daily(db, folder, late + timedelta(hours=5)) is None  # once a day
    # Retention: 14 daily and the newest of each of 12 months.
    record = backup.key_record(db)
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    for day in range(0, 600, 3):
        moment = start + timedelta(days=day)
        (folder / f"kassensturz-{moment.date().isoformat()}.kbak").write_bytes(backup.encrypt(b"x", record))
    (folder / "kassensturz-vor-wiederherstellung-2025-01-01-120000.kbak").write_bytes(backup.encrypt(b"x", record))
    backup.prune(folder)
    dated = sorted(p.name for p in backup.backup_files(folder) if backup.FILE_NAME.match(p.name))
    assert len(dated) <= 14 + 12 and len(dated) >= 14
    assert (folder / "kassensturz-vor-wiederherstellung-2025-01-01-120000.kbak").exists()  # never pruned
    months = {name[12:19] for name in dated}
    assert len(months) >= 12
    db.close()


def test_the_scheduler_backs_up_also_when_blocked_but_never_before_the_switch(home, monkeypatch):
    from kassensturz.jobs import JobManager
    from kassensturz.sync import SyncService

    data, folder = home / "Kassensturz-Daten", home / "Kassensturz-Sicherungen"
    db = make_household(data)
    calls = []
    monkeypatch.setattr(backup, "maybe_daily", lambda database, target, now=None: calls.append(target))
    reasons = iter(["migration", "filevault", "remote_lock"])
    service = SyncService(db, Security(db), JobManager(), data, blocked=lambda: next(reasons), backup_dir=folder)
    service.tick()
    assert calls == []  # before the switch to read-only the old columns are still there
    service.tick()
    service.tick()
    assert calls == [folder, folder]  # encrypted and secret-free: also while blocked
    db.close()


def test_no_backup_from_a_database_with_old_credentials(home, tmp_path):
    from .test_migration import make_old_database

    old = tmp_path / "alt"
    old.mkdir()
    make_old_database(old)
    con = sqlite3.connect(old / "kassensturz.sqlite")
    memory = sqlite3.connect(":memory:")
    con.backup(memory)
    with pytest.raises(backup.BackupError, match="Umstellung"):
        backup.scrub(memory)
    con.close()
    memory.close()


def test_kassensturz_sicherung(home, monkeypatch, capsys):
    from kassensturz.__main__ import main

    data = home / "Kassensturz-Daten"
    db = make_household(data)
    db.close()
    monkeypatch.setenv("KASSENSTURZ_DATA", str(data))
    monkeypatch.setenv("KASSENSTURZ_MODE", "dev")
    monkeypatch.setattr("getpass.getpass", lambda _p="": PASSWORD)
    assert main(["sicherung"]) == 0  # not set up yet: the password sets it up, then the first backup
    assert main(["sicherung"]) == 0
    out = capsys.readouterr().out
    assert "Sicherung geschrieben" in out and str(home / "Kassensturz-Sicherungen") in out


def test_the_app_shows_only_the_status(home):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    app = create_app(Config(data_dir=data, backup_dir=home / "Kassensturz-Sicherungen"), db=db, scheduler=False)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
        status = c.get("/api/backup/status").json()
        assert status["set_up"] is False and status["command"] == "kassensturz sicherung"
        assert "kassensturz" not in status["text"] and "Terminal" not in status["text"]
        backup.setup_interactive(db, data, password=PASSWORD, say=lambda _t: None)
        status = c.get("/api/backup/status").json()
        assert set(status) == {"set_up", "last_at", "count", "old_password_count", "text", "command", "export_text",
                               "export_command"}
        assert status["set_up"] is True and status["count"] == 1 and "Letzte:" in status["text"]
        assert status["command"] is None and status["export_command"] == "kassensturz export"
        assert not re.search(r"\d{2}\.\d{2}\.\d{4}", status["text"]) and " Uhr." in status["text"]  # „1. Dez., 3:02 Uhr“
        assert "kassensturz" not in status["export_text"]
        assert ".kbak" not in json.dumps(status) and str(home) not in json.dumps(status)
        assert c.get("/api/export/backup").status_code == 404
    db.close()


def test_the_setup_names_the_first_backup_only_once(home):
    data = home / "Kassensturz-Daten"
    db = make_household(data)
    first, again = [], []
    assert backup.setup_interactive(db, data, password=PASSWORD, say=first.append) == 0
    assert any("(erste: kassensturz-" in line for line in first)
    assert backup.setup_interactive(db, data, password=PASSWORD, say=again.append) == 0  # a re-run of the setup
    assert again and not any("erste:" in line for line in again) and "Verschlüsselte Sicherungen" in again[-1]
