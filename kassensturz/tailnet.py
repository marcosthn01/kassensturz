"""The pinned Tailscale values and the checks against them (security-model §3.5).

`kassensturz setup` writes ``settings.tailnet`` from `tailscale status --json` (kassensturz/setup_mac.py):
``host``, ``owner_login``, ``owner_user_id``, ``self_stable_id``, ``self_ips``, ``devices`` (the owner's
devices that may open Kassensturz: ``{stable_id, name, ips}``), ``mac_pinned`` and, once published, the
transport (``transport``, ``serve_target``, ``socket``, ``port``). Only the Terminal changes them
(`kassensturz setup`, `kassensturz geraete`).

This module reads them strictly (anything malformed counts as "not set up", so the gate refuses), maps
a client address to a pinned device, decodes the identity header `tailscale serve` sets, and compares the
pins with what Tailscale reports now (the `devices` check, every 60 s). It runs no tool itself; the
callers pass the parsed output of :mod:`kassensturz.macos`.
"""

from __future__ import annotations

import email.header
import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import macos

SETTING = "tailnet"
HOST = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", re.ASCII)
STABLE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
LOGIN = re.compile(r"[^\s\x00-\x1f\x7f]{1,320}")
MAX_DEVICES = 32


@dataclass(frozen=True)
class Device:
    stable_id: str
    name: str
    ips: tuple  # ipaddress objects


@dataclass(frozen=True)
class Pins:
    host: str
    owner_login: str
    owner_user_id: Optional[int]
    self_stable_id: Optional[str]
    self_ips: tuple
    devices: tuple
    mac_pinned: bool
    transport: Optional[str] = None
    serve_target: Optional[str] = None
    socket: Optional[str] = None
    port: Optional[int] = None
    # Decisions recorded on the real devices (security-model §6). Both default to the strict behaviour.
    tailnet_lock_optional: bool = False  # V13: Tailnet Lock unavailable on the plan → warn instead of block
    self_identity_optional: bool = False  # V1: the Mac's own browser arrives without an identity header
    extra: dict = field(default_factory=dict, compare=False)

    def allowed_ips(self) -> set:
        ips = {ip for device in self.devices for ip in device.ips}
        if self.mac_pinned:
            ips |= set(self.self_ips)
        return ips

    def device_for(self, address: Any) -> Optional[Device]:
        """The pinned device an address belongs to; the Mac itself only when it is pinned."""
        ip = _ip(address)
        if ip is None:
            return None
        for device in self.devices:
            if ip in device.ips:
                return device
        if self.mac_pinned and ip in self.self_ips:
            return Device(self.self_stable_id or "self", "Mac", tuple(self.self_ips))
        return None


