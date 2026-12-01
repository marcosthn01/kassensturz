"""Recorded tool outputs of a correctly set-up Mac, for the self-check and gate tests (not collected).

`perfect_mac()` returns the responses for :class:`kassensturz.macos.ScriptedRunner`; tests change single
entries to produce one failure at a time.
"""

from __future__ import annotations

import json
import os
import plistlib

from kassensturz import macos
from kassensturz.macos import reply

from .gate_helpers import HOST, IPAD, IPHONE, OWNER

TS = "/usr/local/bin/tailscale"
MAC = {"ID": "nMAC1CNTRL", "HostName": "mbp-7f3a", "DNSName": HOST + ".", "OS": "macOS", "UserID": 1,
       "TailscaleIPs": ["100.64.0.1", "fd7a:115c:a1e0::100"], "Online": True, "KeyExpiry": "2099-05-01T00:00:00Z"}


def node(device: dict, host_name: str, **extra) -> dict:
    data = {"ID": device["stable_id"], "HostName": host_name, "DNSName": f"{host_name.lower()}.tail1234.ts.net.",
            "OS": "iOS", "UserID": 1, "TailscaleIPs": list(device["ips"]), "Online": True}
    data.update(extra)
    return data


def status_json(peers: dict | None = None, self_node: dict | None = None, **extra) -> str:
    data = {
        "BackendState": "Running",
        "Self": self_node or MAC,
        "User": {"1": {"ID": 1, "LoginName": OWNER}, "2": {"ID": 2, "LoginName": "fremd@example.com"}},
        "Peer": peers if peers is not None else {"a": node(IPHONE, "iphone-von-max"), "b": node(IPAD, "ipad")},
        "CurrentTailnet": {"Name": OWNER, "MagicDNSSuffix": "tail1234.ts.net", "MagicDNSEnabled": True},
        "CertDomains": [HOST],
    }
    data.update(extra)
    return json.dumps(data)


def serve_json(target: str = "http://127.0.0.1:48484", **extra) -> str:
    data = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": target}}}}}
    data.update(extra)
    return json.dumps(data)


def whois(argv) -> macos.RunResult:
    ip = argv[-1]
    for device in (IPHONE, IPAD):
        if ip in device["ips"]:
            return reply(json.dumps({"Node": {"StableID": device["stable_id"], "Tags": None},
                                     "UserProfile": {"ID": 1, "LoginName": OWNER}}))
    return reply("", 1, "no match")


def lsof_line(pid: int, address: str = "127.0.0.1:48484", command: str = "python3.12") -> str:
    return f"p{pid}\nc{command}\nn{address}\n"


TM_DESTINATIONS = plistlib.dumps({"Destinations": [{"Kind": "Local", "MountPoint": "/Volumes/TM", "Name": "TM"}]}).decode()


def perfect_mac(pid: int | None = None, data_dir: str = "/Users/max/Kassensturz-Daten", agent_pid: int | None = None) -> dict:
    pid = os.getpid() if pid is None else pid
    uid = os.getuid() if hasattr(os, "getuid") else 501
    return {
        (macos.FDESETUP, "status"): "FileVault is On.\n",
        (TS, "status", "--json"): status_json(),
        (TS, "serve", "status", "--json"): serve_json(),
        (TS, "lock", "status", "--json"): json.dumps({"Enabled": True, "PublicKey": "tlpub:abc", "NodeKeySigned": True}),
        (TS, "whois", "--json"): whois,
        (macos.LSOF, "-nP", "-a"): lsof_line(pid),
        (macos.LSOF, "-nP", "-iTCP"): lsof_line(999999, "*:22", "sshd"),
        (macos.TMUTIL, "isexcluded"): f"[Excluded]    {data_dir}\n",
        (macos.TMUTIL, "destinationinfo"): TM_DESTINATIONS,
        (macos.DISKUTIL, "info"): plistlib.dumps({"FileVault": True}).decode(),
        (macos.SOCKETFILTERFW, "--getglobalstate"): "Firewall is enabled. (State = 1)\n",
        (macos.DEFAULTS, "read", "/Library/Preferences/com.apple.loginwindow", "autoLoginUser"):
            reply("", 1, "The domain/default pair of (/Library/Preferences/com.apple.loginwindow, autoLoginUser) does not exist"),
        (macos.DEFAULTS, "read", "/Library/Preferences/com.apple.loginwindow", "GuestEnabled"): "0\n",
        (macos.CSRUTIL, "status"): "System Integrity Protection status: enabled.\n",
        (macos.SYSADMINCTL, "-screenLock", "status"): reply("", 0, "2026-12-01 sysadminctl[1] screenLock delay is immediate\n"),
        (macos.DSCL, ".", "-list", "/Users", "UniqueID"): "_mbsetupuser 248\nmax 501\nnobody -2\nroot 0\n",
        (macos.PS, "-axo", "comm="): "/sbin/launchd\n/usr/libexec/logd\n",
        (macos.LAUNCHCTL, "print"): f"gui/{uid}/de.kassensturz.server = {{\n\tpid = {agent_pid or pid}\n}}\n",
    }


def tools(responses: dict) -> macos.Tools:
    return macos.Tools(runner=macos.ScriptedRunner(responses), exists=lambda _p: False, which=lambda _n: None, tailscale=TS)
