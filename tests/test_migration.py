"""The one-time switch to read-only (security-model §3.2 acceptance)."""

import json
import os
import sqlite3
import time
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet, InvalidToken

from kassensturz import security_migration as sm
from kassensturz.db import MIGRATIONS, SECURITY_VERSION, Database
from kassensturz.security import AuthError, Security

from .eb_fake import in_days, signing_key

OLD_PASSWORD = "alt-passwort-1"
NEW_PASSWORD = "ein-ganz-neues-passwort-2"
PHONE = "+4917012345678"  # plaintext marker in an old config
MARKERS = [PHONE.encode(), b"max@example.de", b"max.dkb", b"FINTS-PIN-MARKER", b"TR-COOKIE-MARKER", b"IMAP-PW-MARKER",
           b"DKBWEB-PW-MARKER", b"OLD-SESSION-MARKER"]
TR_EXPIRY = int(datetime(2027, 1, 15, 12, tzinfo=timezone.utc).timestamp())


def make_old_database(data_dir, *, password=OLD_PASSWORD, keyfile=False):
    """A database as the version before Weg 1 left it: FinTS, DKB web, TR live, IMAP and EB rows."""
    path = data_dir / "kassensturz.sqlite"
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    for index, sql in enumerate(MIGRATIONS[:3]):
        con.executescript("BEGIN;\n" + sql + f"\nPRAGMA user_version={index + 1};\nCOMMIT;")
    con.execute("INSERT INTO connections(id, type, name, created_at) VALUES(99, 'fints', 'Platzhalter', '2025-01-01')")
    con.commit()
    con.close()
    db = Database(path)
    assert db.version == 3 and db.security_migration_pending  # not migrated on open: there is something to wipe
    db.execute("DELETE FROM connections WHERE id=99")
    key = Fernet.generate_key()
    if password:
        Security(db)._store_password(password, key)
    fernet = Fernet(key)

    def enc(value):
        return fernet.encrypt(json.dumps(value).encode())

    rows = [
        (1, "fints", "DKB FinTS", {"user": "max", "blz": "12030000", "product_id": "ABC"}, {"pin": "FINTS-PIN-MARKER"}, {"client_data": "eA=="}),
        (2, "dkb_web", "DKB Web", {"user": "max.dkb"}, {"password": "DKBWEB-PW-MARKER"}, {}),
        (3, "traderepublic", "Trade Republic", {"phone": PHONE}, {"pin": "1234"},
         {"cookies": [{"name": "tr_session", "value": "TR-COOKIE-MARKER", "expires": TR_EXPIRY},
                      {"name": "x", "value": "y", "expires": None}]}),
        (4, "imap", "E-Mail", {"provider": "gmx", "user": "max@example.de"}, {"password": "IMAP-PW-MARKER"}, {"folders": {}}),
        (5, "enablebanking", "DKB PSD2", {"app_id": "app-1", "bank": "DKB", "country": "DE",
                                          "redirect_url": "http://localhost:8484/api/eb/callback"},
         {"private_key": signing_key()},
         {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100), "history_loaded": True}),
    ]
    for cid, type_, name, config, secrets, state in rows:
        db.execute("INSERT INTO connections(id, type, name, config, secrets, state, status, created_at) VALUES(?, ?, ?, ?, ?, ?, 'ok', ?)",
                   (cid, type_, name, json.dumps(config), enc(secrets) if password else None, enc(state) if password else None,
                    "2025-01-01T00:00:00Z"))
    for aid, cid, name in [(1, 1, "DKB Girokonto"), (2, 3, "Trade Republic Konto"), (3, 5, "DKB Giro PSD2"), (4, None, "Bargeld")]:
        db.execute("INSERT INTO accounts(id, connection_id, external_id, name, created_at) VALUES(?, ?, ?, ?, '2025-01-01')",
                   (aid, cid, f"ext-{aid}", name))
    for tid, aid in [(1, 1), (2, 2), (3, 3), (4, 4)]:
        db.execute("INSERT INTO transactions(id, account_id, uid, booking_date, amount_cents, created_at, updated_at) "
                   "VALUES(?, ?, ?, '2026-11-01', -1000, '2026-11-01', '2026-11-01')", (tid, aid, f"u{tid}"))
    db.execute("INSERT INTO emails(connection_id, message_id, date, subject, created_at) VALUES(4, '<m1@x>', '2026-11-01', 'Ihre Rechnung', '2026-11-01')")
    db.execute("INSERT INTO sync_log(connection_id, started_at, status, message) VALUES(3, '2026-11-01', 'error', ?)",
               (f"Login für {PHONE} fehlgeschlagen",))
    db.execute("INSERT INTO sync_log(connection_id, started_at, status, message) VALUES(5, '2026-11-01', 'ok', '')")
    db.set_setting("sessions", {"OLD-SESSION-MARKER": {"created": time.time(), "seen": time.time()}})
    db.set_setting("push_subscriptions", [{"subscription": {"endpoint": "https://web.push.apple.com/x", "keys": {}}}])
    db.set_setting("vapid", {"private": "old-vapid", "public": "old-public"})
    db.set_setting("wallet_token", "old-wallet-token")
    db.set_setting("wallet_file", "/Users/max/Library/Mobile Documents/com~apple~CloudDocs/Kassensturz/applepay.txt")
    db.set_setting("auto_unlock", True)
    db.close()
    for name in (".netzwerk", ".dkb-web"):
        (data_dir / name).write_text("0.0.0.0\n")
    if keyfile:
        (data_dir / ".vaultkey").write_bytes(key)
    return path


