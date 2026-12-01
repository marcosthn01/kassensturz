"""Security headers on every response, sw.js and error answers included (security-model §3.8)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import CSP, create_app
from kassensturz.config import Config
from kassensturz.db import Database

from .auth_helpers import PASSWORD, fast_scrypt

H = {"X-Kassensturz": "1"}
EXPECTED = {
    "content-security-policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' "
                                "data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
                                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=(), hid=()",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)

    def broken():
        raise RuntimeError("geheimer Fehlertext DE89370400440532013000")

    app.add_api_route("/api/kaputt-fuer-den-test", broken)
    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the static files' catch-all

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    db.close()


def check(response, api: bool):
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, (response.url, name)
    assert "strict-transport-security" not in response.headers  # plain http here
    if api:
        assert response.headers["cache-control"] == "no-store", response.url


def test_the_csp_is_exactly_the_one_of_the_security_model():
    assert CSP == EXPECTED["content-security-policy"]


def test_headers_on_every_kind_of_response(client):
    pages = {
        "/": 200, "/sw.js": 200, "/styles.css": 200, "/manifest.webmanifest": 200, "/gibt-es-nicht.js": 404,
    }
    for path, status in pages.items():
        response = client.get(path)
        assert response.status_code == status, path
        check(response, api=False)
    anonymous = client.get("/api/overview")
    assert anonymous.status_code == 401
    check(anonymous, api=True)
    assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
    api = [
        client.get("/api/health"),
        client.get("/api/overview"),
        client.get("/api/auth/state"),
        client.get("/api/gibt-es-nicht"),  # 404
        client.post("/api/refresh"),  # 403 without the CSRF header
        client.post("/api/auth/login", content=b"x" * 5000, headers={**H, "Content-Type": "application/json"}),  # 413
        client.get("/api/eb/callback?error=access_denied&state=x"),  # HTML page
        client.get("/api/health", headers={"Host": "evil.example"}),  # 400 unknown address
        client.get("/api/kaputt-fuer-den-test"),  # 500
    ]
    assert [r.status_code for r in api] == [200, 200, 200, 404, 403, 413, 400, 400, 500]
    for response in api:
        check(response, api=True)


def test_a_server_error_says_nothing(client):
    client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
    response = client.get("/api/kaputt-fuer-den-test")
    assert response.status_code == 500
    assert response.json() == {"detail": "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac."}
    assert "geheim" not in response.text and "DE89" not in response.text


def test_hsts_only_over_https(client):
    response = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert response.headers["strict-transport-security"] == "max-age=31536000"
    response = client.get("/sw.js", headers={"X-Forwarded-Proto": "https"})
    assert response.headers["strict-transport-security"] == "max-age=31536000"
    https = TestClient(client.app, base_url="https://localhost")
    assert https.get("/").headers["strict-transport-security"] == "max-age=31536000"
    assert "includesubdomains" not in https.get("/").headers["strict-transport-security"].lower()


def test_clear_site_data_when_a_session_ends(client):
    client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
    for path in ("/api/logout-everywhere", "/api/auth/logout"):
        client.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
        response = client.post(path, headers=H)
        assert response.headers["clear-site-data"] == '"cache", "storage"', path
    client.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    response = client.post("/api/emergency", headers=H)
    assert response.headers["clear-site-data"] == '"cache", "storage"'
    check(client.get("/api/overview"), api=True)  # 423 carries the headers too
