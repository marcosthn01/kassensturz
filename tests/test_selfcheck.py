"""Self-check (security-model §4.7): fixture outputs → each block case gives exit 2 and 503; garbled
output is `unknown`, never `ok`."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kassensturz import macos, selfcheck
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.macos import reply

from .auth_helpers import fast_scrypt
from .gate_helpers import HOST, IPAD, IPHONE, gate_client, pins
from .mac_fixtures import TS, lsof_line, node, perfect_mac, serve_json, status_json, tools

H = {"X-Kassensturz": "1"}


class Clock:
    def __init__(self):
        self.now = 5000.0

    def __call__(self):
        return self.now


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A correctly set-up Mac: data folder, pins, migration done; tools answer like `perfect_mac()`."""
    fast_scrypt(monkeypatch)
    monkeypatch.setitem(selfcheck.CHECKS, "packages", lambda env: selfcheck._r("packages", "ok", "fest"))
    home = tmp_path
    data = home / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    backups = home / "Kassensturz-Sicherungen"
    config = Config(data_dir=data, mode="mac", port=48484, backup_dir=backups)
    db = Database(":memory:")
    db.set_setting("security_migration", {"completed": True, "todos": []})
    db.set_setting("tailnet", pins(transport="tcp", serve_target="http://127.0.0.1:48484", port=48484,
                                   self_stable_id="nMAC1CNTRL"))

    class Mac:
        pass

    m = Mac()
    m.config, m.db, m.home, m.responses, m.clock, m.canary = config, db, home, perfect_mac(), Clock(), "denied"

    def service(**kwargs):
        return selfcheck.SelfCheckService(config, db, tools=tools(m.responses), home=home, clock=m.clock,
                                          canary=lambda _p: m.canary, me="max", **kwargs)

    m.service = service
    yield m
    db.close()


def statuses(results) -> dict:
    return {r.id: r.status for r in results}


def test_a_correct_mac_blocks_nothing(mac):
    service = mac.service()
    results = service.run_full()
    found = statuses(results)
    for check_id in ("mode", "sandbox", "filevault", "bind", "tailscale", "devices", "serve", "peers", "tailnet_lock",
                     "node_key", "local_users", "connectors", "eb_consent", "eb_app", "vault", "files", "timemachine",
                     "macos", "packages", "push", "emergency", "migration"):
        assert found[check_id] == "ok", (check_id, next(r.detail for r in results if r.id == check_id))
    assert found["backup"] == "warn"  # not set up yet
    assert service.blocked() is None
    assert "old_copies" not in found  # Terminal only (outside the sandbox)
    report = json.loads((mac.config.data_dir / "run" / "selfcheck.json").read_text())
    assert report["pid"] == os.getpid() and {r["id"] for r in report["results"]} == set(found)
    assert stat.S_IMODE(os.stat(mac.config.data_dir / "run" / "selfcheck.json").st_mode) == 0o600


BLOCK_CASES = {
    "filevault_off": ("filevault", {(macos.FDESETUP, "status"): "FileVault is Off.\n"}),
    "filevault_garbled": ("filevault", {(macos.FDESETUP, "status"): "Something new in macOS 27\n"}),
    "filevault_missing": ("filevault", {(macos.FDESETUP, "status"): reply(returncode=None, error="missing")}),
    "serve_dev_path": ("serve", {(TS, "serve", "status", "--json"): json.dumps({
        "TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48484"},
                                                                              "/dev": {"Proxy": "http://127.0.0.1:3000"}}}}})}),
    "serve_tcp_handler": ("serve", {(TS, "serve", "status", "--json"): serve_json(
        TCP={"443": {"HTTPS": True}, "2222": {"TCPForward": "127.0.0.1:22"}})}),
    "serve_funnel": ("serve", {(TS, "serve", "status", "--json"): serve_json(AllowFunnel={f"{HOST}:443": True})}),
    "serve_other_port": ("serve", {(TS, "serve", "status", "--json"): json.dumps({
        "TCP": {"443": {"HTTPS": True}, "8443": {"HTTPS": True}},
        "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48484"}}},
                f"{HOST}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9000"}}}}})}),
    "serve_unreadable": ("serve", {(TS, "serve", "status", "--json"): "<html>garbage</html>"}),
    "serve_wrong_target": ("serve", {(TS, "serve", "status", "--json"): serve_json("http://127.0.0.1:8484")}),
    "tailscale_stopped": ("tailscale", {(TS, "status", "--json"): json.dumps({"BackendState": "Stopped"})}),
    "tailscale_garbled": ("tailscale", {(TS, "status", "--json"): "{nicht json"}),
    "tailscale_other_account": ("tailscale", {(TS, "status", "--json"): status_json(
        User={"1": {"ID": 1, "LoginName": "fremd@example.com"}})}),
    "device_moved": ("devices", {(TS, "status", "--json"): status_json(peers={
        "a": node(IPHONE, "iphone-von-max", TailscaleIPs=["100.101.102.150"]), "b": node(IPAD, "ipad")})}),
    "device_ip_taken": ("devices", {(TS, "status", "--json"): status_json(peers={
        "a": node(IPHONE, "iphone-von-max", TailscaleIPs=["fd7a:115c:a1e0::1"]), "b": node(IPAD, "ipad"),
        "c": node({"stable_id": "nNEU", "ips": ["100.101.102.103"]}, "neu", UserID=2)})}),
    "device_gone": ("devices", {(TS, "status", "--json"): status_json(peers={"b": node(IPAD, "ipad")})}),
    "device_now_foreign": ("devices", {(TS, "status", "--json"): status_json(peers={
        "a": node(IPHONE, "iphone-von-max", UserID=2), "b": node(IPAD, "ipad")})}),
    "lock_off": ("tailnet_lock", {(TS, "lock", "status", "--json"): json.dumps({"Enabled": False})}),
    "lock_garbled": ("tailnet_lock", {(TS, "lock", "status", "--json"): reply("", 1),
                                      (TS, "lock", "status"): "Tailnet-Schloss vielleicht\n"}),
    "port_squatter": ("bind", {(macos.LSOF, "-nP", "-a"): lsof_line(os.getpid()) + lsof_line(31337, "*:48484", "nc")}),
    "port_unknown": ("bind", {(macos.LSOF, "-nP", "-a"): reply("", 1, error="missing")}),
    "listening_wide": ("bind", {(macos.LSOF, "-nP", "-a"): lsof_line(os.getpid(), "*:48484")}),
}


@pytest.mark.parametrize("case", sorted(BLOCK_CASES))
def test_each_block_case_gives_503_and_exit_2(mac, case):
    check_id, changes = BLOCK_CASES[case]
    mac.responses.update(changes)
    service = mac.service()
    results = service.run_full()
    result = next(r for r in results if r.id == check_id)
    assert result.status in ("fail", "unknown") and result.blocks, (case, result)
    assert result.detail and result.fix
    assert service.blocked() == check_id or (service.blocked() in selfcheck.SPEC and SPEC_ORDER(service.blocked()) < SPEC_ORDER(check_id))
    app = create_app(mac.config, db=mac.db, scheduler=False, checks=service)
    with gate_client(app) as c:
        response = c.get("/api/overview")
        assert response.status_code == 503 and response.json()["blocked"] == service.blocked()
        assert response.json()["detail"]
        assert c.get("/api/auth/state").json()["blocked"] == service.blocked()
        assert c.get("/api/auth/state").json()["logged_in"] is False
    assert selfcheck.exit_code(results) == 2


def SPEC_ORDER(check_id: str) -> int:
    return [s.id for s in selfcheck.SPECS].index(check_id)