def file_bytes(path):
    out = b""
    for suffix in ("", "-wal", "-journal"):
        candidate = type(path)(str(path) + suffix)
        if candidate.exists():
            out += candidate.read_bytes()
    return out


@pytest.fixture
def old(tmp_path):
    data_dir = tmp_path / "daten"
    data_dir.mkdir()
    path = make_old_database(data_dir)
    temp = tmp_path / "temp"
    stale = temp / "tmpabc" / "kassensturz-backup-2026-11-01.sqlite"
    fresh = temp / "tmpdef" / "kassensturz-backup-2026-12-01.sqlite"
    other = temp / "tmpghi" / "notiz.txt"
    for file in (stale, fresh, other):
        file.parent.mkdir(parents=True)
        file.write_bytes(PHONE.encode())
    os.utime(stale, (time.time() - 7200, time.time() - 7200))
    db = Database(path)
    yield db, data_dir, path, temp, stale, fresh, other
    db.close()


def test_old_credentials_are_listed_wiped_and_the_column_is_gone(old):
    db, data_dir, path, temp, stale, fresh, other = old
    assert all(marker in file_bytes(path) or marker in (b"FINTS-PIN-MARKER", b"TR-COOKIE-MARKER", b"IMAP-PW-MARKER",
                                                        b"DKBWEB-PW-MARKER") for marker in MARKERS)
    report = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)

    # No removed connection, no secret column, and old code can never store a PIN here again.
    assert [r["type"] for r in db.all("SELECT type FROM connections")] == ["enablebanking"]
    assert "secrets" not in db.columns("connections") and "state" not in db.columns("connections")
    with pytest.raises(sqlite3.OperationalError):
        db.execute("INSERT INTO connections(type, name, config, secrets, state, status, created_at) "
                   "VALUES('fints', 'x', '{}', x'00', x'00', 'new', 'now')")
    assert db.version >= SECURITY_VERSION and not db.security_migration_pending

    # The data stays: accounts and bookings, detached; receipts too.
    accounts = {a["id"]: a["connection_id"] for a in db.all("SELECT id, connection_id FROM accounts")}
    assert accounts == {1: None, 2: None, 3: 5, 4: None}
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 4
    assert db.one("SELECT connection_id, subject FROM emails") == {"connection_id": None, "subject": "Ihre Rechnung"}
    assert [r["connection_id"] for r in db.all("SELECT connection_id FROM sync_log")] == [5]

    # The marker bytes are gone from the file and the write-ahead log.
    content = file_bytes(path)
    for marker in MARKERS:
        assert marker not in content, marker

    # The owner's personal list names each removed type, with dates and hosts only.
    ids = [t["id"] for t in report.todos]
    assert ids == ["dkb_zugang", "trade_republic", "mail_app_passwort", "mail_zwei_faktor", "alte_sicherungen",
                   "time_machine", "icloud_applepay", "iphone_mitteilungen", "applepay_link", "enable_banking"]
    texts = " ".join(t["text"] for t in report.todos)
    assert "FinTS" in texts and "DKB-Web-Login" in texts and "15.01.2027" in texts and "imap.gmx.net" in texts
    for secret in ("1234", PHONE, "max@example.de", "max.dkb", "MARKER", "old-wallet-token", "app-1"):
        assert secret not in texts
    assert sorted(report.removed) == ["dkb_web", "fints", "imap", "traderepublic"]
    assert report.had_secrets and not report.had_keyfile
    stored = db.get_setting("security_migration")
    assert stored["todos"] == report.todos and stored["completed"] is None and stored["cleanup_done"]

    # Sessions, push devices, VAPID key and the Apple Pay link are new; old files are gone.
    assert db.get_setting("sessions") == {} and db.get_setting("push_subscriptions") == []
    assert db.get_setting("vapid") is None and db.get_setting("wallet_token") is None and db.get_setting("auto_unlock") is None
    # The Apple Pay link ends (OWN-02): no hidden new link; the old one existed, so the moment is kept.
    assert db.get_setting("wallet_token_hash") is None and db.get_setting("wallet_link_revoked_at")
    assert not (data_dir / ".netzwerk").exists() and not (data_dir / ".dkb-web").exists()
    assert not stale.exists() and fresh.exists() and other.exists()

    # The EB connection moved into one vault blob (still under the old key until the new password).
    row = db.one("SELECT * FROM connections")
    vault = json.loads(Fernet(report.vault_key).decrypt(row["vault_blob"]))
    assert vault["secrets"]["private_key"] == signing_key() and vault["state"]["session_id"] == "sess-1"
    assert row["consent_until"] == vault["state"]["valid_until"]
    assert "redirect_url" not in json.loads(row["config"]) and json.loads(row["config"])["app_id"] == "app-1"


