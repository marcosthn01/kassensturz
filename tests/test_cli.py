"""Terminal commands: `kassensturz bank` (security-model §3.3), `umstieg erledigt`, `reset-password`."""

import json
import os

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from kassensturz import cli_bank
from kassensturz.config import Config
from kassensturz.connectors.enablebanking import EBError
from kassensturz.db import Database
from kassensturz.net import NetError
from kassensturz.security import Security

PASSWORD = "lang-genug-und-sicher-1"
APP_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"


class Client:
    """Stands in for EBClient: records the test call and session deletions."""

    def __init__(self, log, fail=None):
        self.log, self.fail = log, fail

    def __call__(self, app_id, pem):
        self.log.append(("client", app_id, pem))
        return self

    def banks(self, country="DE"):
        self.log.append(("banks", country))
        if self.fail:
            raise self.fail
        return [{"name": "DKB"}]

    def delete_session(self, session_id):
        self.log.append(("delete", session_id))
        return {}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_bank, "KEY_SIZE", 2048)  # fast; the default is checked separately
    config = Config(data_dir=tmp_path / "Kassensturz-Daten")
    db = Database(config.db_path)
    Security(db).set_up(PASSWORD)
    yield config, db
    db.close()


def run(config, db, *answers, password=PASSWORD, client=None, log=None, **flags):
    lines, log = [], log if log is not None else []
    queue = list(answers)
    code = cli_bank.run(config, db=db, ask=lambda _p: password, ask_line=lambda _p: queue.pop(0) if queue else "",
                        say=lines.append, client_factory=client or Client(log), **flags)
    return code, "\n".join(lines), log


def vault(db, connection_id=None):
    security = Security(db)
    security.unlock(PASSWORD)
    row = db.one("SELECT * FROM connections WHERE type='enablebanking' ORDER BY id" + (f" LIMIT 1 OFFSET {connection_id}" if connection_id else ""))
    return security.decrypt(row["vault_blob"]), row


def all_files(folder):
    for root, _dirs, files in os.walk(folder):
        for name in files:
            yield os.path.join(root, name)


def test_the_private_key_exists_only_in_the_vault(home):
    config, db = home
    code, out, log = run(config, db, APP_ID)
    assert code == 0, out
    files = sorted(os.path.relpath(p, config.data_dir) for p in all_files(config.data_dir))
    # Besides the database (and its WAL/SHM), the only file written is the public certificate.
    assert [f for f in files if not f.startswith("kassensturz.sqlite")] == ["eb-zertifikat.pem"]
    for path in all_files(config.data_dir):
        with open(path, "rb") as handle:
            assert b"PRIVATE KEY" not in handle.read(), path
    data, row = vault(db)
    key = serialization.load_pem_private_key(data["secrets"]["private_key"].encode(), password=None)
    cert = x509.load_pem_x509_certificate((config.data_dir / "eb-zertifikat.pem").read_bytes())
    assert cert.public_key().public_numbers() == key.public_key().public_numbers()
    assert (os.stat(config.data_dir / "eb-zertifikat.pem").st_mode & 0o777) == 0o600
    config_row = json.loads(row["config"])
    assert config_row["app_id"] == APP_ID and config_row["checked_at"] and row["status"] == "new"
    assert ("banks", "DE") in log and log[0] == ("client", APP_ID, data["secrets"]["private_key"])
    assert "PRIVATE" not in out and "http://localhost:8484/api/eb/callback" in out and "PRODUCTION" in out


def test_the_default_key_is_rsa_4096(home, monkeypatch):
    monkeypatch.setattr(cli_bank, "KEY_SIZE", 4096)
    assert cli_bank.generate_key().key_size == 4096
    with pytest.raises(ValueError):
        cli_bank.write_certificate(home[0].data_dir, b"-----BEGIN PRIVATE KEY-----")


def test_a_failed_test_call_keeps_the_key_and_can_be_resumed(home):
    config, db = home
    failing = Client([], fail=EBError("unauthorized", 401))
    code, out, _ = run(config, db, APP_ID, client=failing)
    assert code == 1 and "Application-ID" in out
    first_cert = (config.data_dir / "eb-zertifikat.pem").read_bytes()
    first_key = vault(db)[0]["secrets"]["private_key"]
    assert not json.loads(vault(db)[1]["config"]).get("checked_at")

    code, out, _ = run(config, db, APP_ID, client=Client([], fail=NetError("network")))
    assert code == 1 and "nicht erreichbar" in out

    code, out, log = run(config, db, APP_ID)
    assert code == 0 and "noch nicht fertig" in out
    assert (config.data_dir / "eb-zertifikat.pem").read_bytes() == first_cert
    assert vault(db)[0]["secrets"]["private_key"] == first_key  # no new key, no new upload
    assert db.scalar("SELECT COUNT(*) FROM connections") == 1


