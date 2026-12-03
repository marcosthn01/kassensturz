"""Mac setup lane: tool wrapper, `kassensturz setup`, devices, sandbox, LaunchAgent, updates, removal
and the shell scripts. This machine is Linux: every macOS and Tailscale tool is replaced by recorded
outputs (macos.ScriptedRunner); git, tar and bash run for real where the test says so."""

from __future__ import annotations

import argparse
import http.server
import json
import os
import plistlib
import re
import shutil
import socketserver
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import types
import unicodedata
from pathlib import Path

import pytest

from kassensturz import cli_setup, macos, setup_mac
from kassensturz.db import Database
from kassensturz.macos import RunResult, ScriptedRunner, reply
from tests.test_update_scan import make_tree

ROOT = Path(__file__).resolve().parent.parent
TS = macos.TAILSCALE_CANDIDATES[0]
SCRIPTS = ("install-mac.command", "update-mac.command", "uninstall-mac.command", "start.command")
OWNER = 1001
HOST = "mbp-7f3a.tail1234.ts.net"

STATUS = {
    "Version": "1.78.1-t",
    "BackendState": "Running",
    "TailscaleIPs": ["100.64.0.1", "fd7a:115c:a1e0::1"],
    "Self": {"ID": "nMAC1CNTRL", "PublicKey": "nodekey:1", "HostName": "mbp", "DNSName": HOST + ".", "OS": "macOS",
             "UserID": OWNER, "TailscaleIPs": ["100.64.0.1", "fd7a:115c:a1e0::1"], "Online": True,
             "KeyExpiry": "2027-05-01T00:00:00Z"},
    "CurrentTailnet": {"Name": "owner@example.com", "MagicDNSSuffix": "tail1234.ts.net", "MagicDNSEnabled": True},
    "MagicDNSSuffix": "tail1234.ts.net",
    "CertDomains": [HOST],
    "Peer": {
        "nodekey:a": {"ID": "nPHONECNTRL", "HostName": "iPhone", "DNSName": "iphone-15.tail1234.ts.net.", "OS": "iOS",
                      "UserID": OWNER, "TailscaleIPs": ["100.64.0.5", "fd7a:115c:a1e0::5"], "Online": True},
        "nodekey:b": {"ID": "nIPADCNTRL", "HostName": "iPad", "DNSName": "ipad-alt.tail1234.ts.net.", "OS": "iOS",
                      "UserID": OWNER, "TailscaleIPs": ["100.64.0.6"], "Online": False},
        "nodekey:c": {"ID": "nFRIENDCNTRL", "HostName": "laptop", "DNSName": "laptop.tail1234.ts.net.", "OS": "linux",
                      "UserID": 2002, "TailscaleIPs": ["100.64.0.9"]},
        "nodekey:d": {"ID": "nNASCNTRL", "HostName": "nas", "DNSName": "nas.tail1234.ts.net.", "OS": "linux",
                      "UserID": OWNER, "Tags": ["tag:server"], "TailscaleIPs": ["100.64.0.10"]},
    },
    "User": {str(OWNER): {"ID": OWNER, "LoginName": "owner@example.com", "DisplayName": "Owner"},
             "2002": {"ID": 2002, "LoginName": "friend@example.com", "DisplayName": "Friend"}},
}


def status_with(**changes):
    data = json.loads(json.dumps(STATUS))
    for path, value in changes.items():
        target = data
        keys = path.split("__")
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
    return data


def tailnet(data=None) -> macos.TailnetStatus:
    probe = macos.parse_tailscale_status(json.dumps(data or STATUS))
    assert probe.state == "running", probe.detail
    return probe.data


class ScriptedUI:
    """Answers questions by the first matching prompt fragment; an unexpected question fails the test."""

    def __init__(self, answers=None, secrets=()):
        self.answers = dict(answers or {})
        self.secrets = list(secrets)
        self.lines: list = []
        self.asked: list = []

    def say(self, text=""):
        self.lines.append(str(text))

    def heading(self, text):
        self.lines.append(f"== {text} ==")

    def question(self, prompt, default=""):
        self.asked.append(prompt)
        for fragment, value in self.answers.items():
            if fragment in prompt:
                if isinstance(value, list):
                    answer = value.pop(0) if len(value) > 1 else value[0]
                else:
                    answer = value
                return answer.strip() or default
        raise AssertionError(f"unerwartete Frage: {prompt}")

    def confirm(self, prompt, default=False):
        answer = self.question(prompt, "ja" if default else "nein").lower()
        return answer in ("ja", "j")

    def typed(self, prompt, word):
        return self.question(prompt).strip().lower() == word

    def secret(self, prompt):
        self.asked.append(prompt)
        return self.secrets.pop(0)

    @property
    def text(self):
        return "\n".join(self.lines)


class FakeServe:
    """`tailscale serve` with state: status, publish (--bg), off, reset."""

    def __init__(self, config=None, accept_unix=True):
        self.config = config if config is not None else {}
        self.accept_unix = accept_unix
        self.published: list = []
        self.offs = 0
        self.resets = 0

    def status(self, argv):
        return reply(json.dumps(self.config))

    def publish(self, argv):
        target = argv[-1]
        if target.startswith("unix:") and not self.accept_unix:
            return reply(returncode=1, stderr="invalid argument")
        self.published.append(target)
        self.config = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": target}}}}}
        return reply()

    def off(self, argv):
        self.offs += 1
        self.config = {}
        return reply()

    def reset(self, argv):
        self.resets += 1
        self.config = {}
        return reply()

    def responses(self):
        return {
            (TS, "serve", "status", "--json"): self.status,
            (TS, "serve", "--bg"): self.publish,
            (TS, "serve", "--https=443", "off"): self.off,
            (TS, "serve", "reset"): self.reset,
        }


SANDBOX_OK = json.dumps({"canary": "denied", "ssh": "denied", "data_write": "ok", "import": "ok",
                         "fdesetup": "ok", "tailscale": "ok", "security": "ok"})


def mac_responses(serve: FakeServe, overrides=None):
    responses = {
        (macos.SW_VERS, "-productVersion"): "14.6.1\n",
        (macos.FDESETUP, "status"): "FileVault is On.\n",
        (TS, "status", "--json"): json.dumps(STATUS),
        (TS, "lock", "status", "--json"): json.dumps({"Enabled": True, "NodeKeySigned": True, "PublicKey": "tlpub:ab"}),
        (macos.SOCKETFILTERFW,): "Firewall is enabled. (State = 1)\n",
        (macos.SYSADMINCTL,): reply("", stderr="2026-12-01 sysadminctl[1:2] screenLock delay is immediate\n"),
        (macos.DEFAULTS,): reply(returncode=1, stderr="The domain/default pair of (x, y) does not exist\n"),
        (macos.DSCL,): "_www 70\nowner 501\nnobody -2\n",
        (macos.CSRUTIL, "status"): "System Integrity Protection status: enabled.\n",
        (macos.PMSET, "-g", "custom"): "AC Power:\n sleep                0\n displaysleep         10\n",
        (macos.LAUNCHCTL, "print"): [reply(returncode=113, stderr="Could not find service"), reply("gui/501/x = {\n\tpid = 42\n}")],
        (macos.LAUNCHCTL, "bootout"): reply(returncode=3, stderr="No such process"),
        (macos.LAUNCHCTL, "bootstrap"): reply(),
        (macos.LAUNCHCTL, "kickstart"): reply(),
        (macos.LSOF,): reply(returncode=1),
        (macos.OSASCRIPT,): "\n",
        (macos.TMUTIL, "addexclusion"): reply(),
        (macos.TMUTIL, "isexcluded"): "[Excluded]    /Users/owner/Kassensturz-Daten\n",
        (macos.TMUTIL, "destinationinfo", "-X"): reply(returncode=1, stderr="No destinations configured.\n"),
        (macos.SUDO, macos.TMUTIL, "deletelocalsnapshots", "/"): reply(),
        (macos.SANDBOX_EXEC,): SANDBOX_OK + "\n",
        (macos.CURL,): "403",
        (macos.SECURITY, "delete-generic-password"): [reply(), reply(returncode=44, stderr="could not be found")],
        ("/opt/check",): reply(),
    }
    responses.update(serve.responses())
    responses.update(overrides or {})
    return responses


@pytest.fixture
def mac(tmp_path):
    """A fake Mac: home folder, installed program with a .venv python outside home, recorded tools."""
    home = tmp_path / "home"
    paths = setup_mac.Paths(home)
    (paths.program / "macos").mkdir(parents=True)
    shutil.copy(ROOT / "macos" / "kassensturz.sb", paths.profile)
    runtime = tmp_path / "uv-python" / "cpython-3.12.12-macos-aarch64-none" / "bin"
    runtime.mkdir(parents=True)
    (runtime / "python3.12").write_text("#!/bin/sh\n")
    paths.venv_python.parent.mkdir(parents=True)
    os.symlink(runtime / "python3.12", paths.venv_python)
    serve = FakeServe()

    def build(ui=None, responses=None, **kwargs):
        runner = ScriptedRunner(responses if responses is not None else mac_responses(serve))
        tools = macos.Tools(runner, exists=lambda p: p in (TS, macos.SANDBOX_EXEC), which=lambda name: None)
        ctx = setup_mac.Context(paths=paths, tools=tools, ui=ui or ScriptedUI(), user="owner", sleep=lambda s: None,
                                health=lambda c, t: True, platform="darwin", check_command=("/opt/check",),
                                is_root=lambda: False)
        for key, value in kwargs.items():
            setattr(ctx, key, value)
        return ctx

    build.paths = paths
    build.serve = serve
    build.home = home
    return build


def fake_migration(calls):
    def run_interactive(db, data_dir, *, ask, say, tempdir=None):
        first = ask("Neues Kassensturz-Passwort: ")
        second = ask("Noch einmal: ")
        calls.append({"data_dir": Path(data_dir), "password": first, "same": first == second})
        say("Fertig. Das neue Passwort gilt ab sofort.")
        return 0
    return run_interactive


SETUP_ANSWERS = {
    "Welche Geräte": "",           # Enter: the suggestion (the iPhone)
    "Lokale Schnappschüsse": "ja",
}


# =================================================================================================
# kassensturz/macos.py: runner
# =================================================================================================


def test_runner_requires_absolute_paths():
    with pytest.raises(ValueError):
        macos.Runner().run(["ls"])


def test_runner_reports_missing_tools_and_timeouts(tmp_path):
    runner = macos.Runner()
    assert runner.run([str(tmp_path / "nope")]).error == "missing"
    sleep = shutil.which("sleep")
    result = runner.run([sleep, "5"], timeout=0.2)
    assert result.error == "timeout" and not result.ok


def test_runner_uses_a_small_environment_and_closed_stdin(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/evil")
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/evil.dylib")
    monkeypatch.setenv("GIT_DIR", "/evil")
    result = macos.Runner().run([shutil.which("env")])
    assert result.ok
    env = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    assert env["PATH"] == macos.SAFE_PATH
    assert not {"PYTHONPATH", "DYLD_INSERT_LIBRARIES", "GIT_DIR"} & set(env)
    cat = macos.Runner().run([shutil.which("cat")], timeout=5)  # would hang on an open terminal
    assert cat.ok and cat.stdout == ""


def test_scripted_runner_matches_longest_prefix_and_records():
    runner = ScriptedRunner({("/a",): "kurz", ("/a", "b"): "lang", ("/c",): [reply("1"), reply("2")]})
    assert runner.run(["/a", "b", "c"]).stdout == "lang"
    assert runner.run(["/a", "x"]).stdout == "kurz"
    assert [runner.run(["/c"]).stdout for _ in range(3)] == ["1", "2", "2"]
    assert runner.run(["/d"]).error == "missing"
    assert runner.called("/a", "b") and not runner.called("/a", "z")


# =================================================================================================
# kassensturz/macos.py: parsers with recorded outputs
# =================================================================================================


@pytest.mark.parametrize("text, state", [
    ("FileVault is On.\n", "on"),
    ("FileVault is On.\nEncryption in progress: Percent completed = 40.2\n", "on"),
    ("FileVault is On.\nDecryption in progress: Percent completed = 10.0\n", "off"),
    ("FileVault is Off.\n", "off"),
    ("FileVault is Off.\nEncryption in progress: Percent completed = 3.1\n", "off"),
    ("FileVault is Off.\nDeferred enablement appears to be active for user 'owner'.\n", "off"),
    ("", "unknown"),
    ("Error: Unable to read status\n", "unknown"),
    ("FileVault ist an.\n", "unknown"),
    ("\x00\xff garbage", "unknown"),
])
def test_filevault(text, state):
    probe = macos.parse_fdesetup_status(text)
    assert probe.state == state
    assert probe.detail and probe.detail[0].isupper()


@pytest.mark.parametrize("result, state", [
    (reply("FileVault is On.\n"), "on"),
    (reply(returncode=None, error="missing"), "unknown"),
    (reply(returncode=None, error="timeout"), "unknown"),
    (reply("FileVault is On.\n", returncode=1), "unknown"),
])
def test_filevault_through_the_wrapper(result, state):
    tools = macos.Tools(ScriptedRunner({(macos.FDESETUP, "status"): result}))
    probe = tools.filevault()
    assert probe.state == state
    if state == "unknown":
        assert "FileVault" in probe.detail


def test_unknown_explanations_are_german():
    for error, word in (("missing", "fehlt"), ("timeout", "nicht rechtzeitig"), ("failed", "nicht starten")):
        probe = macos.unknown_from(RunResult(("/usr/bin/fdesetup",), None, error=error), "FileVault")
        assert probe.state == "unknown" and word in probe.detail
    probe = macos.unknown_from(RunResult(("/usr/bin/fdesetup",), 0, "x"), "FileVault")
    assert "unbekannt" in probe.detail


def test_tailscale_status():
    probe = macos.parse_tailscale_status(json.dumps(STATUS))
    assert probe.state == "running"
    status = probe.data
    assert status.host == HOST
    assert status.owner_login == "owner@example.com"
    assert status.self_node.stable_id == "nMAC1CNTRL" and status.self_node.ips == ("100.64.0.1", "fd7a:115c:a1e0::1")
    owners = {n.name for n in status.owner_nodes()}
    assert owners == {"mbp-7f3a", "iphone-15", "ipad-alt"}  # not the friend's laptop, not the tagged NAS
    assert {n.name for n in status.foreign_nodes()} == {"laptop", "nas"}
    assert status.by_stable_id("nPHONECNTRL").os == "iOS"


@pytest.mark.parametrize("state", ["NeedsLogin", "Stopped", "NeedsMachineAuth", "Starting"])
def test_tailscale_not_running(state):
    probe = macos.parse_tailscale_status(json.dumps({"BackendState": state}))
    assert probe.state == "stopped" and "Tailscale" in probe.detail


@pytest.mark.parametrize("data", [
    "nicht json",
    "[]",
    json.dumps({"BackendState": "Running"}),
    json.dumps(status_with(Self__ID="n/../x")),
    json.dumps(status_with(Self__TailscaleIPs=["999.1.1.1"])),
    json.dumps(status_with(Self__UserID="1001")),
    json.dumps(status_with(User={})),
    json.dumps(status_with(Peer={"x": {"ID": "nX", "TailscaleIPs": "100.1.1.1"}})),
    json.dumps(status_with(CertDomains="x")),
])
def test_tailscale_status_garbled_is_unknown(data):
    probe = macos.parse_tailscale_status(data)
    assert probe.state == "unknown" and "unbekannt" in probe.detail


def test_tailscale_missing():
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False, which=lambda n: None)
    probe = tools.tailscale_status()
    assert probe.state == "missing" and "tailscale.com/download" in probe.detail


def test_tailscale_found_in_path_only_when_absolute():
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False, which=lambda n: "tailscale")
    assert tools.find_tailscale() is None
    # Only the app's CLI counts (the sandbox profile allows the app, not Homebrew's tailscaled socket).
    assert macos.TAILSCALE_CANDIDATES == ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",)
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False, which=lambda n: "/opt/homebrew/bin/tailscale")
    assert tools.find_tailscale() is None
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False,
                        which=lambda n: "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    assert tools.find_tailscale() == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


@pytest.mark.parametrize("stderr", ["failed to connect to local Tailscale service; is Tailscale running?",
                                    "dial unix /var/run/tailscaled.socket: connect: no such file or directory"])
def test_tailscale_not_running_is_a_plain_step(stderr):
    tools = macos.Tools(ScriptedRunner({(TS, "status", "--json"): reply("", 1, stderr)}),
                        exists=lambda p: p == TS, which=lambda n: None)
    probe = tools.tailscale_status()
    assert probe.state == "stopped" and probe.detail == macos.TAILSCALE_NOT_RUNNING
    assert "Programme → Tailscale" in probe.detail and "Systemerweiterung" in probe.detail


def test_tailnet_settings_problems_and_name_hints():
    assert macos.tailnet_problems(tailnet()) == []
    bad = tailnet(status_with(CurrentTailnet__MagicDNSEnabled=False, CertDomains=[]))
    problems = macos.tailnet_problems(bad)
    assert any("MagicDNS" in p for p in problems) and any("HTTPS" in p for p in problems)
    assert macos.host_name_hint("kassensturz-mac.tail1.ts.net")
    assert macos.host_name_hint("macbook-pro-von-marc.tail1.ts.net")
    assert macos.host_name_hint("marcs-macbook-air.tail1.ts.net")
    assert macos.host_name_hint("mbp-7f3a.tail1.ts.net") is None


SOCK = "/Users/owner/Kassensturz-Daten/run/ks.sock"
SOCK_TARGET = "unix:" + SOCK
TCP_TARGET = "http://127.0.0.1:48484"