def test_the_new_password_must_differ_and_the_vault_key_changes(old):
    db, data_dir, path, temp, *_ = old
    report = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)
    with pytest.raises(sm.MigrationError) as caught:
        sm.finish(db, OLD_PASSWORD, old_vault_key=report.vault_key)
    assert "unterscheiden" in str(caught.value)
    for weak in ("kurz", "mein-kassensturz-pw", "x" * 1025):
        with pytest.raises(sm.MigrationError):
            sm.finish(db, weak, old_vault_key=report.vault_key)
    assert not sm.completed(db)
    assert sm.pending(db, mac_mode=True) and not sm.pending(db, mac_mode=False)

    sm.finish(db, NEW_PASSWORD, old_vault_key=report.vault_key)
    assert sm.completed(db) and not sm.pending(db, mac_mode=True)
    security = Security(db)
    security.verify_password(NEW_PASSWORD)
    with pytest.raises(AuthError):
        Security(db).verify_password(OLD_PASSWORD)
    blob = db.scalar("SELECT vault_blob FROM connections")
    with pytest.raises(InvalidToken):
        Fernet(report.vault_key).decrypt(blob)  # the old key decrypts nothing any more
    new_key = security._unwrap_vault_key(NEW_PASSWORD)
    assert json.loads(Fernet(new_key).decrypt(blob))["state"]["session_id"] == "sess-1"
    assert db.get_setting("sessions") == {}


def test_a_second_run_changes_nothing(old):
    db, data_dir, path, temp, *_ = old
    report = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)
    sm.mark_done(db, "time_machine")

    def snapshot():
        tables = {t: db.all(f"SELECT * FROM {t} ORDER BY rowid") for t in ("connections", "accounts", "transactions", "emails", "sync_log")}
        settings = {r["key"]: r["value"] for r in db.all("SELECT key, value FROM settings")}
        return tables, settings, db.version, sorted(db.columns("connections"))

    before = snapshot()
    again = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)
    assert snapshot() == before
    assert again.already_done and again.todos == sm.todos(db) and again.removed == report.removed
    assert [t["id"] for t in sm.open_todos(db)] == [t["id"] for t in report.todos if t["id"] != "time_machine"]


def test_a_wrong_old_password_changes_nothing(old):
    db, data_dir, path, temp, *_ = old
    with pytest.raises(sm.MigrationError):
        sm.prepare(db, data_dir, "falsches-passwort", tempdir=temp)
    with pytest.raises(sm.MigrationError):
        sm.prepare(db, data_dir, None, tempdir=temp)
    assert db.security_migration_pending and db.scalar("SELECT COUNT(*) FROM connections") == 5
    assert (data_dir / ".netzwerk").exists()