def test_garbled_output_is_unknown_never_ok(mac):
    garbage = reply("§§§ unerwartete Ausgabe §§§\n")
    mac.responses.clear()
    mac.responses.update({prefix: garbage for prefix in perfect_mac()})
    results = selfcheck.run(mac.service().env(), selfcheck.ids_for("mac", terminal=False))
    for result in results:
        if result.spec.system and result.id not in ("sandbox", "files", "updates"):  # these read files, not tool output
            assert result.status != "ok", (result.id, result.detail)
    service = mac.service()
    service.run_full()
    assert service.blocked() is not None


def test_missing_tools_are_unknown_and_block(mac):
    mac.responses.clear()  # every tool "missing"
    service = mac.service()
    found = statuses(service.run_full())
    assert found["filevault"] == "unknown" and found["serve"] in ("unknown", "fail") and found["tailscale"] != "ok"
    assert service.blocked() == "filevault"


def test_the_sandbox(mac, monkeypatch):
    mac.canary = "readable"
    service = mac.service()
    service.run_full()
    assert service.blocked() == "sandbox"
    mac.canary = "missing"
    service.run_full()
    assert service.results["sandbox"].status == "unknown" and service.blocked() == "sandbox"
    # The owner decided at setup to run without it (build-plan §1.3): yellow, not red.
    monkeypatch.setattr("kassensturz.setup_mac.sandbox_waiver",
                        lambda home=None: {"since": "2026-12-01T10:00:00+00:00", "reason": "V18"})
    mac.canary = "readable"
    service.run_full()
    assert service.results["sandbox"].status == "warn" and service.blocked() is None


def _accept_without_tailnet_lock(home):
    from kassensturz import setup_mac

    setup_mac.save_state(setup_mac.Paths(home), {"tailnet_lock": {"owner_accepted_without": "2026-12-01T10:00:00+00:00",
                                                                  "reason": "Tailnet Lock ist aus."}})


def test_tailnet_lock_off_blocks_until_the_owner_decides_in_setup(mac):
    """V13: off (or unreadable) blocks; the owner's stored "ohne Tailnet Lock" from `kassensturz setup`
    (setup.json, which the sandboxed server cannot change) makes it yellow. A database value does not count."""
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": False})
    mac.db.set_setting("tailnet", {**mac.db.get_setting("tailnet"), "tailnet_lock_optional": True})
    service = mac.service()
    service.run_full()
    result = service.results["tailnet_lock"]
    assert result.status == "fail" and service.blocked() == "tailnet_lock"
    assert result.command == "kassensturz setup" and result.fix  # the way out is named (plain fix + command)
    _accept_without_tailnet_lock(mac.home)
    service.run_full()
    result = service.results["tailnet_lock"]
    assert result.status == "warn" and service.blocked() is None
    assert "01.12.2026" in result.detail and result.fix
    # Unreadable output with the decision: yellow too.
    mac.responses[(TS, "lock", "status", "--json")] = "§§§"
    mac.responses[(TS, "lock", "status")] = "§§§"
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "warn" and service.blocked() is None
    # Locked out (lock on, this Mac not signed) stays red: the fix is the signature, not a waiver.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": True, "NodeKeySigned": False})
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "fail" and service.blocked() == "tailnet_lock"
    # On: green, whatever was decided.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": True, "NodeKeySigned": True})
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "ok" and service.blocked() is None


def _lock_decision(home):
    from kassensturz import setup_mac

    return setup_mac.tailnet_lock_waiver(home)


def test_kassensturz_check_ends_the_decision_once_tailnet_lock_is_on(mac):
    """Recorded `tailscale lock status` output: once it reports „on“, `kassensturz check` in the Terminal removes
    the stored „ohne Tailnet Lock“ (one German line), so switching it off later is red again."""
    terminal_setup(mac)
    _accept_without_tailnet_lock(mac.home)
    # Still off: the decision stays, the row is yellow, nothing is said about it.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": False})
    lines = []
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert _lock_decision(mac.home) is not None and selfcheck.LOCK_WAIVER_ENDED not in lines
    assert any(line.startswith(" ! Tailnet Lock") for line in lines)
    # Unreadable: kept as well (only a clear „on“ ends it).
    mac.responses[(TS, "lock", "status", "--json")] = "§§§"
    mac.responses[(TS, "lock", "status")] = "§§§"
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert _lock_decision(mac.home) is not None
    # Locked out (on, but this Mac not signed): not „on“ for this Mac, kept.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": True, "NodeKeySigned": False})
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert _lock_decision(mac.home) is not None and selfcheck.LOCK_WAIVER_ENDED not in lines
    # On: the decision ends, said in exactly one line.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": True, "PublicKey": "tlpub:abc",
                                                                   "NodeKeySigned": True})
    lines = []
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert lines.count(selfcheck.LOCK_WAIVER_ENDED) == 1 and _lock_decision(mac.home) is None
    from kassensturz import setup_mac

    stored = setup_mac.load_state(setup_mac.Paths(mac.home))["tailnet_lock"]
    assert "owner_accepted_without" not in stored and stored["on_since"]
    lines = []
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert selfcheck.LOCK_WAIVER_ENDED not in lines  # nothing left to end: no line
    # Switched off again later: blocks (red) instead of yellow.
    mac.responses[(TS, "lock", "status", "--json")] = json.dumps({"Enabled": False})
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "fail" and service.results["tailnet_lock"].blocks
    lines = []
    assert selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db,
                              me="max") == 2
    assert any(line.startswith(" ✗ Tailnet Lock") for line in lines)


def test_the_server_never_ends_the_decision(mac):
    """The sandboxed server only reads setup.json: its self-check with Tailnet Lock on leaves the file alone."""
    _accept_without_tailnet_lock(mac.home)
    before = (mac.home / ".config" / "kassensturz").iterdir()
    snapshot = {p.name: p.read_bytes() for p in before}
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "ok"
    assert {p.name: p.read_bytes() for p in (mac.home / ".config" / "kassensturz").iterdir()} == snapshot
    assert _lock_decision(mac.home) is not None


def test_a_decision_that_cannot_be_ended_is_said_too(mac, monkeypatch):
    terminal_setup(mac)
    _accept_without_tailnet_lock(mac.home)

    def broken(home=None):
        raise OSError("schreibgeschützt")

    monkeypatch.setattr("kassensturz.setup_mac.end_tailnet_lock_waiver", broken)
    lines = []
    selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    assert lines.count(selfcheck.LOCK_WAIVER_KEPT) == 1


def test_a_neutral_note_is_marked_in_the_api(mac):
    """`neutral`: an optional part that is not set up (Yahoo receipts) is ok with nothing to do."""
    results = {r.id: r for r in mac.service().run_full()}
    mail = results["mail"]
    assert mail.status == "ok" and mail.as_dict()["neutral"] is True and "Nicht eingerichtet" in mail.detail
    assert results["filevault"].as_dict()["neutral"] is False
    assert selfcheck.Result("mail", "warn", "x", neutral=True).as_dict()["neutral"] is False  # only an ok can be neutral
    snapshot = {item["id"]: item for item in mac.service().snapshot()}
    assert all(isinstance(item["neutral"], bool) for item in snapshot.values())
    # The report file carries it, and the Terminal reads it back from there.
    report = json.loads((mac.config.data_dir / "run" / "selfcheck.json").read_text())
    assert next(r for r in report["results"] if r["id"] == "mail")["neutral"] is True
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True,
                        server_pid=os.getpid(), report=selfcheck.read_report(mac.config.data_dir))
    assert selfcheck._report_result(env, "mail").neutral is True
    assert selfcheck._report_result(env, "filevault").neutral is False


def test_outside_the_mac_the_mail_row_is_neutral(tmp_path):
    from kassensturz.config import Config as PlainConfig

    db = Database(":memory:")
    service = selfcheck.SelfCheckService(PlainConfig(data_dir=tmp_path), db)
    rows = {item["id"]: item for item in service.snapshot()}
    assert rows["mail"]["status"] == "ok" and rows["mail"]["neutral"] is True
    db.close()


