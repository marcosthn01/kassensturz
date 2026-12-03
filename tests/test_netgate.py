"""The network gate of the Mac installation (security-model §3.5 acceptance matrix)."""

from __future__ import annotations

import http.client
import os
import socket
import stat
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from kassensturz import netgate, selfcheck, tailnet
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database

from .auth_helpers import fast_scrypt
from .gate_helpers import HOST, IPAD, IPHONE, OWNER, AllClear, forwarded, gate_client, pins
from .mac_fixtures import perfect_mac, tools

H = {"X-Kassensturz": "1"}
PASSWORD = "ein-ganz-neues-passwort"


def mac_db(**pin_extra) -> Database:
    db = Database(":memory:")
    db.set_setting("security_migration", {"completed": True, "todos": []})
    db.set_setting("tailnet", pins(**pin_extra))
    return db


@pytest.fixture
def mac(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    config = Config(data_dir=tmp_path, mode="mac")
    db = mac_db()
    from kassensturz.security import Security

    Security(db).set_password(PASSWORD)
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    yield app
    db.close()


def test_a_request_from_a_pinned_device_of_the_owner_passes(mac):
    with gate_client(mac) as c:
        assert c.get("/api/auth/state").json()["setup"] is True
        assert c.post("/api/auth/login", json={"password": PASSWORD}, headers=H).status_code == 200
        assert c.get("/api/overview").status_code == 200
        assert c.get("/").status_code == 200


def refused(response) -> bool:
    return response.status_code == 403 and response.content == b""


@pytest.mark.parametrize("change", [
    {"client": ("100.101.102.103", 50000)},  # 1. not a loopback peer
    {"client": ("192.168.1.20", 50000)},
    {"headers": {"Host": "attacker.tail1234.ts.net"}},  # 2. foreign host (audit probe)
    {"headers": {"Host": f"{HOST}:443"}},  # 2. no port
    {"headers": {"Host": "mbp-7f3a.tail1234.ts.net.evil.example"}},
    {"headers": {"X-Forwarded-Proto": "http"}},  # 3.
    {"headers": {"X-Forwarded-For": "100.101.102.103, 100.101.102.104"}},  # 4. exactly one address
    {"headers": {"X-Forwarded-For": "100.101.102.200"}},  # 4. an unpinned tailnet node with a valid identity
    {"headers": {"X-Forwarded-For": "100.64.0.1"}},  # 4. the Mac itself is not pinned
    {"headers": {"X-Forwarded-For": "keine-adresse"}},
    {"headers": {"Tailscale-Funnel-Request": "?1"}},  # 5. Funnel, with a valid identity
    {"headers": {"tailscale-funnel-request": "1"}},
    {"headers": {"Tailscale_Funnel_Request": "1"}},  # 5. `_` variant
    {"login": "fremd@example.com"},  # 6. another user
    {"login": None},  # 6. no identity
    {"headers": {"Tailscale_User_Login": OWNER}, "login": None},  # 6. a variant a client wrote itself
    {"headers": {"X_Forwarded_For": "100.101.102.103"}},  # a forwarding header variant
])
def test_every_single_missing_condition_is_refused(mac, change):
    headers = dict(change.get("headers") or {})
    client_address = change.get("client", ("127.0.0.1", 50000))
    login = change["login"] if "login" in change else OWNER
    with gate_client(mac, login=login, headers=headers, client=client_address) as c:
        for path in ("/api/auth/state", "/api/health", "/", "/sw.js"):
            response = c.get(path)
            assert refused(response), (change, path)
            # Even the empty refusal carries the security headers (security-model §3.8).
            assert response.headers["x-frame-options"] == "DENY"


def test_a_missing_forwarding_header_is_refused(mac):
    for missing in ("X-Forwarded-For", "X-Forwarded-Proto"):
        headers = forwarded()
        headers.pop(missing)
        with TestClient(mac, base_url=f"https://{HOST}", headers=headers, client=("127.0.0.1", 50000)) as c:
            assert refused(c.get("/api/auth/state")), missing


def test_duplicate_headers_are_refused():
    base = [(b"host", HOST.encode()), (b"x-forwarded-proto", b"https"), (b"tailscale-user-login", OWNER.encode())]
    scope = {"type": "http", "method": "GET", "path": "/api/auth/state", "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 48484)}
    pinned = tailnet.parse_pins(pins())
    ok = base + [(b"x-forwarded-for", b"100.101.102.103")]
    assert netgate.check({**scope, "headers": ok}, pinned, "tcp", None) == (True, "allow")
    twice = ok + [(b"x-forwarded-for", b"100.101.102.104")]
    assert netgate.check({**scope, "headers": twice}, pinned, "tcp", None)[0] is False
    two_logins = ok + [(b"tailscale-user-login", OWNER.encode())]
    assert netgate.check({**scope, "headers": two_logins}, pinned, "tcp", None)[0] is False
    two_hosts = ok + [(b"host", HOST.encode())]
    assert netgate.check({**scope, "headers": two_hosts}, pinned, "tcp", None)[0] is False


def test_an_ipv6_address_of_a_pinned_device_passes(mac):
    with gate_client(mac, address="fd7a:115c:a1e0::1") as c:
        assert c.get("/api/auth/state").status_code == 200
    with gate_client(mac, IPAD) as c:
        assert c.get("/api/auth/state").status_code == 200


def test_the_identity_may_be_rfc2047_encoded():
    assert tailnet.decode_login("=?utf-8?q?m=C3=BCller=40example=2Ecom?=") == "müller@example.com"
    assert tailnet.decode_login("=?utf-8?b?bcO8bGxlckBleGFtcGxlLmNvbQ==?=") == "müller@example.com"
    assert tailnet.same_login("=?utf-8?q?max=40example=2Ecom?=", OWNER)
    assert tailnet.same_login("MAX@example.com", OWNER)
    assert not tailnet.same_login("max@example.com\x00", OWNER)
    assert not tailnet.same_login("", OWNER) and not tailnet.same_login(None, OWNER)


def test_an_encoded_identity_passes_the_gate(mac):
    with gate_client(mac, login="=?utf-8?q?max=40example=2Ecom?=") as c:
        assert c.get("/api/auth/state").status_code == 200


def test_removing_a_device_in_the_terminal_takes_effect_at_once(mac):
    db = mac.state.ks.db
    with gate_client(mac, IPAD) as c:
        assert c.get("/api/auth/state").status_code == 200
        db.set_setting("tailnet", pins(devices=[IPHONE]))  # kassensturz geraete entfernen ipad
        assert refused(c.get("/api/auth/state"))


def test_without_pins_only_local_health_answers(tmp_path):
    config = Config(data_dir=tmp_path, mode="mac")
    db = Database(":memory:")
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    with gate_client(app) as c:
        assert refused(c.get("/api/auth/state"))
    with TestClient(app, client=("127.0.0.1", 50000)) as bare:
        assert bare.get("/api/health").json() == {"ok": True}
        assert refused(bare.get("/api/auth/state"))
    db.set_setting("tailnet", {"host": "kein host", "owner_login": OWNER})  # malformed: refused, never guessed
    with gate_client(app) as c:
        assert refused(c.get("/api/auth/state"))
    db.close()


def test_health_from_a_bare_local_connection_only(mac):
    with TestClient(mac, client=("127.0.0.1", 50000), headers={"Host": "localhost"}) as bare:
        assert bare.get("/api/health").json() == {"ok": True}
        for path in ("/api/auth/state", "/api/overview", "/", "/sw.js"):
            assert refused(bare.get(path)), path
        assert refused(bare.post("/api/health"))
    with TestClient(mac, client=("100.101.102.200", 50000)) as remote:
        assert refused(remote.get("/api/health"))  # not loopback
    # A tailnet client of an unpinned node does not get through the health exemption.
    with gate_client(mac, address="100.101.102.200") as c:
        assert refused(c.get("/api/health"))


def test_the_mac_itself_only_when_pinned(tmp_path):
    """V1 (security-model §6): the pinned Mac's own address may arrive without an identity header (Tailscale
    could only ever name the Mac's owner for it); an identity that is present must still be the owner's, and
    every other device still needs it. Nothing in the database can widen this."""
    config = Config(data_dir=tmp_path, mode="mac")
    db = mac_db()
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    for login in (OWNER, None):
        with gate_client(app, address="100.64.0.1", login=login) as c:
            assert refused(c.get("/api/auth/state")), login  # the Mac is not pinned
    db.set_setting("tailnet", pins(mac_pinned=True))
    with gate_client(app, address="100.64.0.1") as c:
        assert c.get("/api/auth/state").status_code == 200
    with gate_client(app, address="100.64.0.1", login=None) as c:
        assert c.get("/api/auth/state").status_code == 200
    with gate_client(app, address="100.64.0.1", login="fremd@example.com") as c:
        assert refused(c.get("/api/auth/state"))  # a present identity must be the owner's
    with gate_client(app, login=None) as c:
        assert refused(c.get("/api/auth/state"))  # the exception is only for the Mac's own address
    with gate_client(app, IPAD, login=None) as c:
        assert refused(c.get("/api/auth/state"))
    # The old optional pins are ignored: they can neither let an unpinned Mac in nor drop the identity elsewhere.
    db.set_setting("tailnet", pins(mac_pinned=False, self_identity_optional=True, tailnet_lock_optional=True))
    with gate_client(app, address="100.64.0.1", login=None) as c:
        assert refused(c.get("/api/auth/state"))
    with gate_client(app, login=None) as c:
        assert refused(c.get("/api/auth/state"))
    db.close()


def test_dev_mode_has_no_gate(tmp_path):
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        assert c.get("/api/auth/state").status_code == 200
    db.close()


def test_the_socket_transport_accepts_only_its_own_socket():
    pinned = tailnet.parse_pins(pins())
    headers = [(b"host", HOST.encode()), (b"x-forwarded-proto", b"https"), (b"x-forwarded-for", b"100.101.102.103"),
               (b"tailscale-user-login", OWNER.encode())]
    base = {"type": "http", "method": "GET", "path": "/api/auth/state", "headers": headers}
    path = "/Users/max/Kassensturz-Daten/run/ks.sock"
    assert netgate.check({**base, "client": None, "server": (path, None)}, pinned, "socket", path)[0] is True
    assert netgate.check({**base, "client": ("127.0.0.1", 5), "server": (path, None)}, pinned, "socket", path) == (False, "not_local")
    assert netgate.check({**base, "client": None, "server": ("/tmp/other.sock", None)}, pinned, "socket", path)[0] is False
    assert netgate.check({**base, "client": None, "server": ("127.0.0.1", 48484)}, pinned, "socket", path)[0] is False


# -- serve freshness (gate condition 7) -------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_a_stale_serve_check_blocks_with_serve_unverified(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    config = Config(data_dir=data, mode="mac", port=48484, backup_dir=tmp_path / "Kassensturz-Sicherungen")
    db = mac_db(transport="tcp", serve_target="http://127.0.0.1:48484", port=48484)
    clock = Clock()
    service = selfcheck.SelfCheckService(config, db, tools=tools(perfect_mac()), home=tmp_path, clock=clock,
                                         canary=lambda _p: "denied")
    app = create_app(config, db=db, scheduler=False, checks=service)
    with gate_client(app) as c:
        # Before the first check nothing is served.
        assert c.get("/api/overview").json()["blocked"] == "serve_unverified"
        assert c.get("/api/auth/state").json()["blocked"] == "serve_unverified"
        service.run_full()
        assert service.blocked() is None
        assert c.get("/api/auth/state").json()["blocked"] is None
        clock.now += 119
        assert service.blocked() is None
        clock.now += 2  # 121 s after the last successful serve check
        response = c.get("/api/overview")
        assert response.status_code == 503 and response.json()["blocked"] == "serve_unverified"
        assert "Tailscale" in response.json()["detail"]
        service.run_fast()  # the 60-s loop
        assert c.get("/api/auth/state").json()["blocked"] is None
    db.close()


# -- transport: socket or loopback port, never a network address ------------------------------------


def test_serve_refuses_a_network_address(tmp_path, monkeypatch):
    from kassensturz.__main__ import main

    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_MODE", "dev")
    monkeypatch.setattr("kassensturz.logsetup.setup", lambda *_a, **_k: None)
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    monkeypatch.setenv("KASSENSTURZ_HOST", "192.168.1.5")
    assert main(["serve"]) == 2
    monkeypatch.setenv("KASSENSTURZ_MODE", "mac")
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    with pytest.raises(SystemExit) as stopped:
        main(["serve", "--cert", "x.pem"])  # --cert and --key are gone
    assert stopped.value.code == 2


def test_a_taken_port_makes_the_mac_server_exit_2(tmp_path, monkeypatch):
    from kassensturz import __main__ as cli

    monkeypatch.setattr("kassensturz.logsetup.setup", lambda *_a, **_k: None)
    squatter = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    squatter.bind(("127.0.0.1", 0))
    squatter.listen(1)
    try:
        config = Config(data_dir=tmp_path, mode="mac", transport="tcp", port=squatter.getsockname()[1])
        with pytest.raises(cli.StartError):
            cli.bind_listener(config)
        assert cli.serve(config) == 2
    finally:
        squatter.close()


def test_the_socket_is_private_and_single(tmp_path):
    from kassensturz import __main__ as cli

    config = Config(data_dir=tmp_path, mode="mac", transport="socket")
    sock = cli.bind_listener(config)
    try:
        path = config.socket_file
        assert stat.S_ISSOCK(os.lstat(path).st_mode)
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.lstat(path.parent).st_mode) == 0o700
        with pytest.raises(cli.StartError, match="läuft schon"):
            cli.bind_listener(config)  # a second server never starts on a live socket
    finally:
        sock.close()
    again = cli.bind_listener(config)  # a stale socket file from the last run is replaced
    again.close()
    os.unlink(config.socket_file)
    config.socket_file.write_text("kein socket")
    with pytest.raises(cli.StartError):
        cli.bind_listener(config)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str):
        super().__init__("localhost", timeout=5)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(self.unix_path)