def test_the_key_file_is_used_and_makes_everything_urgent(tmp_path):
    path = make_old_database(tmp_path, keyfile=True)
    db = Database(path)
    report = sm.prepare(db, tmp_path, None, tempdir=tmp_path / "keine")
    assert report.had_keyfile and all(t["urgent"] for t in report.todos)
    assert "Datei" in " ".join(sm.describe(report))
    assert not (tmp_path / ".vaultkey").exists()
    sm.finish(db, NEW_PASSWORD, old_vault_key=report.vault_key)
    key = Security(db)._unwrap_vault_key(NEW_PASSWORD)
    assert json.loads(Fernet(key).decrypt(db.scalar("SELECT vault_blob FROM connections")))["secrets"]["private_key"]
    db.close()


def test_a_reset_installation_still_gets_its_list(tmp_path):
    """After `reset-password` nothing can be decrypted; the list is built from the types alone."""
    path = make_old_database(tmp_path, password=None)
    db = Database(path)
    report = sm.prepare(db, tmp_path, None, tempdir=tmp_path / "keine")
    ids = {t["id"] for t in report.todos}
    assert {"dkb_zugang", "trade_republic", "mail_app_passwort", "enable_banking"} <= ids
    assert "gültig" not in next(t["text"] for t in report.todos if t["id"] == "trade_republic")
    row = db.one("SELECT vault_blob, status FROM connections")
    assert row["vault_blob"] is None and row["status"] == "new"
    sm.finish(db, NEW_PASSWORD, old_vault_key=None)
    Security(db).verify_password(NEW_PASSWORD)
    db.close()


def test_both_ways_end_with_the_same_schema(tmp_path):
    fresh = Database(":memory:")
    path = make_old_database(tmp_path)
    migrated = Database(path)
    sm.prepare(migrated, tmp_path, OLD_PASSWORD, tempdir=tmp_path / "keine")
    def info(db, table):
        return [tuple(r)[1:] for r in db.conn().execute(f"PRAGMA table_info({table})").fetchall()]

    for table in ("connections", "accounts", "settings", "emails"):
        assert info(fresh, table) == info(migrated, table), table
    assert fresh.version == migrated.version
    fresh.close()
    migrated.close()


def test_a_fresh_database_migrates_by_itself_but_a_mac_waits_for_setup():
    db = Database(":memory:")
    assert not db.security_migration_pending and "vault_blob" in db.columns("connections")
    assert not sm.pending(db, mac_mode=False) and sm.pending(db, mac_mode=True)
    db.close()


def test_secure_delete_is_on():
    db = Database(":memory:")
    assert db.scalar("PRAGMA secure_delete") == 1
    db.close()


def test_the_interactive_switch(old, capsys):
    db, data_dir, path, temp, *_ = old
    answers = iter(["falsch-falsch", OLD_PASSWORD, NEW_PASSWORD, "tippfehler-passwort", OLD_PASSWORD, OLD_PASSWORD,
                    NEW_PASSWORD, NEW_PASSWORD])
    lines = []
    assert sm.run_interactive(db, data_dir, ask=lambda _prompt: next(answers), say=lines.append, tempdir=temp) == 0
    text = "\n".join(lines)
    assert "stimmt nicht" in text and "überein" in text and "unterscheiden" in text
    assert "Trade Republic" in text and "kassensturz umstieg erledigt" in text
    assert OLD_PASSWORD not in text and NEW_PASSWORD not in text and PHONE not in text
    assert sm.completed(db)
    assert sm.run_interactive(db, data_dir, ask=lambda _p: pytest.fail("no question"), say=lines.append) == 0


def test_only_the_terminal_ticks_off_the_list(old):
    db, data_dir, path, temp, *_ = old
    report = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)
    answers = iter(["ja"] + ["nein"] * (len(report.todos) - 1))
    lines = []
    assert sm.walk_todos(db, ask_line=lambda _p: next(answers), say=lines.append) == 1
    assert [t["id"] for t in sm.todos(db) if t["done"]] == [report.todos[0]["id"]]
    assert sm.walk_todos(db, ask_line=lambda _p: "ja", say=lines.append) == 0
    assert sm.open_todos(db) == []
    assert sm.walk_todos(db, ask_line=lambda _p: pytest.fail("no question"), say=lines.append) == 0