def test_unreadable_tailnet_lock_without_a_decision_blocks(mac):
    mac.responses[(TS, "lock", "status", "--json")] = "§§§"
    mac.responses[(TS, "lock", "status")] = "§§§"
    service = mac.service()
    service.run_full()
    assert service.results["tailnet_lock"].status == "unknown" and service.blocked() == "tailnet_lock"


def test_a_new_device_of_the_owner_is_a_warning(mac):
    peers = {"a": node(IPHONE, "iphone-von-max"), "b": node(IPAD, "ipad"),
             "c": node({"stable_id": "nNEWMAC", "ips": ["100.101.102.150"]}, "work-laptop", OS="macOS")}
    mac.responses[(TS, "status", "--json")] = status_json(peers=peers)
    service = mac.service()
    service.run_full()
    result = service.results["devices"]
    assert result.status == "warn" and "work-laptop" in result.detail and service.blocked() is None


def test_foreign_peers_and_an_expiring_key_warn(mac):
    peers = {"a": node(IPHONE, "iphone-von-max"), "b": node(IPAD, "ipad"),
             "c": node({"stable_id": "nFREMD", "ips": ["100.101.102.170"]}, "nachbar", UserID=2)}
    soon = {**json.loads(status_json())["Self"], "KeyExpiry": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3 * 86400))}
    mac.responses[(TS, "status", "--json")] = status_json(peers=peers, self_node=soon)
    service = mac.service()
    service.run_full()
    assert service.results["peers"].status == "warn" and "nachbar" in service.results["peers"].detail
    assert service.results["node_key"].status == "warn"
    assert service.blocked() is None


def test_a_vaultkey_file_blocks(mac):
    (mac.config.data_dir / ".vaultkey").write_text("alt")
    service = mac.service()
    service.run_full()
    assert service.blocked() == "vault"


def test_an_old_schema_blocks_connectors(mac, tmp_path):
    from .test_migration import make_old_database

    old_dir = tmp_path / "alt"
    old_dir.mkdir()
    make_old_database(old_dir)
    db = Database(old_dir / "kassensturz.sqlite")
    env = selfcheck.Env(config=mac.config, db=db, tools=tools(mac.responses), home=mac.home)
    assert selfcheck.check_connectors(env).status == "fail"
    assert selfcheck.check_migration(env).status == "fail"
    db.close()


def test_red_results_show_and_push_weekly_but_never_block(mac):
    mac.db.set_setting("security_migration", {"completed": True, "todos": [
        {"id": "tr", "text": "Trade Republic: alle Sitzungen abmelden", "urgent": True, "done": False}]})
    sent = []
    service = mac.service(push_send=lambda kind: sent.append(kind) or 1)
    service.run_full()
    assert service.results["migration"].status == "fail" and service.results["migration"].red
    assert service.blocked() is None
    assert sent == ["security_check"]
    service.run_full()
    assert sent == ["security_check"]  # at most once a week
    record = mac.db.get_setting("security_check_push")
    record["red_at"] -= 8 * 86400
    mac.db.set_setting("security_check_push", record)
    service.run_full()
    assert sent == ["security_check", "security_check"]
    app = create_app(mac.config, db=mac.db, scheduler=False, checks=service)
    from kassensturz.security import Security

    Security(mac.db).set_password("ein-ganz-neues-passwort")
    with gate_client(app) as c:
        c.post("/api/auth/login", json={"password": "ein-ganz-neues-passwort"}, headers=H)
        red = c.get("/api/overview").json()["security"]["red"]
        assert [r["id"] for r in red] == ["migration"] and red[0]["command"] == "kassensturz umstieg erledigt"
        assert red[0]["fix"] and "kassensturz" not in red[0]["fix"]
        status = c.get("/api/security/status").json()
        assert status["red"] == 1 and status["mode"] == "mac"
        assert set(status) == {"mode", "checks", "red", "warnings", "devices", "devices_note"}
        assert all(set(item) == {"id", "status", "title", "detail", "fix", "command", "details", "effect", "neutral",
                                 "tip"}
                   for item in status["checks"])
        assert [item["id"] for item in status["checks"]] == [s.id for s in selfcheck.SPECS if not s.terminal_only]


def test_a_block_pushes_at_most_once_a_day(mac):
    mac.responses[(macos.FDESETUP, "status")] = "FileVault is Off.\n"
    sent = []
    service = mac.service(push_send=lambda kind: sent.append(kind) or 1)
    service.run_full()
    service.run_full()
    assert sent == ["security_check"]


def test_an_unfinished_notfall_sperre_is_red(mac):
    mac.db.execute("INSERT INTO connections(id, type, name, config, status, created_at, consent_until) "
                   "VALUES(1, 'enablebanking', 'DKB', '{}', 'ok', '2026-01-01', '2027-03-01T00:00:00+00:00')")
    mac.db.set_setting("remote_lock", {"since": "2026-12-01T10:00:00Z", "by": "app"})
    mac.db.set_setting("emergency", {"since": "2026-12-01T10:00:00Z", "by": "app", "steps": {"bank": "not_revoked"},
                                     "bank_pending": [1]})
    env = mac.service().env()
    result = selfcheck.check_emergency(env)
    assert result.status == "fail" and result.red and not result.blocks
    # Lifted in the Terminal without ending the consent: still red, until the consent is gone.
    mac.db.execute("DELETE FROM settings WHERE key='remote_lock'")
    assert selfcheck.check_emergency(env).status == "fail"
    mac.db.execute("UPDATE connections SET consent_until=NULL")  # „Freigabe beenden“ in the app
    assert selfcheck.check_emergency(env).status == "ok"


def test_permissions_are_repaired(mac):
    db_file = mac.config.data_dir / "kassensturz.sqlite"
    db_file.write_bytes(b"x")
    os.chmod(db_file, 0o644)
    os.chmod(mac.config.data_dir, 0o755)
    result = selfcheck.check_files(mac.service().env())
    assert result.status == "warn" and "korrigiert" in result.detail
    assert stat.S_IMODE(os.stat(db_file).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(mac.config.data_dir).st_mode) == 0o700
    assert selfcheck.check_files(mac.service().env()).status == "ok"


def test_the_socket_transport_bind_check(mac, tmp_path):
    from kassensturz import __main__ as cli

    config = Config(data_dir=mac.config.data_dir, mode="mac", transport="socket", backup_dir=mac.config.backups)
    mac.db.set_setting("tailnet", {**mac.db.get_setting("tailnet"), "transport": "socket"})
    env = selfcheck.Env(config=config, db=mac.db, tools=tools(mac.responses), home=mac.home, server_pid=os.getpid())
    assert selfcheck.check_bind(env).status == "fail"  # no socket yet
    sock = cli.bind_listener(config)
    try:
        assert selfcheck.check_bind(env).status == "ok"
        os.chmod(config.socket_file, 0o666)
        assert selfcheck.check_bind(env).status == "fail"
        os.chmod(config.socket_file, 0o600)
        mac.responses[(macos.LSOF, "-nP", "-iTCP")] = lsof_line(os.getpid(), "*:8484")
        env = selfcheck.Env(config=config, db=mac.db, tools=tools(mac.responses), home=mac.home, server_pid=os.getpid())
        assert selfcheck.check_bind(env).status == "fail"  # a TCP listener of ours as well
    finally:
        sock.close()
    # The running service and the setup disagree about the transport.
    mac.db.set_setting("tailnet", {**mac.db.get_setting("tailnet"), "transport": "tcp"})
    assert selfcheck.check_bind(env).status == "fail"