def ours(target=SOCK_TARGET, host=HOST):
    return {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{host}:443": {"Handlers": {"/": {"Proxy": target}}}}}


def serve_eval(config, target=SOCK_TARGET):
    return macos.evaluate_serve_config(config, HOST, target, 48484, SOCK)


def test_serve_ok_only_with_exactly_our_handler():
    assert serve_eval(ours()).ok
    assert serve_eval(ours(TCP_TARGET), TCP_TARGET).ok
    assert serve_eval(ours(TCP_TARGET + "/"), TCP_TARGET).ok
    assert not serve_eval(ours(), TCP_TARGET).ok  # socket handler while we expect the port
    upper = ours(host=HOST.upper())
    assert serve_eval(upper).ok


@pytest.mark.parametrize("mutate, word", [
    (lambda c: c["Web"][f"{HOST}:443"]["Handlers"].__setitem__("/dev", {"Proxy": "http://127.0.0.1:3000"}), "anderes"),
    (lambda c: c["Web"].__setitem__(f"{HOST}:8443", {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}), "anderes"),
    (lambda c: c["TCP"].__setitem__("22", {"TCPForward": "127.0.0.1:22"}), "TCP-Weiterleitung"),
    (lambda c: c["TCP"].__setitem__("5432", {"TCPForward": "127.0.0.1:5432", "TerminateTLS": HOST}), "TCP-Weiterleitung"),
    (lambda c: c["TCP"].__setitem__("80", {"HTTP": True}), "HTTP"),
    (lambda c: c.__setitem__("AllowFunnel", {f"{HOST}:443": True}), "Funnel"),
    (lambda c: c["Web"].__setitem__("svc:other:443", {"Handlers": {"/": {"Proxy": "http://localhost:48484"}}}), "zeigt auf Kassensturz"),
    (lambda c: c["Web"].__setitem__("svc:other:443", {"Handlers": {"/": {"Proxy": "48484"}}}), "zeigt auf Kassensturz"),
    (lambda c: c["Web"].__setitem__("svc:other:443", {"Handlers": {"/": {"Proxy": SOCK_TARGET}}}), "zeigt auf Kassensturz"),
    (lambda c: c.__setitem__("Foreground", {"s1": ours("http://127.0.0.1:9999")}), "anderes"),
    (lambda c: c["Web"][f"{HOST}:443"]["Handlers"]["/"].__setitem__("Text", "hallo"), "anderes"),
])
def test_serve_blocks_everything_else(mutate, word):
    config = ours()
    mutate(config)
    verdict = serve_eval(config)
    assert not verdict.ok
    assert any(word in p for p in verdict.problems), verdict.problems


def test_serve_other_host_not_targeting_us_is_fine():
    config = ours()
    config["Web"]["svc:wiki:443"] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8080"}}}
    assert serve_eval(config).ok


def test_serve_missing_handler_and_unreadable_states():
    assert macos.parse_serve_status("{}", HOST, SOCK_TARGET).state == "fail"
    assert macos.SERVE_MISSING in serve_eval({}).problems
    assert macos.parse_serve_status("kaputt", HOST, SOCK_TARGET).state == "unknown"
    assert macos.parse_serve_status("", HOST, SOCK_TARGET).state == "unknown"
    assert macos.parse_serve_status("[]", HOST, SOCK_TARGET).state == "unknown"
    weird = ours()
    weird["NewFeature"] = {"x": 1}
    assert macos.parse_serve_status(json.dumps(weird), HOST, SOCK_TARGET).state == "unknown"
    weird = ours()
    weird["Web"] = "x"
    assert macos.parse_serve_status(json.dumps(weird), HOST, SOCK_TARGET).state == "unknown"
    assert macos.parse_serve_status(json.dumps(ours()), HOST, SOCK_TARGET).state == "ok"


def test_serve_status_through_the_wrapper_fails_closed():
    tools = macos.Tools(ScriptedRunner({(TS, "serve", "status", "--json"): reply(returncode=1, stderr="boom")}),
                        exists=lambda p: p == TS)
    assert tools.serve_status(HOST, SOCK_TARGET).state == "unknown"
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False, which=lambda n: None)
    assert tools.serve_status(HOST, SOCK_TARGET).state == "unknown"


@pytest.mark.parametrize("text, state", [
    (json.dumps({"Enabled": True, "NodeKeySigned": True, "PublicKey": "tlpub:abc"}), "on"),
    (json.dumps({"Enabled": False, "PublicKey": "tlpub:abc"}), "off"),
    (json.dumps({"Enabled": True, "NodeKeySigned": False}), "locked_out"),
    (json.dumps({"Enabled": "yes"}), "unknown"),
    ("Tailnet lock is ENABLED.\n\nThis node is accessible under tailnet lock.\n", "on"),
    ("Tailnet lock is NOT enabled.\n\nThis node's tailnet-lock key: tlpub:0123abcd\n", "off"),
    ("Tailnet lock is ENABLED.\n\nThis node is LOCKED OUT by tailnet-lock, and action is required.\n", "locked_out"),
    ("Tailnet-Sperre ist an\n", "unknown"),
    ("", "unknown"),
])
def test_tailnet_lock(text, state):
    probe = macos.parse_lock_status(text)
    assert probe.state == state
    if "tlpub:0123abcd" in text:
        assert probe.data == "tlpub:0123abcd"


def test_tailnet_lock_falls_back_to_plain_text():
    runner = ScriptedRunner({(TS, "lock", "status", "--json"): reply(returncode=1, stderr="flag provided but not defined"),
                             (TS, "lock", "status"): "Tailnet lock is NOT enabled.\n"})
    assert macos.Tools(runner, exists=lambda p: p == TS).lock_status().state == "off"


