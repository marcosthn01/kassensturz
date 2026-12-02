"""Every call to a macOS or Tailscale command line tool, in one place.

Rules (build plan §1.2, security model §4.7):
- every tool is called by its absolute path, with a timeout (10 s unless a step needs longer) and a
  small fixed environment, never through a shell;
- stdin is closed unless a step is explicitly interactive, so no tool can sit waiting for input;
- every parser is defensive: output it does not recognise becomes the state ``unknown`` with a German
  explanation a non-expert understands. ``unknown`` is never treated as ``ok`` by a caller.

Nothing here can run on Linux. Tests feed recorded outputs through :class:`ScriptedRunner`; the
self-check (``kassensturz/selfcheck.py``) can use the same parsers and runner.
"""

from __future__ import annotations

import ipaddress
import json
import os
import plistlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union
from urllib.parse import urlsplit

DEFAULT_TIMEOUT = 10.0

FDESETUP = "/usr/bin/fdesetup"
SECURITY = "/usr/bin/security"
LAUNCHCTL = "/bin/launchctl"
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PMSET = "/usr/bin/pmset"
TMUTIL = "/usr/bin/tmutil"
LSOF = "/usr/sbin/lsof"
PS = "/bin/ps"
DISKUTIL = "/usr/sbin/diskutil"
DSCL = "/usr/bin/dscl"
DEFAULTS = "/usr/bin/defaults"
CSRUTIL = "/usr/bin/csrutil"
SOCKETFILTERFW = "/usr/libexec/ApplicationFirewall/socketfilterfw"
SYSADMINCTL = "/usr/sbin/sysadminctl"
SW_VERS = "/usr/bin/sw_vers"
SUDO = "/usr/bin/sudo"
CURL = "/usr/bin/curl"
GIT = "/usr/bin/git"
XCODE_SELECT = "/usr/bin/xcode-select"
OSASCRIPT = "/usr/bin/osascript"

# Only the app from tailscale.com/download (docs/mac-einrichtung.md step 2): its CLI is the app binary. A command-line
# install (Homebrew's tailscaled) talks over a Unix socket the sandbox profile does not allow (security model §3.22).
TAILSCALE_APP = "/Applications/Tailscale.app"
TAILSCALE_CANDIDATES = (
    TAILSCALE_APP + "/Contents/MacOS/Tailscale",
)
TAILSCALE_NOT_RUNNING = ("Tailscale läuft nicht. Öffne die App Tailscale (Programme → Tailscale), erlaube die "
                         "Systemerweiterung, falls macOS fragt, und melde dich an.")
# What the CLI says when it cannot reach the Tailscale app or daemon on this Mac.
TAILSCALE_UNREACHABLE = re.compile(
    r"failed to connect|is Tailscale running|connection refused|no such file or directory|dial unix|"
    r"cannot connect|not running", re.I)
DOCKER_CANDIDATES = (
    "/usr/local/bin/docker",
    "/opt/homebrew/bin/docker",
    "/Applications/Docker.app/Contents/Resources/bin/docker",
)

KEYCHAIN_SERVICE = "Kassensturz Tresor"  # security model §3.10
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
MAX_OUTPUT = 4 * 1024 * 1024  # longer output is cut; the parsers then usually see garbage → unknown


# ---------------------------------------------------------------------------------------------
# Running tools
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunResult:
    argv: tuple
    returncode: Optional[int]
    stdout: str = ""
    stderr: str = ""
    error: Optional[str] = None  # None | "missing" | "timeout" | "failed"

    @property
    def ok(self) -> bool:
        return self.error is None and self.returncode == 0

    @property
    def tool(self) -> str:
        return os.path.basename(self.argv[0]) if self.argv else "?"


