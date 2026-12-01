"""Helpers for tests of a mac-mode server behind the network gate (not collected by pytest).

A mac-mode app answers only what `tailscale serve` forwards from a pinned device of the owner
(kassensturz/netgate.py), so a test client has to look exactly like that: a loopback peer, the pinned
host, `X-Forwarded-Proto: https`, one pinned `X-Forwarded-For` and the owner's `Tailscale-User-Login`.
The self-check (kassensturz/selfcheck.py) needs a real Mac; tests replace it with :class:`AllClear`.
"""

from __future__ import annotations

from typing import Optional

from fastapi.testclient import TestClient

HOST = "mbp-7f3a.tail1234.ts.net"
OWNER = "max@example.com"
IPHONE = {"stable_id": "nIPHONE1CNTRL", "name": "iPhone von Max", "ips": ["100.101.102.103", "fd7a:115c:a1e0::1"]}
IPAD = {"stable_id": "nIPAD22CNTRL", "name": "iPad", "ips": ["100.101.102.104"]}
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/18.1 Mobile/15E148 Safari/604.1")


class AllClear:
    """Stands in for the self-check service: nothing blocks (or exactly `blocked`), nothing is red."""

    def __init__(self, blocked: Optional[str] = None, red: Optional[list] = None):
        self.blocked_id = blocked
        self.red_items = red or []
        self.started = False

    def blocked(self) -> Optional[str]:
        return self.blocked_id

    def explain(self, reason: str) -> str:
        return f"Selbstprüfung: {reason}"

    def snapshot(self) -> list:
        return []

    def red(self) -> list:
        return list(self.red_items)

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        pass


def pins(devices=(IPHONE, IPAD), **extra) -> dict:
    record = {"host": HOST, "owner_login": OWNER, "self_ips": ["100.64.0.1"], "devices": list(devices)}
    record.update(extra)
    return record


def forwarded(device=IPHONE, *, login: Optional[str] = OWNER, address: Optional[str] = None) -> dict:
    headers = {"X-Forwarded-For": address or device["ips"][0], "X-Forwarded-Proto": "https", "User-Agent": IPHONE_UA}
    if login is not None:
        headers["Tailscale-User-Login"] = login
    return headers


def gate_client(app, device=IPHONE, *, login: Optional[str] = OWNER, address: Optional[str] = None,
                headers: Optional[dict] = None, **kwargs) -> TestClient:
    """A client that looks like `tailscale serve` forwarding a pinned device (TCP fallback, loopback peer)."""
    merged = forwarded(device, login=login, address=address)
    merged.update(headers or {})
    kwargs.setdefault("client", ("127.0.0.1", 50000))
    return TestClient(app, base_url=f"https://{HOST}", headers=merged, **kwargs)