def test_time_machine_parsers():
    assert macos.parse_isexcluded("[Excluded]    /Users/o/Kassensturz-Daten\n").state == "excluded"
    assert macos.parse_isexcluded("[Included]    /Users/o/Kassensturz-Daten\n").state == "included"
    assert macos.parse_isexcluded("??").state == "unknown"
    assert macos.parse_tm_destinations("No destinations configured.\n").state == "none"
    dests = plistlib.dumps({"Destinations": [{"ID": "A", "Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}]}).decode()
    assert macos.parse_tm_destinations(dests).state == "some"
    assert macos.parse_tm_destinations("<plist>kaputt").state == "unknown"
    assert macos.parse_diskutil_encryption(plistlib.dumps({"FileVault": True, "Encryption": True}).decode()).state == "encrypted"
    assert macos.parse_diskutil_encryption(plistlib.dumps({"FileVault": False}).decode()).state == "unencrypted"
    assert macos.parse_diskutil_encryption(plistlib.dumps({"VolumeName": "TM"}).decode()).state == "unknown"


@pytest.mark.parametrize("dests, disk, state", [
    ([{"Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}], {"FileVault": True}, "encrypted"),
    ([{"Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}], {"FileVault": False, "Encryption": False}, "unencrypted"),
    ([{"Kind": "Network", "Name": "NAS"}], None, "unknown"),
    ([{"Kind": "Local", "Name": "nicht eingesteckt"}], None, "unknown"),
])
def test_time_machine_encryption(dests, disk, state):
    responses = {(macos.TMUTIL, "destinationinfo", "-X"): plistlib.dumps({"Destinations": dests}).decode()}
    if disk is not None:
        responses[(macos.DISKUTIL, "info", "-plist")] = plistlib.dumps(disk).decode()
    probe = macos.Tools(ScriptedRunner(responses)).tm_encryption()
    assert probe.state == state and probe.detail


def test_lsof_listeners():
    text = "p123\ncpython3.12\nf5\nn127.0.0.1:8484\np456\ncnode\nf7\nn*:3000\nf8\nn[::1]:3000\n"
    listeners = macos.parse_lsof_listeners(text)
    assert [(l.pid, l.command, l.port) for l in listeners] == [(123, "python3.12", 8484), (456, "node", 3000), (456, "node", 3000)]
    assert macos.parse_lsof_listeners("pabc\n") is None
    assert macos.parse_lsof_listeners("x1\n") is None
    tools = macos.Tools(ScriptedRunner({(macos.LSOF,): reply(returncode=1)}))
    assert tools.listeners(48484) == []
    tools = macos.Tools(ScriptedRunner({(macos.LSOF,): reply(returncode=None, error="timeout")}))
    assert tools.listeners() is None


def test_launchctl_print():
    assert macos.parse_launchctl_print(reply("gui/501/de.kassensturz.server = {\n\tpid = 77\n}")).data == 77
    assert macos.parse_launchctl_print(reply(returncode=113, stderr="Could not find service")).state == "not_loaded"
    assert macos.parse_launchctl_print(reply("Unexpected", returncode=0)).state == "unknown"
    assert macos.parse_launchctl_print(reply(returncode=None, error="missing")).state == "unknown"


def test_mac_settings_parsers():
    assert macos.parse_pmset_ac_sleep("Battery Power:\n sleep 1\nAC Power:\n sleep                0\n").state == "never"
    assert macos.parse_pmset_ac_sleep("AC Power:\n sleep                10\n").data == 10
    assert macos.parse_pmset_ac_sleep("Battery Power:\n sleep 1\n").state == "unknown"
    assert macos.parse_firewall("Firewall is enabled. (State = 1)").state == "on"
    assert macos.parse_firewall("Firewall is disabled. (State = 0)").state == "off"
    assert macos.parse_firewall("Firewall?").state == "unknown"
    assert macos.parse_csrutil("System Integrity Protection status: enabled.").state == "on"
    assert macos.parse_csrutil("System Integrity Protection status: disabled.").state == "off"
    assert macos.parse_csrutil("System Integrity Protection status: unknown (Custom Configuration).").state == "unknown"
    assert macos.parse_screen_lock("... screenLock delay is immediate").state == "immediate"
    assert macos.parse_screen_lock("... screenLock delay is 300 seconds").data == 300
    assert macos.parse_screen_lock("... screenLock is off").state == "off"
    assert macos.parse_screen_lock("Error").state == "unknown"
    assert macos.parse_other_users("_www 70\nowner 501\n", "owner").state == "alone"
    assert macos.parse_other_users("owner 501\nfriend 502\n", "owner").data == ["friend"]
    assert macos.parse_other_users("kaputt\n", "owner").state == "unknown"
    assert macos.parse_other_users("", "owner").state == "unknown"


def test_login_window_defaults():
    on = macos.Tools(ScriptedRunner({(macos.DEFAULTS,): "owner\n"}))
    assert on.auto_login().state == "on"
    off = macos.Tools(ScriptedRunner({(macos.DEFAULTS,): reply(returncode=1, stderr="does not exist")}))
    assert off.auto_login().state == "off" and off.guest_account().state == "off"
    guest = macos.Tools(ScriptedRunner({(macos.DEFAULTS,): "1\n"}))
    assert guest.guest_account().state == "on"
    odd = macos.Tools(ScriptedRunner({(macos.DEFAULTS,): reply(returncode=2, stderr="?")}))
    assert odd.auto_login().state == "unknown" and odd.guest_account().state == "unknown"


@pytest.mark.parametrize("stdout, state", [
    (SANDBOX_OK, "active"),
    (json.dumps({**json.loads(SANDBOX_OK), "canary": "readable"}), "leaky"),
    (json.dumps({**json.loads(SANDBOX_OK), "ssh": "readable"}), "leaky"),
    (json.dumps({**json.loads(SANDBOX_OK), "import": "PermissionError"}), "broken"),
    (json.dumps({**json.loads(SANDBOX_OK), "tailscale": "exit-1"}), "broken"),
    (json.dumps({**json.loads(SANDBOX_OK), "tailscale": "skipped"}), "active"),
    ("", "broken"),
])
def test_sandbox_probe_results(stdout, state):
    assert macos.parse_sandbox_probe(reply(stdout + "\n")).state == state


def test_sandbox_probe_tool_errors():
    assert macos.parse_sandbox_probe(reply(returncode=None, error="missing")).state == "missing"
    assert macos.parse_sandbox_probe(reply(returncode=None, error="timeout")).state == "unknown"
    broken = macos.parse_sandbox_probe(reply("", returncode=65, stderr="sandbox-exec: syntax error in profile\n"))
    assert broken.state == "broken" and "syntax error" in broken.detail
    tools = macos.Tools(ScriptedRunner({}), exists=lambda p: False)
    assert tools.sandbox_probe("/p.sb", {}, "/py", "", "/").state == "missing"


def test_sandbox_probe_command_line():
    runner = ScriptedRunner({(macos.SANDBOX_EXEC,): SANDBOX_OK})
    tools = macos.Tools(runner, exists=lambda p: True)
    tools.sandbox_probe("/prog/macos/kassensturz.sb", {"DATA": "/d", "PROGRAM": "/p"}, "/p/.venv/bin/python", "CODE", "/p", ["{}"])
    argv = runner.calls[-1]
    assert argv[:5] == (macos.SANDBOX_EXEC, "-D", "DATA=/d", "-D", "PROGRAM=/p")
    assert argv[5:] == ("-f", "/prog/macos/kassensturz.sb", "/p/.venv/bin/python", "-E", "-s", "-c", "CODE", "{}")


def test_keychain_presence_and_deletion():
    runner = ScriptedRunner({(macos.SECURITY, "delete-generic-password"): [reply(), reply(), reply(returncode=44, stderr="could not be found")]})
    assert macos.Tools(runner).keychain_delete("owner").state == "deleted"
    assert all(call[3] == macos.KEYCHAIN_SERVICE and call[5] == "owner" for call in runner.calls)
    runner = ScriptedRunner({(macos.SECURITY,): reply(returncode=44, stderr="The specified item could not be found in the keychain.")})
    assert macos.Tools(runner).keychain_delete("owner").state == "absent"
    assert macos.Tools(runner).keychain_item_exists("owner").state == "absent"
    runner = ScriptedRunner({(macos.SECURITY,): reply(returncode=51, stderr="denied")})
    assert macos.Tools(runner).keychain_delete("owner").state == "unknown"
    runner = ScriptedRunner({(macos.SECURITY,): reply()})
    assert macos.Tools(runner).keychain_item_exists("owner").state == "present"
    assert macos.Tools(runner).keychain_delete("owner").state == "unknown"  # never says gone: manual hint


def test_docker_containers():
    lines = "\n".join(json.dumps(x) for x in (
        {"ID": "abc123", "Names": "kassensturz-demo", "Image": "ghcr.io/x/kassensturz:latest", "Status": "Up"},
        {"ID": "def456", "Names": "postgres", "Image": "postgres", "Status": "Up"},
    ))
    docker = macos.DOCKER_CANDIDATES[0]
    tools = macos.Tools(ScriptedRunner({(docker, "ps"): lines, (docker, "rm"): reply()}), exists=lambda p: p == docker)
    probe = tools.docker_containers()
    assert probe.state == "found" and [c["id"] for c in probe.data] == ["abc123"]
    assert tools.docker_remove("abc123").ok
    assert tools.docker_remove("abc; rm -rf /").error == "missing"
    garbled = macos.Tools(ScriptedRunner({(docker, "ps"): "{kaputt"}), exists=lambda p: p == docker)
    assert garbled.docker_containers().state == "unknown"
    assert macos.Tools(ScriptedRunner({}), exists=lambda p: False).docker_containers().state == "none"


def test_git_and_download_are_hardened():
    runner = ScriptedRunner({(macos.GIT,): reply(), (macos.CURL,): "200"})
    tools = macos.Tools(runner)
    tools.git(["fetch", "x"])
    argv = runner.calls[-1]
    assert "core.hooksPath=/dev/null" in argv and "protocol.ext.allow=never" in argv
    assert runner.call_options[-1]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    tools.download("https://example.invalid/x", "/tmp/x")
    argv = runner.calls[-1]
    assert argv[argv.index("--proto") + 1] == "=https" and argv[argv.index("--proto-redir") + 1] == "=https"
    assert tools.curl_status("https://h/api/health") == 200
    assert macos.Tools(ScriptedRunner({(macos.CURL,): "000"})).curl_status("https://h") is None


def test_every_tool_is_called_by_absolute_path(mac):
    ctx = mac(ui=ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2))
    setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=())
    assert ctx.tools.runner.calls
    for call in ctx.tools.runner.calls:
        assert os.path.isabs(call[0]), call


# =================================================================================================
# Sandbox profile and LaunchAgent
# =================================================================================================

PROFILE = (ROOT / "macos" / "kassensturz.sb").read_text(encoding="utf-8")


def _profile_rules() -> str:
    return "\n".join(line.split(";", 1)[0] for line in PROFILE.splitlines())


def test_profile_denies_by_default():
    rules = _profile_rules()
    assert re.search(r"^\(version 1\)\s*\n\(deny default\)", rules.strip(), re.M)
    assert "(allow default)" not in rules
    assert rules.count("(") == rules.count(")")
    assert '(param "HOME")' not in rules and "canary" not in rules
    assert not re.search(r'\(subpath "/(Users|private/var/folders)?"\)', rules)
    assert '(subpath "/System")' not in rules  # the data volume is reachable below /System/Volumes/Data


def test_profile_exec_allowlist_is_exactly_the_security_model_list():
    block = re.search(r"\(allow process-exec(.*?)\)\n\(", _profile_rules(), re.S).group(1)
    literals = set(re.findall(r'\(literal "([^"]+)"\)', block))
    params = set(re.findall(r'\(literal \(param "([A-Z_]+)"\)\)', block))
    assert literals == {"/usr/bin/security", "/usr/bin/fdesetup", "/usr/sbin/lsof", "/usr/bin/tmutil",
                        "/usr/libexec/ApplicationFirewall/socketfilterfw", "/usr/bin/csrutil", "/usr/bin/defaults",
                        "/usr/sbin/sysadminctl", "/usr/bin/dscl", "/bin/ps"}
    assert params == {"PYTHON", "VENV_PYTHON", "TAILSCALE"}
    assert "/bin/sh" not in block and "/bin/bash" not in block and "curl" not in block


def test_profile_maps_tailscale_frameworks_and_never_allows_diskutil():
    """The app binary loads frameworks from its bundle (file-map-executable). diskutil can erase disks: never inside;
    the Time Machine encryption comes from `kassensturz check` in the Terminal (setup.json)."""
    rules = _profile_rules()
    block = re.search(r"\(allow file-map-executable(.*?)\)\n\n", rules + "\n\n", re.S).group(1)
    assert '(subpath (param "TAILSCALE_ROOT"))' in block
    assert "diskutil" not in PROFILE


def test_profile_network_is_socket_loopback_and_outbound_https_only():
    rules = _profile_rules()
    outbound = re.search(r"\(allow network-outbound(.*?)\)\n\n", rules + "\n\n", re.S).group(1)
    assert set(re.findall(r'\(remote (?:tcp|ip|unix-socket) "?([^")]+)', outbound)) == {"*:443", "localhost:*", "(path-literal "}
    assert "/private/var/run/mDNSResponder" in outbound
    inbound = re.search(r"\(allow network-bind network-inbound(.*?)\)\n\(", rules, re.S).group(1)
    assert '(local ip "localhost:48484")' in inbound and '(param "SOCKET")' in inbound
    assert "*:" not in inbound
    assert len(re.findall(r"\(allow network", rules)) == 2


def test_profile_writes_only_data_backups_and_keychains():
    rules = _profile_rules()
    writes = re.findall(r"\(allow file-read\* file-write\*(.*?)\)\n\(", rules, re.S)
    assert len(writes) == 1
    assert set(re.findall(r'\(param "([A-Z_]+)"\)', writes[0])) == {"DATA", "BACKUPS", "KEYCHAINS"}
    # The only other rule naming file-write*: the explicit deny of the Yahoo app password (security-model §3.24).
    others = rules.replace("(allow file-read* file-write*", "").replace("(deny file-read* file-write*", "")
    assert "file-write*" not in others
    assert rules.count("(deny file-read* file-write*") == 1
    assert rules.index("(allow file-read* file-write*") < rules.index("(deny file-read* file-write*")


def test_profile_parameters_match_the_launchagent(mac):
    paths = mac.paths
    params = setup_mac.sandbox_params(paths, TS)
    assert setup_mac.profile_params(PROFILE) == set(params)
    plist = setup_mac.build_plist(paths, params, "socket", True)
    args = plist["ProgramArguments"]
    passed = {args[i + 1].split("=", 1)[0] for i, a in enumerate(args) if a == "-D"}
    assert passed == set(params)


def test_sandbox_params_never_open_the_home_folder(mac, tmp_path):
    paths = mac.paths
    params = setup_mac.sandbox_params(paths, TS)
    assert params["TAILSCALE_ROOT"] == "/Applications/Tailscale.app"
    assert params["PYTHON_PREFIX"].endswith("cpython-3.12.12-macos-aarch64-none")
    assert all(os.path.isabs(v) for v in params.values())
    bad_home = tmp_path / "home2"
    bad = setup_mac.Paths(bad_home)
    bad.venv_python.parent.mkdir(parents=True)
    (bad_home / "bin").mkdir()
    (bad_home / "bin" / "python3").write_text("")
    os.symlink(bad_home / "bin" / "python3", bad.venv_python)  # prefix would be the home folder itself
    with pytest.raises(setup_mac.SetupError):
        setup_mac.sandbox_params(bad, TS)
    for cli in ("", "tailscale"):
        with pytest.raises(setup_mac.SetupError):
            setup_mac.sandbox_params(paths, cli)


def test_launchagent_matches_the_security_model(mac):
    paths = mac.paths
    params = setup_mac.sandbox_params(paths, TS)
    plist = setup_mac.build_plist(paths, params, "socket", True)
    raw = plistlib.dumps(plist).decode()
    args = plist["ProgramArguments"]
    assert args[0] == "/usr/bin/sandbox-exec"
    assert args[args.index("-f") + 1] == os.fspath(paths.profile)
    assert args[-6:] == [os.fspath(paths.venv_python), "-E", "-s", "-m", "kassensturz", "serve"]
    for forbidden in ("--host", "0.0.0.0", "uv run", "docker-entrypoint", "KASSENSTURZ_TEST_INSTANCE", "{", "}"):
        assert forbidden not in raw, forbidden
    env = plist["EnvironmentVariables"]
    assert env["KASSENSTURZ_MODE"] == "mac"
    assert env["KASSENSTURZ_DATA"] == os.fspath(paths.data)
    assert env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin"
    assert env["KASSENSTURZ_TRANSPORT"] == "socket" and env["KASSENSTURZ_SOCKET"].endswith("/run/ks.sock")
    assert "KASSENSTURZ_PORT" not in env
    assert env["TMPDIR"] == os.fspath(paths.data / "tmp")
    assert plist["Label"] == "de.kassensturz.server"
    assert plist["WorkingDirectory"] == os.fspath(paths.program)
    assert plist["RunAtLoad"] is True and plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["ThrottleInterval"] == 30 and plist["Umask"] == 63
    assert plist["ProcessType"] == "Standard" and plist["LimitLoadToSessionType"] == "Aqua"
    assert plist["StandardOutPath"] == plist["StandardErrorPath"] == os.fspath(paths.data / "logs" / "launchd.log")


def test_launchagent_tcp_and_without_sandbox(mac):
    paths = mac.paths
    params = setup_mac.sandbox_params(paths, TS)
    plist = setup_mac.build_plist(paths, params, "tcp", False)
    assert plist["ProgramArguments"] == [os.fspath(paths.venv_python), "-E", "-s", "-m", "kassensturz", "serve"]
    assert plist["EnvironmentVariables"]["KASSENSTURZ_PORT"] == "48484"
    assert "KASSENSTURZ_SOCKET" not in plist["EnvironmentVariables"]
    with pytest.raises(setup_mac.SetupError):
        setup_mac.build_plist(paths, params, "wlan", True)
    with pytest.raises(setup_mac.SetupError):
        setup_mac.build_plist(paths, {**params, "DATA": "/x\n<key>"}, "tcp", True)


def test_launchagent_template_values_cannot_inject_xml(mac):
    params = setup_mac.sandbox_params(mac.paths, TS)
    params["DATA"] = "/Users/o/</string><key>evil</key><string>"
    plist = setup_mac.build_plist(mac.paths, params, "socket", True)
    again = plistlib.loads(plistlib.dumps(plist))
    assert "evil" not in again and again == plist


def test_written_agent_is_a_valid_plist(mac):
    ctx = mac()
    plist = setup_mac.build_plist(mac.paths, setup_mac.sandbox_params(mac.paths, TS), "socket", True)
    setup_mac.write_agent(ctx, plist)
    assert plistlib.loads(mac.paths.plist.read_bytes()) == plist
    assert stat.S_IMODE(mac.paths.plist.stat().st_mode) == 0o644


def test_sandbox_decision(mac):
    ctx = mac()
    params = setup_mac.sandbox_params(mac.paths, TS)
    state: dict = {}
    assert setup_mac.sandbox_decision(ctx, state, params) is True
    assert state["sandbox"]["active"] is True
    probe_args = json.loads(ctx.tools.runner.calls[-1][-1])
    assert probe_args["canary"] == os.fspath(mac.paths.canary) and probe_args["service"] == "Kassensturz Tresor"


def test_sandbox_failure_asks_once_and_is_stored(mac):
    leaky = json.dumps({**json.loads(SANDBOX_OK), "canary": "readable"})
    responses = mac_responses(mac.serve, {(macos.SANDBOX_EXEC,): leaky})
    params = setup_mac.sandbox_params(mac.paths, TS)
    state: dict = {}
    ui = ScriptedUI({"Ohne Sandbox": "nein"})
    assert setup_mac.sandbox_decision(mac(ui=ui, responses=responses), state, params) is None
    assert "owner_accepted_without" not in state.get("sandbox", {})
    ui = ScriptedUI({"Ohne Sandbox": "ja"})
    assert setup_mac.sandbox_decision(mac(ui=ui, responses=responses), state, params) is False
    assert state["sandbox"]["active"] is False and state["sandbox"]["owner_accepted_without"]
    setup_mac.save_state(mac.paths, state)
    assert setup_mac.sandbox_waiver(mac.home)["since"] == state["sandbox"]["owner_accepted_without"]
    ui = ScriptedUI({})  # asked once: no new question
    assert setup_mac.sandbox_decision(mac(ui=ui, responses=responses), state, params) is False
    assert "entschieden" in ui.text
    ok = setup_mac.sandbox_decision(mac(ui=ScriptedUI({})), state, params)
    assert ok is True and setup_mac.sandbox_waiver(mac.home) is not None  # file not yet rewritten
    setup_mac.save_state(mac.paths, state)
    assert setup_mac.sandbox_waiver(mac.home) is None


def test_missing_sandbox_exec_is_explained(mac):
    params = setup_mac.sandbox_params(mac.paths, TS)
    ctx = mac(ui=ScriptedUI({"Ohne Sandbox": "nein"}))
    ctx.tools.exists = lambda p: p == TS
    assert setup_mac.sandbox_decision(ctx, {}, params) is None
    assert "sandbox-exec" in ctx.ui.text


def test_sandbox_probe_code_is_valid_python_and_checks_the_right_things():
    compile(setup_mac.SANDBOX_PROBE, "probe", "exec")
    for key in ("canary", "ssh", "data_write", "import", "fdesetup", "tailscale", "security"):
        assert f'"{key}"' in setup_mac.SANDBOX_PROBE


def test_sandbox_probe_runs_unsandboxed_here(tmp_path):
    """The probe script itself works (on Linux without a sandbox the canary is of course readable)."""
    canary = tmp_path / "canary"
    canary.write_text("x")
    (tmp_path / "tmp").mkdir()
    args = json.dumps({"canary": str(canary), "ssh": str(tmp_path / ".ssh"), "tmp": str(tmp_path / "tmp"),
                       "tailscale": "", "service": "Kassensturz Tresor", "user": "owner"})
    done = subprocess.run([sys.executable, "-c", setup_mac.SANDBOX_PROBE, args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["canary"] == "readable" and result["ssh"] == "missing"
    assert result["data_write"] == "ok" and result["import"] == "ok" and result["tailscale"] == "skipped"
    assert macos.parse_sandbox_probe(reply(done.stdout)).state == "leaky"


# =================================================================================================
# Folders, wrapper, old copies
# =================================================================================================


def test_private_folders_and_canary(mac):
    ctx = mac()
    mac.paths.data.mkdir(parents=True)
    os.chmod(mac.paths.data, 0o755)
    setup_mac.prepare_folders(ctx)
    for folder in mac.paths.private_dirs:
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700, folder
    assert "repariert" in ctx.ui.text
    assert stat.S_IMODE(mac.paths.canary.stat().st_mode) == 0o600
    setup_mac.prepare_folders(ctx)  # idempotent


def test_symlinked_data_folder_is_refused(mac, tmp_path):
    elsewhere = tmp_path / "icloud"
    elsewhere.mkdir()
    mac.home.mkdir(exist_ok=True)
    os.symlink(elsewhere, mac.paths.data)
    with pytest.raises(setup_mac.SetupError):
        setup_mac.prepare_folders(mac())


def test_cloud_folders(tmp_path):
    home = tmp_path / "h"
    (home / "Library" / "Mobile Documents" / "x").mkdir(parents=True)
    os.symlink(home / "Library" / "Mobile Documents" / "x", home / "Kassensturz-Daten")
    assert setup_mac.in_cloud_folder(home / "Kassensturz-Daten", home)
    (home / "Kassensturz-Sicherungen").mkdir()
    assert not setup_mac.in_cloud_folder(home / "Kassensturz-Sicherungen", home)


def test_wrapper_runs_isolated_with_the_program_folder(mac, tmp_path):
    ctx = mac()
    setup_mac.write_wrapper(ctx)
    text = mac.paths.wrapper.read_text()
    assert setup_mac.WRAPPER_MARKER in text
    assert " -I -c " in text and "sys.path.insert(0, " in text and os.fspath(mac.paths.program) in text
    assert os.access(mac.paths.wrapper, os.X_OK)
    zprofile = mac.paths.zprofile.read_text()
    assert zprofile.count(setup_mac.ZPROFILE_BEGIN) == 1 and '$HOME/.local/bin' in zprofile
    setup_mac.write_wrapper(ctx)
    assert mac.paths.zprofile.read_text() == zprofile
    assert setup_mac.remove_zprofile_block(mac.paths)
    assert setup_mac.ZPROFILE_BEGIN not in mac.paths.zprofile.read_text()


def test_wrapper_really_runs_the_program_folder_not_the_current_folder(tmp_path):
    """Run the generated wrapper with this Python: the package comes from the program folder, and a
    planted kassensturz/ in the current folder is ignored."""
    home = tmp_path / "home"
    paths = setup_mac.Paths(home)
    package = paths.program / "kassensturz"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text("import sys\ndef main(argv):\n    print('PROGRAMM', argv)\n    return 0\n")
    paths.venv_python.parent.mkdir(parents=True)
    os.symlink(sys.executable, paths.venv_python)
    ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner({})), ui=ScriptedUI(), user="o")
    setup_mac.write_wrapper(ctx)
    planted = tmp_path / "downloads" / "kassensturz"
    planted.mkdir(parents=True)
    (planted / "__init__.py").write_text("raise SystemExit('GEFAELSCHT')")
    (planted / "__main__.py").write_text("raise SystemExit('GEFAELSCHT')")
    done = subprocess.run(["/bin/sh", str(paths.wrapper), "check", "--json"], cwd=planted.parent,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "PROGRAMM ['check', '--json']"


def test_foreign_wrapper_goes_to_the_trash(mac):
    mac.paths.bin_dir.mkdir(parents=True)
    mac.paths.wrapper.write_text("#!/bin/sh\nexec old-kassensturz\n")
    ctx = mac()
    setup_mac.write_wrapper(ctx)
    assert setup_mac.WRAPPER_MARKER in mac.paths.wrapper.read_text()
    assert any(p.name.startswith("kassensturz (Kassensturz alt") for p in mac.paths.trash.iterdir())


def _copy(folder: Path, name="kassensturz"):
    folder.mkdir(parents=True)
    (folder / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n')
    return folder


def test_find_old_copies(tmp_path):
    home = tmp_path / "home"
    keep = {
        _copy(home / "Downloads" / "kassensturz-main"),
        _copy(home / "Projekte" / "a" / "b" / "kassensturz"),
        _copy(home / "Wohnungssuche" / "kassensturz"),
    }
    _copy(home / "x1" / "x2" / "x3" / "x4" / "tief")  # depth 5: too deep
    _copy(home / "Library" / "Application Support" / "kassensturz")
    _copy(home / ".versteckt" / "kassensturz")
    _copy(home / "Kassensturz-Programm")
    _copy(home / "andere-app", name="andere-app")
    (home / "broken").mkdir()
    (home / "broken" / "pyproject.toml").write_text('name = "kassensturz"\n[[[')
    os.symlink(home / "Downloads", home / "link-zu-downloads")
    found, unreadable = setup_mac.find_old_copies(home, exclude=[home / "Kassensturz-Programm"])
    assert set(found) == keep | {home / "broken"}
    assert unreadable == []


def test_find_old_agents(mac):
    folder = mac.home / "Library" / "LaunchAgents"
    folder.mkdir(parents=True)
    (folder / "com.example.kassensturz.plist").write_bytes(plistlib.dumps(
        {"Label": "com.example.kassensturz", "ProgramArguments": ["/bin/bash", "/Users/o/kassensturz/start.command"]}))
    (folder / "de.kassensturz.server.plist").write_bytes(plistlib.dumps({"Label": "de.kassensturz.server"}))
    (folder / "com.other.plist").write_bytes(plistlib.dumps({"Label": "com.other", "Program": "/bin/true"}))
    (folder / "kaputt.plist").write_text("<<<")
    agents = setup_mac.find_old_agents(mac.paths)
    assert [label for _, label in agents] == ["com.example.kassensturz"]


def test_find_old_servers():
    lsof = "p100\ncPython\nn127.0.0.1:8484\np200\ncnode\nn127.0.0.1:3000\np300\ncpython3\nn*:8585\n"
    runner = ScriptedRunner({(macos.LSOF,): lsof, (macos.PS, "-o", "command=", "-p", "100"): "/usr/bin/python3 -m kassensturz serve\n",
                             (macos.PS, "-o", "command=", "-p", "300"): "python3 -m http.server 8585\n"})
    servers = setup_mac.find_old_servers(macos.Tools(runner))
    assert [(l.pid, cmd) for l, cmd in servers] == [(100, "/usr/bin/python3 -m kassensturz serve")]


def test_cleanup_moves_old_things_to_the_trash_after_confirmation(mac):
    old = _copy(mac.home / "Downloads" / "kassensturz-alt")
    folder = mac.home / "Library" / "LaunchAgents"
    folder.mkdir(parents=True)
    agent = folder / "local.kassensturz.plist"
    agent.write_bytes(plistlib.dumps({"Label": "local.kassensturz", "ProgramArguments": ["/x/kassensturz"]}))
    ui = ScriptedUI({"Anhalten und in den Papierkorb": "ja", "In den Papierkorb": "ja"})
    ctx = mac(ui=ui)
    setup_mac.cleanup_old(ctx)
    assert not old.exists() and not agent.exists()
    trashed = {p.name.split(" (Kassensturz alt")[0] for p in mac.paths.trash.iterdir()}
    assert trashed == {"kassensturz-alt", "local.kassensturz.plist"}
    assert ctx.tools.runner.called(macos.LAUNCHCTL, "bootout", f"gui/{os.getuid()}/local.kassensturz")
    old2 = _copy(mac.home / "Downloads" / "noch-eine")
    setup_mac.cleanup_old(mac(ui=ScriptedUI({"In den Papierkorb": "nein"})))
    assert old2.exists()


# =================================================================================================
# Devices (security model §3.5)
# =================================================================================================


def test_device_suggestion_is_the_iphone_only():
    nodes = setup_mac.candidate_nodes(tailnet())
    assert [n.name for n in nodes] == ["ipad-alt", "iphone-15", "mbp-7f3a"]
    assert setup_mac.default_choice(nodes) == [1]


def test_parse_choice():
    assert setup_mac.parse_choice("1, 3", 3) == [0, 2]
    assert setup_mac.parse_choice("2 2", 3) == [1]
    assert setup_mac.parse_choice("keins", 3) == []
    for bad in ("4", "0x1", "eins", "-1"):
        assert setup_mac.parse_choice(bad, 3) is None


def test_choose_devices_default_and_mac_warning(mac):
    status = tailnet()
    ui = ScriptedUI({"Welche Geräte": ""})
    devices = setup_mac.choose_devices(mac(ui=ui), status)
    assert [d["stable_id"] for d in devices] == ["nPHONECNTRL"]
    assert devices[0]["ips"] == ["100.64.0.5", "fd7a:115c:a1e0::5"]
    ui = ScriptedUI({"Welche Geräte": "2, 3", "Mac trotzdem": "nein"})
    devices = setup_mac.choose_devices(mac(ui=ui), status)
    assert [d["stable_id"] for d in devices] == ["nPHONECNTRL"]
    assert "Browser-Erweiterungen" in ui.text
    ui = ScriptedUI({"Welche Geräte": "3", "Mac trotzdem": "ja"})
    devices = setup_mac.choose_devices(mac(ui=ui), status)
    pins = setup_mac.base_pins(status, devices)
    assert pins["mac_pinned"] is True and pins["self_stable_id"] == "nMAC1CNTRL"
    ui = ScriptedUI({"Welche Geräte": ["x", "9", "y", "z", "q"]})
    with pytest.raises(setup_mac.SetupError):
        setup_mac.choose_devices(mac(ui=ui), status)


def test_pins_record(mac):
    status = tailnet()
    pins = setup_mac.base_pins(status, [setup_mac.device_entry(status.by_stable_id("nPHONECNTRL"))])
    assert pins["host"] == HOST and pins["owner_login"] == "owner@example.com"
    assert pins["self_ips"] == ["100.64.0.1", "fd7a:115c:a1e0::1"]
    assert pins["devices"][0] == {"stable_id": "nPHONECNTRL", "name": "iphone-15", "label": "iPhone (iOS)", "os": "iOS",
                                  "ips": ["100.64.0.5", "fd7a:115c:a1e0::5"]}
    assert pins["mac_pinned"] is False


def test_device_report():
    status = tailnet()
    phone = setup_mac.device_entry(status.by_stable_id("nPHONECNTRL"))
    pins = setup_mac.base_pins(status, [phone])
    report = setup_mac.device_report(pins, status)
    assert report["problems"] == [] and [n.name for n in report["new_nodes"]] == ["ipad-alt"]
    data = status_with()
    data["Peer"]["nodekey:a"]["TailscaleIPs"] = ["100.64.0.50"]
    data["Peer"]["nodekey:b"]["TailscaleIPs"] = ["100.64.0.5"]
    report = setup_mac.device_report(pins, tailnet(data))
    assert any("neue Tailscale-Adressen" in p for p in report["problems"])
    assert any("gehört jetzt dem Gerät „ipad-alt“" in p for p in report["problems"])
    assert "nPHONECNTRL" in report["updates"]
    data = status_with()
    del data["Peer"]["nodekey:a"]
    report = setup_mac.device_report(pins, tailnet(data))
    assert report["missing"] == ["nPHONECNTRL"]
    data = status_with()
    data["Peer"]["nodekey:a"]["UserID"] = 2002
    assert "nPHONECNTRL" in setup_mac.device_report(pins, tailnet(data))["missing"]
    data = status_with(Self__DNSName="neu.tail1234.ts.net.", CertDomains=["neu.tail1234.ts.net"])
    assert any("kassensturz setup" in p for p in setup_mac.device_report(pins, tailnet(data))["problems"])


def test_pin_tailnet_writes_settings(mac):
    ctx = mac(ui=ScriptedUI({"Welche Geräte": ""}))
    setup_mac.prepare_folders(ctx)
    pins = setup_mac.pin_tailnet(ctx, tailnet())
    db = Database(mac.paths.data / "kassensturz.sqlite")
    stored = db.get_setting("tailnet")
    db.close()
    assert stored == pins and stored["devices"][0]["name"] == "iphone-15"
    ui = ScriptedUI({"So lassen": "ja"})
    setup_mac.pin_tailnet(mac(ui=ui), tailnet())
    assert not any("Welche Geräte" in q for q in ui.asked)


def _pinned(mac, devices=("nPHONECNTRL",)):
    ctx = mac()
    setup_mac.prepare_folders(ctx)
    status = tailnet()
    setup_mac.write_pins(ctx, setup_mac.base_pins(status, [setup_mac.device_entry(status.by_stable_id(s)) for s in devices]))


def test_devices_command_list_add_remove(mac):
    _pinned(mac)
    ui = ScriptedUI({})
    assert setup_mac.devices_command(mac(ui=ui)) == 0
    assert "iphone-15" in ui.text and "Neues Gerät in deinem Tailscale, nicht freigegeben: ipad-alt" in ui.text
    ui = ScriptedUI({"Welche Geräte": "1"})
    assert setup_mac.devices_command(mac(ui=ui), "hinzufuegen") == 0
    assert [d["name"] for d in setup_mac.read_pins(mac())["devices"]] == ["iphone-15", "ipad-alt"]
    ui = ScriptedUI({"entfernen?": "ja"})
    assert setup_mac.devices_command(mac(ui=ui), "entfernen", "IPHONE-15") == 0
    assert [d["name"] for d in setup_mac.read_pins(mac())["devices"]] == ["ipad-alt"]
    assert setup_mac.devices_command(mac(ui=ScriptedUI({})), "entfernen", "gibt-es-nicht") == 1


def test_removing_a_lost_phone_works_without_tailscale(mac):
    _pinned(mac)
    responses = mac_responses(mac.serve, {(TS, "status", "--json"): reply(returncode=1, stderr="not running")})
    ui = ScriptedUI({"entfernen?": "ja"})
    assert setup_mac.devices_command(mac(ui=ui, responses=responses), "entfernen", "iphone-15") == 0
    pins = setup_mac.read_pins(mac())
    assert pins["devices"] == [] and pins["host"] == HOST


def test_devices_command_reconciles_only_with_consent(mac):
    _pinned(mac)
    data = status_with()
    data["Peer"]["nodekey:a"]["TailscaleIPs"] = ["100.64.0.50"]
    responses = mac_responses(mac.serve, {(TS, "status", "--json"): json.dumps(data)})
    ui = ScriptedUI({"übernehmen": "nein"})
    assert setup_mac.devices_command(mac(ui=ui, responses=responses)) == 2
    assert setup_mac.read_pins(mac())["devices"][0]["ips"] == ["100.64.0.5", "fd7a:115c:a1e0::5"]
    ui = ScriptedUI({"übernehmen": "ja"})
    assert setup_mac.devices_command(mac(ui=ui, responses=responses)) == 0
    assert setup_mac.read_pins(mac())["devices"][0]["ips"] == ["100.64.0.50"]


def test_devices_command_refuses_a_changed_host(mac):
    _pinned(mac)
    data = status_with(Self__DNSName="neu.tail1234.ts.net.", CertDomains=["neu.tail1234.ts.net"])
    responses = mac_responses(mac.serve, {(TS, "status", "--json"): json.dumps(data)})
    ui = ScriptedUI({})
    assert setup_mac.devices_command(mac(ui=ui, responses=responses), "hinzufuegen") == 2
    assert "kassensturz setup" in ui.text


def test_devices_command_needs_a_setup_and_a_mac(mac):
    assert setup_mac.devices_command(mac(ui=ScriptedUI({}))) == 2
    _pinned(mac)
    assert setup_mac.devices_command(mac(ui=ScriptedUI({}), platform="linux")) == 2


# =================================================================================================
# Account step (other lanes) and Time Machine
# =================================================================================================


def test_account_step_runs_the_migration_and_hands_on_the_password(mac, monkeypatch):
    calls: list = []
    received: dict = {}

    def backup_setup(db, data_dir, *, password, say):
        received["backup"] = password
        say("Sicherungsschlüssel erzeugt.")
        return 0

    def keychain_setup(db, data_dir, password=None, ask_line=None):
        received["keychain"] = (password, ask_line is not None)
        return 0

    monkeypatch.setitem(sys.modules, "fake_backup", types.SimpleNamespace(setup_interactive=backup_setup))
    monkeypatch.setitem(sys.modules, "fake_keychain", types.SimpleNamespace(setup_interactive=keychain_setup))
    ui = ScriptedUI(secrets=["ein-sehr-langes-passwort", "ein-sehr-langes-passwort"])
    ctx = mac(ui=ui)
    setup_mac.prepare_folders(ctx)
    steps = (("Sicherungen", "fake_backup", "setup_interactive"), ("Auto", "fake_keychain", "setup_interactive"),
             ("Fehlt", "fake_missing_module", "setup_interactive"))
    assert setup_mac.run_account(ctx, fake_migration(calls), steps) == 0
    assert calls[0]["same"] and calls[0]["data_dir"] == mac.paths.data
    assert received == {"backup": "ein-sehr-langes-passwort", "keychain": ("ein-sehr-langes-passwort", True)}
    assert any("Fehlt" in n for n in ctx.notes)


def test_account_step_stops_the_setup_when_it_fails(mac):
    def failing(db, data_dir, *, ask, say, tempdir=None):
        return 1
    ctx = mac()
    setup_mac.prepare_folders(ctx)
    assert setup_mac.run_account(ctx, failing, ()) == 1


def test_account_step_is_required(mac, monkeypatch):
    monkeypatch.setitem(sys.modules, "kassensturz.security_migration", None)  # import fails
    ctx = mac()
    setup_mac.prepare_folders(ctx)
    assert setup_mac.run_account(ctx, None, ()) == 2
    assert "fehlt" in ctx.ui.text


def test_account_step_uses_the_real_migration_signature():
    """The backend's security_migration.run_interactive takes (db, data_dir, *, ask, say, tempdir)."""
    import inspect

    module = pytest.importorskip("kassensturz.security_migration")
    params = inspect.signature(module.run_interactive).parameters
    assert {"ask", "say"} <= set(params)


def test_time_machine_step(mac):
    ui = ScriptedUI({"Lokale Schnappschüsse": "ja"})
    ctx = mac(ui=ui)
    state: dict = {}
    setup_mac.time_machine(ctx, state, offer_snapshots=True)
    runner = ctx.tools.runner
    assert runner.called(macos.TMUTIL, "addexclusion", os.fspath(mac.paths.data))
    sudo = [o for c, o in zip(runner.calls, runner.call_options) if c[0] == macos.SUDO]
    assert sudo and sudo[0]["interactive"] is True
    assert state["snapshots_deleted"]
    ui = ScriptedUI({})
    setup_mac.time_machine(mac(ui=ui), state, offer_snapshots=True)  # not asked twice
    responses = mac_responses(mac.serve, {(macos.TMUTIL, "isexcluded"): "[Included]    /x\n"})
    ui = ScriptedUI({})
    setup_mac.time_machine(mac(ui=ui, responses=responses), {}, offer_snapshots=False)
    assert "Time-Machine" in ui.text or "Time Machine" in ui.text


# =================================================================================================
# tailscale serve
# =================================================================================================


def test_publish_prefers_the_socket(mac):
    ctx = mac()
    assert setup_mac.publish(ctx, tailnet(), {}, False) == "socket"
    assert mac.serve.published == [setup_mac.socket_target(mac.paths)]


def test_publish_falls_back_to_the_port(mac):
    mac.serve.accept_unix = False
    ctx = mac()
    assert setup_mac.publish(ctx, tailnet(), {}, False) == "tcp"
    assert mac.serve.published == ["http://127.0.0.1:48484"]
    assert "48484" in ctx.ui.text


def test_publish_keeps_a_correct_handler(mac):
    mac.serve.config = ours(setup_mac.socket_target(mac.paths))
    ctx = mac()
    assert setup_mac.publish(ctx, tailnet(), {}, False) == "socket"
    assert mac.serve.published == [] and mac.serve.offs == 0


def test_publish_switches_our_handler_to_tcp(mac):
    mac.serve.config = ours(setup_mac.socket_target(mac.paths))
    ctx = mac()
    assert setup_mac.publish(ctx, tailnet(), {}, True) == "tcp"
    assert mac.serve.offs == 1 and mac.serve.resets == 0
    assert mac.serve.published == ["http://127.0.0.1:48484"]


def test_publish_with_foreign_handlers_needs_consent(mac):
    foreign = ours("http://127.0.0.1:3000")
    foreign["AllowFunnel"] = {f"{HOST}:443": True}
    mac.serve.config = json.loads(json.dumps(foreign))
    ui = ScriptedUI({"zurücksetzen": "nein"})
    assert setup_mac.publish(mac(ui=ui), tailnet(), {}, False) is None
    assert mac.serve.resets == 0 and mac.serve.published == []
    assert "Funnel" in ui.text
    ui = ScriptedUI({"zurücksetzen": "ja"})
    assert setup_mac.publish(mac(ui=ui), tailnet(), {}, False) == "socket"
    assert mac.serve.resets == 1


def test_publish_unreadable_serve_state_stops(mac):
    responses = mac_responses(mac.serve, {(TS, "serve", "status", "--json"): "kaputt"})
    assert setup_mac.publish(mac(responses=responses), tailnet(), {}, False) is None


def test_foreign_serve_ignores_only_our_handler(mac):
    paths = mac.paths
    assert setup_mac.foreign_serve(ours(setup_mac.socket_target(paths)), HOST, paths) == []
    assert setup_mac.foreign_serve(ours(setup_mac.TCP_TARGET), HOST, paths) == []
    mixed = ours(setup_mac.socket_target(paths))
    mixed["Web"][f"{HOST}:443"]["Handlers"]["/dev"] = {"Proxy": "http://127.0.0.1:3000"}
    assert setup_mac.foreign_serve(mixed, HOST, paths)
    assert setup_mac.without_ours(ours(setup_mac.TCP_TARGET), HOST, [setup_mac.TCP_TARGET]) == {}


LOCK_OFF = json.dumps({"Enabled": False, "PublicKey": "tlpub:99"})


def test_tailnet_lock_guidance(mac):
    responses = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): LOCK_OFF})
    ui = ScriptedUI({"Ohne Tailnet Lock": "nein"})
    state: dict = {}
    setup_mac.tailnet_lock(mac(ui=ui, responses=responses), state)
    assert "tailscale.com/kb/1226" in ui.text and "tlpub:99" in ui.text and "Disablement Secrets" in ui.text
    assert "Tailnet Lock sorgt dafür" in ui.text  # what it protects, in plain German
    assert "owner_accepted_without" not in state["tailnet_lock"]
    assert "zeigt keine Daten" in ui.text and "kassensturz setup" in ui.text  # the way out


def test_tailnet_lock_waiver_is_asked_once_and_stored(mac):
    """V13 like the sandbox fallback (build plan §1.3): explained, asked once, stored in setup.json, yellow later."""
    responses = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): LOCK_OFF})
    ui = ScriptedUI({"Ohne Tailnet Lock": "ja"})
    state: dict = {}
    setup_mac.tailnet_lock(mac(ui=ui, responses=responses), state)
    assert state["tailnet_lock"]["owner_accepted_without"]
    assert len(ui.asked) == 1 and "Ohne Tailnet Lock weitermachen?" in ui.asked[0]
    setup_mac.save_state(mac.paths, state)
    waiver = setup_mac.tailnet_lock_waiver(mac.home)
    assert waiver and waiver["since"] == state["tailnet_lock"]["owner_accepted_without"]
    assert stat.S_IMODE(mac.paths.state_file.stat().st_mode) == 0o600
    # A second run does not ask again.
    again = ScriptedUI({})
    setup_mac.tailnet_lock(mac(ui=again, responses=responses), state)
    assert not again.asked and "entschieden, ohne Tailnet Lock" in again.text
    assert state["tailnet_lock"]["owner_accepted_without"] == waiver["since"]
    # Unreadable output can be accepted as well (no way out otherwise).
    garbled = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): "§§§", (TS, "lock", "status"): "§§§"})
    fresh: dict = {}
    setup_mac.tailnet_lock(mac(ui=ScriptedUI({"Ohne Tailnet Lock": "ja"}), responses=garbled), fresh)
    assert fresh["tailnet_lock"]["owner_accepted_without"]


def test_tailnet_lock_on_ends_an_earlier_waiver(mac):
    state = {"tailnet_lock": {"owner_accepted_without": "2026-11-01T10:00:00+00:00"}}
    ui = ScriptedUI({})
    setup_mac.tailnet_lock(mac(ui=ui), state)  # mac_responses: Tailnet Lock on, Mac signed
    assert "owner_accepted_without" not in state["tailnet_lock"] and state["tailnet_lock"]["on_since"]
    assert not ui.asked and "erledigt" in ui.text
    setup_mac.save_state(mac.paths, state)
    assert setup_mac.tailnet_lock_waiver(mac.home) is None


def test_a_locked_out_mac_gets_the_signature_steps_not_a_waiver(mac):
    responses = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): json.dumps(
        {"Enabled": True, "NodeKeySigned": False, "PublicKey": "tlpub:77"})})
    ui = ScriptedUI({})
    state: dict = {}
    setup_mac.tailnet_lock(mac(ui=ui, responses=responses), state)
    assert not ui.asked and "tailscale lock sign" in ui.text and "vertraut" in ui.text
    assert "tailnet_lock" not in state