def test_stale_backups_only_in_direct_subfolders_and_never_through_links(tmp_path):
    base = tmp_path / "t"
    deep = base / "a" / "b" / "kassensturz-backup-1.sqlite"
    deep.parent.mkdir(parents=True)
    deep.write_text("x")
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "kassensturz-backup-2.sqlite").write_text("x")
    (base / "link").symlink_to(target)
    for f in (deep, target / "kassensturz-backup-2.sqlite"):
        os.utime(f, (0, 0))
    assert sm.delete_stale_backups(base) == 0
    assert deep.exists() and (target / "kassensturz-backup-2.sqlite").exists()


def test_reset_works_on_the_migrated_schema(old):
    """`kassensturz reset-password` (Security.reset) on a database that went through the read-only switch:
    no `secrets`/`state` columns any more, the EB blob and consent date are wiped, and a new start works."""
    db, data_dir, path, temp, *_ = old
    report = sm.prepare(db, data_dir, OLD_PASSWORD, tempdir=temp)
    sm.finish(db, NEW_PASSWORD, old_vault_key=report.vault_key)
    assert "secrets" not in db.columns("connections") and "state" not in db.columns("connections")
    assert db.scalar("SELECT consent_until FROM connections") is not None
    db.set_setting("vapid", {"public": "p", "private_blob": "x"})
    db.set_setting("push_subscriptions", [{"id": "abcdefabcdef", "subscription": {"endpoint": "https://web.push.apple.com/x"}}])
    db.set_setting("auto_unlock", True)
    security = Security(db)
    security.unlock(NEW_PASSWORD)
    security.reset()
    row = db.one("SELECT vault_blob, consent_until, status FROM connections")
    assert row == {"vault_blob": None, "consent_until": None, "status": "new"}
    for key in ("auth", "vault", "sessions", "auto_unlock", "vapid", "push_subscriptions"):
        assert db.get_setting(key) is None, key
    assert security.unlocked is False
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 4 and db.scalar("SELECT COUNT(*) FROM transactions") == 4
    assert not db.security_migration_pending and sm.completed(db)  # the switch stays done
    fresh = Security(db)
    fresh.set_password("noch-ein-neues-passwort-3")
    fresh.unlock("noch-ein-neues-passwort-3")
    assert fresh.unlocked


def test_a_brand_new_installation_hears_no_switch_wording(tmp_path):
    """A first installation never had an old version: no „alte Zugangsdaten“, no „anders als das bisherige“."""
    db = Database(":memory:")
    lines: list = []
    answers = iter([NEW_PASSWORD, NEW_PASSWORD])
    assert sm.run_interactive(db, tmp_path, ask=lambda _p: next(answers), say=lines.append, tempdir=tmp_path) == 0
    text = "\n".join(lines)
    assert "Lege jetzt dein Kassensturz-Passwort fest: mindestens 12 Zeichen, nirgends sonst benutzt." in text
    assert lines[-1] == "Gespeichert."
    for words in ("alte Zugangsdaten", "anders als das bisherige", "alle Geräte müssen sich neu anmelden", "Umstellung"):
        assert words not in text
    assert db.get_setting(sm.SETTING)["old_install"] is False and sm.completed(db)
    lines.clear()
    assert sm.run_interactive(db, tmp_path, ask=lambda _p: pytest.fail("no question"), say=lines.append) == 0
    assert lines == []  # a re-run says nothing about a switch that never was
    db.close()


def test_an_upgrade_keeps_the_switch_wording(old):
    db, data_dir, path, temp, *_ = old
    answers = iter([OLD_PASSWORD, NEW_PASSWORD, NEW_PASSWORD])
    lines: list = []
    assert sm.run_interactive(db, data_dir, ask=lambda _p: next(answers), say=lines.append, tempdir=temp) == 0
    text = "\n".join(lines)
    assert "alte Zugangsdaten" in text and "anders als das bisherige" in text and "alle Geräte müssen sich neu anmelden" in text
    assert db.get_setting(sm.SETTING)["old_install"] is True
