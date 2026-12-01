"""A stand-in for `net.session()` in Enable Banking tests: records requests, answers from a table."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

EB = "https://api.enablebanking.com"
_KEY: list[str] = []


def signing_key() -> str:
    """A small RSA key for signing test JWTs (made once per test run)."""
    if not _KEY:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _KEY.append(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()).decode())
    return _KEY[0]



def in_days(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")


class FakeResponse:
    def __init__(self, status: int = 200, data=None, text: str | None = None):
        self.status_code = status
        self._data = data
        if data is not None:
            self.content = json.dumps(data).encode()
        else:
            self.content = (text or "").encode()
        self.text = self.content.decode()

    def json(self):
        if self._data is None:
            raise ValueError("no JSON")
        return self._data


class FakeEB:
    def __init__(self, routes: dict | None = None):
        self.calls: list[dict] = []
        self.routes = dict(routes or {})

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        assert url.startswith(EB + "/"), url
        path = url[len(EB):]
        self.calls.append({"method": method, "path": path, "params": dict(params or {}), "body": json})
        handler = self.routes.get((method, path))
        if handler is None:
            return FakeResponse(404, {"error": "NOT_FOUND", "message": "nicht da"})
        if callable(handler):
            handler = handler(dict(params or {}), json)
        if isinstance(handler, BaseException):
            raise handler
        return handler

    def close(self) -> None:
        pass

    def paths(self) -> list[str]:
        return [f"{c['method']} {c['path']}" for c in self.calls]