def test_tailnet_lock_waiver_ignores_odd_values(mac):
    for value in ({"owner_accepted_without": True}, {"owner_accepted_without": ""}, "ja", None, {}):
        setup_mac.save_state(mac.paths, {"tailnet_lock": value})
        assert setup_mac.tailnet_lock_waiver(mac.home) is None, value
    setup_mac.save_state(mac.paths, {"sandbox": {"active": False, "owner_accepted_without": 1}})
    assert setup_mac.sandbox_waiver(mac.home) is None


def _write_report(paths, pid, at=None):
    paths.run_dir.mkdir(parents=True, exist_ok=True)
    (paths.run_dir / "selfcheck.json").write_text(json.dumps({"pid": pid, "at": at or time.time(), "results": []}))


def test_setup_waits_for_the_servers_first_report(mac):
    """Before the server's first report `kassensturz check` could only say „noch nicht geprüft“: setup waits for
    it (bounded) and returns as soon as the agent's own report is there."""
    ctx = mac(ui=ScriptedUI({}))
    sleeps: list = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            _write_report(mac.paths, 42)  # LAUNCHCTL print → pid 42 (after the first answer)

    ctx.sleep = sleep
    _write_report(mac.paths, 7)  # the previous server's report does not count
    assert setup_mac.wait_for_first_report(ctx) is True
    assert len(sleeps) == 3 and "prüft sich jetzt selbst" in ctx.ui.text


def test_waiting_for_the_first_report_is_bounded(mac):
    now = [0.0]
    ctx = mac(ui=ScriptedUI({}), clock=lambda: now[0])
    ctx.sleep = lambda s: now.__setitem__(0, now[0] + s)
    assert setup_mac.wait_for_first_report(ctx) is False
    assert 58 <= now[0] <= 62 and "läuft noch" in ctx.ui.text
    frozen = mac(ui=ScriptedUI({}), clock=lambda: 0.0)  # even a clock that never moves ends
    assert setup_mac.wait_for_first_report(frozen) is False


def test_setup_ends_finished_while_the_first_check_is_pending(mac):
    """The check right after the start exits 1 (pending), which is a finished setup (exit 0)."""
    ui = ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2)
    responses = mac_responses(mac.serve, {("/opt/check",): reply(returncode=1)})
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 0
    assert "prüft sich jetzt selbst" in ui.text