def test_the_application_judgement():
    redirect = f"https://{HOST}/api/eb/callback"
    good = {"environment": "PRODUCTION", "redirect_urls": [redirect], "services": ["AIS"]}
    assert selfcheck.judge_application(good, redirect)[0] == "ok"
    assert selfcheck.judge_application({**good, "environment": "SANDBOX"}, redirect)[0] == "fail"
    assert selfcheck.judge_application({**good, "services": ["AIS", "PIS"]}, redirect)[0] == "fail"
    assert selfcheck.judge_application({**good, "redirect_urls": ["https://evil.example/cb"]}, redirect)[0] == "fail"
    assert selfcheck.judge_application({k: v for k, v in good.items() if k != "services"}, redirect)[0] == "unknown"
    assert selfcheck.judge_application("kaputt", redirect)[0] == "unknown"


def test_the_application_check_blocks_a_payment_capable_app(mac):
    mac.db.execute("INSERT INTO connections(type, name, config, status, created_at) VALUES('enablebanking', 'DKB', '{}', 'ok', '2026-01-01')")

    class Vault:
        unlocked = True

    class Sync:
        calls = 0

        def application_info(self, _connection_id):
            Sync.calls += 1
            return {"environment": "PRODUCTION", "redirect_urls": [f"https://{HOST}/api/eb/callback"], "services": ["AIS", "PIS"]}

    service = mac.service(security=Vault(), sync=Sync())
    service.run_full()
    assert service.results["eb_app"].status == "fail" and service.blocked() == "eb_app"
    service.run_full()
    assert Sync.calls == 1  # Enable Banking is asked at most every 6 hours
    # Without the vault the check cannot run: unknown, which does not block.
    locked = mac.service()
    locked.run_full()
    assert locked.results["eb_app"].status == "unknown" and locked.blocked() is None


def test_the_backup_check(mac):
    from kassensturz import backup

    env = mac.service().env()
    assert selfcheck.check_backup(env).status == "warn"
    from kassensturz.security import Security

    Security(mac.db).set_password("ein-ganz-neues-passwort")
    assert backup.setup_interactive(mac.db, mac.config.data_dir, password="ein-ganz-neues-passwort", say=lambda _t: None) == 0
    assert selfcheck.check_backup(env).status == "ok"
    old = backup.new_key_pair("altes-passwort-123")
    (mac.config.backups / "kassensturz-2026-01-01.kbak").write_bytes(backup.encrypt(b"alt", old))
    result = selfcheck.check_backup(env)
    assert result.status == "warn" and "früheren Passwort" in result.detail and result.command == "kassensturz sicherung"


def test_outside_mac_mode_nothing_blocks_and_only_database_checks_run(tmp_path):
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    assert app.state.ks.checks.blocked() is None
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
        status = c.get("/api/security/status").json()
        ids = [item["id"] for item in status["checks"]]
        assert "filevault" not in ids and "serve" not in ids and "migration" in ids and "mode" in ids
        assert next(i for i in status["checks"] if i["id"] == "mode")["status"] == "warn"
        assert c.get("/api/overview").json()["security"] == {"red": []}
    db.close()


# -- `kassensturz check` in the Terminal -------------------------------------------------------------


def terminal_setup(mac, agent_pid=4242):
    mac.responses.update(perfect_mac(pid=agent_pid, agent_pid=agent_pid))
    agents = mac.home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "de.kassensturz.server.plist").write_bytes(plistlib.dumps({
        "Label": "de.kassensturz.server", "ProgramArguments": [macos.SANDBOX_EXEC, "-f", "/x/kassensturz.sb", "/x/python"]}))
    run_dir = mac.config.data_dir / "run"
    run_dir.mkdir(mode=0o700)
    (run_dir / "selfcheck.json").write_text(json.dumps({"pid": agent_pid, "at": time.time(), "results": [
        {"id": "sandbox", "status": "ok", "detail": "Die Sandbox ist aktiv.", "fix": ""}]}))


def test_kassensturz_check_in_the_terminal(mac, monkeypatch):
    terminal_setup(mac)
    lines = []
    code = selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
    text = "\n".join(lines)
    assert code == 1, text  # backups not set up yet: a warning
    assert "✓ Sandbox" not in text and "Prüfungen in Ordnung (alle zeigen: kassensturz check --alle)" in text
    assert "✗" not in text
    lines.clear()
    assert selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db,
                              me="max", alle=True) == 1
    text = "\n".join(lines)
    assert "✓ Sandbox" in text and "Alte Kassensturz-Kopien" in text and "✗" not in text
    # Each block case gives exit 2 in the Terminal as well.
    mac.responses[(macos.FDESETUP, "status")] = "FileVault is Off.\n"
    lines.clear()
    assert selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db,
                              me="max") == 2
    assert any("✗ FileVault" in line for line in lines)


def test_the_terminal_sees_a_server_without_sandbox_or_without_report(mac):
    terminal_setup(mac)
    plist = mac.home / "Library" / "LaunchAgents" / "de.kassensturz.server.plist"
    plist.write_bytes(plistlib.dumps({"ProgramArguments": ["/x/python", "-m", "kassensturz", "serve"]}))
    lines = []
    assert selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db) == 2
    terminal_setup_report_stale = mac.config.data_dir / "run" / "selfcheck.json"
    plist.write_bytes(plistlib.dumps({"ProgramArguments": [macos.SANDBOX_EXEC, "-f", "x", "/x/python"]}))
    terminal_setup_report_stale.write_text(json.dumps({"pid": 1, "at": time.time(), "results": []}))  # another PID
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True,
                        server_pid=4242, report=selfcheck.read_report(mac.config.data_dir))
    assert selfcheck.check_sandbox(env).status == "unknown"


def test_right_after_a_start_the_sandbox_is_pending_not_a_failure(mac):
    """`kassensturz setup` runs `kassensturz check` right after starting the agent: before the server's first
    report the sandbox line says „wird noch geprüft“ (…) and the exit code is 1, not 2."""
    terminal_setup(mac)
    report = mac.config.data_dir / "run" / "selfcheck.json"
    for content in (None, {"pid": 1, "at": time.time(), "results": []}):  # none yet / from the previous server
        if content is None:
            report.unlink()
        else:
            report.write_text(json.dumps(content))
        lines = []
        code = selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db, me="max")
        text = "\n".join(lines)
        assert code == 1, text
        assert "… Sandbox: Wird noch geprüft" in text and "noch einmal nach: kassensturz check" in text
        assert "✗" not in text and "? Sandbox" not in text
    # A report of this very server that is merely old is not "pending": the server stopped checking itself.
    report.write_text(json.dumps({"pid": 4242, "at": time.time() - 3600, "results": []}))
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True,
                        server_pid=4242, report=selfcheck.read_report(mac.config.data_dir))
    result = selfcheck.check_sandbox(env)
    assert result.status == "unknown" and not result.pending and result.blocks
    # Without a running agent nothing is pending either.
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True,
                        server_pid=None, report=None)
    assert selfcheck.check_sandbox(env).blocks


def test_report_ready_needs_the_agents_own_fresh_report(mac):
    run_dir = mac.config.data_dir / "run"
    run_dir.mkdir(mode=0o700)
    assert not selfcheck.report_ready(mac.config.data_dir, 42)
    (run_dir / "selfcheck.json").write_text(json.dumps({"pid": 41, "at": time.time(), "results": []}))
    assert not selfcheck.report_ready(mac.config.data_dir, 42) and not selfcheck.report_ready(mac.config.data_dir, None)
    (run_dir / "selfcheck.json").write_text(json.dumps({"pid": 42, "at": time.time() - 7200, "results": []}))
    assert not selfcheck.report_ready(mac.config.data_dir, 42)
    (run_dir / "selfcheck.json").write_text(json.dumps({"pid": 42, "at": time.time(), "results": []}))
    assert selfcheck.report_ready(mac.config.data_dir, 42)


def test_kassensturz_check_outside_the_mac(tmp_path):
    lines = []
    assert selfcheck.terminal(Config(data_dir=tmp_path), say=lines.append) == 2
    assert "Mac" in lines[0]


