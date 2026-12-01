"""Push notifications (security-model §3.11): kinds only, allowlisted endpoints, bound to sessions,
VAPID private key only inside the vault, nothing sent while the vault is locked."""

import json
from datetime import datetime

import pywebpush
import pytest

from kassensturz import push
from kassensturz.engine.importer import ensure_account, set_balance

from .auth_helpers import owner, subscribe


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(pywebpush, "webpush", lambda subscription, data, **kw: out.append((subscription["endpoint"], data)))
    return out


def test_vapid_keys_are_created_once_and_only_inside_the_vault(db, monkeypatch):
    sec, _session = owner(db, monkeypatch)
    first = push.keys(db, sec)
    assert len(first["public"]) == 87  # 65 bytes, base64url without padding
    assert push.keys(db, sec) == first
    stored = db.get_setting("vapid")
    assert set(stored) == {"public", "private_blob"} and first["private"] not in json.dumps(stored)
    sec.lock()
    assert push.keys(db, sec) is None and push.public_key(db) == first["public"]
    assert push.ensure_keys(db, None) == first["public"]  # a locked vault changes nothing


def test_an_old_plaintext_vapid_key_moves_into_the_vault(db, monkeypatch):
    sec, _session = owner(db, monkeypatch)
    private, public = push._new_pair()
    db.set_setting("vapid", {"private": private, "public": public})
    assert push.public_key(db) is None  # not usable until it is in the vault
    assert push.ensure_keys(db, sec) == public
    assert "private" not in db.get_setting("vapid") and push.keys(db, sec)["private"] == private


def test_new_hints_are_pushed_once(db, monkeypatch, sent):
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('old', 'x', 'warn', 'Alt', 'b', '2026-11-01', '2026-11-01T00:00:00Z')")
    vault = subscribe(db, monkeypatch)  # hints that existed before do not arrive later
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('salary:1', 'salary', 'good', 'Dein Gehalt ist da', 'b', '2026-11-30', ?)",
               (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),))
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('info:1', 'review', 'info', 'Rückblick', 'b', '2026-11-30', ?)",
               (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),))
    # The salary and the Monatsrückblick are pushed (both on by default); each payload is a kind, never a text.
    assert push.notify_insights(db, vault=vault) == 2
    assert sorted(json.loads(data)["kind"] for _e, data in sent) == ["review", "salary"]
    assert all(set(json.loads(data)) == {"kind", "url"} for _e, data in sent)
    assert push.notify_insights(db, vault=vault) == 0


def test_nothing_is_sent_while_the_vault_is_locked(db, monkeypatch, sent):
    vault = subscribe(db, monkeypatch)
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('salary:1', 'salary', 'good', 'T', 'b', '2026-11-30', ?)",
               (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),))
    vault.lock()
    assert push.send(db, "test", vault=vault) == 0 and push.send(db, "test") == 0
    assert push.notify_insights(db, vault=vault) == 0
    assert db.scalar("SELECT notified FROM insights WHERE key='salary:1'") == 0  # waits for the unlock
    vault.unlock("lang-genug-1")
    assert push.notify_insights(db, vault=vault) == 1 and sent


def test_gone_devices_are_removed(db, monkeypatch):
    class Gone(pywebpush.WebPushException):
        def __init__(self):
            super().__init__("gone")
            self.response = type("R", (), {"status_code": 410})()

    def fail(*_args, **_kwargs):
        raise Gone()

    monkeypatch.setattr(pywebpush, "webpush", fail)
    vault = subscribe(db, monkeypatch)
    assert push.send(db, "test", "/#/start", vault=vault) == 0
    assert push.subscriptions(db) == []


def test_devices_are_bound_to_their_session(db, monkeypatch, sent):
    vault = subscribe(db, monkeypatch)
    session_id = push.subscriptions(db)[0]["session"]
    assert push.send(db, "test", vault=vault) == 1
    assert vault.end_session_id(session_id)
    assert push.subscriptions(db) == []  # removed with its session
    # Even a device whose session vanished without a prune gets nothing.
    other, other_session = owner(db, monkeypatch)
    push.subscribe(db, {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "x", "auth": "y"}},
                   session_id=other_session)
    db.set_setting("sessions", {})
    assert push.send(db, "test", vault=other) == 0 and push.subscriptions(db) == []


def test_endpoint_allowlist_and_subscription_checks(db, monkeypatch):
    _sec, session_id = owner(db, monkeypatch)
    keys = {"p256dh": "BPx", "auth": "a1"}
    for endpoint in ("https://push.example/abc", "http://web.push.apple.com/abc", "https://web.push.apple.com.evil.example/x",
                     "https://evil.example/web.push.apple.com", "", None, "https://web.push.apple.com/" + "a" * 1100):
        with pytest.raises(ValueError):
            push.subscribe(db, {"endpoint": endpoint, "keys": keys}, session_id=session_id)
    for bad_keys in (None, {}, {"p256dh": "x"}, {"p256dh": "<script>", "auth": "y"}, {"p256dh": 1, "auth": "y"}):
        with pytest.raises(ValueError):
            push.subscribe(db, {"endpoint": "https://web.push.apple.com/ok", "keys": bad_keys}, session_id=session_id)
    with pytest.raises(ValueError):
        push.subscribe(db, {"endpoint": "https://web.push.apple.com/ok", "keys": keys}, session_id="")
    item = push.subscribe(db, {"endpoint": "https://web.push.apple.com/ok", "keys": keys, "extra": "dropped"},
                          session_id=session_id)
    assert item["subscription"] == {"endpoint": "https://web.push.apple.com/ok", "keys": keys}
    assert item["confirmed"] is False and item["session"] == session_id
    assert push.check(db, "https://web.push.apple.com/ok", session_id)
    assert not push.check(db, "https://web.push.apple.com/ok", "0" * 16) and not push.check(db, "https://x", session_id)