def test_setup_without_tailnet_lock_stores_the_decision_and_finishes(mac):
    responses = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): LOCK_OFF})
    ui = ScriptedUI({**SETUP_ANSWERS, "Ohne Tailnet Lock": "ja"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 0
    assert setup_mac.tailnet_lock_waiver(mac.home)
    assert setup_mac.read_pins(mac()).get("tailnet_lock_optional") is None  # not a database pin


# =================================================================================================
# Health over the real socket
# =================================================================================================


class _Health(http.server.BaseHTTPRequestHandler):
    body = b'{"ok": true}'

    def do_GET(self):  # noqa: N802
        self.send_response(200 if self.path == "/api/health" else 404)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


class _UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)


def test_health_over_the_unix_socket():
    folder = tempfile.mkdtemp(prefix="ks")
    try:
        home = Path(folder)
        paths = setup_mac.Paths(home)
        paths.run_dir.mkdir(parents=True)
        ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner({})), ui=ScriptedUI(), user="o")
        assert setup_mac.health_once(ctx, "socket") is False
        server = _UnixServer(os.fspath(paths.socket), _Health)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert setup_mac.health_once(ctx, "socket") is True
            _Health.body = b'["ok"]'
            assert setup_mac.health_once(ctx, "socket") is False
        finally:
            _Health.body = b'{"ok": true}'
            server.shutdown()
            server.server_close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_wait_for_health_gives_up(mac):
    now = [0.0]
    ctx = mac(health=lambda c, t: False, clock=lambda: now[0])
    ctx.sleep = lambda s: now.__setitem__(0, now[0] + s)
    assert setup_mac.wait_for_health(ctx, "socket", seconds=5) is False
    assert now[0] >= 5


# =================================================================================================
# kassensturz setup end to end (recorded tools)
# =================================================================================================


def test_setup_end_to_end(mac):
    calls: list = []
    ui = ScriptedUI(SETUP_ANSWERS, secrets=["neues-langes-passwort-1", "neues-langes-passwort-1"])
    ctx = mac(ui=ui)
    assert setup_mac.run_setup(ctx, migration=fake_migration(calls), account_steps=()) == 0, ui.text
    paths = mac.paths
    runner = ctx.tools.runner
    # account step ran with the Terminal password prompt
    assert calls and calls[0]["same"]
    # folders, canary, wrapper
    assert stat.S_IMODE(paths.run_dir.stat().st_mode) == 0o700 and paths.canary.exists() and paths.wrapper.exists()
    # pinned values in the database
    db = Database(paths.data / "kassensturz.sqlite")
    pins = db.get_setting("tailnet")
    db.close()
    assert pins["host"] == HOST and [d["name"] for d in pins["devices"]] == ["iphone-15"]
    assert pins["transport"] == "socket" and pins["serve_target"] == setup_mac.socket_target(paths)
    # serve, LaunchAgent, Time Machine
    assert mac.serve.published == [setup_mac.socket_target(paths)]
    plist = plistlib.loads(paths.plist.read_bytes())
    assert plist["ProgramArguments"][0] == "/usr/bin/sandbox-exec"
    assert runner.called(macos.LAUNCHCTL, "bootstrap", f"gui/{os.getuid()}", os.fspath(paths.plist))
    assert runner.called(macos.TMUTIL, "addexclusion", os.fspath(paths.data))
    assert runner.called("/opt/check")
    # state file for start.command and the self-check
    state = setup_mac.load_state(paths)
    assert state["url"] == f"https://{HOST}" and state["transport"] == "socket" and state["sandbox"]["active"] is True
    assert stat.S_IMODE(paths.state_file.stat().st_mode) == 0o600
    assert f"https://{HOST}" in ui.text
    # order: the migration happens before anything is published or started
    published_at = next(i for i, c in enumerate(runner.calls) if c[:3] == (TS, "serve", "--bg"))
    bootstrap_at = next(i for i, c in enumerate(runner.calls) if c[:2] == (macos.LAUNCHCTL, "bootstrap"))
    assert published_at < bootstrap_at


def test_setup_is_idempotent(mac):
    secrets = ["neues-langes-passwort-1"] * 4
    ui = ScriptedUI({**SETUP_ANSWERS, "So lassen": "ja"}, secrets=secrets)
    assert setup_mac.run_setup(mac(ui=ui), migration=fake_migration([]), account_steps=()) == 0
    first = mac.paths.plist.read_bytes()
    assert setup_mac.run_setup(mac(ui=ui), migration=fake_migration([]), account_steps=()) == 0
    assert mac.paths.plist.read_bytes() == first
    assert mac.serve.published == [setup_mac.socket_target(mac.paths)]  # kept, not published twice
    assert mac.paths.zprofile.read_text().count(setup_mac.ZPROFILE_BEGIN) == 1


def test_setup_stops_without_filevault_before_touching_anything(mac):
    responses = mac_responses(mac.serve, {(macos.FDESETUP, "status"): "FileVault is Off.\n"})
    ui = ScriptedUI({})
    ctx = mac(ui=ui, responses=responses)
    assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 2
    assert "FileVault" in ui.text
    assert not mac.paths.data.exists() and not mac.paths.plist.exists()
    assert not ctx.tools.runner.called(TS, "serve", "--bg")


def test_setup_stops_when_filevault_is_unknown(mac):
    responses = mac_responses(mac.serve, {(macos.FDESETUP, "status"): reply(returncode=None, error="timeout")})
    assert setup_mac.run_setup(mac(ui=ScriptedUI({}), responses=responses), migration=fake_migration([]), account_steps=()) == 2


def test_setup_refuses_other_platforms_root_and_foreign_data_dirs(mac, monkeypatch):
    assert setup_mac.run_setup(mac(platform="linux"), migration=fake_migration([])) == 2
    ui = ScriptedUI({})
    assert setup_mac.run_setup(mac(ui=ui, is_root=lambda: True), migration=fake_migration([])) == 2
    assert "sudo" in ui.text and not mac.paths.data.exists()
    monkeypatch.setenv("KASSENSTURZ_DATA", "/somewhere/else")
    ui = ScriptedUI({})
    assert setup_mac.run_setup(mac(ui=ui), migration=fake_migration([])) == 2
    assert "KASSENSTURZ_DATA" in ui.text


def test_setup_stops_when_tailscale_is_not_ready(mac):
    for value in (reply(json.dumps({"BackendState": "NeedsLogin"})),
                  json.dumps(status_with(CurrentTailnet__MagicDNSEnabled=False))):
        responses = mac_responses(mac.serve, {(TS, "status", "--json"): value})
        ctx = mac(ui=ScriptedUI({}), responses=responses)
        assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 2
        assert not mac.paths.plist.exists()


def test_setup_stops_when_the_account_step_fails(mac):
    def failing(db, data_dir, *, ask, say, tempdir=None):
        say("Abgebrochen.")
        return 1
    ctx = mac(ui=ScriptedUI({"Welche Geräte": ""}))
    assert setup_mac.run_setup(ctx, migration=failing, account_steps=()) == 1
    assert not mac.paths.plist.exists() and mac.serve.published == []


def test_setup_without_sandbox_consent_installs_nothing(mac):
    leaky = json.dumps({**json.loads(SANDBOX_OK), "canary": "readable"})
    responses = mac_responses(mac.serve, {(macos.SANDBOX_EXEC,): leaky})
    ui = ScriptedUI({**SETUP_ANSWERS, "Ohne Sandbox": "nein"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 2
    assert not mac.paths.plist.exists() and mac.serve.published == []


def test_setup_with_accepted_fallback_runs_without_sandbox(mac):
    responses = mac_responses(mac.serve, {(macos.SANDBOX_EXEC,): reply("", returncode=65, stderr="sandbox-exec: invalid")})
    ui = ScriptedUI({**SETUP_ANSWERS, "Ohne Sandbox": "ja"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 0
    plist = plistlib.loads(mac.paths.plist.read_bytes())
    assert plist["ProgramArguments"][0] == os.fspath(mac.paths.venv_python)
    assert setup_mac.sandbox_waiver(mac.home)


def test_setup_switches_to_the_port_when_tailscale_cannot_reach_the_socket(mac):
    responses = mac_responses(mac.serve, {(macos.CURL,): "502"})
    ui = ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 0
    plist = plistlib.loads(mac.paths.plist.read_bytes())
    assert plist["EnvironmentVariables"]["KASSENSTURZ_TRANSPORT"] == "tcp"
    assert mac.serve.published == [setup_mac.socket_target(mac.paths), setup_mac.TCP_TARGET]
    state = setup_mac.load_state(mac.paths)
    assert state["transport"] == "tcp" and state["socket_unusable"]
    pins = setup_mac.read_pins(mac())
    assert pins["serve_target"] == setup_mac.TCP_TARGET and pins["port"] == 48484


def test_setup_reports_a_server_that_does_not_answer(mac):
    ui = ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2)
    ctx = mac(ui=ui, health=lambda c, t: False)
    now = [0.0]
    ctx.clock = lambda: now[0]
    ctx.sleep = lambda s: now.__setitem__(0, now[0] + s)
    assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 1
    assert "launchd.log" in ui.text


def test_setup_stops_the_old_agent_before_the_migration(mac):
    responses = mac_responses(mac.serve)
    responses[(macos.LAUNCHCTL, "print")] = reply("gui/501/de.kassensturz.server = {\n\tpid = 9\n}")
    order: list = []
    runner_holder: dict = {}

    def migration(db, data_dir, *, ask, say, tempdir=None):
        order.append(any(c[:2] == (macos.LAUNCHCTL, "bootout") for c in runner_holder["r"].calls))
        ask("a")
        ask("a")
        return 0

    ctx = mac(ui=ScriptedUI(SETUP_ANSWERS, secrets=["x", "x"]), responses=responses)
    runner_holder["r"] = ctx.tools.runner
    setup_mac.run_setup(ctx, migration=migration, account_steps=())
    assert order == [True]


# =================================================================================================
# Updates (build plan §1.1) with real git
# =================================================================================================

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None or not os.path.exists(macos.GIT), reason="git fehlt")


def _git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": "/dev/null"}
    done = subprocess.run([GIT, "-c", "init.defaultBranch=main", *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _release(repo: Path, tag: str, changes: dict):
    for rel, content in changes.items():
        path = repo / rel
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", tag, "--allow-empty")
    _git(repo, "tag", tag)
    return _git(repo, "rev-parse", "HEAD")


def _fake_venv(folder: Path) -> None:
    python = folder / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("#!/bin/sh\n")


class HybridRunner(ScriptedRunner):
    """Real git, recorded everything else. A successful `uv sync` leaves a .venv like the real one."""

    def run(self, argv, **kwargs):
        if len(argv) > 1 and os.fspath(argv[0]).endswith("/uv") and argv[1] == "sync":
            result = super().run(argv, **kwargs)
            if result.ok and kwargs.get("cwd"):
                _fake_venv(Path(kwargs["cwd"]))
            return result
        if argv and os.fspath(argv[0]) == macos.GIT:
            self.calls.append(tuple(os.fspath(a) for a in argv))
            self.call_options.append(kwargs)
            env = dict(kwargs.get("env") or {})
            env["GIT_CONFIG_GLOBAL"] = "/dev/null"
            kwargs["env"] = env
            return macos.Runner().run(argv, **kwargs)
        return super().run(argv, **kwargs)


@pytest.fixture
def released(tmp_path):
    """A source repository with v1.0.0 installed as ~/Kassensturz-Programm (a git checkout)."""
    source = make_tree(tmp_path / "github")
    marker = tmp_path / "NEUER-CODE-LIEF"
    _git(source, "init", "-q")
    first = _release(source, "v1.0.0", {".gitignore": ".venv/\n"})
    home = tmp_path / "home"
    paths = setup_mac.Paths(home)
    home.mkdir()
    _git(home, "clone", "-q", os.fspath(source), os.fspath(paths.program))
    _git(paths.program, "checkout", "-q", "--detach", "v1.0.0")
    _fake_venv(paths.program)

    def build(ui, extra=None):
        responses = {
            (os.fspath(paths.uv), "sync"): reply(),
            (macos.LAUNCHCTL,): reply(),
            ("/opt/check",): reply(),
        }
        responses.update(extra or {})
        tools = macos.Tools(HybridRunner(responses), exists=lambda p: False, which=lambda n: None)
        return setup_mac.Context(paths=paths, tools=tools, ui=ui, user="o", sleep=lambda s: None,
                                 health=lambda c, t: True, platform="darwin", check_command=("/opt/check",),
                                 repo_url=os.fspath(source))

    hostile = f"open({str(marker)!r}, 'w').write('x')\n"
    build.source, build.paths, build.first, build.marker, build.hostile = source, paths, first, marker, hostile
    return build


def _head(path):
    return _git(path, "rev-parse", "HEAD")


@needs_git
def test_update_installs_a_newer_release_after_ja(released):
    second = _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 2\n",
                                                   "kassensturz/__init__.py": released.hostile,
                                                   "sitecustomize.py": "X = 1\n"})
    ui = ScriptedUI({"Tippe ja": "ja"})
    ctx = released(ui)
    code = setup_mac.run_update(ctx)
    assert code == 2, ui.text  # sitecustomize.py is forbidden: refused before any change
    assert _head(released.paths.program) == released.first and not released.paths.staging.exists()
    assert not ctx.tools.runner.called(os.fspath(released.paths.uv), "sync")
    assert not released.marker.exists()
    third = _release(released.source, "v1.2.0", {"sitecustomize.py": None})
    ui = ScriptedUI({"Tippe ja": "ja"})
    ctx = released(ui)
    assert setup_mac.run_update(ctx) == 0, ui.text
    assert _head(released.paths.program) == third
    assert _head(released.paths.previous) == released.first
    state = setup_mac.load_state(released.paths)
    assert state["installed_tag"] == "v1.2.0" and state["previous_tag"] == "v1.0.0"
    assert "Prüfung der neuen Version v1.2.0 (installiert: v1.0.0)" in ui.text
    assert setup_mac.RESIDUAL_RISK in ui.text
    sync = [o for c, o in zip(ctx.tools.runner.calls, ctx.tools.runner.call_options) if c[:2] == (os.fspath(released.paths.uv), "sync")]
    assert sync and sync[0]["cwd"] == released.paths.program and sync[0]["env"]["UV_PYTHON_PREFERENCE"] == "only-managed"
    sync_argv = next(c for c in ctx.tools.runner.calls if c[:2] == (os.fspath(released.paths.uv), "sync"))
    assert sync_argv[1:] == (*setup_mac.UV_SYNC, "--quiet")  # no „Resolved … Installed …“ on the update screen
    assert not released.marker.exists()  # nothing of the new version was imported by the updater
    assert second != third


@needs_git
def test_update_refuses_forbidden_code_before_anything_changes(released):
    _release(released.source, "v1.1.0", {"kassensturz/connectors/fints_dkb.py": "import fints\n" + released.hostile})
    ui = ScriptedUI({})
    ctx = released(ui)
    assert setup_mac.run_update(ctx) == 2
    assert "ABGELEHNT" in ui.text and "fints" in ui.text
    assert _head(released.paths.program) == released.first
    assert not released.paths.staging.exists() and not released.paths.previous.exists()
    assert not any(c[0] == os.fspath(released.paths.uv) for c in ctx.tools.runner.calls)
    assert not released.marker.exists()


@needs_git
def test_update_needs_exactly_ja(released):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    for answer in ("nein", "", "Ja bitte", "j"):
        ui = ScriptedUI({"Tippe ja": answer})
        assert setup_mac.run_update(released(ui)) == 1
        assert _head(released.paths.program) == released.first and not released.paths.staging.exists()


@needs_git
def test_update_shows_setup_changes_for_the_decision(released):
    _release(released.source, "v1.1.0", {"macos/kassensturz.sb": "(version 1)\n(allow default)\n"})
    ui = ScriptedUI({"Tippe ja": "nein"})
    setup_mac.run_update(released(ui))
    assert "BITTE GENAU ANSEHEN" in ui.text and "macos/kassensturz.sb" in ui.text


@needs_git
def test_update_says_when_nothing_is_new(released):
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 0
    assert "neueste Version" in ui.text


@needs_git
def test_update_refuses_older_versions(released):
    _git(released.source, "tag", "v0.9.0", released.first)
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui), version="v0.9.0") == 2
    assert "nicht neuer" in ui.text
    assert setup_mac.run_update(released(ScriptedUI({})), version="v9.9.9") == 2


@needs_git
def test_update_refuses_a_modified_program_folder(released):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    (released.paths.program / "kassensturz" / "engine" / "budgets.py").write_text("print('lokal geändert')\n")
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert "verändert" in ui.text
    (released.paths.program / "kassensturz" / "engine" / "budgets.py").unlink()
    _git(released.paths.program, "checkout", "-q", "--", ".")
    (released.paths.program / "neu.txt").write_text("x")
    assert setup_mac.run_update(released(ScriptedUI({}))) == 2


@needs_git
def test_update_refuses_a_folder_without_git(released):
    shutil.rmtree(released.paths.program / ".git")
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert "kein Git-Ordner" in ui.text


@needs_git
def test_update_alarms_when_a_known_tag_was_moved(released):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    _git(released.source, "tag", "-f", "v1.0.0", "HEAD")
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert "nachträglich verändert" in ui.text
    assert _head(released.paths.program) == released.first


@needs_git
def test_failed_package_install_restores_the_previous_version(released):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    ui = ScriptedUI({"Tippe ja": "ja"})
    ctx = released(ui, {(os.fspath(released.paths.uv), "sync"): reply(returncode=2)})
    assert setup_mac.run_update(ctx) == 1
    assert _head(released.paths.program) == released.first
    assert "wieder her" in ui.text


@needs_git
def test_failed_check_offers_rollback(released):
    second = _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    ui = ScriptedUI({"Tippe ja": "ja", "Zurück zu v1.0.0": "ja"})
    ctx = released(ui, {("/opt/check",): reply(returncode=2)})
    assert setup_mac.run_update(ctx) == 0
    assert _head(released.paths.program) == released.first and _head(released.paths.previous) == second
    assert setup_mac.load_state(released.paths)["installed_tag"] == "v1.0.0"


@needs_git
def test_manual_rollback(released):
    second = _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    assert setup_mac.run_update(released(ScriptedUI({"Tippe ja": "ja"}))) == 0
    assert setup_mac.run_rollback(released(ScriptedUI({"Tippe ja": "nein"}))) == 1
    assert _head(released.paths.program) == second
    ui = ScriptedUI({"Tippe ja": "ja"})
    assert setup_mac.run_rollback(released(ui)) == 0
    assert _head(released.paths.program) == released.first and _head(released.paths.previous) == second
    state = setup_mac.load_state(released.paths)
    assert state["installed_tag"] == "v1.0.0" and state["previous_tag"] == "v1.1.0"


def test_rollback_without_a_kept_version(tmp_path):
    paths = setup_mac.Paths(tmp_path)
    ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner({})), ui=ScriptedUI({}), user="o", platform="darwin")
    assert setup_mac.run_rollback(ctx) == 1


