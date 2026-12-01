"""The network gate of the Mac installation (security-model §3.5). It runs before everything else.

A request is served only if all of these hold, otherwise 403 with an empty body:

1. it arrived on our Unix socket, or (TCP fallback) from a loopback peer;
2. ``Host`` is exactly the pinned host (no port, case-insensitive);
3. ``X-Forwarded-Proto`` is ``https``;
4. ``X-Forwarded-For`` holds exactly one address, and it belongs to a pinned device (or to the Mac's own
   addresses if the Mac is pinned);
5. there is no ``Tailscale-Funnel-Request`` header (any casing, ``_`` variants included);
6. ``Tailscale-User-Login`` (RFC 2047 decoded) is the pinned owner login. Only a request from the Mac's
   own addresses, when the owner pinned the Mac, may come without it (V1, see ``own_mac_address``).

Conditions 7 and 8 (a serve check younger than 2 minutes; not in blocked mode) are blocked-mode
reasons that the app answers with 503/423 and a German text (see ``AppState.blocked_reason``).

The only request answered for a direct local connection **without** forwarding headers is
``GET /api/health`` (the CLI and the installer use it); a request that carries any forwarding or
Tailscale header goes through the whole gate.

Conditions 2–6 are only as trustworthy as whatever connects: a process that can open the socket (the
owner's macOS user) or the loopback port (any local user in the TCP fallback) can write them. Then only
the app password protects (security-model §1.3). uvicorn runs with ``proxy_headers=False``; this module
reads the headers itself.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import time
from typing import Any, Callable, Optional

from . import tailnet

log = logging.getLogger("kassensturz.netgate")

HEALTH = "/api/health"
FUNNEL = "tailscale-funnel-request"
IDENTITY = "tailscale-user-login"
# Headers that only `tailscale serve` (or another proxy) sets. Any of them makes a request a forwarded one.
FORWARDING = ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-forwarded-port", "forwarded",
              "x-real-ip")


def _normalized(name: bytes) -> str:
    return name.decode("latin-1").strip().lower().replace("_", "-")


def _loopback(host: Any) -> bool:
    try:
        address = ipaddress.ip_address(str(host))
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


class Verdict:
    ALLOW = "allow"
    HEALTH = "health"  # bare local connection: only GET /api/health


def arrived_locally(scope: dict, transport: str, socket_path: Optional[str]) -> bool:
    """Condition 1: our Unix socket (uvicorn reports no client address and the socket path as the
    server), or a loopback TCP peer."""
    client = scope.get("client")
    if transport == "socket":
        server = scope.get("server")
        return (not client) and isinstance(server, (tuple, list)) and len(server) >= 1 and bool(socket_path) \
            and server[0] == socket_path
    if not client or not isinstance(client, (tuple, list)):
        return False
    return _loopback(client[0])


def check(scope: dict, pins: Optional[tailnet.Pins], transport: str, socket_path: Optional[str]) -> tuple[bool, str]:
    """(allowed, reason code). The reason is for the log only; the client gets an empty 403."""
    if not arrived_locally(scope, transport, socket_path):
        return False, "not_local"
    headers: dict[str, list[bytes]] = {}
    raw_names: list[bytes] = []
    for name, value in scope.get("headers") or []:
        raw_names.append(name)
        headers.setdefault(name.decode("latin-1").lower(), []).append(value)
    normalized = {_normalized(n) for n in raw_names}
    forwarded = any(n in FORWARDING or n.startswith("tailscale-") for n in normalized)
    if not forwarded:
        if scope.get("method") in ("GET", "HEAD") and scope.get("path") == HEALTH:
            return True, Verdict.HEALTH
        return False, "bare_local"
    if pins is None:
        return False, "not_set_up"
    # 5. Funnel: any casing, `_` variants included.
    if FUNNEL in normalized:
        return False, "funnel"
    # Identity and forwarding headers must be exactly the ones `tailscale serve` sets: an `_` variant is
    # something a client sent itself (serve strips and resets only the canonical names).
    for name in raw_names:
        text = name.decode("latin-1").lower()
        if "_" in text and (_normalized(name).startswith("tailscale-") or _normalized(name) in FORWARDING):
            return False, "header_variant"
    # 2. Host.
    host = headers.get("host") or []
    if len(host) != 1 or host[0].decode("latin-1").strip().lower() != pins.host:
        return False, "host"
    # 3. Proto.
    proto = headers.get("x-forwarded-proto") or []
    if len(proto) != 1 or proto[0].decode("latin-1").strip().lower() != "https":
        return False, "proto"
    # 4. Exactly one client address, of a pinned device.
    xff = headers.get("x-forwarded-for") or []
    if len(xff) != 1:
        return False, "xff"
    parts = [p.strip() for p in xff[0].decode("latin-1").split(",")]
    if len(parts) != 1 or not parts[0]:
        return False, "xff"
    device = pins.device_for(parts[0])
    if device is None:
        return False, "device"
    # 6. The owner's identity. An identity header that is present must always be the owner's.
    login = headers.get(IDENTITY) or []
    if len(login) > 1:
        return False, "identity"
    if login:
        if not tailnet.same_login(login[0].decode("utf-8", "replace"), pins.owner_login):
            return False, "identity"
    elif not own_mac_address(pins, parts[0]):
        return False, "identity"
    return True, Verdict.ALLOW


def own_mac_address(pins: tailnet.Pins, address: str) -> bool:
    """Security-model §6 V1: the only request that may lack `Tailscale-User-Login` is one from the Mac
    itself, and only when the owner pinned the Mac (`kassensturz geraete hinzufuegen`).

    Why this is safe: `tailscale serve` derives the identity from the source address. A source address of
    the Mac's own node can only come from software on this Mac, and Tailscale would name the Mac's owner for
    it (the node belongs to him) or nobody, so the header adds no information there. Every other device
    still needs the owner's identity; condition 4 (pinned devices only) is unchanged."""
    return bool(pins.mac_pinned) and tailnet._ip(address) in set(pins.self_ips)


class NetGate:
    """ASGI middleware. ``pins`` is called per request, so `kassensturz geraete entfernen` in the
    Terminal takes effect on the next request."""

    def __init__(self, app, *, pins: Callable[[], Optional[tailnet.Pins]], transport: str,
                 socket_path: Optional[os.PathLike | str] = None):
        self.app = app
        self.pins = pins
        self.transport = transport
        self.socket_path = os.fspath(socket_path) if socket_path else None
        self._logged: dict[str, float] = {}

    async def __call__(self, scope, receive, send):
        kind = scope.get("type")
        if kind == "lifespan":
            await self.app(scope, receive, send)
            return
        if kind != "http":
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        try:
            pins = self.pins()
        except Exception:  # noqa: BLE001 - an unreadable record refuses (fail closed)
            log.exception("Freigegebene Geräte ließen sich nicht lesen")
            pins = None
        allowed, reason = check(scope, pins, self.transport, self.socket_path)
        if allowed:
            await self.app(scope, receive, send)
            return
        self._log(reason)
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-length", b"0"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b""})

    def _log(self, reason: str) -> None:
        now = time.monotonic()
        if now - self._logged.get(reason, -1e9) >= 60:
            self._logged[reason] = now
            log.warning("Netzwerk-Schranke: Anfrage abgewiesen (%s)", reason)
