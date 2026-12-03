"""Login, sessions, idle lock and step-up (security-model §3.6, §3.7)."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from kassensturz import push, security, security_migration
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.security import Security, check_password_policy, password_problem

from .auth_helpers import fast_scrypt
from .gate_helpers import AllClear, gate_client
from .test_api import add_eb, fake_eb  # noqa: F401 - fixture

H = {"X-Kassensturz": "1"}
A = {**H, "X-Kassensturz-Activity": "1"}
PASSWORD = "lang-genug-1"
NEW_PASSWORD = "ein-ganz-neues-passwort"
HOST = "mbp-7f3a.tail1234.ts.net"
IPHONE = {"stable_id": "nIPHONE1CNTRL", "name": "iPhone von Max", "ips": ["100.101.102.103", "fd7a:115c:a1e0::1"]}
IPAD = {"stable_id": "nIPAD22CNTRL", "name": "iPad", "ips": ["100.101.102.104"]}
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/18.1 Mobile/15E148 Safari/604.1")


class Clock:
    """Stands in for the `time` module inside kassensturz.security."""

    def __init__(self, now: float | None = None):
        self.now = time.time() if now is None else now

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(security, "time", fake)
    return fake


@pytest.fixture
def client(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        yield c
    db.close()


@pytest.fixture
def owner(client):
    assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
    return client


def mac_app(tmp_path, monkeypatch, *, password: str = NEW_PASSWORD, db: Database | None = None):
    """A mac-mode server after `kassensturz setup`: migration done, tailnet pinned (iPhone, iPad)."""
    fast_scrypt(monkeypatch)
    config = Config(data_dir=tmp_path)
    config.mode = "mac"
    db = db or Database(":memory:")
    security_migration.prepare(db, tmp_path, tempdir=tmp_path / "none")
    security_migration.finish(db, password, old_vault_key=None)
    db.set_setting("tailnet", {"host": HOST, "owner_login": "max@example.com", "self_ips": ["100.64.0.1"],
                               "devices": [IPHONE, IPAD]})
    # The self-check needs a real Mac; the network gate is real (tests/gate_helpers.py).
    return create_app(config, db=db, scheduler=False, checks=AllClear()), db


def mac_client(app, device=IPHONE, **kwargs) -> TestClient:
    """What `tailscale serve` forwards from a pinned device of the owner (kassensturz/netgate.py)."""
    return gate_client(app, device, **kwargs)


# -- password policy ------------------------------------------------------------------------------


def test_the_password_policy():
    assert password_problem(PASSWORD) is None
    assert "mindestens 12" in password_problem("elf-zeichen")
    assert "zu lang" in password_problem("x" * 1025)
    assert password_problem("x" * 1024) is None
    assert "kassensturz" in password_problem("Mein-KassenSturz-2026")
    # The bundled list of the 10,000 most common passwords (SecLists), case-insensitive.
    assert "häufigsten" in password_problem("unbelievable")
    assert "häufigsten" in password_problem("UnBelievable")
    assert "häufigsten" in password_problem("scandinavian ")
    assert password_problem("") and password_problem(None) and password_problem(1234567890123)
    with pytest.raises(security.PasswordPolicyError):
        check_password_policy("kurz")


def test_the_common_password_list_is_bundled():
    words = security.common_passwords()
    assert words is not None and len(words) >= 9990
    assert {"password", "123456", "qwerty"} <= words


def test_without_the_list_no_new_password_is_set(monkeypatch, tmp_path):
    """Fail closed: a cut or missing list refuses new passwords; logging in keeps working."""
    monkeypatch.setattr(security, "COMMON_PASSWORDS", tmp_path / "fehlt.txt")
    security.common_passwords.cache_clear()
    try:
        assert password_problem(PASSWORD) == security.LIST_MISSING
        assert password_problem(PASSWORD, require_list=False) is None
        (tmp_path / "kurz.txt").write_text("password\n123456\n")
        monkeypatch.setattr(security, "COMMON_PASSWORDS", tmp_path / "kurz.txt")
        security.common_passwords.cache_clear()
        assert password_problem(PASSWORD) == security.LIST_MISSING  # obviously cut short
    finally:
        security.common_passwords.cache_clear()


def test_the_migration_uses_the_same_policy():
    with pytest.raises(security_migration.MigrationError, match="häufigsten"):
        security_migration.check_new_password("Unbelievable")
    security_migration.check_new_password(NEW_PASSWORD)


# -- the password is set only in the Terminal -----------------------------------------------------


def test_password_change_over_the_network_is_gone(owner):
    response = owner.post("/api/password", json={"old": PASSWORD, "new": NEW_PASSWORD}, headers=A)
    assert response.status_code == 403 and "kassensturz passwort" in response.json()["detail"]
    assert owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H).status_code == 200


def test_setup_works_once_in_dev_mode(client):
    assert client.post("/api/auth/setup", json={"password": "unbelievable"}, headers=H).status_code == 400
    assert client.post("/api/auth/setup", json={"password": 123456789012345}, headers=H).status_code == 400
    assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
    again = client.post("/api/auth/setup", json={"password": NEW_PASSWORD}, headers=H)
    assert again.status_code == 401 and "bereits" in again.json()["detail"]


def test_mac_mode_has_no_password_endpoint(tmp_path, monkeypatch):
    app, db = mac_app(tmp_path, monkeypatch)
    with mac_client(app) as c:
        r = c.post("/api/auth/setup", json={"password": "noch-ein-passwort-1"}, headers=H)
        assert r.status_code == 403 and "kassensturz setup" in r.json()["detail"]
        assert c.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H).status_code == 200
        assert c.post("/api/password", json={"old": NEW_PASSWORD, "new": "x" * 20}, headers=H).status_code == 403
        assert c.patch("/api/settings", json={"auto_unlock": True, "password": NEW_PASSWORD}, headers=A).status_code == 400
        assert c.patch("/api/settings", json={"password": NEW_PASSWORD}, headers=A).status_code == 400
    db.close()


def test_a_weak_old_password_logs_in_but_blocks_until_changed_in_the_terminal(tmp_path, monkeypatch):
    from kassensturz import cli_auth
    from cryptography.fernet import Fernet

    app, db = mac_app(tmp_path, monkeypatch)
    # A password from before the policy (it was shorter): stored as it would have been.
    Security(db)._store_password("kurz-alt", Fernet.generate_key())
    db.execute("UPDATE settings SET value=json_set(value, '$.weak', json('false')) WHERE key='auth'")
    with mac_client(app) as c:
        assert c.post("/api/auth/login", json={"password": "kurz-alt"}, headers=H).status_code == 200
        blocked = c.get("/api/overview")
        assert blocked.status_code == 503 and blocked.json()["blocked"] == "password_change"
        assert "kassensturz passwort" in blocked.json()["detail"]
        assert c.get("/api/auth/state").json()["blocked"] == "password_change"
        answers = iter(["kurz-alt", NEW_PASSWORD, NEW_PASSWORD])
        assert cli_auth.passwort(Config(data_dir=tmp_path), ask=lambda _p: next(answers), say=lambda _l: None,
                                 security=Security(db)) == 0
        assert c.get("/api/auth/state").json()["blocked"] is None
        assert c.get("/api/overview").status_code == 401  # every device signed out by the change
        assert c.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H).status_code == 200
        assert c.get("/api/overview").status_code == 200
    db.close()


# -- cookie --------------------------------------------------------------------------------------


def test_the_mac_cookie_is_host_prefixed_strict_and_30_days(tmp_path, monkeypatch):
    app, db = mac_app(tmp_path, monkeypatch)
    with mac_client(app) as c:
        r = c.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H)
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("__Host-ks_session=")
        parts = {p.strip().split("=")[0].lower() for p in cookie.split(";")}
        assert {"secure", "httponly", "path", "samesite", "max-age"} <= parts and "domain" not in parts
        assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
        assert "Max-Age=2592000" in cookie and "Path=/" in cookie
        assert c.get("/api/overview").status_code == 200
        # The dev cookie name means nothing in mac mode.
        token = c.cookies.get("__Host-ks_session")
        other = mac_client(app, cookies={"ks_session": token})
        assert other.get("/api/overview").status_code == 401
    db.close()


def test_the_dev_cookie(owner):
    cookie = owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H).headers["set-cookie"]
    assert cookie.startswith("ks_session=") and "HttpOnly" in cookie and "Max-Age=2592000" in cookie


# -- idle lock -------------------------------------------------------------------------------------


def test_only_user_activity_keeps_the_session_open(owner, clock):
    owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    start = clock.now
    clock.now = start + 200
    assert owner.get("/api/overview").status_code == 200  # no header: does not count
    clock.now = start + 290
    for path in ("/api/jobs", "/api/auth/state"):
        owner.get(path, headers=A)  # polling never counts, even with the header
    clock.now = start + 301
    locked = owner.get("/api/overview", headers=A)
    assert locked.status_code == 401 and locked.json()["locked"] is True and "login" not in locked.json()
    assert owner.get("/api/auth/state").json()["locked"] is True
    # A locked session cannot be woken by the activity header, only by the password.
    clock.now = start + 302
    assert owner.get("/api/accounts", headers=A).status_code == 401
    wrong = owner.post("/api/auth/unlock", json={"password": "falsch-falsch-1"}, headers=H)
    assert wrong.status_code == 401 and wrong.json()["detail"] == "Falsches Passwort."
    assert owner.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H).status_code == 200
    assert owner.get("/api/auth/state").json()["locked"] is False


def test_activity_moves_the_idle_timer(owner, clock):
    start = clock.now
    clock.now = start + 250
    assert owner.get("/api/accounts", headers=A).status_code == 200
    clock.now = start + 500  # 250 s after the last activity
    assert owner.get("/api/overview").status_code == 200
    clock.now = start + 551
    assert owner.get("/api/overview").status_code == 401


def test_the_idle_lock_can_be_set_and_lengthening_needs_step_up(owner, clock):
    start = clock.now
    assert owner.patch("/api/settings", json={"idle_lock_minutes": 2}, headers=A).status_code == 200  # shorter: fine
    clock.now = start + 121
    assert owner.get("/api/overview").status_code == 401
    assert owner.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H).status_code == 200
    for bad in (0, 16, "5", True, 2.5):
        assert owner.patch("/api/settings", json={"idle_lock_minutes": bad}, headers=A).status_code == 400
    clock.now += 100
    assert owner.get("/api/accounts", headers=A).status_code == 200  # 100 s < 2 min: still open, timer restarts
    clock.now += 60  # the unlock (a password entry) is 160 s old now
    r = owner.patch("/api/settings", json={"idle_lock_minutes": 10}, headers=A)
    assert r.status_code == 403 and r.json()["step_up"] is True
    assert owner.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H).status_code == 200
    assert owner.patch("/api/settings", json={"idle_lock_minutes": 10}, headers=A).status_code == 200
    assert owner.get("/api/settings").json()["idle_lock_minutes"] == 10


def test_unlock_needs_a_session(client):
    client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
    anonymous = TestClient(client.app)
    r = anonymous.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H)
    assert r.status_code == 401 and r.json()["login"] is True
    r = anonymous.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H)
    assert r.status_code == 401 and r.json()["login"] is True


def test_sessions_end_after_30_days(owner, clock):
    start = clock.now
    for day in range(1, 30):  # used every day: still a full login after 30 days
        clock.now = start + day * 86400
        owner.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H)
    clock.now = start + 30 * 86400 + 1
    r = owner.get("/api/overview")
    assert r.status_code == 401 and r.json()["login"] is True
    assert owner.app.state.ks.db.get_setting("sessions") == {}


def test_a_session_ended_in_the_terminal_stays_ended(owner, clock):
    """`kassensturz notfall`/`passwort` empty the sessions while the server runs: no write brings them back."""
    db = owner.app.state.ks.db
    clock.now += 10
    assert owner.get("/api/accounts", headers=A).status_code == 200
    db.set_setting("sessions", {})  # another process
    clock.now += 10
    assert owner.get("/api/accounts", headers=A).status_code == 401
    assert db.get_setting("sessions") == {}
    owner.app.state.ks.security.touch(security.SessionInfo(key="a" * 64, id="b" * 16, record={}, locked=False))
    assert db.get_setting("sessions") == {}


def test_auth_state_is_minimal(owner):
    state = owner.get("/api/auth/state").json()
    assert set(state) == {"setup", "logged_in", "locked", "blocked", "test_instance", "demo_password"}
    assert state == {"setup": True, "logged_in": True, "locked": False, "blocked": None, "test_instance": False,
                     "demo_password": None}
    assert TestClient(owner.app).get("/api/auth/state").json()["logged_in"] is False


# -- step-up -------------------------------------------------------------------------------------


def test_step_up_for_sensitive_actions(owner, clock, fake_eb):
    ks = owner.app.state.ks
    connection = add_eb(owner)
    # Not a cash book: its bookings may be older than the account (RN4-03 applies only to the cash book).
    account = owner.post("/api/accounts", json={"name": "Bar", "type": "other", "balance": "10"}, headers=A).json()["id"]
    owner.post("/api/transactions", json={"account_id": account, "amount": "-5", "date": "2026-11-20",
                                          "merchant": "Bäcker"}, headers=A)
    empty = owner.post("/api/accounts", json={"name": "Leer", "type": "cash"}, headers=A).json()["id"]
    clock.now += 121  # the login's password entry is too old now
    actions = [
        ("post", f"/api/connections/{connection}/authorize", None),
        ("patch", f"/api/connections/{connection}", {"name": "Giro"}),
        ("delete", f"/api/connections/{connection}", None),
        ("post", "/api/wallet/token", None),
        ("delete", f"/api/accounts/{account}", None),
        ("patch", "/api/settings", {"push_details": True}),
        ("post", "/api/push/subscribe", {"subscription": {"endpoint": "https://web.push.apple.com/x",
                                                          "keys": {"p256dh": "x", "auth": "y"}}}),
    ]
    for method, path, body in actions:
        kwargs = {"headers": A, **({"json": body} if body is not None else {})}
        r = getattr(owner, method)(path, **kwargs) if method != "delete" else owner.delete(path, headers=A)
        assert r.status_code == 403 and r.json() == {"detail": "Bitte bestätige das mit deinem Passwort.", "step_up": True}, path
    # Nothing happened.
    assert ks.db.scalar("SELECT name FROM connections WHERE id=?", (connection,)) == "DKB"
    assert ks.db.scalar("SELECT 1 FROM accounts WHERE id=?", (account,))
    assert ks.db.get_setting("push_details") is None and push.subscriptions(ks.db) == []
    # Protective or harmless actions need no step-up.
    assert owner.patch(f"/api/connections/{connection}", json={"auto_sync": False}, headers=A).status_code == 200
    assert owner.patch("/api/settings", json={"push_details": False}, headers=A).status_code == 200
    assert owner.delete(f"/api/accounts/{empty}", headers=A).status_code == 200
    # The password confirms for 120 seconds.
    assert owner.post("/api/auth/confirm", json={"password": "falsch-falsch-1"}, headers=H).status_code == 401
    confirm = owner.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H)
    assert confirm.status_code == 200 and confirm.json() == {"ok": True, "valid_seconds": 120}
    assert owner.patch(f"/api/connections/{connection}", json={"name": "Giro"}, headers=A).status_code == 200
    assert owner.post(f"/api/connections/{connection}/authorize", headers=A).status_code == 200
    assert owner.post("/api/wallet/token", headers=A).status_code == 200
    assert owner.patch("/api/settings", json={"push_details": True}, headers=A).status_code == 200
    assert owner.delete(f"/api/accounts/{account}", headers=A).status_code == 200
    clock.now += 121
    assert owner.delete(f"/api/connections/{connection}", headers=A).status_code == 403
    owner.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H)
    assert owner.delete(f"/api/connections/{connection}", headers=A).status_code == 200


def test_confirm_needs_an_unlocked_session(owner, clock):
    clock.now += 301
    r = owner.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H)
    assert r.status_code == 401 and r.json()["locked"] is True


# -- session list ------------------------------------------------------------------------------------


def test_session_list_and_sign_out(tmp_path, monkeypatch):
    app, db = mac_app(tmp_path, monkeypatch)
    with mac_client(app) as phone, mac_client(app, IPAD, ) as tablet:
        phone.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H)
        tablet.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H)
        items = phone.get("/api/sessions").json()
        assert len(items) == 2
        assert set(items[0]) == {"id", "label", "device", "created", "last_used", "locked", "current"}
        mine = next(i for i in items if i["current"])
        assert mine["label"] == "iPhone · Safari" and mine["device"] == "iPhone von Max"
        other = next(i for i in items if not i["current"])
        assert other["device"] == "iPad"
        # The raw token and its hash never leave the server.
        raw = json.dumps(items)
        assert phone.cookies.get("__Host-ks_session") not in raw
        assert all(len(i["id"]) == 16 for i in items)
        assert phone.delete(f"/api/sessions/{other['id']}", headers=A).json() == {"ok": True, "current": False}
        assert tablet.get("/api/overview").status_code == 401
        assert phone.delete("/api/sessions/0123456789abcdef", headers=A).status_code == 404
        assert phone.delete("/api/sessions/nicht-hex", headers=A).status_code == 404
        own = phone.delete(f"/api/sessions/{mine['id']}", headers=A)
        assert own.json() == {"ok": True, "current": True} and own.headers["clear-site-data"] == '"cache", "storage"'
        assert phone.get("/api/overview").status_code == 401
    db.close()


def test_logout_wipes_the_device(owner):
    r = owner.post("/api/auth/logout", headers=H)
    assert r.status_code == 200 and r.headers["clear-site-data"] == '"cache", "storage"'
    assert "ks_session=" in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
    assert owner.get("/api/overview").status_code == 401


# -- throttle and CSRF ---------------------------------------------------------------------------------


def test_the_throttle_counts_per_pinned_device(tmp_path, monkeypatch):
    app, db = mac_app(tmp_path, monkeypatch)
    alerts = []
    app.state.ks.security.on_failed_logins = lambda: alerts.append(1)
    with mac_client(app) as phone, mac_client(app, IPAD) as tablet:
        for _ in range(5):
            assert phone.post("/api/auth/login", json={"password": "falsch-falsch-1"}, headers=H).status_code == 401
        blocked = phone.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H)
        assert blocked.status_code == 401 and "warten" in blocked.json()["detail"]
        # The other device is not affected (the client address is the pinned device, not rotatable).
        assert tablet.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers=H).status_code == 200
        for _ in range(5):
            tablet.post("/api/auth/login", json={"password": "falsch-falsch-2"}, headers=H)
        assert alerts == [1]  # 10 failures within 15 minutes: one alert
    db.close()


def test_the_origin_must_be_ours(tmp_path, monkeypatch):
    app, db = mac_app(tmp_path, monkeypatch)
    with mac_client(app) as c:
        for origin in ("https://evil.example", "null", f"http://{HOST}", f"https://{HOST}.evil.example"):
            r = c.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers={**H, "Origin": origin})
            assert r.status_code == 403, origin
        ok = c.post("/api/auth/login", json={"password": NEW_PASSWORD}, headers={**H, "Origin": f"https://{HOST}"})
        assert ok.status_code == 200
        assert c.post("/api/auth/login", json={"password": NEW_PASSWORD},
                      headers={**H, "Origin": f"https://{HOST.upper()}:443"}).status_code == 200
    db.close()


def test_the_origin_in_dev_mode(owner):
    assert owner.post("/api/refresh", headers={**H, "Origin": "http://testserver"}).status_code == 200
    assert owner.post("/api/refresh", headers={**H, "Origin": "http://evil.example"}).status_code == 403


# -- test instance -----------------------------------------------------------------------------------


def test_a_test_instance_has_its_password_from_the_start(monkeypatch, tmp_path):
    fast_scrypt(monkeypatch)
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    config = Config(data_dir=tmp_path, test_instance=True)
    db = Database(":memory:")
    with TestClient(create_app(config, db=db, scheduler=False)) as c:
        assert c.get("/api/auth/state").json()["demo_password"] == "kassensturz-demo"
        assert c.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H).status_code == 200
        assert c.get("/api/overview").status_code == 200  # weak, but a test copy is never blocked for it
    db.close()
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "kurz")  # the owner's Render copy: honoured as it is
    db = Database(":memory:")
    with TestClient(create_app(config, db=db, scheduler=False)) as c:
        assert c.get("/api/auth/state").json()["demo_password"] is None
        assert c.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H).status_code == 401
        assert c.post("/api/auth/login", json={"password": "kurz"}, headers=H).status_code == 200
    db.close()


def test_the_serve_command_sets_the_test_password_before_anything(monkeypatch, tmp_path):
    from kassensturz.__main__ import prepare_password

    fast_scrypt(monkeypatch)
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    config = Config(data_dir=tmp_path / "test", test_instance=True)
    assert prepare_password(config) == ["Demo-Passwort gesetzt (steht auf der Anmeldeseite)"]
    assert prepare_password(config) == []
    db = Database(config.db_path)
    Security(db).verify_password("kassensturz-demo")
    assert Security(db).is_demo_password()
    db.close()
    # A development copy (the web lane's demo servers) takes its environment password as it is.
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "kassensturz-test")
    dev = Config(data_dir=tmp_path / "dev")
    assert prepare_password(dev) == ["Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt"]
    db = Database(dev.db_path)
    Security(db).verify_password("kassensturz-test")
    assert not Security(db).is_demo_password()
    db.close()
    # On the Mac it is ignored: the password comes only from the Terminal.
    mac = Config(data_dir=tmp_path / "mac")
    mac.mode = "mac"
    assert "nicht beachtet" in prepare_password(mac)[0]
    assert "KASSENSTURZ_INITIAL_PASSWORD" not in __import__("os").environ
    assert not (tmp_path / "mac").exists()
    assert prepare_password(Config(data_dir=tmp_path / "leer")) == []


def test_a_new_login_ends_the_session_the_browser_had(owner):
    db = owner.app.state.ks.db
    assert len(db.get_setting("sessions")) == 1
    owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    owner.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    assert len(db.get_setting("sessions")) == 1
    assert owner.get("/api/overview").status_code == 200