def base_env(extra: Optional[Mapping[str, str]] = None) -> dict:
    """A small environment: no DYLD_*, no PYTHON*, no GIT_* from the owner's shell."""
    env = {"PATH": SAFE_PATH, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}
    for key in ("HOME", "USER", "LOGNAME", "TMPDIR", "TERM", "SSH_AUTH_SOCK"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


class Runner:
    """Runs a tool by absolute path. Never raises for tool failures; the result says what happened."""

    def run(
        self,
        argv: Sequence[Union[str, os.PathLike]],
        *,
        timeout: float = DEFAULT_TIMEOUT,
        input_text: Optional[str] = None,
        interactive: bool = False,
        cwd: Optional[Union[str, os.PathLike]] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> RunResult:
        args = tuple(os.fspath(a) for a in argv)
        if not args or not os.path.isabs(args[0]):
            raise ValueError("Werkzeuge werden nur mit absolutem Pfad aufgerufen")
        if not os.path.exists(args[0]):
            return RunResult(args, None, error="missing")
        environment = base_env(env)
        try:
            if interactive:
                # The owner sees and answers the tool directly (sudo, git asking for a login).
                proc = subprocess.run(args, timeout=timeout, cwd=cwd, env=environment, check=False)
                return RunResult(args, proc.returncode)
            proc = subprocess.run(
                args,
                input=input_text,
                stdin=None if input_text is not None else subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                cwd=cwd,
                env=environment,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return RunResult(args, None, error="timeout")
        except OSError as exc:
            return RunResult(args, None, stderr=str(exc), error="failed")
        return RunResult(args, proc.returncode, proc.stdout[:MAX_OUTPUT], proc.stderr[:MAX_OUTPUT])


Reply = Union[RunResult, str, Callable[..., RunResult]]


def reply(stdout: str = "", returncode: Optional[int] = 0, stderr: str = "", error: Optional[str] = None) -> RunResult:
    """A recorded tool answer for :class:`ScriptedRunner`."""
    return RunResult((), returncode, stdout, stderr, error)


class ScriptedRunner(Runner):
    """Answers with recorded outputs, matched by the longest argv prefix. For tests and dry runs.

    ``responses`` maps an argv prefix (tuple of strings) to a :func:`reply`, a plain stdout string,
    a list of replies (used one after the other, the last one repeats) or a callable taking the argv.
    Unmatched calls answer ``default`` (a missing tool unless given). Every call is recorded.
    """

    def __init__(self, responses: Optional[Mapping[tuple, Any]] = None, default: Optional[RunResult] = None):
        self.responses = {tuple(k): v for k, v in (responses or {}).items()}
        self.default = default if default is not None else reply(returncode=None, error="missing")
        self.calls: list[tuple] = []
        self.call_options: list[dict] = []
        self._used: dict[tuple, int] = {}

    def run(self, argv, *, timeout=DEFAULT_TIMEOUT, input_text=None, interactive=False, cwd=None, env=None):
        args = tuple(os.fspath(a) for a in argv)
        self.calls.append(args)
        self.call_options.append({"timeout": timeout, "input_text": input_text, "interactive": interactive,
                                  "cwd": cwd, "env": dict(env or {})})
        best = None
        for prefix in self.responses:
            if args[: len(prefix)] == prefix and (best is None or len(prefix) > len(best)):
                best = prefix
        value = self.responses[best] if best is not None else self.default
        if isinstance(value, list):
            index = self._used.get(best, 0)
            self._used[best] = index + 1
            value = value[min(index, len(value) - 1)]
        if callable(value) and not isinstance(value, RunResult):
            value = value(args)
        if isinstance(value, str):
            value = reply(value)
        return RunResult(args, value.returncode, value.stdout, value.stderr, value.error)

    def called(self, *prefix: str) -> bool:
        return any(call[: len(prefix)] == tuple(prefix) for call in self.calls)


# ---------------------------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Probe:
    """One fact about the Mac. ``state`` depends on the probe ("on", "off", "unknown", ...);
    ``detail`` is a German sentence for the owner; ``data`` holds parsed values."""

    state: str
    detail: str
    data: Any = None

    @property
    def unknown(self) -> bool:
        return self.state == "unknown"


GARBLED = (
    "Die Antwort von „{tool}“ sieht anders aus als erwartet – vielleicht hat ein Update von macOS "
    "oder Tailscale das Format geändert. Sicherheitshalber gilt das Ergebnis als unbekannt."
)


def unknown_from(result: RunResult, what: str) -> Probe:
    """A German explanation why ``what`` could not be determined."""
    tool = result.tool
    if result.error == "missing":
        text = f"{what}: das Programm „{tool}“ fehlt auf diesem Mac, deshalb lässt es sich nicht prüfen."
    elif result.error == "timeout":
        text = f"{what}: „{tool}“ hat nicht rechtzeitig geantwortet. Später noch einmal versuchen."
    elif result.error:
        text = f"{what}: „{tool}“ ließ sich nicht starten."
    elif result.returncode not in (0, None):
        text = f"{what}: „{tool}“ hat mit einem Fehler geantwortet (Code {result.returncode})."
    else:
        text = f"{what}: " + GARBLED.format(tool=tool)
    return Probe("unknown", text)


def garbled(tool: str, what: str) -> Probe:
    return Probe("unknown", f"{what}: " + GARBLED.format(tool=tool))


# ---------------------------------------------------------------------------------------------
# Parsers (pure functions, tested with recorded outputs)
# ---------------------------------------------------------------------------------------------


def parse_fdesetup_status(text: str) -> Probe:
    """`fdesetup status`. Only an explicit "FileVault is On." counts (security model §3.9)."""
    lines = [line.strip() for line in (text or "").strip().splitlines() if line.strip()]
    if not lines:
        return garbled("fdesetup", "FileVault")
    if lines[0] == "FileVault is On.":
        if any(line.startswith("Decryption in progress") for line in lines):
            return Probe("off", "FileVault wird gerade ausgeschaltet. Kassensturz zeigt ohne FileVault keine Daten.")
        return Probe("on", "FileVault ist an.")
    if lines[0] == "FileVault is Off.":
        if any(line.startswith("Encryption in progress") for line in lines):
            return Probe("off", "FileVault wird gerade eingeschaltet. Warte, bis die Verschlüsselung fertig ist.")
        return Probe("off", "FileVault ist aus. Schalte es ein: Systemeinstellungen → Datenschutz & Sicherheit → FileVault.")
    return garbled("fdesetup", "FileVault")


@dataclass(frozen=True)
class Node:
    stable_id: str
    name: str  # first label of the MagicDNS name, e.g. "iphone-15"
    host_name: str
    dns_name: str
    os: str
    user_id: Optional[int]
    ips: tuple
    online: Optional[bool] = None
    is_self: bool = False
    key_expiry: Optional[str] = None
    tagged: bool = False
    shared: bool = False

    def label(self) -> str:
        bits = [self.host_name or self.name]
        if self.os:
            bits.append(f"({self.os})")
        return " ".join(bits)


@dataclass(frozen=True)
class TailnetStatus:
    backend_state: str
    self_node: Node
    host: str
    owner_login: str
    owner_user_id: Optional[int]
    magic_dns: Optional[bool]
    cert_domains: tuple
    peers: tuple
    tailnet_name: str = ""

    def owner_nodes(self, include_self: bool = True) -> list:
        nodes = [self.self_node] if include_self else []
        nodes += [p for p in self.peers if p.user_id == self.owner_user_id and not p.tagged and not p.shared]
        return nodes

    def foreign_nodes(self) -> list:
        return [p for p in self.peers if p.user_id != self.owner_user_id or p.tagged or p.shared]

    def by_stable_id(self, stable_id: str) -> Optional[Node]:
        for node in (self.self_node, *self.peers):
            if node.stable_id == stable_id:
                return node
        return None


_STABLE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _clean_ips(value: Any) -> Optional[tuple]:
    if value is None:
        return ()
    if not isinstance(value, list):
        return None
    out = []
    for item in value:
        if not isinstance(item, str):
            return None
        try:
            out.append(str(ipaddress.ip_address(item)))
        except ValueError:
            return None
    return tuple(out)


def _node(raw: Any, is_self: bool) -> Optional[Node]:
    if not isinstance(raw, dict):
        return None
    stable_id = raw.get("ID", raw.get("StableID"))
    dns_name = raw.get("DNSName", "")
    host_name = raw.get("HostName", "")
    os_name = raw.get("OS", "")
    user_id = raw.get("UserID")
    ips = _clean_ips(raw.get("TailscaleIPs"))
    if not isinstance(stable_id, str) or not _STABLE_ID.fullmatch(stable_id):
        return None
    if not isinstance(dns_name, str) or not isinstance(host_name, str) or not isinstance(os_name, str):
        return None
    if user_id is not None and (not isinstance(user_id, int) or isinstance(user_id, bool)):
        return None
    if ips is None:
        return None
    dns_clean = dns_name.rstrip(".").lower()
    name = dns_clean.split(".")[0] if dns_clean else host_name.lower()
    online = raw.get("Online")
    expiry = raw.get("KeyExpiry")
    return Node(
        stable_id=stable_id,
        name=name,
        host_name=host_name,
        dns_name=dns_clean,
        os=os_name,
        user_id=user_id,
        ips=ips,
        online=online if isinstance(online, bool) else None,
        is_self=is_self,
        key_expiry=expiry if isinstance(expiry, str) else None,
        tagged=bool(raw.get("Tags")),
        shared=bool(raw.get("ShareeNode")),
    )


def parse_tailscale_status(text: str) -> Probe:
    """`tailscale status --json`. States: running (data = TailnetStatus), stopped, unknown."""
    what = "Tailscale"
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return garbled("tailscale", what)
    if not isinstance(data, dict) or not isinstance(data.get("BackendState"), str):
        return garbled("tailscale", what)
    state = data["BackendState"]
    if state != "Running":
        hints = {
            "NeedsLogin": "Tailscale ist nicht angemeldet. Öffne Tailscale und melde dich mit deinem Konto an.",
            "Stopped": "Tailscale ist ausgeschaltet. Klicke oben in der Menüleiste auf Tailscale → Connect.",
            "NeedsMachineAuth": "Dieser Mac wartet auf Freigabe in der Tailscale-Verwaltung (login.tailscale.com).",
        }
        return Probe("stopped", hints.get(state, f"Tailscale läuft nicht (Zustand „{state}“)."), state)
    self_node = _node(data.get("Self"), True)
    if self_node is None or not self_node.dns_name:
        return garbled("tailscale", what)
    users = data.get("User") or {}
    if not isinstance(users, dict):
        return garbled("tailscale", what)
    owner = users.get(str(self_node.user_id))
    login = owner.get("LoginName") if isinstance(owner, dict) else None
    if not isinstance(login, str) or not login:
        return garbled("tailscale", what)
    raw_peers = data.get("Peer") or {}
    if not isinstance(raw_peers, dict):
        return garbled("tailscale", what)
    peers = []
    for raw in raw_peers.values():
        node = _node(raw, False)
        if node is None:
            return garbled("tailscale", what)
        peers.append(node)
    tailnet = data.get("CurrentTailnet") if isinstance(data.get("CurrentTailnet"), dict) else {}
    magic = tailnet.get("MagicDNSEnabled")
    certs = data.get("CertDomains") or []
    if not isinstance(certs, list) or not all(isinstance(c, str) for c in certs):
        return garbled("tailscale", what)
    status = TailnetStatus(
        backend_state=state,
        self_node=self_node,
        host=self_node.dns_name,
        owner_login=login,
        owner_user_id=self_node.user_id,
        magic_dns=magic if isinstance(magic, bool) else None,
        cert_domains=tuple(c.rstrip(".").lower() for c in certs),
        peers=tuple(sorted(peers, key=lambda n: n.name)),
        tailnet_name=tailnet.get("Name", "") if isinstance(tailnet.get("Name", ""), str) else "",
    )
    return Probe("running", "Tailscale läuft.", status)


def tailnet_problems(status: TailnetStatus) -> list:
    """What must be fixed in the Tailscale settings before Kassensturz can be published (§4.2)."""
    problems = []
    if status.magic_dns is False:
        problems.append("MagicDNS ist aus. In login.tailscale.com → DNS: MagicDNS einschalten.")
    if status.host not in status.cert_domains:
        problems.append("HTTPS-Zertifikate sind aus. In login.tailscale.com → DNS: „HTTPS Certificates“ einschalten.")
    return problems


def host_name_hint(host: str) -> Optional[str]:
    """The Mac's name appears in public certificate logs (T9); warn about telling names."""
    label = host.split(".")[0].lower()
    if "kassensturz" in label:
        return ("Der Name deines Macs enthält „kassensturz“. Er steht in öffentlichen Zertifikatslisten. "
                "Benenne den Mac in login.tailscale.com neutral um (z. B. mbp-7f3a), am besten bevor HTTPS an ist.")
    if "-von-" in label or re.search(r"s-(macbook|imac|mac-mini|mac)", label):
        return ("Der Name deines Macs verrät vielleicht deinen Namen. Er steht in öffentlichen Zertifikatslisten. "
                "Ein neutraler Name (z. B. mbp-7f3a) ist besser – umbenennen in login.tailscale.com.")
    return None


# -- tailscale serve -----------------------------------------------------------------------------

SERVE_PORT = 443
KNOWN_SERVE_KEYS = {"TCP", "Web", "AllowFunnel", "Foreground", "Services", "ETag"}
SERVE_MISSING = "Die Freigabe für Kassensturz fehlt in Tailscale."
SERVE_UNREADABLE = "Die Tailscale-Freigaben ließen sich nicht lesen."


@dataclass(frozen=True)
class ServeVerdict:
    ok: bool
    problems: tuple
    ours: bool  # our handler is present exactly as expected


_LOOPBACK_NAMES = {"localhost", "::1", "0.0.0.0", "::", ""}


def _targets_us(proxy: str, target: str, port: int, socket_path: Optional[str]) -> bool:
    """Does a serve or TCP target reach Kassensturz (our socket or our loopback port)?"""
    value = (proxy or "").strip().rstrip("/")
    if not value:
        return False
    if value.lower() == target.rstrip("/").lower():
        return True
    if value.lower().startswith("unix:"):
        return bool(socket_path) and os.path.normpath(value[5:]) == os.path.normpath(socket_path or "")
    if value.isdigit():
        return int(value) == port  # tailscale expands a bare port to http://127.0.0.1:<port>
    parsed = urlsplit(value if "://" in value else f"tcp://{value}")
    try:
        target_port = parsed.port
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return target_port == port and (host in _LOOPBACK_NAMES or host.startswith("127."))


def evaluate_serve_config(
    config: Any, host: str, target: str, port: int = 48484, socket_path: Optional[str] = None
) -> ServeVerdict:
    """The serve check of security model §3.5 on a parsed `tailscale serve status --json`.

    OK only when there is exactly one web handler, ``<host>:443`` path ``/`` → ``target``, nothing else
    on our host, no TCP or TLS-terminated TCP handler anywhere, nothing else pointing at our socket or
    port and no Funnel. Unknown keys with content make the result not OK (fail closed).
    """
    problems: list = []
    host = host.rstrip(".").lower()
    ours = False
    if not isinstance(config, dict):
        return ServeVerdict(False, (SERVE_UNREADABLE,), False)

    configs = [("", config)]
    foreground = config.get("Foreground") or {}
    if not isinstance(foreground, dict):
        return ServeVerdict(False, (SERVE_UNREADABLE,), False)
    configs += [(f" (Vordergrund {k})", v) for k, v in foreground.items()]
    services = config.get("Services") or {}
    if not isinstance(services, dict):
        return ServeVerdict(False, (SERVE_UNREADABLE,), False)
    configs += [(f" (Dienst {k})", v) for k, v in services.items()]

    for where, cfg in configs:
        if not isinstance(cfg, dict):
            problems.append(SERVE_UNREADABLE)
            continue
        for key, value in cfg.items():
            if key not in KNOWN_SERVE_KEYS and value not in (None, {}, [], "", False):
                problems.append(f"Unbekannter Eintrag „{key}“ in den Tailscale-Freigaben{where} – kann nicht geprüft werden.")
        tcp = cfg.get("TCP") or {}
        if not isinstance(tcp, dict):
            problems.append(SERVE_UNREADABLE)
            tcp = {}
        for tcp_port, entry in tcp.items():
            if not isinstance(entry, dict):
                problems.append(SERVE_UNREADABLE)
                continue
            if entry.get("TCPForward") or entry.get("TerminateTLS"):
                problems.append(f"Eine TCP-Weiterleitung auf Port {tcp_port}{where} ist eingerichtet. Die muss weg.")
            elif entry.get("HTTP"):
                problems.append(f"Eine unverschlüsselte Freigabe (HTTP) auf Port {tcp_port}{where} ist eingerichtet.")
            elif entry.get("HTTPS") and str(tcp_port) != str(SERVE_PORT) and not where.startswith(" (Dienst"):
                problems.append(f"Eine zusätzliche Freigabe auf Port {tcp_port}{where} ist eingerichtet.")
            extra = set(entry) - {"HTTPS", "HTTP", "TCPForward", "TerminateTLS", "ProxyProtocol"}
            if any(entry[k] not in (None, False, "", 0) for k in extra):
                problems.append(f"Unbekannte Einstellung an Port {tcp_port}{where} – kann nicht geprüft werden.")
        web = cfg.get("Web") or {}
        if not isinstance(web, dict):
            problems.append(SERVE_UNREADABLE)
            web = {}
        for hostport, entry in web.items():
            if not isinstance(hostport, str) or not isinstance(entry, dict):
                problems.append(SERVE_UNREADABLE)
                continue
            web_host, _, web_port = hostport.rpartition(":")
            handlers = entry.get("Handlers") or {}
            if not isinstance(handlers, dict):
                problems.append(SERVE_UNREADABLE)
                continue
            on_our_host = web_host.rstrip(".").lower() == host
            for path, handler in handlers.items():
                if not isinstance(handler, dict):
                    problems.append(SERVE_UNREADABLE)
                    continue
                proxy = handler.get("Proxy") if isinstance(handler.get("Proxy"), str) else ""
                kinds = {k for k, v in handler.items() if v not in (None, "", False)}
                is_ours = (
                    on_our_host and web_port == str(SERVE_PORT) and path == "/" and kinds == {"Proxy"}
                    and proxy.rstrip("/") == target.rstrip("/") and not where
                )
                if is_ours:
                    ours = True
                    continue
                if on_our_host:
                    problems.append(
                        f"Auf der Adresse deines Macs ist noch etwas anderes freigegeben ({web_host}:{web_port}{path}{where})."
                    )
                elif _targets_us(proxy, target, port, socket_path):
                    problems.append(f"Eine weitere Freigabe ({hostport}{path}{where}) zeigt auf Kassensturz.")
    funnel = config.get("AllowFunnel") or {}
    if not isinstance(funnel, dict):
        problems.append(SERVE_UNREADABLE)
    elif any(bool(v) for v in funnel.values()):
        problems.append("Tailscale Funnel ist eingeschaltet – damit wäre Kassensturz aus dem Internet erreichbar.")
    for _, cfg in configs[1:]:
        if isinstance(cfg, dict) and isinstance(cfg.get("AllowFunnel"), dict) and any(cfg["AllowFunnel"].values()):
            problems.append("Tailscale Funnel ist eingeschaltet – damit wäre Kassensturz aus dem Internet erreichbar.")
    if not ours:
        problems.append(SERVE_MISSING)
    unique = tuple(dict.fromkeys(problems))
    return ServeVerdict(ok=ours and not unique, problems=unique, ours=ours)


def parse_serve_status(text: str, host: str, target: str, port: int = 48484, socket_path: Optional[str] = None) -> Probe:
    """`tailscale serve status --json` → state ok / fail / unknown (data = ServeVerdict or raw dict)."""
    try:
        config = json.loads(text) if (text or "").strip() else None
    except ValueError:
        return garbled("tailscale serve", "Tailscale-Freigaben")
    if config is None or not isinstance(config, dict):
        return garbled("tailscale serve", "Tailscale-Freigaben")
    verdict = evaluate_serve_config(config, host, target, port, socket_path)
    if any(p == SERVE_UNREADABLE or "kann nicht geprüft werden" in p for p in verdict.problems):
        return Probe("unknown", " ".join(verdict.problems), verdict)
    if verdict.ok:
        return Probe("ok", "Kassensturz ist über Tailscale freigegeben, sonst nichts.", verdict)
    return Probe("fail", " ".join(verdict.problems), verdict)


def parse_lock_status(text: str) -> Probe:
    """`tailscale lock status --json` or the plain text form. States: on, off, locked_out, unknown."""
    stripped = (text or "").strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            return garbled("tailscale lock", "Tailnet Lock")
        enabled = data.get("Enabled") if isinstance(data, dict) else None
        if not isinstance(enabled, bool):
            return garbled("tailscale lock", "Tailnet Lock")
        key = data.get("PublicKey") if isinstance(data.get("PublicKey"), str) else None
        if enabled and data.get("NodeKeySigned") is False:
            return Probe("locked_out", "Tailnet Lock ist an, aber dieser Mac ist noch nicht signiert.", key)
        return Probe("on" if enabled else "off", _lock_detail(enabled), key)
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if not lines:
        return garbled("tailscale lock", "Tailnet Lock")
    key_match = re.search(r"tailnet-lock key:\s*(tlpub:[0-9a-f]+)", stripped)
    key = key_match.group(1) if key_match else None
    if lines[0] == "Tailnet lock is ENABLED.":
        if "LOCKED OUT" in stripped:
            return Probe("locked_out", "Tailnet Lock ist an, aber dieser Mac ist noch nicht signiert.", key)
        return Probe("on", _lock_detail(True), key)
    if lines[0] == "Tailnet lock is NOT enabled.":
        return Probe("off", _lock_detail(False), key)
    return garbled("tailscale lock", "Tailnet Lock")


def _lock_detail(enabled: bool) -> str:
    return "Tailnet Lock ist an." if enabled else (
        "Tailnet Lock ist aus. Ohne Tailnet Lock zeigt Kassensturz keine Daten (Anleitung: tailscale.com/kb/1226)."
    )


def parse_isexcluded(text: str) -> Probe:
    """`tmutil isexcluded <path>` → excluded / included / unknown."""
    first = (text or "").strip().splitlines()[:1]
    if first and first[0].startswith("[Excluded]"):
        return Probe("excluded", "Der Datenordner ist von Time Machine ausgenommen.")
    if first and first[0].startswith("[Included]"):
        return Probe("included", "Der Datenordner landet in Time-Machine-Sicherungen.")
    return garbled("tmutil", "Time-Machine-Ausnahme")


def parse_tm_destinations(text: str) -> Probe:
    """`tmutil destinationinfo -X` → none / some (data = list of dicts) / unknown."""
    if "No destinations configured" in (text or ""):
        return Probe("none", "Time Machine ist nicht eingerichtet.", [])
    try:
        data = plistlib.loads((text or "").encode("utf-8"))
    except Exception:  # noqa: BLE001 - any parse problem is "unknown"
        return garbled("tmutil", "Time Machine")
    dests = data.get("Destinations") if isinstance(data, dict) else None
    if not isinstance(dests, list) or not all(isinstance(d, dict) for d in dests):
        return garbled("tmutil", "Time Machine")
    if not dests:
        return Probe("none", "Time Machine ist nicht eingerichtet.", [])
    return Probe("some", f"{len(dests)} Time-Machine-Ziel(e).", dests)


def parse_diskutil_encryption(text: str) -> Probe:
    """`diskutil info -plist <mount>` → encrypted / unencrypted / unknown."""
    try:
        data = plistlib.loads((text or "").encode("utf-8"))
    except Exception:  # noqa: BLE001
        return garbled("diskutil", "Verschlüsselung der Backup-Platte")
    if not isinstance(data, dict):
        return garbled("diskutil", "Verschlüsselung der Backup-Platte")
    flags = [data.get(k) for k in ("FileVault", "Encryption") if isinstance(data.get(k), bool)]
    if any(flags):
        return Probe("encrypted", "Die Time-Machine-Platte ist verschlüsselt.")
    if flags and not any(flags):
        return Probe("unencrypted", "Die Time-Machine-Platte ist NICHT verschlüsselt.")
    return garbled("diskutil", "Verschlüsselung der Backup-Platte")


@dataclass(frozen=True)
class Listener:
    pid: int
    command: str
    address: str

    @property
    def port(self) -> Optional[int]:
        match = re.search(r":(\d+)$", self.address)
        return int(match.group(1)) if match else None


def parse_lsof_listeners(text: str) -> Optional[list]:
    """`lsof -nP -iTCP -sTCP:LISTEN -F pcn` field output → listeners, or None when garbled."""
    listeners: list = []
    pid: Optional[int] = None
    command = ""
    for line in (text or "").splitlines():
        if not line:
            continue
        tag, value = line[0], line[1:]
        if tag == "p":
            if not value.isdigit():
                return None
            pid, command = int(value), ""
        elif tag == "c":
            command = value
        elif tag == "n":
            if pid is None:
                return None
            listeners.append(Listener(pid, command, value.split("->")[0]))
        elif tag in "fPtTagulLRK":
            continue
        else:
            return None
    return listeners


def parse_launchctl_print(result: RunResult) -> Probe:
    """`launchctl print gui/<uid>/<label>` → loaded (data = pid or None) / not_loaded / unknown."""
    if result.error:
        return unknown_from(result, "Kassensturz-Hintergrunddienst")
    if result.returncode == 0 and "= {" in result.stdout:
        match = re.search(r"^\s*pid = (\d+)", result.stdout, re.M)
        return Probe("loaded", "Der Kassensturz-Hintergrunddienst ist geladen.", int(match.group(1)) if match else None)
    if result.returncode in (113, 3) or "Could not find service" in (result.stdout + result.stderr):
        return Probe("not_loaded", "Der Kassensturz-Hintergrunddienst ist nicht geladen.")
    return unknown_from(result, "Kassensturz-Hintergrunddienst")


def parse_pmset_ac_sleep(text: str) -> Probe:
    """`pmset -g custom` → the AC "sleep" minutes: never (0) / minutes / unknown."""
    section = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.endswith(":") and not raw.startswith(" "):
            section = line[:-1]
            continue
        if section == "AC Power":
            match = re.match(r"^sleep\s+(\d+)\b", line)
            if match:
                minutes = int(match.group(1))
                if minutes == 0:
                    return Probe("never", "Der Mac schläft am Strom nicht ein.", 0)
                return Probe("sleeps", (
                    f"Der Mac schläft am Strom nach {minutes} Minuten ein; dann ist Kassensturz nicht erreichbar. "
                    "Systemeinstellungen → Batterie → Optionen → „Ruhezustand bei Netzbetrieb verhindern …“ einschalten."
                ), minutes)
    return garbled("pmset", "Ruhezustand")


def parse_firewall(text: str) -> Probe:
    match = re.search(r"\(State = (\d+)\)", text or "")
    if not match:
        return garbled("socketfilterfw", "Firewall")
    if int(match.group(1)) >= 1:
        return Probe("on", "Die Firewall ist an.")
    return Probe("off", "Die Firewall ist aus: Systemeinstellungen → Netzwerk → Firewall → an.")


def parse_csrutil(text: str) -> Probe:
    text = (text or "").strip()
    if text.startswith("System Integrity Protection status: enabled."):
        return Probe("on", "Der Systemschutz (SIP) ist an.")
    if text.startswith("System Integrity Protection status: disabled."):
        return Probe("off", "Der Systemschutz (SIP) ist aus.")
    return garbled("csrutil", "Systemschutz (SIP)")


def parse_screen_lock(text: str) -> Probe:
    """`sysadminctl -screenLock status` (the answer comes on stderr; V10)."""
    if re.search(r"screenLock delay is immediate", text or ""):
        return Probe("immediate", "Der Mac verlangt nach dem Ruhezustand sofort das Passwort.")
    match = re.search(r"screenLock delay is (\d+) seconds", text or "")
    if match:
        return Probe("delayed", f"Der Mac verlangt das Passwort erst nach {match.group(1)} Sekunden. Besser: sofort.", int(match.group(1)))
    if re.search(r"screenLock is off", text or ""):
        return Probe("off", "Der Mac verlangt nach dem Ruhezustand kein Passwort. Bitte auf „Sofort“ stellen.")
    return garbled("sysadminctl", "Bildschirmsperre")


def parse_other_users(text: str, me: str) -> Probe:
    """`dscl . -list /Users UniqueID` → other human accounts (UniqueID ≥ 501)."""
    others = []
    seen = False
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
            return garbled("dscl", "Weitere Benutzer")
        seen = True
        name, uid = parts[0], int(parts[1])
        if uid >= 501 and not name.startswith("_") and name != me:
            others.append(name)
    if not seen:
        return garbled("dscl", "Weitere Benutzer")
    if others:
        return Probe("others", "Weitere Benutzer auf diesem Mac: " + ", ".join(others), others)
    return Probe("alone", "Du bist der einzige Benutzer auf diesem Mac.", [])


def parse_sandbox_probe(result: RunResult) -> Probe:
    """Output of the sandbox self-test (see :meth:`Tools.sandbox_probe`).

    States: active (sandbox works and Kassensturz can do its job), leaky (canary readable),
    broken (Python or a needed tool does not work inside), missing (no sandbox-exec), unknown.
    """
    if result.error == "missing":
        return Probe("missing", "Auf diesem Mac gibt es „sandbox-exec“ nicht.")
    if result.error:
        return unknown_from(result, "Sandbox")
    last = (result.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        data = json.loads(last[0])
    except ValueError:
        data = None
    if not isinstance(data, dict):
        detail = (result.stderr or "").strip().splitlines()[-1:] or [""]
        return Probe("broken", "In der Sandbox startet Kassensturz nicht" + (f" ({detail[0][:160]})" if detail[0] else "") + ".")
    if data.get("canary") != "denied":
        return Probe("leaky", "Die Sandbox schützt deine übrigen Dateien nicht (Testdatei lesbar).", data)
    if data.get("ssh") not in ("denied", "missing"):
        return Probe("leaky", "Die Sandbox schützt deinen SSH-Ordner nicht.", data)
    needed = {"data_write": "ok", "import": "ok"}
    for key, expected in needed.items():
        if data.get(key) != expected:
            return Probe("broken", f"In der Sandbox fehlt Kassensturz etwas Nötiges ({key}).", data)
    for tool in ("fdesetup", "tailscale", "security"):
        if data.get(tool) not in ("ok", "skipped"):
            return Probe("broken", f"In der Sandbox funktioniert „{tool}“ nicht ({data.get(tool)}).", data)
    return Probe("active", "Die Sandbox ist aktiv: Kassensturz kommt nicht an deine übrigen Dateien.", data)


# ---------------------------------------------------------------------------------------------
# High-level calls
# ---------------------------------------------------------------------------------------------


class Tools:
    """The macOS and Tailscale calls Kassensturz needs, each with its timeout and parser."""

    def __init__(
        self,
        runner: Optional[Runner] = None,
        exists: Callable[[str], bool] = os.path.exists,
        which: Callable[[str], Optional[str]] = shutil.which,
        tailscale: Optional[str] = None,
    ):
        self.runner = runner or Runner()
        self.exists = exists
        self.which = which
        self._tailscale = tailscale

    # -- basics ---------------------------------------------------------------------------------

    def run(self, argv, **kwargs) -> RunResult:
        return self.runner.run(argv, **kwargs)

    def macos_version(self) -> Probe:
        result = self.run([SW_VERS, "-productVersion"])
        match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?\s*$", result.stdout or "") if result.ok else None
        if not match:
            return unknown_from(result, "macOS-Version")
        version = tuple(int(x or 0) for x in match.groups())
        return Probe("ok", f"macOS {'.'.join(map(str, version))}", version)

    def filevault(self) -> Probe:
        result = self.run([FDESETUP, "status"])
        if result.error or result.returncode != 0:
            return unknown_from(result, "FileVault")
        return parse_fdesetup_status(result.stdout)

    # -- Tailscale ------------------------------------------------------------------------------

    def find_tailscale(self) -> Optional[str]:
        if self._tailscale:
            return self._tailscale
        for candidate in TAILSCALE_CANDIDATES:
            if self.exists(candidate):
                self._tailscale = candidate
                return candidate
        found = self.which("tailscale")
        # A `tailscale` on the PATH counts only as the app's own CLI (a link into the app bundle).
        if found and os.path.isabs(found) and os.path.realpath(found).startswith(TAILSCALE_APP + "/"):
            self._tailscale = found
        return self._tailscale

    def _tailscale_run(self, args: Sequence[str], what: str, **kwargs) -> Union[RunResult, Probe]:
        cli = self.find_tailscale()
        if not cli:
            return Probe("missing", (
                f"{what}: Tailscale ist nicht installiert. Lade die Standalone-Version von tailscale.com/download "
                "(nicht zusätzlich die App-Store-Version) und melde dich an."
            ))
        return self.run([cli, *args], **kwargs)

    def tailscale_status(self) -> Probe:
        result = self._tailscale_run(["status", "--json"], "Tailscale")
        if isinstance(result, Probe):
            return result
        if not result.error and not result.stdout.strip() and TAILSCALE_UNREACHABLE.search(result.stderr or ""):
            return Probe("stopped", TAILSCALE_NOT_RUNNING, "NotRunning")
        if result.error or not result.stdout.strip():
            return unknown_from(result, "Tailscale")
        return parse_tailscale_status(result.stdout)

    def serve_status(self, host: str, target: str, port: int = 48484, socket_path: Optional[str] = None) -> Probe:
        result = self._tailscale_run(["serve", "status", "--json"], "Tailscale-Freigaben")
        if isinstance(result, Probe):
            return Probe("unknown", result.detail)
        if not result.ok:
            return unknown_from(result, "Tailscale-Freigaben")
        return parse_serve_status(result.stdout, host, target, port, socket_path)

    def serve_raw(self) -> Probe:
        result = self._tailscale_run(["serve", "status", "--json"], "Tailscale-Freigaben")
        if isinstance(result, Probe):
            return Probe("unknown", result.detail)
        if not result.ok:
            return unknown_from(result, "Tailscale-Freigaben")
        try:
            data = json.loads(result.stdout) if result.stdout.strip() else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return garbled("tailscale serve", "Tailscale-Freigaben")
        return Probe("ok", "", data)

    def serve_publish(self, target: str) -> RunResult:
        result = self._tailscale_run(["serve", "--bg", f"--https={SERVE_PORT}", target], "Tailscale-Freigabe", timeout=30)
        if isinstance(result, Probe):
            return RunResult((), None, stderr=result.detail, error="missing")
        return result

    def serve_off(self) -> RunResult:
        result = self._tailscale_run(["serve", f"--https={SERVE_PORT}", "off"], "Tailscale-Freigabe", timeout=30)
        if isinstance(result, Probe):
            return RunResult((), None, stderr=result.detail, error="missing")
        return result

    def serve_reset(self) -> RunResult:
        result = self._tailscale_run(["serve", "reset"], "Tailscale-Freigabe", timeout=30)
        if isinstance(result, Probe):
            return RunResult((), None, stderr=result.detail, error="missing")
        return result

    def lock_status(self) -> Probe:
        result = self._tailscale_run(["lock", "status", "--json"], "Tailnet Lock")
        if isinstance(result, Probe):
            return Probe("unknown", result.detail)
        if result.ok:
            probe = parse_lock_status(result.stdout)
            if not probe.unknown:
                return probe
        plain = self._tailscale_run(["lock", "status"], "Tailnet Lock")
        if isinstance(plain, Probe):
            return Probe("unknown", plain.detail)
        if not plain.ok:
            return unknown_from(plain, "Tailnet Lock")
        return parse_lock_status(plain.stdout)

    # -- launchd --------------------------------------------------------------------------------

    @staticmethod
    def domain() -> str:
        return f"gui/{os.getuid()}"

    def agent_state(self, label: str) -> Probe:
        return parse_launchctl_print(self.run([LAUNCHCTL, "print", f"{self.domain()}/{label}"]))

    def agent_bootstrap(self, plist: Union[str, Path]) -> RunResult:
        return self.run([LAUNCHCTL, "bootstrap", self.domain(), os.fspath(plist)], timeout=30)

    def agent_bootout(self, label: str) -> RunResult:
        return self.run([LAUNCHCTL, "bootout", f"{self.domain()}/{label}"], timeout=30)

    def agent_kickstart(self, label: str) -> RunResult:
        return self.run([LAUNCHCTL, "kickstart", "-k", f"{self.domain()}/{label}"], timeout=30)

    # -- Time Machine ---------------------------------------------------------------------------

    def tm_add_exclusion(self, path: Union[str, Path]) -> RunResult:
        return self.run([TMUTIL, "addexclusion", os.fspath(path)])

    def tm_is_excluded(self, path: Union[str, Path]) -> Probe:
        result = self.run([TMUTIL, "isexcluded", os.fspath(path)])
        if not result.ok:
            return unknown_from(result, "Time-Machine-Ausnahme")
        return parse_isexcluded(result.stdout)

    def tm_delete_local_snapshots(self) -> RunResult:
        """Interactive: sudo asks for the Mac password in the Terminal (V21)."""
        return self.run([SUDO, TMUTIL, "deletelocalsnapshots", "/"], interactive=True, timeout=600)

    def tm_encryption(self, allow_diskutil: bool = True) -> Probe:
        """Are all Time Machine destinations encrypted? encrypted / unencrypted / none / unknown (V21).

        ``allow_diskutil=False`` (the sandboxed server, whose profile does not allow diskutil): a local destination
        then stays unknown instead of starting diskutil."""
        result = self.run([TMUTIL, "destinationinfo", "-X"])
        if result.error:
            return unknown_from(result, "Time Machine")
        dests = parse_tm_destinations(result.stdout + result.stderr if not result.ok else result.stdout)
        if dests.state != "some":
            return dests
        states = []
        for dest in dests.data:
            mount = dest.get("MountPoint")
            if dest.get("Kind") == "Network" or not isinstance(mount, str):
                states.append(Probe("unknown", (
                    f"Ob die Time-Machine-Sicherung „{dest.get('Name', '?')}“ verschlüsselt ist, lässt sich hier nicht "
                    "sehen. Prüfe es in den Time-Machine-Einstellungen („Verschlüsselt“)."
                )))
                continue
            if not allow_diskutil:
                states.append(Probe("unknown", "Ob die Backup-Platte verschlüsselt ist, wird am Mac im Terminal geprüft."))
                continue
            info = self.run([DISKUTIL, "info", "-plist", mount])
            states.append(parse_diskutil_encryption(info.stdout) if info.ok else unknown_from(info, "Backup-Platte"))
        if any(s.state == "unencrypted" for s in states):
            return Probe("unencrypted", (
                "Deine Time-Machine-Platte ist nicht verschlüsselt. In den Time-Machine-Einstellungen die Platte "
                "entfernen und mit „Backup verschlüsseln“ neu hinzufügen."
            ))
        if all(s.state == "encrypted" for s in states):
            return Probe("encrypted", "Deine Time-Machine-Sicherungen sind verschlüsselt.")
        return Probe("unknown", " ".join(s.detail for s in states if s.state != "encrypted"))

    # -- keychain (presence and removal only; writing belongs to kassensturz/keychain.py) -------

    def keychain_item_exists(self, account: str, service: str = KEYCHAIN_SERVICE) -> Probe:
        result = self.run([SECURITY, "find-generic-password", "-s", service, "-a", account])
        if result.ok:
            return Probe("present", "Der Tresor-Schlüssel liegt im Schlüsselbund.")
        if result.returncode == 44 or "could not be found" in (result.stderr or ""):
            return Probe("absent", "Im Schlüsselbund liegt kein Tresor-Schlüssel.")
        return unknown_from(result, "Schlüsselbund")

    def keychain_delete(self, account: str, service: str = KEYCHAIN_SERVICE) -> Probe:
        """Delete every matching item (there should be one). States: deleted / absent / unknown."""
        deleted = False
        for _ in range(5):
            result = self.run([SECURITY, "delete-generic-password", "-s", service, "-a", account])
            if result.ok:
                deleted = True
                continue
            if result.returncode == 44 or "could not be found" in (result.stderr or ""):
                return Probe("deleted" if deleted else "absent", "Der Tresor-Schlüssel ist aus dem Schlüsselbund entfernt."
                             if deleted else "Im Schlüsselbund lag kein Tresor-Schlüssel.")
            return unknown_from(result, "Schlüsselbund")
        return Probe("unknown", "Der Schlüsselbund hat den Eintrag nicht gelöscht. Öffne „Schlüsselbundverwaltung“ "
                     f"und lösche „{service}“ von Hand.")

    # -- processes and ports --------------------------------------------------------------------

    def listeners(self, port: Optional[int] = None) -> Optional[list]:
        argv = [LSOF, "-nP"]
        argv += ["-a", f"-iTCP:{port}"] if port else ["-iTCP"]
        argv += ["-sTCP:LISTEN", "-F", "pcn"]
        result = self.run(argv)
        if result.error:
            return None
        if result.returncode == 1 and not result.stdout.strip():
            return []  # lsof exits 1 when nothing matches
        if result.returncode != 0:
            return None
        return parse_lsof_listeners(result.stdout)

    def process_command(self, pid: int) -> Optional[str]:
        result = self.run([PS, "-o", "command=", "-p", str(int(pid))])
        return result.stdout.strip() if result.ok else None

    # -- Mac settings (hints in the setup, checks in the self-check) ----------------------------

    def ac_sleep(self) -> Probe:
        result = self.run([PMSET, "-g", "custom"])
        return parse_pmset_ac_sleep(result.stdout) if result.ok else unknown_from(result, "Ruhezustand")

    def firewall(self) -> Probe:
        result = self.run([SOCKETFILTERFW, "--getglobalstate"])
        return parse_firewall(result.stdout) if result.ok else unknown_from(result, "Firewall")

    def sip(self) -> Probe:
        result = self.run([CSRUTIL, "status"])
        return parse_csrutil(result.stdout) if result.ok else unknown_from(result, "Systemschutz (SIP)")

    def screen_lock(self) -> Probe:
        result = self.run([SYSADMINCTL, "-screenLock", "status"])
        if result.error:
            return unknown_from(result, "Bildschirmsperre")
        return parse_screen_lock(result.stderr + "\n" + result.stdout)

    def auto_login(self) -> Probe:
        result = self.run([DEFAULTS, "read", "/Library/Preferences/com.apple.loginwindow", "autoLoginUser"])
        if result.ok and result.stdout.strip():
            return Probe("on", "Die automatische Anmeldung ist an. Bitte ausschalten: Systemeinstellungen → Benutzer:innen & Gruppen.")
        if result.returncode == 1 and "does not exist" in (result.stderr + result.stdout):
            return Probe("off", "Keine automatische Anmeldung.")
        return unknown_from(result, "Automatische Anmeldung")

    def guest_account(self) -> Probe:
        result = self.run([DEFAULTS, "read", "/Library/Preferences/com.apple.loginwindow", "GuestEnabled"])
        if result.ok and result.stdout.strip() in ("0", "1"):
            on = result.stdout.strip() == "1"
            return Probe("on" if on else "off", "Der Gastzugang ist an. Bitte ausschalten." if on else "Der Gastzugang ist aus.")
        if result.returncode == 1 and "does not exist" in (result.stderr + result.stdout):
            return Probe("off", "Der Gastzugang ist aus.")
        return unknown_from(result, "Gastzugang")

    def other_users(self, me: str) -> Probe:
        result = self.run([DSCL, ".", "-list", "/Users", "UniqueID"])
        return parse_other_users(result.stdout, me) if result.ok else unknown_from(result, "Weitere Benutzer")

    # -- sandbox --------------------------------------------------------------------------------

    def sandbox_probe(
        self,
        profile: Union[str, Path],
        params: Mapping[str, str],
        python: Union[str, Path],
        probe_code: str,
        cwd: Union[str, Path],
        probe_args: Sequence[str] = (),
    ) -> Probe:
        """Start Python under the profile, exactly as the LaunchAgent would, and run ``probe_code``."""
        if not self.exists(SANDBOX_EXEC):
            return Probe("missing", "Auf diesem Mac gibt es „sandbox-exec“ nicht.")
        argv = [SANDBOX_EXEC]
        for key, value in params.items():
            argv += ["-D", f"{key}={value}"]
        argv += ["-f", os.fspath(profile), os.fspath(python), "-E", "-s", "-c", probe_code, *probe_args]
        return parse_sandbox_probe(self.run(argv, cwd=cwd, timeout=60))

    # -- other tools ----------------------------------------------------------------------------

    def find_docker(self) -> Optional[str]:
        for candidate in DOCKER_CANDIDATES:
            if self.exists(candidate):
                return candidate
        return None

    def docker_containers(self) -> Probe:
        """Docker containers whose name or image mentions kassensturz. States: none / found / unknown."""
        docker = self.find_docker()
        if not docker:
            return Probe("none", "Docker ist nicht installiert.", [])
        result = self.run([docker, "ps", "-a", "--format", "{{json .}}"], timeout=20)
        if not result.ok and not result.error and re.search(r"Cannot connect to the Docker daemon|daemon running",
                                                           result.stderr or "", re.I):
            return Probe("not_running", "Docker ist installiert, läuft aber gerade nicht.", [])
        if not result.ok:
            return unknown_from(result, "Docker-Container")
        found = []
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                return garbled("docker", "Docker-Container")
            if not isinstance(item, dict):
                return garbled("docker", "Docker-Container")
            text = f"{item.get('Names', '')} {item.get('Image', '')}".lower()
            if "kassensturz" in text:
                found.append({"id": str(item.get("ID", "")), "name": str(item.get("Names", "")),
                              "image": str(item.get("Image", "")), "status": str(item.get("Status", ""))})
        return Probe("found" if found else "none", f"{len(found)} Kassensturz-Container in Docker.", found)

    def docker_remove(self, container_id: str) -> RunResult:
        docker = self.find_docker()
        if not docker or not re.fullmatch(r"[0-9a-f]{6,64}", container_id):
            return RunResult((), None, error="missing")
        return self.run([docker, "rm", "-f", container_id], timeout=60)

    def login_items(self) -> Probe:
        """Names of login items (asks for the Automation permission once; V-unsure)."""
        script = 'tell application "System Events" to get the name of every login item'
        result = self.run([OSASCRIPT, "-e", script], timeout=20)
        if not result.ok:
            return unknown_from(result, "Anmeldeobjekte")
        names = [n.strip() for n in result.stdout.strip().split(",") if n.strip()]
        return Probe("ok", "", names)

    def developer_tools(self) -> bool:
        """Apple's command line tools (git) are installed. Never starts git when they are not."""
        return self.run([XCODE_SELECT, "-p"]).ok

    def git(self, args: Sequence[str], cwd: Optional[Union[str, Path]] = None, timeout: float = 120,
            interactive: bool = False) -> RunResult:
        hardening = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.file.allow=user",
                     "-c", "protocol.ext.allow=never", "-c", "submodule.recurse=false", "-c", "advice.detachedHead=false"]
        return self.run([GIT, *hardening, *args], cwd=cwd, timeout=timeout, interactive=interactive,
                        env={"GIT_TERMINAL_PROMPT": "1" if interactive else "0"})

    def curl_status(self, url: str) -> Optional[int]:
        """HTTP status of a GET over HTTPS (curl uses the macOS trust store), None if unreachable."""
        result = self.run([CURL, "--proto", "=https", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                           "--max-time", "10", url], timeout=20)
        code = (result.stdout or "").strip()
        if result.error or not code.isdigit() or code == "000":
            return None
        return int(code)

    def download(self, url: str, dest: Union[str, Path], timeout: float = 600) -> RunResult:
        """HTTPS only, also for redirects; fails on HTTP errors."""
        return self.run([CURL, "--proto", "=https", "--proto-redir", "=https", "--tlsv1.2", "-fsSL",
                         "--retry", "2", "--max-time", str(int(timeout)), "-o", os.fspath(dest), url],
                        timeout=timeout + 30)


def parse_iso_date(value: Optional[str]) -> Optional[str]:
    """YYYY-MM-DD from an RFC 3339 timestamp, for German messages."""
    if not value or not isinstance(value, str):
        return None
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value)
    return f"{match.group(3)}.{match.group(2)}.{match.group(1)}" if match else None