def test_old_copies_are_found_in_the_terminal(mac):
    old = mac.home / "Downloads" / "kassensturz-main"
    old.mkdir(parents=True)
    (old / "pyproject.toml").write_text('[project]\nname = "kassensturz"\n')
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True)
    result = selfcheck.check_old_copies(env)
    assert result.status == "warn" and "~/Downloads/kassensturz-main" in result.details
    assert result.command == "kassensturz alte-kopien" and "Downloads" not in result.detail


def test_every_check_has_a_german_title_and_a_function():
    assert set(selfcheck.CHECKS) == set(selfcheck.SPEC)
    assert {s.effect for s in selfcheck.SPECS} == {"block", "red", "warn"}
    assert [s.id for s in selfcheck.SPECS if s.effect == "red"] == ["emergency", "migration"]


def test_the_packages_check_compares_with_the_lockfile(tmp_path):
    import importlib.metadata

    name, version = "fastapi", importlib.metadata.version("fastapi")
    lock = tmp_path / "uv.lock"
    lock.write_text(f'version = 1\n[[package]]\nname = "{name}"\nversion = "{version}"\n')
    env = selfcheck.Env(config=Config(data_dir=tmp_path), db=None, tools=None, home=tmp_path)
    assert selfcheck.check_packages(env, lock).status == "ok"
    lock.write_text(f'version = 1\n[[package]]\nname = "{name}"\nversion = "0.0.1"\n')
    result = selfcheck.check_packages(env, lock)
    assert result.status == "warn" and result.detail == "Ein Programmteil hat nicht die geprüfte Version."
    assert result.fix == "Aktualisiere Kassensturz einmal am Mac." and result.command == "kassensturz update"
    assert result.details == f"Abweichend: fastapi {version} statt 0.0.1 (festgelegt in uv.lock)."
    assert selfcheck.check_packages(env, tmp_path / "fehlt.lock").status == "unknown"


def test_a_package_locked_per_platform_counts_with_any_of_its_versions(tmp_path):
    """uv.lock holds cryptography twice (48.0.1 for Intel Macs, the newest elsewhere): either installed version is fine."""
    import importlib.metadata

    version = importlib.metadata.version("fastapi")
    lock = tmp_path / "uv.lock"
    lock.write_text(f'version = 1\n[[package]]\nname = "fastapi"\nversion = "0.0.1"\n\n'
                    f'[[package]]\nname = "fastapi"\nversion = "{version}"\n')
    env = selfcheck.Env(config=Config(data_dir=tmp_path), db=None, tools=None, home=tmp_path)
    assert selfcheck.check_packages(env, lock).status == "ok"
    lock.write_text('version = 1\n[[package]]\nname = "fastapi"\nversion = "0.0.1"\n\n'
                    '[[package]]\nname = "fastapi"\nversion = "0.0.2"\n')
    assert selfcheck.check_packages(env, lock).details == f"Abweichend: fastapi {version} statt 0.0.1 oder 0.0.2 (festgelegt in uv.lock)."


def test_the_server_shows_the_time_machine_result_the_terminal_saw(tmp_path):
    """diskutil is not allowed in the sandbox: the server shows the Terminal's stored result, or a neutral note."""
    from kassensturz import setup_mac

    home = tmp_path / "home"
    (home / ".config" / "kassensturz").mkdir(parents=True)
    dests = plistlib.dumps({"Destinations": [{"Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}]}).decode()
    responses = {(macos.TMUTIL, "isexcluded"): "[Excluded]    /x\n", (macos.TMUTIL, "destinationinfo"): dests,
                 (macos.DISKUTIL, "info"): plistlib.dumps({"FileVault": True}).decode()}
    runner = macos.ScriptedRunner(responses)
    tools = macos.Tools(runner=runner, exists=lambda _p: False, which=lambda _n: None)
    server = selfcheck.Env(config=Config(data_dir=tmp_path), db=None, tools=tools, home=home, terminal=False)
    first = selfcheck.check_timemachine(server)
    assert first.status == "ok" and "im Terminal geprüft" in first.detail and not runner.called(macos.DISKUTIL)
    terminal = selfcheck.Env(config=Config(data_dir=tmp_path), db=None, tools=tools, home=home, terminal=True)
    assert selfcheck.check_timemachine(terminal).status == "ok" and runner.called(macos.DISKUTIL)
    assert setup_mac.stored_tm_encryption(home)["state"] == "encrypted"
    calls = len(runner.calls)
    later = selfcheck.check_timemachine(server)
    assert later.status == "ok" and "verschlüsselt" in later.detail and "im Terminal)" in later.detail
    assert not any(c[0] == macos.DISKUTIL for c in runner.calls[calls:])


def test_a_crashing_check_is_unknown(mac, monkeypatch):
    def boom(_env):
        raise RuntimeError("kaputt")

    monkeypatch.setitem(selfcheck.CHECKS, "filevault", boom)
    service = mac.service()
    service.run_full()
    assert service.results["filevault"].status == "unknown" and service.blocked() == "filevault"


def test_the_report_file_never_follows_a_link(mac, tmp_path):
    target = tmp_path / "anderswo.json"
    target.write_text("{}")
    run_dir = mac.config.data_dir / "run"
    run_dir.mkdir(mode=0o700)
    (run_dir / "selfcheck.json").symlink_to(target)
    assert selfcheck.read_report(mac.config.data_dir) is None


def test_paths_are_absolute_tools():
    for name in ("FDESETUP", "LSOF", "TMUTIL", "DSCL", "PS", "LAUNCHCTL"):
        assert Path(getattr(macos, name)).is_absolute()


# -- B06: every self-check, keychain and backup text is plain German (build-plan §1.2, api-contract §3.19) ----------

PLAIN_FORBIDDEN = ('.lock', '.command', '.json', '.plist', '.sb', 'pytest', 'uv.', 'Arbeitsspeicher', 'POST', 'JSON',
                   'Terminal:', 'kassensturz ')


def _assert_plain(result_or_dict, where=""):
    item = result_or_dict.as_dict() if hasattr(result_or_dict, "as_dict") else result_or_dict
    for key in ("detail", "fix"):
        for token in PLAIN_FORBIDDEN:
            assert token not in (item.get(key) or ""), (where, item["id"], key, token, item.get(key))
    command = item.get("command")
    assert command is None or selfcheck.COMMAND.fullmatch(command), (where, item["id"], command)
    assert isinstance(item.get("details"), str)
    if item["status"] in ("fail", "unknown") and SPEC_ORDER(item["id"]) >= 0 and selfcheck.SPEC[item["id"]].effect == "block":
        assert item["fix"], (where, item["id"])  # a block always names the way out


def _all_results(mac) -> list:
    """Every check in every state the recorded tool outputs produce."""
    from kassensturz import backup
    from kassensturz.security import Security

    out = []

    def collect(where, responses=None, **service_args):
        if responses is not None:
            mac.responses.clear()
            mac.responses.update(responses)
        service = mac.service(**service_args)
        out.extend((where, r) for r in service.run_full())
        out.extend((where, r) for r in selfcheck.run(service.env(), ["old_copies"]))

    base = perfect_mac()
    collect("perfect", dict(base))
    for case, (_check_id, changes) in BLOCK_CASES.items():
        collect(case, {**base, **changes})
    collect("garbled", {prefix: reply("§§§ unerwartete Ausgabe §§§\n") for prefix in base})
    collect("missing", {})
    peers = {"a": node(IPHONE, "iphone-von-max"), "b": node(IPAD, "ipad"),
             "c": node({"stable_id": "nFREMD", "ips": ["100.101.102.170"]}, "nachbar", UserID=2),
             "d": node({"stable_id": "nNEWMAC", "ips": ["100.101.102.150"]}, "work-laptop", OS="macOS")}
    soon = {**json.loads(status_json())["Self"],
            "KeyExpiry": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3 * 86400))}
    collect("peers_and_key", {**base, (TS, "status", "--json"): status_json(peers=peers, self_node=soon)})
    collect("lock_locked_out", {**base, (TS, "lock", "status", "--json"): json.dumps({"Enabled": True,
                                                                                    "NodeKeySigned": False})})
    _accept_without_tailnet_lock(mac.home)
    collect("lock_waived", {**base, (TS, "lock", "status", "--json"): json.dumps({"Enabled": False})})
    mac.canary = "readable"
    collect("canary_readable", dict(base))
    mac.canary = "missing"
    collect("canary_missing", dict(base))
    mac.canary = "denied"
    # Database states: open migration to-dos, an unfinished Notfall-Sperre, a removed connector, a key file,
    # an expiring consent, backups with an old password and a failed run.
    mac.db.set_setting("security_migration", {"completed": True, "todos": [
        {"id": "tr", "text": "Trade Republic abmelden", "urgent": True, "done": False}]})
    mac.db.execute("INSERT INTO connections(id, type, name, config, status, created_at, consent_until) "
                   "VALUES(1, 'enablebanking', 'DKB', '{}', 'ok', '2026-01-01', ?)",
                   (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3 * 86400)),))
    mac.db.set_setting("emergency", {"since": "2026-12-01T10:00:00Z", "by": "app", "steps": {"bank": "not_revoked"},
                                     "bank_pending": [1]})
    (mac.config.data_dir / ".vaultkey").write_text("alt")
    old = mac.home / "Downloads" / "kassensturz-main"
    old.mkdir(parents=True)
    (old / "pyproject.toml").write_text('[project]\nname = "kassensturz"\n')
    db_file = mac.config.data_dir / "kassensturz.sqlite"
    db_file.write_bytes(b"x")
    os.chmod(db_file, 0o644)
    Security(mac.db).set_password("ein-ganz-neues-passwort")
    assert backup.setup_interactive(mac.db, mac.config.data_dir, password="ein-ganz-neues-passwort",
                                    say=lambda _t: None) == 0
    (mac.config.backups / "kassensturz-2026-01-01.kbak").write_bytes(
        backup.encrypt(b"alt", backup.new_key_pair("altes-passwort-123")))
    state = mac.db.get_setting(backup.STATE) or {}
    mac.db.set_setting(backup.STATE, {**state, "last_error": backup.NOT_SET_UP})
    collect("database_states", dict(base))
    # The Terminal run: no LaunchAgent, then one without sandbox; the packages and mail rows.
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True)
    out.extend(("terminal", r) for r in selfcheck.run(env, selfcheck.ids_for("mac", terminal=True)))
    agents = mac.home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "de.kassensturz.server.plist").write_bytes(plistlib.dumps({"ProgramArguments": ["/x/python"]}))
    (agents / "de.kassensturz.mail.plist").write_bytes(plistlib.dumps({"ProgramArguments": ["/x/python", "abholen"]}))
    config_dir = mac.home / ".config" / "kassensturz"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "yahoo.json").write_text(json.dumps({"format": "kassensturz-yahoo", "version": 1,
                                                       "address_masked": "m…@yahoo.de",
                                                       "configured_at": "2026-11-01T10:00:00+00:00"}))
    out.extend(("terminal_unsandboxed", r) for r in selfcheck.run(env, selfcheck.ids_for("mac", terminal=True)))
    for result in (selfcheck.check_packages(env, mac.home / "fehlt.lock"),):
        out.append(("packages_missing", result))
    return out


