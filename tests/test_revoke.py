"""Notfall-Sperre, finishing the bank revoke with the password, `kassensturz entsperren`, logout
everywhere (security-model §3.18, §3.7)."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient

from kassensturz import cli_auth, emergency, push
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.net import NetError
from kassensturz.security import Security

from .auth_helpers import fast_scrypt
from .eb_fake import FakeResponse, in_days
from .test_api import add_eb, fake_eb  # noqa: F401 - fixture
from .test_security import FakeKeychain

H = {"X-Kassensturz": "1"}
A = {**H, "X-Kassensturz-Activity": "1"}
PASSWORD = "lang-genug-1"
SUBSCRIPTION = {"endpoint": "https://web.push.apple.com/geraet-1", "keys": {"p256dh": "x", "auth": "y"}}
CONSENT = {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)}


@pytest.fixture
def pushed(monkeypatch):
    import pywebpush

    sent = []
    monkeypatch.setattr(pywebpush, "webpush", lambda subscription, data, **kw: sent.append((subscription["endpoint"], data)))
    return sent


@pytest.fixture
def owner(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    chain = FakeKeychain()
    app.state.ks.keychain = chain
    app.state.ks.security.keychain = chain
    with TestClient(app) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
        chain.key = app.state.ks.security.current_key()
        db.set_setting("auto_unlock", True)
        yield client
    db.close()


def hook_path(client) -> str:
    """„Link erneuern“ (step-up, fresh after the login): the link is shown only then (security-model §3.15)."""
    return client.post("/api/wallet/token", headers=A).json()["path"]


def test_the_notfall_sperre_ends_everything(owner, fake_eb, pushed):
    ks = owner.app.state.ks
    connection = add_eb(owner, CONSENT)
    assert owner.post("/api/push/subscribe", json={"subscription": SUBSCRIPTION}, headers=A).status_code == 200
    other = TestClient(owner.app)
    other.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    link = hook_path(owner)
    r = owner.post("/api/emergency", headers=A)
    assert r.status_code == 200
    body = r.json()
    assert body["steps"] == {"bank": "revoked", "sessions": "ended", "push": "removed", "wallet": "rotated",
                             "vault": "locked", "keychain": "deleted", "remote_lock": "set"}
    assert body["bank_pending"] is False and "kassensturz entsperren" in body["detail"]
    assert r.headers["clear-site-data"] == '"cache", "storage"' and "Max-Age=0" in r.headers["set-cookie"]
    assert "DELETE /sessions/sess-1" in fake_eb.paths()
    assert push.subscriptions(ks.db) == [] and ks.db.get_setting("sessions") == {}
    assert ks.security.unlocked is False and ks.keychain.key is None
    assert ks.db.get_setting("remote_lock")["by"] == "app"
    # From now on: 423 everywhere, for every device, also for logging in.
    for client in (owner, other, TestClient(owner.app)):
        locked = client.get("/api/overview")
        assert locked.status_code == 423 and locked.json()["blocked"] == "remote_lock"
    assert owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H).status_code == 423
    assert TestClient(owner.app).post(link, content='{"amount": "1,00"}').status_code == 423
    state = owner.get("/api/auth/state").json()
    assert state["blocked"] == "remote_lock" and state["logged_in"] is False
    assert ks.security.try_auto_unlock(force=True) is False  # no way back except the Terminal
    record = emergency.state(ks.db)
    assert record["steps"]["bank"] == "revoked" and ks.db.get_setting("emergency_log")[-1]["by"] == "app"
    # The consent is gone from the vault, too.
    with ks.security.temporary_key(Security(ks.db).unwrap_vault_key(PASSWORD)):
        state = ks.sync._vault(ks.db.one("SELECT * FROM connections WHERE id=?", (connection,)))[1]
    assert "session_id" not in state


def test_a_locked_vault_leaves_the_bank_step_open_until_the_password(owner, fake_eb):
    ks = owner.app.state.ks
    add_eb(owner, CONSENT)
    ks.security.lock()
    ks.keychain.key = None
    r = owner.post("/api/emergency", headers=A)
    assert r.json()["steps"]["bank"] == "not_revoked" and r.json()["bank_pending"] is True
    assert "DELETE /sessions/sess-1" not in fake_eb.paths()
    anonymous = TestClient(owner.app)  # every session is gone: this endpoint needs none
    assert anonymous.post("/api/emergency/bank", json={"password": PASSWORD}).status_code == 403  # CSRF header
    wrong = anonymous.post("/api/emergency/bank", json={"password": "falsch-falsch-1"}, headers=H)
    assert wrong.status_code == 401 and "DELETE /sessions/sess-1" not in fake_eb.paths()
    ok = anonymous.post("/api/emergency/bank", json={"password": PASSWORD}, headers=H)
    assert ok.status_code == 200 and ok.json()["bank"] == "revoked"
    assert "DELETE /sessions/sess-1" in fake_eb.paths()
    assert ks.security.unlocked is False  # the key was used and dropped again
    assert anonymous.post("/api/emergency/bank", json={"password": PASSWORD}, headers=H).status_code == 409
    assert anonymous.get("/api/overview").status_code == 423  # still locked: only the Terminal lifts it
    assert emergency.state(ks.db)["steps"]["bank"] == "revoked" and emergency.state(ks.db)["bank_finished_at"]


def test_the_bank_step_reports_when_enable_banking_cannot_be_reached(owner, fake_eb):
    ks = owner.app.state.ks
    add_eb(owner, CONSENT)
    fake_eb.routes[("DELETE", "/sessions/sess-1")] = NetError("timeout")
    r = owner.post("/api/emergency", headers=A)
    assert r.json()["steps"]["bank"] == "not_revoked" and r.json()["steps"]["sessions"] == "ended"
    retry = TestClient(owner.app).post("/api/emergency/bank", json={"password": PASSWORD}, headers=H)
    assert retry.status_code == 502 and retry.json()["bank"] == "not_revoked"
    assert "im Control Panel von Enable Banking" in retry.json()["detail"]
    assert emergency.bank_pending(ks.db)


def test_without_a_bank_connection_and_without_a_lock(owner):
    assert owner.get("/api/emergency").json() == {"last": None, "history": []}
    assert TestClient(owner.app).post("/api/emergency/bank", json={"password": PASSWORD}, headers=H).status_code == 409
    r = owner.post("/api/emergency", headers=A)
    assert r.json()["steps"]["bank"] == "none" and r.json()["bank_pending"] is False


def test_an_idle_locked_session_can_still_pull_the_emergency_lock(owner, monkeypatch):
    from kassensturz import security

    class Later:
        @staticmethod
        def time():
            import time

            return time.time() + 3600

    monkeypatch.setattr(security, "time", Later)
    assert owner.get("/api/overview").json().get("locked") is True
    assert owner.post("/api/emergency", headers=A).status_code == 200


def test_kassensturz_entsperren(owner, fake_eb, tmp_path):
    ks = owner.app.state.ks
    connection = add_eb(owner, CONSENT)
    ks.security.lock()
    owner.post("/api/emergency", headers=A)  # bank step open
    config = Config(data_dir=tmp_path)
    db = ks.db
    lines = []
    assert cli_auth.entsperren(config, ask=lambda _p: "falsch-falsch-1", ask_line=lambda _p: "nein", say=lines.append,
                               security=Security(db)) == 1
    assert db.get_setting("remote_lock")
    old_key = Security(db).unwrap_vault_key(PASSWORD)
    chain = FakeKeychain()
    answers = iter(["ja"])
    assert cli_auth.entsperren(config, ask=lambda _p: PASSWORD, ask_line=lambda _p: next(answers, "ja"), say=lines.append,
                               security=Security(db, keychain=chain)) == 0
    assert "DELETE /sessions/sess-1" in fake_eb.paths()  # the open bank step was finished first
    assert db.get_setting("remote_lock") is None and emergency.state(db)["lifted_at"]
    new_key = Security(db).unwrap_vault_key(PASSWORD)
    assert new_key != old_key and chain.key == new_key  # auto-unlock was on: the new key is in the keychain
    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(bytes(db.scalar("SELECT vault_blob FROM connections WHERE id=?", (connection,))))
    assert owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H).status_code == 200
    assert owner.get("/api/overview").status_code == 200
    shown = owner.get("/api/emergency").json()  # the Sicherheit page shows what happened
    assert shown["last"]["steps"]["bank"] == "revoked" and shown["last"]["bank_pending"] is False
    assert shown["last"]["lifted_at"] and shown["last"]["by"] == "app" and shown["history"][-1]["by"] == "app"
    assert set(shown["last"]) == {"since", "by", "steps", "bank_pending", "bank_finished_at", "lifted_at"}
    assert cli_auth.entsperren(config, ask=lambda _p: PASSWORD, say=lines.append, security=Security(db)) == 2


def test_kassensturz_notfall_from_the_terminal(owner, fake_eb, tmp_path):
    ks = owner.app.state.ks
    add_eb(owner, CONSENT)
    chain = FakeKeychain()
    chain.key = ks.security.current_key()
    lines = []
    terminal = Security(ks.db, keychain=chain)
    code = cli_auth.notfall(Config(data_dir=tmp_path), ask_line=lambda _p: "ja", ask=lambda _p: "", say=lines.append,
                            security=terminal, sync=ks.sync.__class__(ks.db, terminal, ks.jobs, tmp_path))
    assert code == 0, lines
    assert "DELETE /sessions/sess-1" in fake_eb.paths()  # the key came from the keychain
    assert ks.db.get_setting("remote_lock")["by"] == "terminal" and chain.key is None
    assert ks.security.unlocked is False  # the running server dropped its key as well
    assert owner.get("/api/overview").status_code == 423
    assert any("kassensturz entsperren" in line for line in lines)


def test_logout_everywhere(owner, pushed):
    ks = owner.app.state.ks
    other = TestClient(owner.app)
    other.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    owner.post("/api/push/subscribe", json={"subscription": SUBSCRIPTION}, headers=A)
    link = hook_path(owner)
    assert owner.post("/api/logout-everywhere", json={"rotate_wallet": "ja"}, headers=A).status_code == 400
    r = owner.post("/api/logout-everywhere", headers=A)
    assert r.status_code == 200 and r.json() == {"ok": True, "wallet": "rotated"}
    assert r.headers["clear-site-data"] == '"cache", "storage"'
    assert owner.get("/api/overview").status_code == 401 and other.get("/api/overview").status_code == 401
    assert push.subscriptions(ks.db) == []
    assert TestClient(owner.app).post(link, content='{"amount": "1,00"}').status_code == 404  # the old link is dead
    owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    link = hook_path(owner)
    r = owner.post("/api/logout-everywhere", json={"rotate_wallet": False}, headers=A)
    assert r.json()["wallet"] == "kept"
    assert TestClient(owner.app).post(link, content='{"amount": "1,00 €"}').status_code == 200


def test_the_bank_step_without_a_consent_is_no_session(owner, fake_eb):
    ks = owner.app.state.ks
    add_eb(owner, {})
    ks.db.execute("UPDATE connections SET status='new'")
    ks.security.lock()
    r = owner.post("/api/emergency", headers=A)
    assert r.json()["steps"]["bank"] == "no_session" and r.json()["bank_pending"] is False
    fake_eb.routes[("DELETE", "/sessions/sess-1")] = FakeResponse(200, {})