def test_end_to_end_over_the_real_unix_socket(tmp_path, monkeypatch):
    """uvicorn on our own socket: the gate sees the socket as the server and no client address."""
    from kassensturz import __main__ as cli

    fast_scrypt(monkeypatch)
    config = Config(data_dir=tmp_path, mode="mac", transport="socket")
    db = mac_db()
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    sock = cli.bind_listener(config)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", proxy_headers=False, log_config=None,
                                           access_log=False, lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started

        def get(path: str, headers: dict) -> tuple[int, bytes]:
            conn = _UnixConnection(str(config.socket_file))
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            body = response.read()
            conn.close()
            return response.status, body

        assert get("/api/health", {"Host": "localhost"}) == (200, b'{"ok":true}')
        assert get("/api/auth/state", {"Host": "localhost"})[0] == 403
        status, body = get("/api/auth/state", {"Host": HOST, **forwarded()})
        assert status == 200 and b'"setup"' in body
        assert get("/api/auth/state", {"Host": HOST, **forwarded(address="100.101.102.200")})[0] == 403
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        db.close()


# -- OWN-07: an unpinned device of the owner gets a word, not a blank page -----------------------------------

SAFARI = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def _explained(response) -> bool:
    body = response.content.decode("utf-8")
    return (response.status_code == 403 and response.headers["content-type"].startswith("text/html")
            and "Dieses Gerät ist für Kassensturz nicht freigegeben." in body
            and "Öffne Kassensturz auf deinem iPhone." in body
            and "Ein weiteres Gerät erlaubst du am Mac:<br><code>kassensturz geraete hinzufuegen</code>" in body)