def _ip(value: Any) -> Optional[Any]:
    if isinstance(value, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        address = value
    else:
        try:
            address = ipaddress.ip_address(str(value).strip())
        except ValueError:
            return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address


def _ips(value: Any) -> Optional[tuple]:
    if not isinstance(value, list) or len(value) > 8:
        return None
    out = []
    for item in value:
        if not isinstance(item, str):
            return None
        ip = _ip(item)
        if ip is None:
            return None
        out.append(ip)
    return tuple(out)


def parse_pins(raw: Any) -> Optional[Pins]:
    """Strict: a malformed record is no record (the gate then refuses everything but local health)."""
    if not isinstance(raw, dict):
        return None
    host = raw.get("host")
    login = raw.get("owner_login")
    if not isinstance(host, str) or not HOST.fullmatch(host.strip().lower().rstrip(".")):
        return None
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        return None
    self_ips = _ips(raw.get("self_ips") or [])
    if self_ips is None:
        return None
    devices = []
    raw_devices = raw.get("devices") or []
    if not isinstance(raw_devices, list) or len(raw_devices) > MAX_DEVICES:
        return None
    for item in raw_devices:
        if not isinstance(item, dict):
            return None
        stable_id, ips = item.get("stable_id"), _ips(item.get("ips") or [])
        if not isinstance(stable_id, str) or not STABLE_ID.fullmatch(stable_id) or ips is None:
            return None
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        devices.append(Device(stable_id, name[:60], ips))
    user_id = raw.get("owner_user_id")
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        user_id = None
    self_id = raw.get("self_stable_id")
    self_id = self_id if isinstance(self_id, str) and STABLE_ID.fullmatch(self_id) else None
    transport = raw.get("transport") if raw.get("transport") in ("socket", "tcp") else None
    port = raw.get("port") if isinstance(raw.get("port"), int) and not isinstance(raw.get("port"), bool) else None
    return Pins(
        host=host.strip().lower().rstrip("."),
        owner_login=login,
        owner_user_id=user_id,
        self_stable_id=self_id,
        self_ips=self_ips,
        devices=tuple(devices),
        mac_pinned=raw.get("mac_pinned") is True,
        transport=transport,
        serve_target=raw.get("serve_target") if isinstance(raw.get("serve_target"), str) else None,
        socket=raw.get("socket") if isinstance(raw.get("socket"), str) else None,
        port=port,
        tailnet_lock_optional=raw.get("tailnet_lock_optional") is True,
        self_identity_optional=raw.get("self_identity_optional") is True,
    )


def load_pins(db) -> Optional[Pins]:
    return parse_pins(db.get_setting(SETTING))


# -- identity ------------------------------------------------------------------------------------


def decode_login(value: Optional[str]) -> Optional[str]:
    """`Tailscale-User-Login` as `tailscale serve` sets it: plain, or RFC 2047 Q-/B-encoded UTF-8 for
    non-ASCII logins. Anything odd (several encoded words mixed with text, control characters) → None."""
    if value is None:
        return None
    text = value.strip()
    if not text or len(text) > 1024:
        return None
    if text.startswith("=?"):
        try:
            parts = email.header.decode_header(text)
        except (ValueError, LookupError, UnicodeError):
            return None
        decoded = []
        for chunk, charset in parts:
            if isinstance(chunk, bytes):
                try:
                    decoded.append(chunk.decode(charset or "ascii"))
                except (LookupError, UnicodeDecodeError):
                    return None
            else:
                decoded.append(chunk)
        text = "".join(decoded).strip()
    return text if LOGIN.fullmatch(text) else None


def same_login(header_value: Optional[str], pinned: str) -> bool:
    login = decode_login(header_value)
    return login is not None and login.casefold() == pinned.casefold()


# -- serve target --------------------------------------------------------------------------------


def socket_bind_path(socket_path: os.PathLike | str) -> str:
    """Where the server binds its socket: the real folder plus the file name. uvicorn reports this exact
    string as the server address of every connection on it (netgate condition 1)."""
    path = os.fspath(socket_path)
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def socket_target(socket_path: os.PathLike | str) -> str:
    """The serve target for our socket, exactly as `kassensturz setup` publishes it."""
    return "unix:" + socket_bind_path(socket_path)


def tcp_target(port: int) -> str:
    return f"http://127.0.0.1:{int(port)}"


def serve_target(config) -> str:
    return socket_target(config.socket_file) if config.transport == "socket" else tcp_target(config.port)


# -- device check (every 60 s) ------------------------------------------------------------------


@dataclass(frozen=True)
class DeviceReport:
    problems: tuple  # each blocks until `kassensturz geraete` or `kassensturz setup`
    new_nodes: tuple  # unpinned devices of the owner (warn)
    setup_needed: bool  # host or owner changed: `kassensturz setup`


def device_report(pins: Pins, status: macos.TailnetStatus) -> DeviceReport:
    """Each pinned StableID must still hold its pinned IPs, no pinned IP may belong to another node,
    and the pinned devices must still be the owner's own. Host or login changes need a new setup."""
    problems: list = []
    setup_needed = False
    if pins.host != status.host:
        problems.append(f"Dein Mac heißt in Tailscale jetzt {status.host} (eingerichtet war {pins.host}). "
                        "Am Mac: kassensturz setup")
        setup_needed = True
    if pins.owner_login.casefold() != status.owner_login.casefold():
        problems.append(f"Tailscale ist mit einem anderen Konto angemeldet ({status.owner_login}). Am Mac: kassensturz setup")
        setup_needed = True
    if pins.self_stable_id and pins.self_stable_id != status.self_node.stable_id:
        problems.append("Dieser Mac ist in Tailscale ein neues Gerät. Am Mac: kassensturz setup")
        setup_needed = True
    owner_of_ip: dict = {}
    for node in (status.self_node, *status.peers):
        for ip in node.ips:
            parsed = _ip(ip)
            if parsed is not None:
                owner_of_ip[parsed] = node
    pinned_ids = set()
    for device in pins.devices:
        pinned_ids.add(device.stable_id)
        node = status.by_stable_id(device.stable_id)
        label = device.name or device.stable_id
        if node is None:
            problems.append(f"Das freigegebene Gerät „{label}“ gibt es in Tailscale nicht mehr. Am Mac: kassensturz geraete")
            continue
        now_ips = {_ip(ip) for ip in node.ips}
        if not set(device.ips) <= now_ips:
            problems.append(f"„{label}“ hat neue Tailscale-Adressen. Am Mac: kassensturz geraete")
        if node.user_id != status.owner_user_id or node.tagged or node.shared:
            problems.append(f"„{label}“ gehört nicht mehr zu deinem Tailscale-Konto. Am Mac: kassensturz geraete")
        for ip in device.ips:
            other = owner_of_ip.get(ip)
            if other is not None and other.stable_id != device.stable_id:
                problems.append(f"Eine Adresse von „{label}“ gehört jetzt dem Gerät „{other.name}“. Am Mac: kassensturz geraete")
    if pins.mac_pinned:
        now_self = {_ip(ip) for ip in status.self_node.ips}
        if not set(pins.self_ips) <= now_self:
            problems.append("Dieser Mac hat neue Tailscale-Adressen. Am Mac: kassensturz geraete")
    new_nodes = tuple(n for n in status.owner_nodes(include_self=False) if n.stable_id not in pinned_ids)
    return DeviceReport(tuple(dict.fromkeys(problems)), new_nodes, setup_needed)


# -- tailscale whois -----------------------------------------------------------------------------


@dataclass(frozen=True)
class WhoIs:
    stable_id: str
    login: str
    user_id: Optional[int]
    tagged: bool


def parse_whois(text: str) -> Optional[WhoIs]:
    """`tailscale whois --json <ip>` → the node and user behind an address, or None when unreadable."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    node, user = data.get("Node"), data.get("UserProfile")
    if not isinstance(node, dict) or not isinstance(user, dict):
        return None
    stable_id = node.get("StableID")
    login = user.get("LoginName")
    if not isinstance(stable_id, str) or not STABLE_ID.fullmatch(stable_id) or not isinstance(login, str) or not login:
        return None
    user_id = user.get("ID")
    return WhoIs(stable_id, login, user_id if isinstance(user_id, int) and not isinstance(user_id, bool) else None,
                 bool(node.get("Tags")))


def whois_problems(tools: macos.Tools, pins: Pins) -> Optional[list]:
    """For every pinned address: `tailscale whois` must name the pinned device of the owner.
    Returns problem texts, or None when whois could not be asked (the status check still applies)."""
    cli = tools.find_tailscale()
    if not cli:
        return None
    problems: list = []
    for device in pins.devices:
        for ip in device.ips:
            result = tools.run([cli, "whois", "--json", str(ip)])
            if not result.ok:
                return None
            who = parse_whois(result.stdout)
            if who is None:
                return None
            label = device.name or device.stable_id
            if who.stable_id != device.stable_id:
                problems.append(f"Die Adresse {ip} von „{label}“ gehört laut Tailscale einem anderen Gerät.")
            elif who.login.casefold() != pins.owner_login.casefold() or who.tagged:
                problems.append(f"„{label}“ gehört laut Tailscale nicht mehr dir.")
    return problems
