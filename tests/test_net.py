"""The single outbound HTTP helper (security-model §3.16): host allowlist, EB path check, TLS, timeouts."""

import pytest
import requests

from kassensturz import net


@pytest.fixture
def wire(monkeypatch):
    """Replaces the transport: records what would have gone out, answers 200 (or what a test sets)."""
    sent = []
    answer = {"status": 200, "headers": {}}

    def send(adapter, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        sent.append({"method": request.method, "url": request.url, "timeout": timeout, "verify": verify,
                     "proxies": proxies, "cert": cert})
        response = requests.Response()
        response.status_code = answer["status"]
        response.headers.update(answer["headers"])
        response._content = b"{}"
        response.url = request.url
        response.request = request
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return sent, answer


@pytest.mark.parametrize("method, url", [
    ("GET", "https://api.enablebanking.com/aspsps"),
    ("POST", "https://api.enablebanking.com/auth"),
    ("POST", "https://api.enablebanking.com/sessions"),
    ("GET", "https://api.enablebanking.com/sessions/3fa85f64-5717-4562-b3fc-2c963f66afa6"),
    ("DELETE", "https://api.enablebanking.com/sessions/abc-1"),
    ("GET", "https://api.enablebanking.com/accounts/abc-1/balances"),
    ("GET", "https://api.enablebanking.com/accounts/abc-1/transactions?date_from=2026-01-01&continuation_key=x%2Fy"),
    ("GET", "https://api.enablebanking.com/accounts/abc-1/details"),
    ("GET", "https://api.enablebanking.com/application"),
    ("GET", "https://api.enablebanking.com:443/aspsps"),
    ("POST", "https://web.push.apple.com/QGF1aB2c"),
    ("POST", "https://fcm.googleapis.com/fcm/send/abc"),
    ("POST", "https://updates.push.services.mozilla.com/wpush/v2/abc"),
    ("POST", "https://wns2-par02p.notify.windows.com/w/?token=abc"),
])
def test_allowed_requests_go_out(wire, method, url):
    sent, _ = wire
    response = net.request(method, url)
    assert response.status_code == 200
    assert len(sent) == 1 and sent[0]["method"] == method


@pytest.mark.parametrize("method, url", [
    ("GET", "https://evil.example/"),
    ("POST", "https://api.enablebanking.com/payments"),
    ("POST", "https://api.enablebanking.com/payments/x/submit"),
    ("GET", "https://api.enablebanking.com/accounts/x%2F..%2F..%2Fpayments/balances"),
    ("GET", "https://api.enablebanking.com/accounts/x/../../payments/abc/balances"),
    ("GET", "https://api.enablebanking.com/accounts/x.y/balances"),
    ("PUT", "https://api.enablebanking.com/sessions/abc"),
    ("GET", "https://api.enablebanking.com/"),
    ("GET", "http://api.enablebanking.com/aspsps"),
    ("GET", "https://api.enablebanking.com:8443/aspsps"),
    ("GET", "https://user:pw@api.enablebanking.com/aspsps"),
    ("GET", "https://api.enablebanking.com.evil.example/aspsps"),
    ("GET", "https://tilisy.enablebanking.com/aspsps"),
    ("GET", "https://api.enablebanking.com/aspsps#x"),
    ("GET", "https://web.push.apple.com/abc"),
    ("POST", "http://web.push.apple.com/abc"),
    ("POST", "https://push.example/abc"),
    ("POST", "https://notify.windows.com/abc"),
    ("POST", "https://a..notify.windows.com/abc"),
    ("POST", "https://evil.com/.notify.windows.com"),
    ("POST", "https://web.push.apple.com.evil.example/abc"),
    ("POST", "https://127.0.0.1/abc"),
    ("GET", "file:///etc/passwd"),
])
def test_everything_else_is_blocked_before_any_connection(wire, method, url):
    sent, _ = wire
    with pytest.raises(net.BlockedRequest) as caught:
        net.request(method, url)
    assert str(caught.value) == net.NetError.MESSAGES["blocked"]
    assert sent == []


def test_redirects_are_not_followed(wire):
    sent, answer = wire
    answer.update(status=302, headers={"Location": "https://evil.example/steal"})
    response = net.request("GET", "https://api.enablebanking.com/aspsps")
    assert response.status_code == 302
    assert [s["url"] for s in sent] == ["https://api.enablebanking.com/aspsps"]


def test_a_redirect_hop_to_a_foreign_host_is_blocked(wire):
    sent, answer = wire
    answer.update(status=307, headers={"Location": "https://evil.example/steal"})
    http = net.session()
    first = http.request("POST", "https://web.push.apple.com/abc")
    with pytest.raises(net.BlockedRequest):
        list(http.resolve_redirects(first, first.request))
    assert len(sent) == 1


def test_tls_is_always_verified_with_a_timeout_and_no_proxy(wire, monkeypatch):
    sent, _ = wire
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.evil.example:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/tmp/evil-ca.pem")
    http = net.session()
    http.request("GET", "https://api.enablebanking.com/aspsps", verify=False, proxies={"https": "http://x:1"})
    http.request("GET", "https://api.enablebanking.com/aspsps", timeout=5)
    import certifi

    assert all(s["verify"] == certifi.where() for s in sent)
    assert all(not s["proxies"] for s in sent)
    assert sent[0]["timeout"] is not None and sent[1]["timeout"] == 5


def test_transport_failures_become_fixed_texts(monkeypatch):
    def boom(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("https://api.enablebanking.com/accounts/SECRET-UID/balances refused")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", boom)
    with pytest.raises(net.NetError) as caught:
        net.request("GET", "https://api.enablebanking.com/aspsps")
    assert caught.value.kind == "network" and "SECRET" not in str(caught.value)

    def tls(*_args, **_kwargs):
        raise requests.exceptions.SSLError("bad cert")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", tls)
    with pytest.raises(net.NetError) as caught:
        net.request("GET", "https://api.enablebanking.com/aspsps")
    assert caught.value.kind == "tls"


def test_push_endpoint_check():
    assert net.push_endpoint_allowed("https://web.push.apple.com/QGF1aB2c")
    assert net.push_endpoint_allowed("https://wns2-par02p.notify.windows.com/w/?token=x")
    assert not net.push_endpoint_allowed("https://push.example/abc")
    assert not net.push_endpoint_allowed("https://api.enablebanking.com/aspsps")


def test_the_route_list_is_read_only():
    assert set(net.EB_ROUTES) == {
        ("GET", "/aspsps"), ("POST", "/auth"), ("POST", "/sessions"), ("GET", "/sessions/{id}"),
        ("DELETE", "/sessions/{id}"), ("GET", "/accounts/{id}/balances"), ("GET", "/accounts/{id}/transactions"),
        ("GET", "/accounts/{id}/details"), ("GET", "/application"),
    }
    assert not net.eb_route_allowed("POST", "/payments")
    assert not net.eb_route_allowed("GET", None)


def test_web_push_goes_through_the_guarded_session(wire, db, monkeypatch):
    """How push.py must send (lane B3): pywebpush with requests_session=net.session()."""
    import base64
    import os

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from pywebpush import webpush

    from kassensturz import push

    from .auth_helpers import owner

    vault, _session = owner(db, monkeypatch)  # the VAPID private key lives in the vault (lane B3)
    sent, _ = wire
    device = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    keys = {"p256dh": base64.urlsafe_b64encode(device).rstrip(b"=").decode(),
            "auth": base64.urlsafe_b64encode(os.urandom(16)).rstrip(b"=").decode()}
    options = {"data": '{"kind": "insight"}', "vapid_private_key": push.keys(db, vault)["private"],
               "vapid_claims": {"sub": "mailto:kassensturz@users.noreply.github.com"}, "timeout": 5}
    webpush({"endpoint": "https://web.push.apple.com/QGF1aB2c", "keys": keys}, requests_session=net.session(), **options)
    assert [s["url"] for s in sent] == ["https://web.push.apple.com/QGF1aB2c"]
    with pytest.raises(net.BlockedRequest):
        webpush({"endpoint": "https://push.evil.example/x", "keys": keys}, requests_session=net.session(), **options)
    assert len(sent) == 1