def test_every_self_check_text_is_plain_german(mac, tmp_path):
    results = _all_results(mac)
    seen = {(r.id, r.status) for _where, r in results}
    assert len(seen) >= 45, sorted(seen)  # many states really ran
    for where, result in results:
        _assert_plain(result, where)
    # The service's own fallbacks: not yet checked, a crashed check, blocked-mode explanation.
    service = mac.service()
    for item in service.snapshot():
        _assert_plain(item, "snapshot")
    _assert_plain(selfcheck.run(service.env(), ["mode"])[0], "run")
    # Outside the Mac: dev mode and the test copy.
    for mode in ("dev", "test-instance"):
        config = Config(data_dir=tmp_path / mode, mode=mode)
        config.data_dir.mkdir()
        db = Database(":memory:")
        other = selfcheck.SelfCheckService(config, db, tools=tools({}), home=tmp_path, me="max")
        for item in other.snapshot():
            _assert_plain(item, mode)
        db.close()


def test_the_test_copy_backup_row_is_a_neutral_note(tmp_path):
    db = Database(":memory:")
    config = Config(data_dir=tmp_path, mode="test-instance")
    rows = {r["id"]: r for r in selfcheck.SelfCheckService(config, db, tools=tools({}), home=tmp_path, me="x").snapshot()}
    assert rows["backup"] == {**rows["backup"], "status": "ok", "neutral": True,
                              "detail": "Sicherungen gibt es nur in deiner Mac-Installation.", "fix": "", "command": None}
    assert rows["mode"]["status"] == "warn" and rows["mode"]["command"] is None  # outside mac mode `mode` stays warn
    db.close()


def test_the_dev_mode_row_names_the_installer_only_in_the_details(tmp_path):
    db = Database(":memory:")
    row = next(r for r in selfcheck.SelfCheckService(Config(data_dir=tmp_path), db, tools=tools({}), home=tmp_path,
                                                     me="x").snapshot() if r["id"] == "mode")
    assert row["detail"] == ("Das ist eine Entwicklungsversion. Verbinde hier nie echte Konten – deine echte Installation "
                             "läuft auf deinem Mac.")
    assert "install-mac.command" in row["details"] and row["status"] == "warn"
    db.close()


def test_keychain_and_backup_texts_are_plain_german(tmp_path, monkeypatch):
    from kassensturz import keychain

    fast_scrypt(monkeypatch)
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    for text in (keychain.UNAVAILABLE, keychain.TEXT_ON, keychain.TEXT_OFF, keychain.TEXT_BROKEN):
        for token in PLAIN_FORBIDDEN:
            assert token not in text, (token, text)
    assert keychain.UNAVAILABLE == ("Auf diesem Computer gibt es keinen Schlüsselbund. Nach jedem Neustart musst du dich "
                                    "einmal anmelden, bevor Kassensturz wieder abruft oder Mitteilungen schickt.")
    for command in (keychain.COMMAND_ON, keychain.COMMAND_OFF):
        assert selfcheck.COMMAND.fullmatch(command)
    for test_instance in (False, True):
        data = tmp_path / str(test_instance)
        data.mkdir()
        db = Database(":memory:")
        app = create_app(Config(data_dir=data, test_instance=test_instance, backup_dir=tmp_path / f"b{test_instance}"),
                         db=db, scheduler=False)
        with TestClient(app) as c:
            if test_instance:
                assert c.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H).status_code == 200
            else:
                assert c.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H).status_code == 200
            body = c.get("/api/backup/status").json()
            for key in ("text", "export_text"):
                for token in PLAIN_FORBIDDEN:
                    assert token not in body[key], (test_instance, key, token)
            assert body["export_command"] == "kassensturz export"
            if test_instance:
                assert body["text"] == "Sicherungen gibt es nur in deiner Mac-Installation." and body["command"] is None
            else:
                assert body["command"] == "kassensturz sicherung" and "noch nicht eingerichtet" in body["text"]
            settings = c.get("/api/settings").json()
            assert settings["auto_unlock_text"] == keychain.UNAVAILABLE and settings["auto_unlock_command"] is None
            assert c.patch("/api/settings", json={"auto_unlock_command": "x"}, headers=H).status_code == 400  # read-only
        db.close()


# -- review round 3 (mac): a calm `kassensturz check`, plain rows, no tracebacks -----------------------------


def _check(mac, **kwargs) -> tuple:
    lines = []
    code = selfcheck.terminal(mac.config, say=lines.append, tools=tools(mac.responses), home=mac.home, db=mac.db,
                              me="max", **kwargs)
    return code, lines