def test_later_and_a_bad_application_id(home):
    config, db = home
    code, out, log = run(config, db, "")
    assert code == 0 and "Später weitermachen" in out and log == []
    code, out, log = run(config, db, "nicht gültig!", "x/../y", "a b")
    assert code == 1 and log == []
    assert db.scalar("SELECT COUNT(*) FROM connections") == 1


def test_a_finished_setup_is_not_touched_again(home):
    config, db = home
    run(config, db, APP_ID)
    before = db.all("SELECT * FROM connections")
    code, out, log = run(config, db)
    assert code == 0 and "--weitere" in out and "--neuer-schluessel" in out
    assert db.all("SELECT * FROM connections") == before and log == []


def test_another_connection_with_the_same_key(home):
    config, db = home
    run(config, db, APP_ID)
    cert = (config.data_dir / "eb-zertifikat.pem").read_bytes()
    code, out, _ = run(config, db, "DKB Gemeinschaftskonto", weitere=True)
    assert code == 0
    rows = db.all("SELECT name, config FROM connections ORDER BY id")
    assert [r["name"] for r in rows] == ["DKB", "DKB Gemeinschaftskonto"]
    assert json.loads(rows[1]["config"])["app_id"] == APP_ID
    assert vault(db)[0]["secrets"] == vault(db, 1)[0]["secrets"]
    assert (config.data_dir / "eb-zertifikat.pem").read_bytes() == cert


def test_another_connection_needs_a_finished_first_one(home):
    config, db = home
    code, out, _ = run(config, db, weitere=True)
    assert code == 1 and db.scalar("SELECT COUNT(*) FROM connections") == 0


def test_a_new_key_replaces_every_connection_and_ends_the_old_consent(home):
    config, db = home
    run(config, db, APP_ID)
    run(config, db, "Zweite", weitere=True)
    security = Security(db)
    security.unlock(PASSWORD)
    old_key = vault(db)[0]["secrets"]["private_key"]
    for row in db.all("SELECT id FROM connections"):
        blob = security.encrypt({"secrets": {"private_key": old_key},
                                 "state": {"session_id": f"sess-{row['id']}", "accounts": [{"uid": "a"}], "valid_until": "2027-05-01T00:00:00+00:00"}})
        db.execute("UPDATE connections SET vault_blob=?, consent_until='2027-05-01T00:00:00+00:00', status='ok' WHERE id=?", (blob, row["id"]))
    old_cert = (config.data_dir / "eb-zertifikat.pem").read_bytes()

    code, out, _ = run(config, db, "nein", neuer_schluessel=True)
    assert code == 1 and vault(db)[0]["secrets"]["private_key"] == old_key

    log = []
    code, out, log = run(config, db, "ja", "4fa85f64-5717-4562-b3fc-2c963f66afa7", neuer_schluessel=True, log=log)
    assert code == 0, out
    assert ("delete", "sess-1") in log and ("delete", "sess-2") in log
    new_key = vault(db)[0]["secrets"]["private_key"]
    assert new_key != old_key and vault(db, 1)[0]["secrets"]["private_key"] == new_key
    for offset in (0, 1):
        data, row = vault(db, offset)
        assert data["state"] == {} and row["consent_until"] is None and row["status"] == "new"
        assert json.loads(row["config"])["app_id"] == "4fa85f64-5717-4562-b3fc-2c963f66afa7"
    assert (config.data_dir / "eb-zertifikat.pem").read_bytes() != old_cert


def test_a_key_downloaded_from_enable_banking_is_taken_over_and_wiped(home):
    config, db = home
    folder = config.data_dir / "import"
    folder.mkdir(mode=0o700)
    key = cli_bank.generate_key()
    pem = cli_bank.private_pem(key)
    (folder / "app.pem").write_text(pem)
    code, out, _ = run(config, db, "ja", APP_ID)
    assert code == 0, out
    assert not (folder / "app.pem").exists() and not (config.data_dir / "eb-zertifikat.pem").exists()
    assert vault(db)[0]["secrets"]["private_key"] == pem


