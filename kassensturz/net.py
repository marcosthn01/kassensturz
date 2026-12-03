"""The only way Kassensturz talks to the internet (security-model §3.16).

Every outgoing HTTP request goes through a `GuardedSession`. It lets a request out only when
its target is on a short, fixed list:

- `api.enablebanking.com`, and there only the method and path of a read-only call
  (`EB_ROUTES`; ids are letters, digits and hyphens, so nothing can be smuggled into a path),
- the Web Push services of Apple, Google, Mozilla and Microsoft, only with POST.

Everything else raises `BlockedRequest` before a connection is opened. Redirects are never
followed, TLS is always verified against certifi's bundle, every request has a timeout, and
proxy or CA settings from the environment are ignored.

This is the inner layer. It cannot stop a malicious dependency that opens its own sockets;
the sandbox's outbound rule (TCP 443 only, §3.22) is the outer one. The guard-rail tests in
`tests/test_security_model.py` make sure no other module imports an HTTP client and that the
lists below stay exactly as they are.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional
from urllib.parse import urlsplit

import certifi
import requests

log = logging.getLogger("kassensturz.net")

EB_HOST = "api.enablebanking.com"
EB_BASE = "https://api.enablebanking.com"

# Read-only Enable Banking calls: (method, path). "{id}" stands for a session id or an account uid.
EB_ROUTES = (
    ("GET", "/aspsps"),
    ("POST", "/auth"),
    ("POST", "/sessions"),
    ("GET", "/sessions/{id}"),
    ("DELETE", "/sessions/{id}"),
    ("GET", "/accounts/{id}/balances"),
    ("GET", "/accounts/{id}/transactions"),
    ("GET", "/accounts/{id}/details"),
    ("GET", "/application"),
)

# Web Push services (security-model §3.11). Only POST, only https.
PUSH_HOSTS = ("web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com")
PUSH_HOST_SUFFIXES = (".notify.windows.com",)

ID_PATTERN = r"[A-Za-z0-9-]{1,64}"
DEFAULT_TIMEOUT = (10, 60)  # seconds: connect, read
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)


def _compile(template: str) -> re.Pattern:
    parts = template.split("{id}")
    return re.compile(ID_PATTERN.join(re.escape(p) for p in parts), re.ASCII)


_EB_PATTERNS = tuple((method, _compile(template)) for method, template in EB_ROUTES)


class NetError(Exception):
    """A request did not get through. The text is a fixed German sentence, safe to show.

    `kind` is one of: blocked, tls, timeout, network.
    """

    MESSAGES = {
        "blocked": "Kassensturz hat eine Verbindung zu einem nicht erlaubten Ziel verhindert.",
        "tls": "Die sichere Verbindung zum Dienst ist fehlgeschlagen (Zertifikat).",
        "timeout": "Der Dienst hat nicht rechtzeitig geantwortet. Später erneut versuchen.",
        "network": "Der Dienst ist gerade nicht erreichbar. Besteht eine Internetverbindung?",
    }

    def __init__(self, kind: str, text: Optional[str] = None):
        self.kind = kind if kind in self.MESSAGES else "network"
        super().__init__(text or self.MESSAGES[self.kind])


# An Enable Banking call that got no answer (OWN-09): say which service, never anything that sounds like the Mac.
EB_UNREACHABLE = ("Enable Banking (der Dienst für deinen Bankzugang) antwortet gerade nicht. Hat dein Mac Internet? "
                  "Versuch es in ein paar Minuten noch einmal.")


def service_error(exc: NetError) -> NetError:
    """The Enable Banking wording for a network or timeout failure of one of its calls; other kinds stay as they are."""
    if exc.kind in ("network", "timeout") and str(exc) != EB_UNREACHABLE:
        return NetError(exc.kind, EB_UNREACHABLE)
    return exc


class BlockedRequest(NetError):
    def __init__(self) -> None:
        super().__init__("blocked")


def eb_route_allowed(method: str, path: str) -> bool:
    """True only for the exact method and path of a read-only Enable Banking call."""
    if not isinstance(method, str) or not isinstance(path, str):
        return False
    method = method.upper()
    return any(m == method and pattern.fullmatch(path) for m, pattern in _EB_PATTERNS)


def _push_host(host: str) -> bool:
    if host in PUSH_HOSTS:
        return True
    for suffix in PUSH_HOST_SUFFIXES:
        if host.endswith(suffix):
            labels = host[: -len(suffix)].split(".")
            return bool(labels) and all(_LABEL.fullmatch(label) for label in labels)
    return False


def push_endpoint_allowed(url: str) -> bool:
    """A Web Push endpoint Kassensturz may deliver to (for checking a new subscription)."""
    return _verdict("POST", url) == "push"


def _verdict(method: str, url: str) -> Optional[str]:
    """'eb' or 'push' when the request may go out, None otherwise."""
    if not isinstance(url, str) or not isinstance(method, str):
        return None
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url) or "\\" in url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or parts.fragment:
        return None
    if port not in (None, 443):
        return None
    host = parts.hostname or ""
    method = method.upper()
    if host == EB_HOST:
        return "eb" if eb_route_allowed(method, parts.path) else None
    if method == "POST" and _push_host(host):
        return "push"
    return None


def check(method: str, url: str) -> None:
    """Raise BlockedRequest unless the request is on the allowlist."""
    if _verdict(method, url) is None:
        try:
            host = urlsplit(url).hostname if isinstance(url, str) else None
        except ValueError:
            host = None
        log.warning("Ausgehende Verbindung verhindert: %s %s", str(method)[:10], (host or "?")[:80])
        raise BlockedRequest()


class GuardedSession(requests.Session):
    """requests.Session that refuses every target outside the allowlist, including redirect hops."""

    def __init__(self) -> None:
        super().__init__()
        self.trust_env = False  # no proxies, CA bundles or .netrc from the environment
        self.verify = certifi.where()
        self.proxies = {}

    def send(self, request: Any, **kwargs: Any) -> requests.Response:  # every request ends up here
        check(request.method, request.url)
        kwargs["allow_redirects"] = False
        kwargs["verify"] = certifi.where()
        kwargs["proxies"] = {}
        kwargs["cert"] = None
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = DEFAULT_TIMEOUT
        try:
            return super().send(request, **kwargs)
        except requests.exceptions.SSLError as exc:
            raise NetError("tls") from exc
        except requests.exceptions.Timeout as exc:
            raise NetError("timeout") from exc
        except requests.exceptions.RequestException as exc:
            raise NetError("network") from exc

    def rebuild_proxies(self, prepared_request: Any, proxies: Any) -> dict:
        return {}


def session() -> GuardedSession:
    """A session for one connector or one push run (pass it to pywebpush as requests_session)."""
    return GuardedSession()


def request(method: str, url: str, **kwargs: Any) -> requests.Response:
    """One request through a fresh GuardedSession."""
    with session() as http:
        return http.request(method, url, **kwargs)