def test_a_calm_check_folds_the_ok_rows_and_alle_lists_every_row(mac):
    """OWN-16: the ✓ rows fold into „N Prüfungen in Ordnung“, not-applicable rows are named once after „–“,
    `kassensturz check --alle` lists every row; the exit code is the same."""
    terminal_setup(mac)
    code, lines = _check(mac)
    text = "\n".join(lines)
    ok_rows = [line for line in lines if line.startswith(" ✓ ")]
    assert len(ok_rows) == 1 and ok_rows[0].endswith("Prüfungen in Ordnung (alle zeigen: kassensturz check --alle)")
    count = int(ok_rows[0].split()[1])
    neutral = next(line for line in lines if line.startswith(" – "))
    assert neutral.startswith(" – Nicht eingerichtet oder nicht nötig: ")
    for title in ("Bankfreigabe", "Enable-Banking-Application", "Umstiegs-Liste", "Belege aus dem Yahoo-Postfach"):
        assert title in neutral
    assert "Details:" not in text.split("! Verschlüsselte Sicherungen")[0]  # nothing technical before the first hint
    full_code, full = _check(mac, alle=True)
    assert full_code == code == 1
    rows = [line for line in full if line[:3] in (" ✓ ", " ! ", " ✗ ", " ? ", " – ", " i ", " … ")]
    assert len(rows) == len(selfcheck.ids_for("mac", terminal=True))
    assert sum(1 for line in rows if line.startswith(" ✓ ")) == count
    assert " – Bankfreigabe: Noch keine Bankverbindung eingerichtet." in full
    assert any(line.startswith(" – Umstiegs-Liste: Keine Umstiegs-Liste") for line in full)
    assert any(line.startswith(" ✓ Sandbox") for line in full)


def test_kassensturz_check_alle_is_a_command(monkeypatch):
    from kassensturz.__main__ import build_parser, main

    assert build_parser().parse_args(["check", "--alle"]).alle is True
    assert build_parser().parse_args(["check"]).alle is False
    seen = {}
    monkeypatch.setenv("KASSENSTURZ_MODE", "mac")
    monkeypatch.setattr(selfcheck, "terminal", lambda config, **kwargs: seen.update(kwargs) or 0)
    assert main(["check", "--alle"]) == 0 and seen == {"alle": True}
    assert main(["check"]) == 0 and seen == {"alle": False}


def test_not_applicable_rows_are_neutral_and_a_done_list_is_ok(mac):
    env = mac.service().env()
    for check in (selfcheck.check_eb_consent, selfcheck.check_eb_app, selfcheck.check_migration):
        result = check(env)
        assert result.status == "ok" and result.neutral and result.as_dict()["neutral"] is True, result
    assert selfcheck.check_migration(env).detail.startswith("Keine Umstiegs-Liste")
    mac.db.set_setting("security_migration", {"completed": True, "todos": [
        {"id": "pin", "text": "PIN ändern", "urgent": False, "done": True}]})
    done = selfcheck.check_migration(env)
    assert done.status == "ok" and not done.neutral and done.detail == "Die Umstiegs-Liste ist abgehakt."


def test_the_vault_row_says_plainly_where_the_key_is(mac, monkeypatch):
    from kassensturz import keychain

    env = mac.service().env()
    for state, start in (("on", "Der Tresor-Schlüssel liegt nur im Schlüsselbund deines Macs (für „automatisch weiter "
                                "abrufen“)."),
                         ("off", "Der Tresor-Schlüssel liegt nirgends auf dem Mac"),
                         ("unavailable", "Der Tresor-Schlüssel liegt nirgends auf dem Mac")):
        monkeypatch.setattr(keychain, "status", lambda *_a, _s=state, **_k: {"state": _s, "text": "x", "command": None})
        result = selfcheck.check_vault(env)
        assert result.status == "ok" and result.detail.startswith(start) and not result.info, (state, result.detail)
    monkeypatch.setattr(keychain, "status", lambda *_a, **_k: {"state": "missing", "text": keychain.TEXT_BROKEN,
                                                               "command": keychain.COMMAND_ON})
    missing = selfcheck.check_vault(env)
    assert missing.status == "ok" and missing.info and missing.command == keychain.COMMAND_ON
    assert "fehlt im Schlüsselbund" in missing.detail


def _connection(mac, until, name="DKB"):
    mac.db.execute("DELETE FROM connections")
    mac.db.execute("INSERT INTO connections(id, type, name, config, status, created_at, consent_until) "
                   "VALUES(1, 'enablebanking', ?, '{\"bank\": \"DKB\"}', 'ok', '2026-01-01', ?)", (name, until))


def test_the_consent_row_names_the_apps_own_buttons(mac):
    """OWN-04: never granted → „Lesezugriff bei der Bank erlauben“; expired or ending within 14 days → „Lesezugriff
    erneuern“ (the labels of pages/verbindungen.js); no 14-day remark; a valid consent needs nothing."""
    web = (Path(__file__).resolve().parent.parent / "kassensturz" / "web" / "pages" / "verbindungen.js").read_text(
        encoding="utf-8")
    assert '? "Lesezugriff erneuern" : "Lesezugriff bei der Bank erlauben"' in web  # consentLabel: a date → erneuern
    env = mac.service().env()
    stamp = lambda days: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + days * 86400))  # noqa: E731
    _connection(mac, None)
    never = selfcheck.check_eb_consent(env)
    assert never.status == "warn" and never.detail == "DKB: noch keine Freigabe."
    assert never.fix == ("Am iPhone: Konten › Bankverbindungen › DKB › „Lesezugriff bei der Bank erlauben“, dann in der "
                         "DKB-App bestätigen.")
    _connection(mac, stamp(-3))
    expired = selfcheck.check_eb_consent(env)
    assert expired.status == "warn" and "abgelaufen" in expired.detail
    assert expired.fix == "Am iPhone: Konten › Bankverbindungen › DKB › „Lesezugriff erneuern“, dann in der DKB-App bestätigen."
    _connection(mac, stamp(5), name="DKB 2")
    soon = selfcheck.check_eb_consent(env)
    assert soon.status == "warn" and "läuft am" in soon.detail
    assert soon.fix == ("Am iPhone: Konten › Bankverbindungen › DKB 2 › „Lesezugriff erneuern“, dann in der DKB-App "
                        "bestätigen.")
    _connection(mac, stamp(90))
    valid = selfcheck.check_eb_consent(env)
    assert valid.status == "ok" and valid.fix == "" and not valid.neutral
    for result in (never, expired, soon, valid):
        assert "14 Tage" not in result.fix and "„Erneuern“" not in result.fix
        _assert_plain(result, "consent")


@pytest.fixture
def terminal_logging():
    import logging
    import sys
    import threading

    from kassensturz import logsetup

    root = logging.getLogger()
    saved = (root.handlers[:], root.level, sys.excepthook, threading.excepthook)
    access = logging.getLogger("uvicorn.access")
    access_state = (access.disabled, access.propagate)
    yield logsetup
    for handler in root.handlers[:]:
        if getattr(handler, logsetup._MARK, False):
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    sys.excepthook, threading.excepthook = saved[2], saved[3]
    access.disabled, access.propagate = access_state
    logging.captureWarnings(False)