def test_an_unpinned_device_of_the_owner_gets_a_fixed_german_page(mac):
    # Another device of the owner (his identity), and Safari on the Mac itself (its own address, no identity).
    for kwargs in ({"address": "100.101.102.200"}, {"address": "100.64.0.1", "login": None}):
        with gate_client(mac, headers=SAFARI, **kwargs) as c:
            for path in ("/", "/sw.js", "/#/start", "/irgendwas"):
                response = c.get(path)
                assert _explained(response), (kwargs, path)
                body = response.content.decode("utf-8").lower()
                assert "<script" not in body and "src=" not in body and "href=" not in body and "http" not in body
                # The same security headers as every answer; never cached.
                assert response.headers["x-frame-options"] == "DENY"
                assert "script-src 'self'" in response.headers["content-security-policy"]
                assert response.headers["cache-control"] == "no-store"
            # API requests, other methods and clients that do not ask for a page keep the empty 403.
            assert refused(c.get("/api/auth/state"))
            assert refused(c.get("/api/health"))
            assert refused(c.post("/", headers=H))
            assert refused(c.get("/", headers={"Accept": "*/*"}))
            head = c.head("/")
            assert head.status_code == 403 and head.content == b""


def test_strangers_keep_the_empty_refusal_even_with_a_browser(mac):
    for kwargs in ({"address": "100.101.102.200", "login": "fremd@example.com"},  # another user's device
                   {"address": "100.101.102.200", "login": None},  # no identity, not the Mac
                   {"headers": {**SAFARI, "Tailscale-Funnel-Request": "?1"}},  # Funnel
                   {"client": ("192.168.1.20", 50000)}):  # not through tailscale serve
        headers = kwargs.pop("headers", SAFARI)
        with gate_client(mac, headers=headers, **kwargs) as c:
            assert refused(c.get("/")), kwargs
    # A pinned device still gets the app.
    with gate_client(mac, headers=SAFARI) as c:
        assert c.get("/").status_code == 200


def test_the_page_names_a_real_command():
    from kassensturz.__main__ import build_parser

    args = build_parser().parse_args(["geraete", "hinzufuegen"])
    assert args.aktion == "hinzufuegen"
    assert b"kassensturz geraete hinzufuegen" in netgate.UNPINNED_PAGE