def test_the_device_list_shows_hosts_not_endpoints(db, monkeypatch):
    subscribe(db, monkeypatch, endpoint="https://web.push.apple.com/SECRET-CAPABILITY")
    session_id = push.subscriptions(db)[0]["session"]
    listed = push.devices(db, session_id)
    assert listed[0]["host"] == "web.push.apple.com" and listed[0]["current"] is True
    assert "SECRET-CAPABILITY" not in json.dumps(listed)
    assert set(listed[0]) == {"id", "label", "created", "host", "confirmed", "current"}


def test_amounts_only_for_confirmed_devices(db, monkeypatch, sent):
    vault = subscribe(db, monkeypatch)
    db.set_setting("push_details", True)
    push.send(db, "low_balance", "/#/konten/1", 1234, vault=vault)
    assert "amount_cents" not in json.loads(sent[-1][1])  # not confirmed yet
    device = push.subscriptions(db)[0]["id"]
    assert push.confirm_device(db, device) and not push.confirm_device(db, "0" * 12)
    push.send(db, "low_balance", "/#/konten/1", 1234, vault=vault)
    assert json.loads(sent[-1][1]) == {"kind": "low_balance", "url": "/#/konten/1", "amount_cents": 1234}


def test_a_new_device_replaces_the_same_endpoint_and_the_list_is_capped(db, monkeypatch):
    _sec, session_id = owner(db, monkeypatch)
    keys = {"p256dh": "x", "auth": "y"}
    for n in range(12):
        push.subscribe(db, {"endpoint": f"https://web.push.apple.com/d{n}", "keys": keys}, session_id=session_id)
    push.subscribe(db, {"endpoint": "https://web.push.apple.com/d11", "keys": keys}, "neu", session_id=session_id)
    items = push.subscriptions(db)
    assert len(items) == push.MAX_DEVICES
    assert [i["subscription"]["endpoint"] for i in items].count("https://web.push.apple.com/d11") == 1
    assert items[-1]["label"] == "neu"


def test_a_long_send_never_brings_back_removed_devices(db, monkeypatch):
    """A Notfall-Sperre while a push is under way: the send must not write back its old list."""
    vault = subscribe(db, monkeypatch)
    calls = []

    def slow(subscription, data, **kw):
        calls.append(1)
        db.set_setting("push_subscriptions", [])  # meanwhile: everything removed

    monkeypatch.setattr(pywebpush, "webpush", slow)
    push.send(db, "test", vault=vault)
    assert calls and push.subscriptions(db) == []


def test_weekend_note_on_fridays_only(db, monkeypatch, sent):
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="DKB", type="giro")
    set_balance(db, account, 50000, "2026-11-27")
    vault = subscribe(db, monkeypatch)
    assert not push.weekend_note(db, datetime(2026, 11, 26, 18, 0), vault=vault)  # Thursday
    assert not push.weekend_note(db, datetime(2026, 11, 27, 9, 30))  # no vault: waits, not used up
    assert push.weekend_note(db, datetime(2026, 11, 27, 9, 30), vault=vault)  # Friday
    assert not push.weekend_note(db, datetime(2026, 11, 27, 20, 0), vault=vault)  # only once per week
    assert json.loads(sent[0][1]) == {"kind": "weekend", "url": "/#/start"}


# -- the API (security-model §3.11) --------------------------------------------------------------------

H = {"X-Kassensturz": "1"}
A = {**H, "X-Kassensturz-Activity": "1"}
DEVICE = {"endpoint": "https://web.push.apple.com/geraet-1", "keys": {"p256dh": "x", "auth": "y"}}


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from kassensturz.api.app import create_app
    from kassensturz.config import Config
    from kassensturz.db import Database

    from .auth_helpers import PASSWORD, fast_scrypt

    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
        yield client
    db.close()


def test_get_push_changes_nothing(api):
    db = api.app.state.ks.db
    first = api.get("/api/push").json()
    assert first["public_key"] and first["devices"] == [] and first["amounts"] is False
    db.execute("DELETE FROM settings WHERE key='vapid'")
    assert api.get("/api/push").json()["public_key"] is None and db.get_setting("vapid") is None