def test_an_unreachable_enable_banking_prints_no_traceback(mac, monkeypatch, terminal_logging):
    """OWN-03: `kassensturz check` (in-process, with the real Terminal logging) while Enable Banking cannot be reached:
    no traceback in the Terminal, the ? row says what to do, and the log file still holds the details."""
    import io

    from kassensturz.net import NetError
    from kassensturz.security import Security
    from kassensturz.sync import SyncService

    terminal_setup(mac)
    _connection(mac, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 90 * 86400)))
    monkeypatch.setattr(Security, "unlocked", property(lambda self: True))

    def offline(self, _connection_id):
        raise NetError("network")

    monkeypatch.setattr(SyncService, "application_info", offline)
    stream = io.StringIO()
    handlers = terminal_logging.setup_terminal(mac.config.data_dir, stream=stream)
    code, lines = _check(mac)
    for handler in handlers:
        handler.flush()
    shown = stream.getvalue() + "\n".join(lines)
    assert "Traceback" not in shown and "Application-Prüfung" not in stream.getvalue()
    assert code == 1  # unknown does not block (eb_app)
    assert " ? Enable-Banking-Application: Enable Banking war gerade nicht erreichbar. Hat dein Mac Internet?" in lines
    at = lines.index(" ? Enable-Banking-Application: Enable Banking war gerade nicht erreichbar. Hat dein Mac Internet?")
    assert lines[at + 1:at + 3] == ["     → Prüf es später noch einmal.", "     Befehl: kassensturz check"]
    log_text = (mac.config.data_dir / "logs" / "terminal.log").read_text(encoding="utf-8")
    assert "Application-Prüfung fehlgeschlagen (NetError)" in log_text and "Traceback" in log_text


def test_the_terminal_never_shows_a_traceback_but_the_log_file_keeps_it(tmp_path, terminal_logging):
    import io
    import logging

    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    stream = io.StringIO()
    handlers = terminal_logging.setup_terminal(data, stream=stream)
    log = logging.getLogger("kassensturz.test")
    try:
        raise ValueError("kaputt")
    except ValueError:
        log.exception("Etwas ist schiefgegangen")
        log.warning("Nur im Protokoll", exc_info=True, extra={terminal_logging.FILE_ONLY: True})
    for handler in handlers:
        handler.flush()
    assert stream.getvalue().strip() == "Etwas ist schiefgegangen (ValueError)"
    text = (data / "logs" / "terminal.log").read_text(encoding="utf-8")
    assert text.count("Traceback (most recent call last)") == 2 and "Nur im Protokoll" in text


def test_no_time_machine_is_a_tip_not_a_warning(mac):
    """OWN-14: no Time Machine at all → ok with the note and the tip (not counted as „zum Ansehen“ on the Sicherheit
    page); included or unencrypted stay warn."""
    mac.responses[(macos.TMUTIL, "destinationinfo")] = "No destinations configured\n"
    service = mac.service()
    service.run_full()
    row = next(item for item in service.snapshot() if item["id"] == "timemachine")
    assert row["status"] == "ok" and row["neutral"] is False
    assert "Time Machine ist nicht eingerichtet; die verschlüsselten Sicherungen liegen nur auf diesem Mac." in row["detail"]
    assert row["fix"] == selfcheck.TM_TIP
    assert service.results["timemachine"].info
    looks = [item for item in service.snapshot() if item["status"] in ("warn", "unknown")]
    assert "timemachine" not in {item["id"] for item in looks}
    shutil.rmtree(mac.config.data_dir / "run")
    terminal_setup(mac)
    mac.responses[(macos.TMUTIL, "destinationinfo")] = "No destinations configured\n"
    _code, lines = _check(mac)
    at = next(i for i, line in enumerate(lines) if line.startswith(" i Time Machine:"))
    assert lines[at + 1] == f"     → {selfcheck.TM_TIP}"
    # Included in Time Machine or unencrypted backups stay yellow.
    mac.responses[(macos.TMUTIL, "isexcluded")] = "[Included]    /x\n"
    assert selfcheck.check_timemachine(mac.service().env()).status == "warn"
    mac.responses[(macos.TMUTIL, "isexcluded")] = perfect_mac()[(macos.TMUTIL, "isexcluded")]
    mac.responses[(macos.TMUTIL, "destinationinfo")] = perfect_mac()[(macos.TMUTIL, "destinationinfo")]
    mac.responses[(macos.DISKUTIL, "info")] = plistlib.dumps({"FileVault": False}).decode()
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True)
    assert selfcheck.check_timemachine(env).status == "warn"


def _last_check(mac, iso):
    from kassensturz import setup_mac

    paths = setup_mac.Paths(mac.home)
    state = setup_mac.load_state(paths)
    state[setup_mac.LAST_UPDATE_CHECK] = iso
    setup_mac.save_state(paths, state)


def test_after_60_days_without_an_update_check_the_check_shows_a_tip(mac):
    """OWN-13: a time-based nudge without network access; the sandboxed server only reads setup.json."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    _last_check(mac, (now - timedelta(days=61)).isoformat(timespec="seconds"))
    service = mac.service()
    service.run_full()
    old = service.results["updates"]
    assert old.status == "ok" and old.info and old.detail == "Seit 61 Tagen nicht nach Updates geschaut."
    assert old.command == "kassensturz update" and "einmal im Monat" in old.fix
    assert "updates" not in {i["id"] for i in service.snapshot() if i["status"] in ("warn", "unknown")}
    shutil.rmtree(mac.config.data_dir / "run")
    terminal_setup(mac)
    _code, lines = _check(mac)
    at = lines.index(" i Updates: Seit 61 Tagen nicht nach Updates geschaut.")
    assert lines[at + 2] == "     Befehl: kassensturz update"
    fresh = (now - timedelta(days=3)).isoformat(timespec="seconds")
    _last_check(mac, fresh)
    before = (mac.home / ".config" / "kassensturz" / "setup.json").read_bytes()
    service.run_full()
    assert service.results["updates"].status == "ok" and not service.results["updates"].info
    assert service.results["updates"].detail.startswith("Zuletzt nach Updates geschaut am ")
    assert (mac.home / ".config" / "kassensturz" / "setup.json").read_bytes() == before  # the server never writes
    _code, lines = _check(mac)
    assert not any(line.startswith(" i Updates") for line in lines)
    _assert_plain(old, "updates")


def test_the_api_tells_a_tip_from_a_plain_ok(mac):
    """OWN-14 (api-contract §3.19): `tip` true for an ok row with a hint (no update check for 61 days, no Time Machine
    at all), false for a plain ✓ and a neutral note; counts and status stay as they are."""
    from datetime import datetime, timedelta, timezone

    _last_check(mac, (datetime.now(timezone.utc) - timedelta(days=61)).isoformat(timespec="seconds"))
    mac.responses[(macos.TMUTIL, "destinationinfo")] = "No destinations configured\n"
    service = mac.service()
    service.run_full()
    rows = {item["id"]: item for item in service.snapshot()}
    assert all(isinstance(item["tip"], bool) for item in rows.values())
    for check_id in ("updates", "timemachine"):
        row = rows[check_id]
        assert row["status"] == "ok" and row["tip"] is True and row["neutral"] is False and row["fix"], row
    assert rows["updates"]["command"] == "kassensturz update"
    assert rows["filevault"]["status"] == "ok" and rows["filevault"]["tip"] is False and rows["filevault"]["fix"] == ""
    assert rows["mail"]["neutral"] is True and rows["mail"]["tip"] is False
    assert {i for i, item in rows.items() if item["tip"]} <= {"updates", "timemachine", "vault"}
    assert "updates" not in {i for i, item in rows.items() if item["status"] in ("warn", "unknown")}
    # Only an ok row with a fix is a tip; a warning never is.
    assert selfcheck.Result("updates", "ok", "x", "", info=True).as_dict()["tip"] is False
    assert selfcheck.Result("timemachine", "warn", "x", "y", info=True).as_dict()["tip"] is False
    # The report file carries it, and the Terminal reads it back as a tip.
    report = json.loads((mac.config.data_dir / "run" / "selfcheck.json").read_text())
    assert next(r for r in report["results"] if r["id"] == "updates")["tip"] is True
    env = selfcheck.Env(config=mac.config, db=mac.db, tools=tools(mac.responses), home=mac.home, terminal=True,
                        server_pid=os.getpid(), report=selfcheck.read_report(mac.config.data_dir))
    assert selfcheck._report_result(env, "updates").info is True
    assert selfcheck._report_result(env, "filevault").info is False