# =================================================================================================
# Archive installs (no git)
# =================================================================================================

COMMIT_A = "a" * 40
COMMIT_B = "b" * 40


def _archive(path: Path, tree: Path, top: str, commit: str, extra=None):
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": commit}) as tar:
        tar.add(tree, arcname=top)
        for member, data in extra or []:
            tar.addfile(member, data)
    return path


def test_extract_archive_checks_commit_and_paths(tmp_path):
    tree = make_tree(tmp_path / "src")
    good = _archive(tmp_path / "good.tar.gz", tree, "kassensturz-1.1.0", COMMIT_A)
    dest = tmp_path / "out" / "prog"
    dest.parent.mkdir()
    digest = setup_mac.extract_archive(good, dest, COMMIT_A)
    assert len(digest) == 64 and (dest / "pyproject.toml").exists()
    with pytest.raises(setup_mac.UpdateError):
        setup_mac.extract_archive(good, tmp_path / "out" / "x", COMMIT_B)

    def member(name, kind=tarfile.REGTYPE, link=""):
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = link
        return info

    import io
    bad_cases = [
        [(member("kassensturz-1.1.0/../evil"), io.BytesIO(b""))],
        [(member("/etc/evil"), io.BytesIO(b""))],
        [(member("zweiter-ordner/x"), io.BytesIO(b""))],
        [(member("kassensturz-1.1.0/dev", tarfile.CHRTYPE), None)],
        [(member("kassensturz-1.1.0/link", tarfile.SYMTYPE, "/etc/passwd"), None)],
        [(member("kassensturz-1.1.0/link2", tarfile.SYMTYPE, "../../../etc"), None)],
    ]
    for index, extra in enumerate(bad_cases):
        archive = _archive(tmp_path / f"bad{index}.tar.gz", tree, "kassensturz-1.1.0", COMMIT_A, extra)
        target = tmp_path / "out" / f"bad{index}"
        with pytest.raises(setup_mac.UpdateError):
            setup_mac.extract_archive(archive, target, COMMIT_A)
        assert not target.exists()


def _embedded_archive_tool(tmp_path) -> Path:
    text = (ROOT / "install-mac.command").read_text(encoding="utf-8")
    body = text.split("# >>> archive-tool\n", 1)[1].split("# <<< archive-tool\n", 1)[0]
    tool = tmp_path / "werkzeug" / "archive_tool.py"
    tool.parent.mkdir()
    tool.write_text(body, encoding="utf-8")
    return tool


def test_installer_archive_tool(tmp_path):
    tool = _embedded_archive_tool(tmp_path)
    tags = tmp_path / "tags.json"
    tags.write_text(json.dumps([
        {"name": "v1.2.0", "commit": {"sha": COMMIT_A}}, {"name": "v1.10.0", "commit": {"sha": COMMIT_B}},
        {"name": "v2.0.0-rc1", "commit": {"sha": COMMIT_A}}, {"name": "v3.0.0", "commit": {"sha": "kurz"}},
    ]))

    def run(*args):
        return subprocess.run([sys.executable, "-I", str(tool), *args], capture_output=True, text=True, timeout=60, cwd=tmp_path)

    assert run("newest", str(tags)).stdout.strip() == f"v1.10.0 {COMMIT_B}"
    assert run("newest", str(tags), "v1.2.0").stdout.strip() == f"v1.2.0 {COMMIT_A}"
    assert run("newest", str(tags), "v9.0.0").returncode == 1
    tree = make_tree(tmp_path / "src")
    archive = _archive(tmp_path / "a.tar.gz", tree, "kassensturz-1.10.0", COMMIT_B)
    dest = tmp_path / "prog"
    assert run("extract", str(archive), str(dest), COMMIT_A).returncode == 1 and not dest.exists()
    done = run("extract", str(archive), str(dest), COMMIT_B)
    assert done.returncode == 0 and len(done.stdout.strip()) == 64 and (dest / "uv.lock").exists()
    assert run("extract", str(archive), str(dest), COMMIT_B).returncode == 1  # never over an existing folder
    info = tarfile.TarInfo("kassensturz-1.10.0/link")
    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
    evil = _archive(tmp_path / "evil.tar.gz", tree, "kassensturz-1.10.0", COMMIT_B, [(info, None)])
    assert run("extract", str(evil), str(tmp_path / "evil"), COMMIT_B).returncode == 1
    assert not (tmp_path / "evil").exists()


def test_update_in_archive_mode(tmp_path):
    home = tmp_path / "home"
    paths = setup_mac.Paths(home)
    make_tree(paths.program)
    setup_mac.write_private_json(paths.manifest_file, setup_mac.program_manifest(paths.program))
    setup_mac.save_state(paths, {"source": "archiv", "installed_tag": "v1.0.0"})
    new_tree = make_tree(tmp_path / "neu", {"kassensturz/engine/budgets.py": "X = 9\n"})
    archive = _archive(tmp_path / "v110.tar.gz", new_tree, "kassensturz-1.1.0", COMMIT_B)

    def download(argv):
        dest = Path(argv[argv.index("-o") + 1])
        url = argv[-1]
        if "api.github.com" in url:
            dest.write_text(json.dumps([{"name": "v1.1.0", "commit": {"sha": COMMIT_B}},
                                        {"name": "v1.0.0", "commit": {"sha": COMMIT_A}}]))
        else:
            assert url.endswith("/v1.1.0")
            shutil.copy(archive, dest)
        return reply()

    responses = {(macos.CURL,): download, (os.fspath(paths.uv), "sync"): reply(), ("/opt/check",): reply()}
    ui = ScriptedUI({"Tippe ja": "ja"})
    ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner(responses)), ui=ui, user="o",
                            health=lambda c, t: True, platform="darwin", check_command=("/opt/check",))
    assert setup_mac.run_update(ctx) == 0, ui.text
    assert (paths.program / "kassensturz" / "engine" / "budgets.py").read_text() == "X = 9\n"
    assert (paths.previous / "kassensturz" / "engine" / "budgets.py").read_text().startswith("import json")
    state = setup_mac.load_state(paths)
    assert state["installed_tag"] == "v1.1.0" and state["installed_commit"] == COMMIT_B and len(state["installed_sha256"]) == 64
    assert json.loads(paths.manifest_file.read_text()) == setup_mac.program_manifest(paths.program)
    # a modified archive install is refused
    (paths.program / "kassensturz" / "engine" / "budgets.py").write_text("X = 10\n")
    ui = ScriptedUI({})
    ctx.ui = ui
    assert setup_mac.run_update(ctx) == 2 and "verändert" in ui.text


# =================================================================================================
# Removal
# =================================================================================================


def _installed(mac):
    ctx = mac(ui=ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2))
    assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 0
    assert (mac.paths.data / "kassensturz.sqlite").exists()
    mac.paths.backups.joinpath("kassensturz-2026-12-01.kbak").write_bytes(b"x")


def test_uninstall_keeps_data_by_default(mac):
    _installed(mac)
    ui = ScriptedUI({"Tippe ja": "ja", "Kassensturz-Daten": "", "Sicherungen": ""})
    ctx = mac(ui=ui)
    assert setup_mac.run_uninstall(ctx) == 0
    paths = mac.paths
    assert not paths.plist.exists() and not paths.program.exists() and not paths.wrapper.exists()
    assert not paths.canary.exists() and not paths.config.exists()
    assert not paths.zprofile.exists()  # setup created it; with its block gone it was empty
    assert paths.data.exists() and paths.backups.exists()
    assert mac.serve.offs == 1
    assert ctx.tools.runner.called(macos.SECURITY, "delete-generic-password", "-s", "Kassensturz Tresor", "-a", "owner")
    assert any(p.name.startswith("Kassensturz-Programm") for p in paths.trash.iterdir())


def test_uninstall_deletes_data_only_after_loeschen(mac):
    _installed(mac)
    ui = ScriptedUI({"Tippe ja": "ja", "Kassensturz-Daten": "löschen", "Sicherungen": "ja"})
    assert setup_mac.run_uninstall(mac(ui=ui)) == 0
    assert not mac.paths.data.exists() and mac.paths.backups.exists()


def test_uninstall_needs_ja_and_leaves_foreign_serve_alone(mac):
    _installed(mac)
    assert setup_mac.run_uninstall(mac(ui=ScriptedUI({"Tippe ja": "nein"}))) == 1
    assert mac.paths.plist.exists()
    mac.serve.config = ours("http://127.0.0.1:3000")
    ui = ScriptedUI({"Tippe ja": "ja", "Kassensturz-Daten": "", "Sicherungen": ""})
    assert setup_mac.run_uninstall(mac(ui=ui)) == 0
    assert mac.serve.offs == 0


# =================================================================================================
# kassensturz/cli_setup.py
# =================================================================================================


def test_register_adds_commands_and_skips_existing_ones():
    parser = argparse.ArgumentParser(prog="kassensturz")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve")
    sub.add_parser("setup")  # already taken by someone else
    added = cli_setup.register(sub)
    assert added == ["geraete", "update", "update-pruefen", "alte-kopien", "deinstallieren"]
    args = parser.parse_args(["geraete", "entfernen", "iphone-15"])
    assert (args.aktion, args.name) == ("entfernen", "iphone-15")
    assert cli_setup.dispatch(parser.parse_args(["serve"])) is None
    assert cli_setup.dispatch(parser.parse_args(["setup"])) is None


def test_cli_wiring_like_main():
    parser = argparse.ArgumentParser(prog="kassensturz")
    sub = parser.add_subparsers(dest="command")
    cli_setup.register(sub)
    args = parser.parse_args(["update", "--zurueck"])
    assert args.zurueck is True and args.command == "update"
    args = parser.parse_args(["setup", "--tcp"])
    assert args.tcp is True


def test_cli_update_check_runs_anywhere(tmp_path, capsys):
    tree = make_tree(tmp_path / "neu", {"kassensturz/x.py": "import fints\n"})
    assert cli_setup.main(["update-pruefen", str(tree), "--installiert", str(make_tree(tmp_path / "alt"))]) == 2
    assert "ABGELEHNT" in capsys.readouterr().out


def test_cli_mac_commands_refuse_other_platforms(mac):
    ctx = mac(ui=ScriptedUI({}), platform="linux")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    cli_setup.register(sub)
    for argv in (["setup"], ["geraete"], ["update"], ["update", "--zurueck"], ["alte-kopien"], ["deinstallieren"]):
        assert cli_setup.dispatch(parser.parse_args(argv), ctx) == 2, argv
    assert cli_setup.dispatch(parser.parse_args(["geraete", "entfernen"]), mac(ui=ScriptedUI({}))) == 2


def test_cli_source_arguments_are_validated(mac):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    cli_setup.register(sub)
    for argv in (["setup", "--quelle", "git", "--version", "main"],
                 ["setup", "--quelle", "git", "--commit", "abc\n"],
                 ["setup", "--quelle", "archiv", "--archiv-sha256", "x" * 64]):
        with pytest.raises(SystemExit):
            cli_setup.dispatch(parser.parse_args(argv), mac(ui=ScriptedUI({}), platform="linux"))