def test_a_new_device_needs_step_up_an_allowed_endpoint_and_tells_the_others(api, sent, monkeypatch):
    from kassensturz import security

    assert api.post("/api/push/subscribe", json={"subscription": DEVICE, "label": "iPhone"}, headers=A).status_code == 200
    attacker = {"endpoint": "https://push.evil.example/x", "keys": {"p256dh": "x", "auth": "y"}}
    r = api.post("/api/push/subscribe", json={"subscription": attacker}, headers=A)
    assert r.status_code == 400 and r.json()["detail"] == "Ungültiges Push-Abo."
    second = {"endpoint": "https://fcm.googleapis.com/fcm/send/geraet-2", "keys": {"p256dh": "x", "auth": "y"}}
    r = api.post("/api/push/subscribe", json={"subscription": second}, headers=A)
    assert r.status_code == 200 and r.json()["devices"] == 2
    # The first device hears about the new one; the new one does not get its own notice.
    notices = [(endpoint, json.loads(data)) for endpoint, data in sent]
    assert notices == [("https://web.push.apple.com/geraet-1", {"kind": "new_push_device", "url": "/#/einstellungen/sicherheit"})]
    # Without a fresh password entry: 403 step-up, nothing stored.
    real = security.time.time
    monkeypatch.setattr(security, "time", type("Later", (), {"time": staticmethod(lambda: real() + 130)}))
    third = {"endpoint": "https://web.push.apple.com/geraet-3", "keys": {"p256dh": "x", "auth": "y"}}
    r = api.post("/api/push/subscribe", json={"subscription": third}, headers=A)
    assert r.status_code == 403 and r.json()["step_up"] is True
    assert len(push.subscriptions(api.app.state.ks.db)) == 2


def test_check_list_confirm_and_remove(api, sent, monkeypatch):
    from fastapi.testclient import TestClient

    api.post("/api/push/subscribe", json={"subscription": DEVICE}, headers=A)
    assert api.post("/api/push/check", json={"endpoint": DEVICE["endpoint"]}, headers=H).json()["known"] is True
    assert api.post("/api/push/check", json={"endpoint": "https://web.push.apple.com/fremd"}, headers=H).json()["known"] is False
    other = TestClient(api.app)
    other.post("/api/auth/login", json={"password": "lang-genug-1"}, headers=H)
    check = other.post("/api/push/check", json={"endpoint": DEVICE["endpoint"]}, headers=H).json()
    assert check["known"] is False and check["public_key"] == api.get("/api/push").json()["public_key"]
    devices = api.get("/api/push").json()["devices"]
    assert len(devices) == 1 and devices[0]["host"] == "web.push.apple.com" and devices[0]["current"] is True
    assert "geraet-1" not in json.dumps(devices) and devices[0]["confirmed"] is False
    device_id = devices[0]["id"]
    assert other.get("/api/push").json()["devices"][0]["current"] is False
    from kassensturz import security

    real = security.time.time
    monkeypatch.setattr(security, "time", type("Later", (), {"time": staticmethod(lambda: real() + 130)}))
    assert api.post(f"/api/push/devices/{device_id}/confirm", headers=A).status_code == 403
    api.post("/api/auth/confirm", json={"password": "lang-genug-1"}, headers=H)
    assert api.post(f"/api/push/devices/{device_id}/confirm", headers=A).status_code == 200
    assert api.get("/api/push").json()["devices"][0]["confirmed"] is True
    assert api.post("/api/push/devices/000000000000/confirm", headers=A).status_code == 404
    # Removing is protective: no step-up.
    assert other.delete(f"/api/push/devices/{device_id}", headers=A).status_code == 200
    assert api.get("/api/push").json()["devices"] == []
    assert api.delete(f"/api/push/devices/{device_id}", headers=A).status_code == 404


def test_logout_removes_the_devices_of_that_session(api, sent):
    api.post("/api/push/subscribe", json={"subscription": DEVICE}, headers=A)
    assert push.subscriptions(api.app.state.ks.db)
    api.post("/api/auth/logout", headers=H)
    assert push.subscriptions(api.app.state.ks.db) == []


def test_the_test_push_needs_the_vault(api, sent):
    api.post("/api/push/subscribe", json={"subscription": DEVICE}, headers=A)
    assert api.post("/api/push/test", headers=A).json() == {"sent": 1}
    assert json.loads(sent[-1][1]) == {"kind": "test", "url": "/#/start"}
    api.app.state.ks.security.lock()
    r = api.post("/api/push/test", headers=A)
    assert r.status_code == 423 and r.json()["locked"] is True


def test_many_failed_logins_send_a_content_free_push(api, sent):
    import time as real_time

    from fastapi.testclient import TestClient

    api.post("/api/push/subscribe", json={"subscription": DEVICE}, headers=A)
    sent.clear()
    stranger = TestClient(api.app)
    for n in range(10):
        stranger.post("/api/auth/login", json={"password": f"falsch-falsch-{n}"}, headers={**H, "X-Forwarded-For": f"10.0.0.{n}"})
    deadline = real_time.time() + 5
    while not sent and real_time.time() < deadline:
        real_time.sleep(0.02)
    assert [json.loads(data) for _e, data in sent] == [{"kind": "failed_logins", "url": "/#/einstellungen/sicherheit"}]
