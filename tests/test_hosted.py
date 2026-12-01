"""A copy hosted on the internet for trying Kassensturz out (e.g. on Render)."""

import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import create_app
from kassensturz.config import load_config, prepare_hosted
from kassensturz.db import Database
from kassensturz.security import Security

H = {"X-Kassensturz": "1"}


def test_port_comes_from_the_hosting_service(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.delenv("KASSENSTURZ_PORT", raising=False)
    monkeypatch.setenv("PORT", "10000")
    assert load_config().port == 10000
    monkeypatch.setenv("KASSENSTURZ_PORT", "8484")
    assert load_config().port == 8484
    assert load_config().test_instance is False


def test_first_start_sets_password_and_demo_once(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "test-passwort-123")
    monkeypatch.setenv("KASSENSTURZ_DEMO", "1")
    config = load_config()
    assert prepare_hosted(config) == ["Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt", "Beispieldaten geladen"]
    # A second start keeps what is there: the password the user chose later and their data.
    assert prepare_hosted(config) == []
    db = Database(config.db_path)
    Security(db).verify_password("test-passwort-123", "test")  # raises when wrong
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE demo=1") > 0
    db.close()


def test_normal_installation_is_untouched(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    monkeypatch.delenv("KASSENSTURZ_DEMO", raising=False)
    assert prepare_hosted(load_config()) == []
    assert not (tmp_path / "kassensturz.sqlite").exists()


@pytest.fixture
def test_client(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_TEST_INSTANCE", "1")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "kassensturz-test.onrender.com")
    db = Database(":memory:")
    app = create_app(load_config(), db=db, scheduler=False)
    with TestClient(app) as c:
        yield c
    db.close()


def test_test_instance_switches_bank_connections_off(test_client):
    c = test_client
    assert c.get("/api/auth/state").json()["test_instance"] is True
    assert c.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H).status_code == 200
    r = c.post("/api/connections", json={"type": "fints", "name": "DKB", "values": {}}, headers=H)
    assert r.status_code == 403 and "Testversion" in r.json()["detail"]
    assert c.get("/api/overview").json()["test_instance"] is True


def test_the_hosting_address_is_allowed(test_client):
    assert test_client.get("/api/health", headers={"Host": "kassensturz-test.onrender.com"}).status_code == 200
    assert test_client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
