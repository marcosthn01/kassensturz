import json
from datetime import datetime

import pywebpush

from kassensturz import push
from kassensturz.engine.importer import ensure_account, set_balance


def _subscribe(db):
    return push.subscribe(db, {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "x", "auth": "y"}}, "iPhone")


def test_vapid_keys_are_created_once(db):
    first = push.keys(db)
    assert len(first["public"]) == 87  # 65 bytes, base64url without padding
    assert push.keys(db) == first


def test_new_hints_are_pushed_once(db, monkeypatch):
    sent = []
    monkeypatch.setattr(pywebpush, "webpush", lambda subscription, data, **kw: sent.append(data))
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('old', 'x', 'warn', 'Alt', 'b', '2026-11-01', '2026-11-01T00:00:00Z')")
    _subscribe(db)  # hints that existed before do not arrive later
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('salary:1', 'salary', 'good', 'Dein Gehalt ist da', 'b', '2026-11-30', ?)",
               (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),))
    db.execute("INSERT INTO insights(key, type, severity, title, body, date, created_at) VALUES('info:1', 'review', 'info', 'Rückblick', 'b', '2026-11-30', ?)",
               (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),))
    # The salary and the Monatsrückblick are pushed (both on by default); each payload is a kind, never a text.
    assert push.notify_insights(db) == 2
    assert sorted(json.loads(item)["kind"] for item in sent) == ["review", "salary"]
    assert all(set(json.loads(item)) == {"kind", "url"} for item in sent)
    assert push.notify_insights(db) == 0


def test_gone_devices_are_removed(db, monkeypatch):
    class Gone(pywebpush.WebPushException):
        def __init__(self):
            super().__init__("gone")
            self.response = type("R", (), {"status_code": 410})()

    def fail(*_args, **_kwargs):
        raise Gone()

    monkeypatch.setattr(pywebpush, "webpush", fail)
    _subscribe(db)
    assert push.send(db, "t", "b") == 0
    assert push.subscriptions(db) == []


def test_weekend_note_on_fridays_only(db, monkeypatch):
    sent = []
    monkeypatch.setattr(pywebpush, "webpush", lambda subscription, data, **kw: sent.append(data))
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="DKB", type="giro")
    set_balance(db, account, 50000, "2026-11-27")
    _subscribe(db)
    assert not push.weekend_note(db, datetime(2026, 11, 26, 18, 0))  # Thursday
    assert push.weekend_note(db, datetime(2026, 11, 27, 9, 30))  # Friday
    assert not push.weekend_note(db, datetime(2026, 11, 27, 20, 0))  # only once per week
    assert json.loads(sent[0]) == {"kind": "weekend", "url": "/#/start"}