def test_the_import_never_follows_a_link(home, tmp_path):
    config, db = home
    folder = config.data_dir / "import"
    folder.mkdir(mode=0o700)
    victim = tmp_path / "wichtig.pem"
    victim.write_text(cli_bank.private_pem(cli_bank.generate_key()))
    (folder / "app.pem").symlink_to(victim)
    code, out, _ = run(config, db, "ja", APP_ID)
    assert code == 1 and "Verknüpfungen" in out
    assert victim.read_text().startswith("-----BEGIN PRIVATE KEY-----")
    assert db.scalar("SELECT COUNT(*) FROM connections") == 0


def test_the_import_refuses_what_is_not_a_private_key(home):
    config, db = home
    folder = config.data_dir / "import"
    folder.mkdir(mode=0o700)
    (folder / "cert.pem").write_bytes(cli_bank.certificate_pem(cli_bank.generate_key()))
    code, out, _ = run(config, db, "ja")
    assert code == 1 and "keinen privaten Schlüssel" in out and (folder / "cert.pem").exists()


def test_the_password_is_required(home):
    config, db = home
    code, out, log = run(config, db, APP_ID, password="falsch-falsch")
    assert code == 1 and db.scalar("SELECT COUNT(*) FROM connections") == 0 and log == []
    assert not (config.data_dir / "eb-zertifikat.pem").exists()


def test_bank_waits_for_setup(tmp_path):
    from .test_migration import make_old_database

    data_dir = tmp_path / "d"
    data_dir.mkdir()
    make_old_database(data_dir)
    config = Config(data_dir=data_dir)
    db = Database(config.db_path)
    code, out, _ = run(config, db, APP_ID, password="alt-passwort-1")
    assert code == 2 and "kassensturz setup" in out
    db.close()
    mac = Config(data_dir=tmp_path / "mac")
    mac.mode = "mac"
    db = Database(mac.db_path)
    Security(db).set_up(PASSWORD)
    code, out, _ = run(mac, db, APP_ID)
    assert code == 2 and "kassensturz setup" in out
    db.close()


def test_umstieg_erledigt_and_reset_password(tmp_path, monkeypatch, capsys):
    from kassensturz import security_migration
    from kassensturz.__main__ import main

    from .test_migration import OLD_PASSWORD, make_old_database

    make_old_database(tmp_path)
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    assert main(["umstieg", "erledigt"]) == 2  # not switched yet
    assert main(["demo"]) == 2
    db = Database(tmp_path / "kassensturz.sqlite")
    security_migration.prepare(db, tmp_path, OLD_PASSWORD, tempdir=tmp_path / "keine")
    assert main(["umstieg"]) == 1
    monkeypatch.setattr("builtins.input", lambda _prompt="": "ja")
    assert main(["umstieg", "erledigt"]) == 0
    assert security_migration.open_todos(db) == []
    # reset-password asks for the new password first (twice, policy), so there is never a moment without one.
    monkeypatch.setattr("kassensturz.cli_auth.getpass", lambda _prompt="": "ein-neues-passwort-1")
    assert main(["reset-password"]) == 0
    assert db.scalar("SELECT vault_blob FROM connections") is None
    Security(db).verify_password("ein-neues-passwort-1", "test")  # raises when wrong
    out = capsys.readouterr().out
    assert "kassensturz setup" in out and "Erledigt" in out
    db.close()


def test_kassensturz_bank_opens_the_vault_only_through_the_public_api(home, monkeypatch):
    """`kassensturz bank` never touches the vault key directly: it uses `Security.unlock` (one password check)."""
    import inspect

    source = inspect.getsource(cli_bank)
    assert "._vault_key" not in source and "._unwrap_vault_key" not in source
    config, db = home
    calls = []
    original = Security.unlock

    def unlock(self, password, client="local"):
        calls.append(client)
        return original(self, password, client)

    monkeypatch.setattr(Security, "unlock", unlock)
    code, out, _ = run(config, db, APP_ID)
    assert code == 0, out
    assert calls == ["terminal"]
    # Three wrong passwords end it; nothing is stored.
    calls.clear()
    before = db.scalar("SELECT COUNT(*) FROM connections")
    code, out, _ = run(config, db, password="falsch-falsch-falsch", weitere=True)
    assert code == 1 and calls == ["terminal"] * 3 and "Falsches Passwort" in out and "Abgebrochen" in out
    assert db.scalar("SELECT COUNT(*) FROM connections") == before


def test_kassensturz_bank_with_a_vault_the_password_cannot_open(home):
    """A wrapped key that does not open (a damaged record) is a German message, never a traceback."""
    config, db = home
    vault_record = db.get_setting("vault")
    db.set_setting("vault", {**vault_record, "wrapped": "kaputt"})
    code, out, _ = run(config, db, APP_ID)
    assert code == 1 and "Tresor" in out and "Traceback" not in out