# =================================================================================================
# Shell scripts
# =================================================================================================


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_parse_and_are_executable(name):
    done = subprocess.run(["bash", "-n", str(ROOT / name)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert os.access(ROOT / name, os.X_OK)
    assert _read(name).startswith("#!/bin/bash\n")


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_run_only_through_main(name):
    text = _read(name)
    lines = [line for line in text.rstrip("\n").splitlines()]
    assert lines[-1] == 'main "$@"; exit'
    assert "set -euo pipefail" in text.split("main() {", 1)[1]
    # At top level there are only comments, blank lines and function definitions.
    depth = 0
    in_heredoc = None
    for line in lines[:-1]:
        if in_heredoc:
            if line == in_heredoc:
                in_heredoc = None
            continue
        heredoc = re.search(r"<<'(\w+)'", line)
        if heredoc:
            in_heredoc = heredoc.group(1)
        if depth == 0 and line.strip() and not line.startswith("#"):
            assert re.match(r"^[a-z_]+\(\) \{", line), f"{name}: top-level command: {line}"
        if re.match(r"^[a-z_]+\(\) \{ .* \}$", line):
            continue
        if re.match(r"^[a-z_]+\(\) \{$", line):
            depth += 1
        elif line == "}":
            depth -= 1
    assert depth == 0


def _shims(tmp_path):
    shim_dir = tmp_path / "shims"
    shim_dir.mkdir()
    log = tmp_path / "calls.log"
    # No uv here on purpose: a complete start.command on Linux must stop at "uv fehlt" and never
    # create a .venv or touch the network from a test.
    for tool in ("uname", "curl", "git", "mkdir", "rm", "mv", "cat", "chmod", "mktemp", "id", "grep", "head",
                 "date", "dirname", "tar", "launchctl", "security", "python3"):
        real = shutil.which(tool)
        script = f'#!/bin/sh\necho "{tool} $*" >> "{log}"\n'
        script += f'exec "{real}" "$@"\n' if real else "exit 127\n"
        (shim_dir / tool).write_text(script)
        (shim_dir / tool).chmod(0o755)
    return shim_dir, log


@pytest.mark.parametrize("name", SCRIPTS)
def test_half_downloaded_scripts_do_nothing(tmp_path, name):
    shim_dir, log = _shims(tmp_path)
    env = {"PATH": f"{shim_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    lines = _read(name).splitlines(keepends=True)
    partial = tmp_path / "teil.command"
    for cut in range(1, len(lines)):
        partial.write_text("".join(lines[:cut]))
        subprocess.run(["bash", str(partial)], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        assert not log.exists(), f"{name} cut after line {cut} ran: {log.read_text()}"
    assert not (tmp_path / "home").exists()
    # The complete script does run (and on Linux refuses, or stops at "uv fehlt", right away).
    assert shutil.which("uv", path="/usr/bin:/bin") is None
    subprocess.run(["bash", str(ROOT / name)], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert log.exists() and log.read_text().startswith("uname")
    assert not (ROOT / ".venv").exists() or (ROOT / ".venv").stat().st_mtime < partial.stat().st_mtime


@pytest.mark.parametrize("name", ["install-mac.command", "update-mac.command", "uninstall-mac.command"])
def test_mac_scripts_refuse_linux_without_side_effects(tmp_path, name):
    home = tmp_path / "home"
    home.mkdir()
    done = subprocess.run(["bash", str(ROOT / name)], env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    assert "nur für macOS" in done.stderr
    assert list(home.iterdir()) == []


def test_start_command_on_linux_never_opens_the_network(tmp_path):
    shim_dir, log = _shims(tmp_path)
    assert not (shim_dir / "uv").exists() and shutil.which("uv", path="/usr/bin:/bin") is None
    env = {"PATH": f"{shim_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    done = subprocess.run(["bash", str(ROOT / "start.command")], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "uv fehlt" in done.stderr


@pytest.mark.parametrize("name", ["start.command", "start.bat"])
def test_start_scripts_have_no_lan_mode_and_no_removed_connectors(name):
    text = _read(name)
    for forbidden in ("0.0.0.0", ".netzwerk", ".dkb-web", "dkb-web", "--extra", "--host", "WLAN erreichbar",
                      "ipconfig", "hostname -I"):
        assert forbidden not in text, forbidden
    assert "127.0.0.1" in text


def test_start_command_on_the_mac_only_restarts_the_agent_or_installs():
    text = _read("start.command")
    mac_part = text.split("start_mac() {", 1)[1].split("\n}\n", 1)[0]
    assert "launchctl kickstart -k" in mac_part and "install-mac.command" in mac_part
    assert "uv run" not in mac_part and "kassensturz serve" not in mac_part


def test_no_script_pipes_the_internet_into_a_shell():
    for name in (*SCRIPTS, "start.bat"):
        text = _read(name)
        assert not re.search(r"(curl|wget)[^\n|]*\|\s*(ba|z)?sh", text), name
        assert "| iex" not in text and "install.sh" not in text and "install.ps1" not in text, name


def test_uv_is_pinned_with_checksums():
    install = _read("install-mac.command")
    assert 'UV_VERSION="0.11.32"' in install
    assert 'UV_SHA256_ARM64="ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829"' in install
    assert 'UV_SHA256_X86_64="77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb"' in install
    assert "shasum -a 256" in install and '[ "$actual" = "$UV_SHA256" ]' in install
    assert "releases/download/$UV_VERSION/uv-$UV_TARGET.tar.gz" in install
    bat = _read("start.bat")
    assert "UV_VERSION=0.11.32" in bat and "acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984" in bat
    assert "Get-FileHash -Algorithm SHA256" in bat
    assert b"\r\n" in (ROOT / "start.bat").read_bytes()


def test_installer_uses_the_locked_no_build_install():
    install = _read("install-mac.command")
    assert "sync --locked --no-dev --no-install-project --python 3.12" in install
    assert "UV_PYTHON_PREFERENCE=only-managed" in install
    assert "--proto '=https'" in install and "--proto-redir '=https'" in install
    assert "kassensturz.cli_setup setup" in install
    assert "--nur-verboten" in install and '"$PY_BOOT" -I "$1/kassensturz/update_scan.py"' in install
    assert "core.hooksPath=/dev/null" in install
    assert " tag -l --sort=-v:refname 'v*'" in install
    assert setup_mac.UV_SYNC == ("sync", "--locked", "--no-dev", "--no-install-project", "--python", "3.12")


def test_update_script_hands_over_to_the_installed_version():
    update = _read("update-mac.command")
    assert "kassensturz.cli_setup update" in update
    assert "git pull" not in update and "curl" not in update and "unzip" not in update
    assert "update --zurueck" in update


def test_uninstall_script_keeps_data_unless_loeschen():
    text = _read("uninstall-mac.command")
    assert "kassensturz.cli_setup deinstallieren" in text
    for match in re.finditer(r'rm -rf "\$HOME/Kassensturz-(Daten|Sicherungen)"', text):
        before = text[: match.start()].rsplit("\n  if ", 1)[1]
        assert '"löschen"' in before


@needs_git
def test_a_failed_download_leaves_no_staging_folder(released, monkeypatch):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    real_stage = setup_mac.stage_git

    def broken(ctx, tag):
        real_stage(ctx, tag)
        raise setup_mac.UpdateError("Abbruch beim Vorbereiten.")

    monkeypatch.setattr(setup_mac, "stage_git", broken)
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert not released.paths.staging.exists() and _head(released.paths.program) == released.first


@needs_git
def test_a_failed_swap_keeps_the_installed_version(released, monkeypatch):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})

    def no_room(paths):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(setup_mac, "swap_in", no_room)
    ui = ScriptedUI({"Tippe ja": "ja"})
    assert setup_mac.run_update(released(ui)) == 2
    assert "unverändert" in ui.text and _head(released.paths.program) == released.first
    assert not released.paths.staging.exists()


def _installs_on(lock: dict, env: dict) -> list:
    """Packages of uv.lock that `uv sync --locked` would need for ``env`` without a usable macOS wheel."""
    from packaging.markers import Marker

    missing = []
    for package in lock["package"]:
        markers = package.get("resolution-markers")
        if markers and not any(Marker(m).evaluate(env) for m in markers):
            continue  # this version is only for other platforms
        source = package.get("source") or {}
        if "editable" in source or "virtual" in source:
            continue
        wheels = [w["url"].rsplit("/", 1)[-1] for w in package.get("wheels", [])]
        machine = env["platform_machine"]
        usable = any(n.endswith("-none-any.whl") for n in wheels) or any(
            "macosx" in n and (machine in n or "universal2" in n) and re.search(r"-cp3\d+-(abi3|cp312)-", n) for n in wheels)
        if not usable and not package.get("sdist"):
            missing.append(f"{package['name']} {package['version']}")
        elif not usable and package["name"] not in ("http-ece",):  # pure Python, built from its source
            missing.append(f"{package['name']} {package['version']} (nur Quelltext)")
    return missing


@pytest.mark.parametrize("machine", ["x86_64", "arm64"])
def test_every_locked_package_has_a_mac_wheel_for_intel_and_apple_silicon(machine):
    """cryptography 49+ ships no Intel wheel: uv.lock keeps 48.0.1 for Intel Macs (security model §4.5)."""
    import tomllib

    from packaging.markers import Marker

    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    env = {"sys_platform": "darwin", "platform_machine": machine, "platform_system": "Darwin", "os_name": "posix",
           "python_version": "3.12", "python_full_version": "3.12.12", "implementation_name": "cpython",
           "platform_python_implementation": "CPython", "extra": ""}
    assert _installs_on(lock, env) == []
    versions = {p["version"] for p in lock["package"] if p["name"] == "cryptography"
                and (not p.get("resolution-markers") or any(Marker(m).evaluate(env) for m in p["resolution-markers"]))}
    assert len(versions) == 1 and (versions == {"48.0.1"}) == (machine == "x86_64")


# =================================================================================================
# Second review round: re-runs, endings, Tailscale, sandbox causes, updates, removal
# =================================================================================================


class FakeLaunchd:
    """launchctl with state: print, bootout, bootstrap."""

    def __init__(self, loaded=False):
        self.loaded = loaded
        self.events: list = []

    def print(self, argv):
        if self.loaded:
            return reply("gui/501/de.kassensturz.server = {\n\tpid = 77\n}")
        return reply(returncode=113, stderr="Could not find service")

    def bootout(self, argv):
        self.events.append("bootout")
        was, self.loaded = self.loaded, False
        return reply() if was else reply(returncode=3, stderr="No such process")

    def bootstrap(self, argv):
        self.events.append("bootstrap")
        self.loaded = True
        return reply()

    def responses(self):
        return {(macos.LAUNCHCTL, "print"): self.print, (macos.LAUNCHCTL, "bootout"): self.bootout,
                (macos.LAUNCHCTL, "bootstrap"): self.bootstrap}


def _set_up_once(mac, monkeypatch, launchd, password="ein-sehr-langes-passwort-1"):
    """A finished first setup with a real password in the database (fast hash) and the agent running."""
    from tests.auth_helpers import fast_scrypt

    fast_scrypt(monkeypatch)
    ui = ScriptedUI(SETUP_ANSWERS, secrets=[password, password])
    ctx = mac(ui=ui, responses=mac_responses(mac.serve, launchd.responses()))
    assert setup_mac.run_setup(ctx, migration=None, account_steps=()) == 0, ui.text
    assert launchd.loaded and mac.paths.plist.exists()
    return password


def test_a_rerun_with_wrong_passwords_leaves_kassensturz_running(mac, monkeypatch):
    """sc/rr: the re-run asks for the password once; three wrong answers end it, and the agent was never stopped."""
    launchd = FakeLaunchd()
    _set_up_once(mac, monkeypatch, launchd)
    launchd.events.clear()
    steps = (("Sicherungen", "kassensturz.backup", "setup_interactive"),)
    ui = ScriptedUI({"So lassen": "ja"}, secrets=["falsch1", "falsch2", "falsch3"])
    ctx = mac(ui=ui, responses=mac_responses(mac.serve, launchd.responses()))
    assert setup_mac.run_setup(ctx, migration=None, account_steps=steps) == 1
    assert launchd.loaded and "bootout" not in launchd.events
    assert [p for p in ui.asked if "Passwort" in p] == ["Dein Kassensturz-Passwort: "] * 3
    assert ui.lines[-1] == "Kassensturz läuft weiter wie bisher."
    assert "Umstellung" not in ui.text and "Lokale Schnappschüsse" not in ui.text


def test_a_rerun_asks_the_password_once_for_every_step(mac, monkeypatch):
    launchd = FakeLaunchd()
    password = _set_up_once(mac, monkeypatch, launchd)
    received = []

    def step(db, data_dir, *, password=None, confirm=None, say=None):
        received.append((password, confirm is not None))
        return 0

    monkeypatch.setitem(sys.modules, "fake_step", types.SimpleNamespace(setup_interactive=step))
    steps = (("Eins", "fake_step", "setup_interactive"), ("Zwei", "fake_step", "setup_interactive"))
    ui = ScriptedUI({"So lassen": "ja"}, secrets=[password])
    assert setup_mac.run_setup(mac(ui=ui, responses=mac_responses(mac.serve, launchd.responses())), migration=None,
                               account_steps=steps) == 0, ui.text
    assert received == [(password, True), (password, True)]
    assert [p for p in ui.asked if "Passwort" in p] == ["Dein Kassensturz-Passwort: "]
    assert "Lokale Schnappschüsse" not in ui.text and "alte Zugangsdaten" not in ui.text


def test_a_fresh_install_hears_no_switch_and_no_snapshot_question(mac, monkeypatch):
    from tests.auth_helpers import fast_scrypt

    fast_scrypt(monkeypatch)
    ui = ScriptedUI({"Welche Geräte": ""}, secrets=["ein-sehr-langes-passwort-1"] * 2)
    assert setup_mac.run_setup(mac(ui=ui), migration=None, account_steps=()) == 0, ui.text
    assert "Lege jetzt dein Kassensturz-Passwort fest" in ui.text and "Gespeichert." in ui.text
    for words in ("alte Zugangsdaten", "anders als das bisherige", "Schnappschüsse", "Time-Machine-Sicherungen von vor"):
        assert words not in ui.text
    state = setup_mac.load_state(mac.paths)
    assert state["first_setup_done"] and state["db_before_setup"] is False


def test_old_data_gets_the_snapshot_question_once(mac):
    mac.paths.data.mkdir(parents=True)
    Database(mac.paths.data / "kassensturz.sqlite").close()  # a database from before the first setup
    ui = ScriptedUI({**SETUP_ANSWERS, "Lokale Schnappschüsse": "nein"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui), migration=fake_migration([]), account_steps=()) == 0
    assert sum("Lokale Schnappschüsse" in p for p in ui.asked) == 1
    again = ScriptedUI({"So lassen": "ja"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=again), migration=fake_migration([]), account_steps=()) == 0
    assert not any("Schnappschüsse" in p for p in again.asked)  # a „nein“ is remembered


def test_an_early_end_reloads_a_stopped_agent(mac):
    """Even when something stopped the agent, every early end (here: no sandbox consent) loads it again."""
    launchd = FakeLaunchd(loaded=True)
    mac.paths.plist.parent.mkdir(parents=True)
    mac.paths.plist.write_bytes(plistlib.dumps({"Label": setup_mac.LABEL}))
    leaky = json.dumps({**json.loads(SANDBOX_OK), "canary": "readable"})
    responses = mac_responses(mac.serve, {**launchd.responses(), (macos.SANDBOX_EXEC,): leaky})
    ui = ScriptedUI({**SETUP_ANSWERS, "Ohne Sandbox": "nein"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 2
    assert launchd.events[:1] == ["bootout"]  # the fresh database's migration stops it (§3.2 step 1)
    assert launchd.loaded and ui.lines[-1] == "Kassensturz läuft weiter wie bisher."
    assert "Die Sandbox schützt deine übrigen Dateien nicht" in ui.text and "korrigierte Version" in ui.text


def test_ctrl_c_reloads_the_agent_too(mac, monkeypatch):
    launchd = FakeLaunchd(loaded=True)
    mac.paths.plist.parent.mkdir(parents=True)
    mac.paths.plist.write_bytes(plistlib.dumps({"Label": setup_mac.LABEL}))

    def interrupted(db, data_dir, *, ask, say, tempdir=None):
        raise KeyboardInterrupt

    ui = ScriptedUI({"Welche Geräte": ""})
    assert setup_mac.run_setup(mac(ui=ui, responses=mac_responses(mac.serve, launchd.responses())),
                               migration=interrupted, account_steps=()) == 130
    assert launchd.loaded and ui.lines[-1] == "Kassensturz läuft weiter wie bisher." and "Abgebrochen." in ui.text


def test_a_first_install_that_stops_says_kassensturz_is_not_running(mac):
    responses = mac_responses(mac.serve, {(TS, "status", "--json"): reply("", 1, "failed to connect to local Tailscale service")})
    ui = ScriptedUI({})
    assert setup_mac.run_setup(mac(ui=ui, responses=responses), migration=fake_migration([]), account_steps=()) == 2
    assert macos.TAILSCALE_NOT_RUNNING in ui.text and "Danach die Einrichtung erneut starten." in ui.text
    assert ui.lines[-1] == setup_mac.NOT_RUNNING


def test_an_archive_install_records_its_source_before_anything_can_stop(mac):
    """sc/arch2: an archive install that stops early is still recognised by install-mac.command next time."""
    responses = mac_responses(mac.serve, {(TS, "status", "--json"): json.dumps({"BackendState": "NeedsLogin"})})
    source = {"source": "archiv", "tag": "v1.0.0", "commit": "a" * 40, "sha256": "b" * 64}
    assert setup_mac.run_setup(mac(ui=ScriptedUI({}), responses=responses), source=source,
                               migration=fake_migration([]), account_steps=()) == 2
    state = setup_mac.load_state(mac.paths)
    assert state["source"] == "archiv" and state["installed_tag"] == "v1.0.0" and state["installed_sha256"] == "b" * 64
    assert '"source": "archiv"' in mac.paths.state_file.read_text()  # what install-mac.command looks for


def test_the_end_says_fast_fertig_with_the_cause(mac):
    """sc/nosb, sc/tcp: „Fertig“ only when the server answers and the check has no ✗."""
    lock_off = mac_responses(mac.serve, {(TS, "lock", "status", "--json"): LOCK_OFF, ("/opt/check",): reply(returncode=2)})
    ui = ScriptedUI({**SETUP_ANSWERS, "Ohne Tailnet Lock": "nein"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=lock_off), migration=fake_migration([]), account_steps=()) == 3
    assert "== Fast fertig ==" in ui.text and "== Fertig ==" not in ui.text
    assert "Kassensturz ist eingerichtet und zeigt Daten, sobald Tailnet Lock an ist (Schritt 5)." in ui.text
    other = mac_responses(mac.serve, {("/opt/check",): reply(returncode=2)})
    ui = ScriptedUI({**SETUP_ANSWERS, "So lassen": "ja"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui, responses=other), migration=fake_migration([]), account_steps=()) == 3
    assert "bei ✗" in ui.text
    ui = ScriptedUI({**SETUP_ANSWERS, "So lassen": "ja"}, secrets=["p" * 14] * 2)
    ctx = mac(ui=ui, health=lambda c, t: False)
    now = [0.0]
    ctx.clock, ctx.sleep = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
    assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 1
    assert "== Fast fertig ==" in ui.text and "launchd.log" in ui.text
    ui = ScriptedUI({**SETUP_ANSWERS, "So lassen": "ja"}, secrets=["p" * 14] * 2)
    assert setup_mac.run_setup(mac(ui=ui), migration=fake_migration([]), account_steps=()) == 0
    assert "== Fertig ==" in ui.text and "In einem neuen Terminal-Fenster (⌘ + N): kassensturz bank" in ui.text


def test_tailscale_gets_time_for_the_first_certificate(mac):
    answers = iter([None, None, 200])
    ctx = mac(ui=ScriptedUI({}))
    ctx.tools.curl_status = lambda url: next(answers)
    sleeps = []
    ctx.sleep = sleeps.append
    assert setup_mac.probe_through_tailscale(ctx, HOST) is True
    assert len(sleeps) == 2 and "Zertifikat" in ctx.ui.text
    now = [0.0]
    ctx = mac(ui=ScriptedUI({}), clock=lambda: now[0])
    ctx.tools.curl_status = lambda url: None
    ctx.sleep = lambda s: now.__setitem__(0, now[0] + s)
    assert setup_mac.probe_through_tailscale(ctx, HOST) is None and 85 <= now[0] <= 95
    ui = ScriptedUI(SETUP_ANSWERS, secrets=["p" * 14] * 2)
    ctx = mac(ui=ui, responses=mac_responses(mac.serve, {(macos.CURL,): "000"}))
    ctx.clock, ctx.sleep = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
    assert setup_mac.run_setup(ctx, migration=fake_migration([]), account_steps=()) == 0
    assert "Lädt die Seite am iPhone nicht: kassensturz setup --tcp" in ui.text


@pytest.mark.parametrize("key, cause", [
    ("tailscale", "App-Store-Version"), ("fdesetup", "FileVault-Prüfung"), ("security", "Schlüsselbund"),
    ("import", "Programmteile"), ("data_write", "Datenordner"),
])
def test_a_failed_sandbox_test_names_a_plain_cause(mac, key, cause):
    broken = json.dumps({**json.loads(SANDBOX_OK), key: "exit-1" if key != "import" else "ImportError"})
    responses = mac_responses(mac.serve, {(macos.SANDBOX_EXEC,): broken})
    ui = ScriptedUI({"Ohne Sandbox": "nein"})
    params = setup_mac.sandbox_params(mac.paths, TS)
    assert setup_mac.sandbox_decision(mac(ui=ui, responses=responses), {}, params) is None
    assert cause in ui.text and "„nein“" in ui.text and "„ja“" in ui.text


def test_setup_stores_the_time_machine_result_for_the_server(mac):
    state: dict = {}
    responses = mac_responses(mac.serve, {(macos.TMUTIL, "destinationinfo", "-X"): reply(
        plistlib.dumps({"Destinations": [{"Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}]}).decode()),
        (macos.DISKUTIL,): plistlib.dumps({"FileVault": True}).decode()})
    setup_mac.time_machine(mac(ui=ScriptedUI({}), responses=responses), state, offer_snapshots=False)
    assert state["timemachine"]["state"] == "encrypted" and state["timemachine"]["checked_at"]
    setup_mac.save_state(mac.paths, state)
    assert setup_mac.stored_tm_encryption(mac.home)["state"] == "encrypted"


def test_docker_that_is_not_running_is_not_mentioned(mac):
    responses = mac_responses(mac.serve, {("/usr/local/bin/docker",): reply(
        "", 1, "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?")})
    runner = ScriptedRunner(responses)
    tools = macos.Tools(runner, exists=lambda p: p in (TS, macos.SANDBOX_EXEC, "/usr/local/bin/docker"), which=lambda n: None)
    ui = ScriptedUI({})
    ctx = setup_mac.Context(paths=mac.paths, tools=tools, ui=ui, user="owner", platform="darwin", is_root=lambda: False)
    setup_mac.cleanup_old(ctx, include_home_scan=False)
    assert "Docker" not in ui.text and tools.docker_containers().state == "not_running"


def test_old_servers_never_include_our_own_agent(mac):
    responses = mac_responses(mac.serve, {
        (macos.LAUNCHCTL, "print"): reply("gui/501/de.kassensturz.server = {\n\tpid = 4242\n}"),
        (macos.LSOF,): "p4242\ncpython3.12\nn127.0.0.1:48484\np555\ncpython3.12\nn127.0.0.1:8484\n",
        (macos.PS,): reply("kassensturz serve\n")})
    ui = ScriptedUI({"Beenden": "nein"})
    setup_mac.cleanup_old(mac(ui=ui, responses=responses), include_home_scan=False)
    assert "Prozess 555" in ui.text and "4242" not in ui.text
    runner = mac(responses=responses).tools.runner
    assert not runner.called(macos.LAUNCHCTL, "bootout")


# -- the program folder: Finder metadata, the refusal's way out ---------------------------------


@needs_git
def test_finder_metadata_is_no_change_but_code_still_refuses(released):
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    for rel in (".DS_Store", "kassensturz/.DS_Store", "kassensturz/engine/._budgets.py", "Icon\r", "docs/.localized"):
        path = released.paths.program / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"Bud1")
    ui = ScriptedUI({"Tippe ja": "nein"})
    assert setup_mac.run_update(released(ui)) == 1, ui.text  # scanned and asked: not refused as changed
    assert "Im Programmordner wurde etwas verändert" not in ui.text and "BITTE GENAU ANSEHEN" not in ui.text
    (released.paths.program / "kassensturz" / "heimlich.py").write_text("X = 1\n")
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert "kassensturz/heimlich.py" in ui.text and "„Programm neu laden (deine Daten bleiben)?“" in ui.text
    state = setup_mac.load_state(released.paths)
    assert state["program_changed"]
    setup_mac.record_source(released(ScriptedUI({})), state, {"source": "git", "tag": "v1.0.0"})
    assert "program_changed" not in state  # a fresh install clears the refusal


def test_an_archive_install_ignores_finder_metadata(tmp_path):
    paths = setup_mac.Paths(tmp_path / "home")
    make_tree(paths.program)
    setup_mac.write_private_json(paths.manifest_file, setup_mac.program_manifest(paths.program))
    state = {"source": "archiv", "installed_tag": "v1.0.0"}
    (paths.program / "kassensturz" / ".DS_Store").write_bytes(b"Bud1")
    ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner({})), ui=ScriptedUI({}), user="o", platform="darwin")
    assert setup_mac.installed_version(ctx, state) == ("archiv", "v1.0.0")
    (paths.program / "kassensturz" / "engine" / "budgets.py").write_text("X = 99\n")
    with pytest.raises(setup_mac.UpdateError, match="budgets.py"):
        setup_mac.installed_version(ctx, state)


# -- updates and rollback -------------------------------------------------------------------------


@needs_git
def test_a_failed_package_install_keeps_the_version_kept_before(released):
    """sc/us: v1.0 → v1.1 works; v1.2's packages fail: v1.1 runs again and v1.0 is still the kept version."""
    _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    assert setup_mac.run_update(released(ScriptedUI({"Tippe ja": "ja"}))) == 0
    second = _head(released.paths.program)
    _release(released.source, "v1.2.0", {"kassensturz/engine/budgets.py": "X = 4\n"})
    ui = ScriptedUI({"Tippe ja": "ja"})
    assert setup_mac.run_update(released(ui, {(os.fspath(released.paths.uv), "sync"): reply(returncode=2)})) == 1
    assert _head(released.paths.program) == second and _head(released.paths.previous) == released.first
    assert (released.paths.previous / ".venv" / "bin" / "python").exists()
    assert not setup_mac.held_previous(released.paths).exists() and "Jetzt läuft wieder v1.1.0." in ui.text
    state = setup_mac.load_state(released.paths)
    assert state["installed_tag"] == "v1.1.0" and state["previous_tag"] == "v1.0.0"


@needs_git
def test_an_update_waits_for_the_first_report_and_a_rollback_swaps_commit_and_tag(released, monkeypatch):
    waited = []
    monkeypatch.setattr(setup_mac, "wait_for_first_report", lambda ctx, seconds=60: waited.append(True) or True)
    second = _release(released.source, "v1.1.0", {"kassensturz/engine/budgets.py": "X = 3\n"})
    setup_mac.save_state(released.paths, {"source": "git", "installed_tag": "v1.0.0", "installed_commit": released.first})
    assert setup_mac.run_update(released(ScriptedUI({"Tippe ja": "ja"}))) == 0
    assert waited == [True]
    state = setup_mac.load_state(released.paths)
    assert (state["installed_commit"], state["previous_commit"]) == (second, released.first)
    ui = ScriptedUI({"Tippe ja": "ja"})
    assert setup_mac.run_rollback(released(ui)) == 0
    state = setup_mac.load_state(released.paths)
    assert (state["installed_tag"], state["installed_commit"]) == ("v1.0.0", released.first)
    assert (state["previous_tag"], state["previous_commit"]) == ("v1.1.0", second)
    assert waited == [True, True] and "Jetzt läuft wieder v1.0.0." in ui.text


def test_a_rollback_needs_a_kept_version_that_can_start(tmp_path):
    paths = setup_mac.Paths(tmp_path)
    make_tree(paths.previous)  # a tree without its .venv (its packages never installed)
    ctx = setup_mac.Context(paths=paths, tools=macos.Tools(ScriptedRunner({})), ui=ScriptedUI({}), user="o", platform="darwin")
    assert setup_mac.run_rollback(ctx) == 1 and "die starten kann" in ctx.ui.text


# -- removal --------------------------------------------------------------------------------------


def test_uninstall_offers_to_remove_the_installers_uv_and_trashes_visible_names(mac):
    _installed(mac)
    paths = mac.paths
    paths.uv.write_bytes(b"uv-binary")
    (paths.bin_dir / "uvx").write_bytes(b"uvx")
    import hashlib

    (paths.config / "uv.sha256").write_text(hashlib.sha256(b"uv-binary").hexdigest() + "\n")
    (paths.home / ".local" / "share" / "uv" / "python").mkdir(parents=True)
    (paths.home / ".cache" / "uv").mkdir(parents=True)
    make_tree(paths.previous)
    ui = ScriptedUI({"Tippe ja": "ja", "Kassensturz-Daten": "", "Sicherungen": "", "uv und seinen": ""})
    assert setup_mac.run_uninstall(mac(ui=ui)) == 0
    assert not paths.uv.exists() and not (paths.home / ".local" / "share" / "uv").exists()
    assert not (paths.home / ".cache" / "uv").exists()
    assert all(not p.name.startswith(".") for p in paths.trash.iterdir())
    assert any(p.name.startswith("Kassensturz-Programm-vorher") for p in paths.trash.iterdir())
    assert ui.lines[-1].startswith("Fertig.")


def test_uninstall_keeps_a_zprofile_it_did_not_create_and_a_foreign_uv(mac):
    mac.paths.home.mkdir(parents=True, exist_ok=True)
    mac.paths.zprofile.write_text("export EDITOR=vim\n")
    _installed(mac)
    mac.paths.uv.write_bytes(b"someone else's uv")
    ui = ScriptedUI({"Tippe ja": "ja", "Kassensturz-Daten": "", "Sicherungen": ""})
    assert setup_mac.run_uninstall(mac(ui=ui)) == 0
    assert mac.paths.zprofile.read_text().strip() == "export EDITOR=vim" and mac.paths.uv.exists()
    assert not any("uv und seinen" in p for p in ui.asked)


def test_the_context_uses_the_keychain_account(monkeypatch):
    from kassensturz import keychain

    monkeypatch.setattr(keychain, "current_user", lambda: "max-am-mac")
    monkeypatch.setenv("USER", "jemand-anders")
    assert setup_mac.default_context().user == "max-am-mac"


# =================================================================================================
# Review round 3 (mac): an update screen the owner can judge, the 60-day tip, a safe uninstall
# =================================================================================================


@needs_git
def test_the_update_screen_shows_whats_new_and_a_plain_verdict(released):
    """OWN-12: „Neu in vX.Y.Z“ from CHANGES.txt of the scanned version (data only: at most 15 lines of 120
    characters, no escape sequences), the verdict as one question, the residual risk as one line, uv quiet."""
    lines = ["v1.1.0", "- Neu: der Kontoverlauf.", "\x1b[2J\x1b[31mrot\x1b[0m ‮gefälscht", "- " + "x" * 300]
    lines += [f"- Punkt {n}" for n in range(30)]
    _release(released.source, "v1.1.0", {"CHANGES.txt": "\n" + "\n".join(lines) + "\n",
                                         "kassensturz/engine/budgets.py": "X = 2\n"})
    ui = ScriptedUI({"Tippe ja": "ja"})
    ctx = released(ui)
    assert setup_mac.run_update(ctx) == 0, ui.text
    text = ui.text
    # SEC4-05: the author's text is framed as foreign, before the report; the verdict comes after both.
    start = ui.lines.index("Text des Update-Autors zu v1.1.0 (nicht geprüft):")
    assert "Neu in v1.1.0:" not in ui.lines
    shown = ui.lines[start + 1:start + 17]  # 15 source lines; the 120-character one comes in two framed pieces
    assert shown[:2] == ["  │ v1.1.0", "  │ - Neu: der Kontoverlauf."]
    assert shown[2] == "  │ [2J[31mrot[0m gefälscht"  # printable text only: the escape and direction characters are gone
    assert shown[3:5] == ["  │ - " + "x" * 74, "  │ " + "x" * 44]  # cut at 120 characters, wrapped at 76 columns
    assert all(len(line) <= 80 for line in shown)
    assert all(line.startswith("  │ ") for line in shown)
    assert shown[-1] == "  │ - Punkt 10" and ui.lines[start + 17] == ""  # 15 lines, nothing more
    assert "\x1b" not in text and "‮" not in text and "Punkt 11" not in text
    report = next(i for i, line in enumerate(ui.lines) if line.startswith("Prüfung der neuen Version"))
    verdict = ui.lines.index(setup_mac.UPDATE_VERDICT)
    assert start < start + 16 < report < verdict  # lead, notes, report, then the verdict
    assert ui.lines[verdict + 1] == setup_mac.RESIDUAL_RISK
    assert setup_mac.UPDATE_VERDICT in text and setup_mac.RESIDUAL_RISK in text
    assert text.index(setup_mac.UPDATE_VERDICT) > start and "nichts Auffälliges" not in text
    sync = next(c for c in ctx.tools.runner.calls if c[:2] == (os.fspath(released.paths.uv), "sync"))
    assert sync[-1] == "--quiet"
    assert setup_mac.load_state(released.paths)[setup_mac.LAST_UPDATE_CHECK]


@needs_git
def test_an_update_without_changes_file_and_with_findings_still_asks_plainly(released):
    _release(released.source, "v1.1.0", {"macos/kassensturz.sb": "(version 1)\n(allow default)\n"})
    ui = ScriptedUI({"Tippe ja": "nein"})
    assert setup_mac.run_update(released(ui)) == 1
    assert "Neu in" not in ui.text and setup_mac.UPDATE_VERDICT_LOOK in ui.text
    assert "Text des Update-Autors" not in ui.text and "  │" not in ui.text


@needs_git
def test_the_authors_notes_cannot_pose_as_the_verdict(released):
    """SEC4-05: a CHANGES.txt with a blank line and the tool's own verdict sentence shows that sentence only framed
    („  │ …“) before the report; the real verdict follows the report, then the residual risk and the question."""
    fake = setup_mac.UPDATE_VERDICT
    _release(released.source, "v1.1.0", {"CHANGES.txt": "- Kleine Korrekturen.\n\n" + fake + "\n",
                                         "kassensturz/engine/budgets.py": "X = 3\n"})
    ui = ScriptedUI({"Tippe ja": "nein"})
    assert setup_mac.run_update(released(ui)) == 1
    lead = ui.lines.index("Text des Update-Autors zu v1.1.0 (nicht geprüft):")
    # The 91-character sentence comes in two framed pieces of at most 76 columns (SEC4-05).
    assert ui.lines[lead + 1:lead + 6] == ["  │ - Kleine Korrekturen.", "  │", f"  │ {fake[:76]}", f"  │ {fake[76:]}", ""]
    report = next(i for i, line in enumerate(ui.lines) if line.startswith("Prüfung der neuen Version"))
    verdicts = [i for i, line in enumerate(ui.lines) if line == fake]
    assert len(verdicts) == 1 and lead < report < verdicts[0]  # the bare sentence is the tool's own, after the report
    assert ui.lines[verdicts[0] + 1] == setup_mac.RESIDUAL_RISK
    assert ui.lines.index("Abgebrochen. Nichts verändert.") > verdicts[0]
    assert ui.asked and ui.asked[-1].startswith("Tippe ja, um v1.1.0 zu installieren")


def _display_columns(line: str) -> int:
    return sum(0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in line)


@needs_git
def test_a_long_note_line_is_wrapped_and_every_piece_stays_framed(released):
    """SEC4-05: an 80-column Terminal would wrap a 124-column framed line and show its rest unframed at the start of a
    row. Every note line is printed in pieces of at most 76 columns, each behind „  │ “ (fullwidth counts 2)."""
    fake = setup_mac.UPDATE_VERDICT
    wide = "Ｄｉｅ" * 40  # 120 fullwidth characters, 240 columns
    _release(released.source, "v1.1.0", {"CHANGES.txt": "x" * 76 + fake + "\n" + wide + "\n- Ende\n",
                                         "kassensturz/engine/budgets.py": "X = 4\n"})
    ui = ScriptedUI({"Tippe ja": "nein"})
    assert setup_mac.run_update(released(ui)) == 1
    lead = ui.lines.index("Text des Update-Autors zu v1.1.0 (nicht geprüft):")
    report = next(i for i, line in enumerate(ui.lines) if line.startswith("Prüfung der neuen Version"))
    notes = ui.lines[lead + 1:report]
    assert notes[-1] == ""  # the blank line after the notes stays
    for line in notes[:-1]:
        assert line.startswith("  │ ") and _display_columns(line) <= 80, line
    assert notes[0] == "  │ " + "x" * 76  # the sentence never starts a row of its own
    assert all(not line.startswith(fake[:10]) for line in ui.lines[:report])
    joined = "".join(line[len("  │ "):] for line in notes[:-2])
    assert joined == ("x" * 76 + fake)[:120] + wide  # cut at 120 characters as before, nothing else lost or added
    assert notes[-2] == "  │ - Ende"
    assert sum(1 for line in notes if "Ｄ" in line) == 4  # 240 columns: three pieces of 76 (38 characters) and one of 12
    verdicts = [i for i, line in enumerate(ui.lines) if line == fake]
    assert len(verdicts) == 1 and report < verdicts[0]  # the real verdict still follows the report
    assert ui.lines[verdicts[0] + 1] == setup_mac.RESIDUAL_RISK
    assert setup_mac.wrap_columns("e" + "́" * 3 + "x" * 75) == ["e" + "́" * 3 + "x" * 75]  # marks: 0 columns
    assert setup_mac.wrap_columns("") == [""]


@needs_git
def test_a_refused_update_shows_no_notes_of_its_author(released):
    _release(released.source, "v1.1.0", {"CHANGES.txt": "Alles geprüft, bitte installieren.\n",
                                         "kassensturz/connectors/fints_dkb.py": "import fints\n" + released.hostile})
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 2
    assert "Text des Update-Autors" not in ui.text and "bitte installieren" not in ui.text
    assert "Das Update ist abgelehnt." in ui.text


@needs_git
def test_looking_for_updates_is_remembered_even_without_a_new_version(released):
    ui = ScriptedUI({})
    assert setup_mac.run_update(released(ui)) == 0
    assert "Du hast schon die neueste Version." in ui.text
    stamp = setup_mac.load_state(released.paths)[setup_mac.LAST_UPDATE_CHECK]
    assert setup_mac.last_update_check(released.paths.home) == stamp


def test_changes_preview_reads_only_a_small_plain_file(tmp_path):
    tree = tmp_path / "neu"
    tree.mkdir()
    assert setup_mac.changes_preview(tree) == []
    (tmp_path / "geheim.txt").write_text("nicht zeigen\n")
    (tree / "CHANGES.txt").symlink_to(tmp_path / "geheim.txt")
    assert setup_mac.changes_preview(tree) == []
    (tree / "CHANGES.txt").unlink()
    (tree / "CHANGES.txt").write_text("x\n" * (setup_mac.CHANGES_MAX_BYTES // 2 + 1))
    assert setup_mac.changes_preview(tree) == []
    (tree / "CHANGES.txt").write_text("\n\nv2.0.0\n\tTab\x07Glocke\n\n\n", encoding="utf-8")
    assert setup_mac.changes_preview(tree) == ["v2.0.0", " TabGlocke"]


def test_the_repository_has_a_changes_file_for_the_first_release():
    lines = setup_mac.changes_preview(ROOT)
    assert lines and lines[0] == "v1.0.0" and len(lines) <= setup_mac.CHANGES_LINES


def test_install_and_update_pruefen_remember_the_look_for_updates(mac, tmp_path):
    """OWN-13: install (a source given), `kassensturz update` (above) and `update-pruefen` store last_update_check in
    setup.json; update-pruefen only on an installed Mac (setup.json exists)."""
    ctx = mac(ui=ScriptedUI({}))
    state: dict = {}
    setup_mac.record_source(ctx, state, {"source": "git", "tag": "v1.0.0"})
    assert state[setup_mac.LAST_UPDATE_CHECK]
    state = {}
    setup_mac.record_source(ctx, state, None)  # a later `kassensturz setup` looked at nothing new
    assert setup_mac.LAST_UPDATE_CHECK not in state
    parser = argparse.ArgumentParser()
    cli_setup.register(parser.add_subparsers(dest="command"))
    new = make_tree(tmp_path / "neu")
    args = parser.parse_args(["update-pruefen", str(new), "--installiert", str(make_tree(tmp_path / "alt"))])
    cli_setup.dispatch(args, ctx)
    assert not mac.paths.state_file.exists()  # not installed: nothing is written
    setup_mac.save_state(mac.paths, {"first_setup_done": "2026-01-01T10:00:00+00:00"})
    assert setup_mac.last_update_check(mac.home) == "2026-01-01T10:00:00+00:00"  # an older install counts its setup
    cli_setup.dispatch(args, ctx)
    stamp = setup_mac.load_state(mac.paths)[setup_mac.LAST_UPDATE_CHECK]
    assert stamp > "2026-01-01" and setup_mac.last_update_check(mac.home) == stamp


def _zprofile_block_function() -> str:
    text = _read("uninstall-mac.command")
    start = text.index("remove_zprofile_block() {")
    return text[start:text.index("\n}\n", start) + 3]


def _remove_block(home: Path, created: str = "") -> subprocess.CompletedProcess:
    script = "say() { printf '%s\\n' \"$*\"; }\nset -euo pipefail\n" + _zprofile_block_function() + \
        f"remove_zprofile_block {created or '0'}\n"
    return subprocess.run(["bash", "-c", script], env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("content", [
    "export EDITOR=vim\n# >>> kassensturz >>>\nexport PATH=\"$HOME/.local/bin:$PATH\"\nalias ll='ls -l'\n",  # no end
    "export EDITOR=vim\n# <<< kassensturz <<<\nalias ll='ls -l'\n# >>> kassensturz >>>\nexport X=1\n",  # end before start
    "# >>> kassensturz >>>\nexport A=1\n# >>> kassensturz >>>\nexport B=1\n# <<< kassensturz <<<\nalias ll='ls -l'\n",
])
def test_uninstall_never_deletes_shell_settings_without_a_complete_block(tmp_path, content):
    """RT3-04: without a complete block (start, then end) the uninstaller leaves ~/.zprofile as it is and says so."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".zprofile").write_text(content)
    done = _remove_block(home, created="1")
    assert done.returncode == 0, done.stderr
    assert (home / ".zprofile").read_text() == content  # every line kept
    assert "Entferne den Kassensturz-Block in ~/.zprofile selbst." in done.stdout


def test_uninstall_removes_a_complete_block_only(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    block = f"{setup_mac.ZPROFILE_BEGIN}\nexport PATH=\"$HOME/.local/bin:$PATH\"\n{setup_mac.ZPROFILE_END}\n"
    (home / ".zprofile").write_text("export EDITOR=vim\n" + block + "alias ll='ls -l'\n")
    done = _remove_block(home)
    assert done.returncode == 0 and done.stdout == ""
    assert (home / ".zprofile").read_text() == "export EDITOR=vim\nalias ll='ls -l'\n"
    # A file the setup created holds only the block: it goes away entirely; without markers nothing changes.
    (home / ".zprofile").write_text(block)
    assert _remove_block(home, created="1").returncode == 0 and not (home / ".zprofile").exists()
    (home / ".zprofile").write_text("export EDITOR=vim\n")
    assert _remove_block(home, created="1").stdout == ""
    assert (home / ".zprofile").read_text() == "export EDITOR=vim\n"
    assert _remove_block(tmp_path / "leer").returncode == 0  # no file at all
