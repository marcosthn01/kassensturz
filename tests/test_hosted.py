"""A copy hosted on the internet for trying Kassensturz out (e.g. on Render)."""

import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import create_app
from kassensturz.config import load_config, prepare_hosted
from kassensturz.db import Database
from kassensturz.security import Security

H = {"X-Kassensturz": "1"}


def test_only_kassensturz_port_moves_the_port(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.delenv("KASSENSTURZ_PORT", raising=False)
    # A PORT exported for other tools on the Mac must not move Kassensturz off 8484.
    monkeypatch.setenv("PORT", "3000")
    assert load_config().port == 8484
    monkeypatch.setenv("KASSENSTURZ_PORT", "10000")
    assert load_config().port == 10000
    assert load_config().test_instance is False


def test_first_start_sets_password_and_demo_once(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "test-passwort-123")
    monkeypatch.setenv("KASSENSTURZ_DEMO", "1")
    config = load_config()
    assert prepare_hosted(config) == ["Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt", "Beispieldaten geladen"]
    # A second start keeps what is there: the password the user chose later and their data.
    assert prepare_hosted(config) == []
    db = Database(config.db_path)
    Security(db).verify_password("test-passwort-123", "test")  # raises when wrong
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE demo=1") > 0
    db.close()


def test_normal_installation_is_untouched(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    monkeypatch.delenv("KASSENSTURZ_DEMO", raising=False)
    assert prepare_hosted(load_config()) == []
    assert not (tmp_path / "kassensturz.sqlite").exists()


@pytest.fixture
def test_client(monkeypatch, tmp_path):
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_TEST_INSTANCE", "1")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "kassensturz-test.onrender.com")
    db = Database(":memory:")
    app = create_app(load_config(), db=db, scheduler=False)
    with TestClient(app) as c:
        yield c
    db.close()


def test_test_instance_switches_bank_connections_off(test_client):
    c = test_client
    assert c.get("/api/auth/state").json()["test_instance"] is True
    assert c.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H).status_code == 200
    # No copy accepts a bank connection over the network any more; the test copy also refuses consents.
    r = c.post("/api/connections", json={"type": "fints", "name": "DKB", "values": {}}, headers=H)
    assert r.status_code in (404, 405)
    r = c.post("/api/connections/1/authorize", headers=H)
    assert r.status_code == 403 and "Testversion" in r.json()["detail"]
    # The wizard offers no connector at all, so nobody types a PIN into the public copy.
    assert all(c_["available"] for c_ in c.get("/api/connectors").json())
    assert c.get("/api/overview").json()["test_instance"] is True


def test_the_hosting_address_is_allowed(test_client):
    assert test_client.get("/api/health", headers={"Host": "kassensturz-test.onrender.com"}).status_code == 200
    assert test_client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_password_hashes_run_one_at_a_time(monkeypatch):
    """Each scrypt needs 128 MB; parallel logins must not add up on a small server."""
    import threading
    import time

    import kassensturz.security as sec

    running, peak = 0, 0
    lock = threading.Lock()

    def fake_scrypt(*_args, **_kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return b"x" * 32

    monkeypatch.setattr(sec.hashlib, "scrypt", fake_scrypt)
    threads = [threading.Thread(target=sec._scrypt, args=("passwort", b"salz")) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert peak == 1


def _entrypoint():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "docker-entrypoint.py"
    spec = importlib.util.spec_from_file_location("docker_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_a_test_copy_updates_itself(monkeypatch):
    entry = _entrypoint()
    monkeypatch.delenv("KASSENSTURZ_AUTO_UPDATE", raising=False)
    monkeypatch.delenv("KASSENSTURZ_TEST_INSTANCE", raising=False)
    assert entry.wanted() is False  # NAS, Raspberry Pi: never
    monkeypatch.setenv("KASSENSTURZ_TEST_INSTANCE", "1")
    assert entry.wanted() is True
    monkeypatch.setenv("KASSENSTURZ_AUTO_UPDATE", "0")
    assert entry.wanted() is False


def test_update_archive_is_unpacked_safely(monkeypatch, tmp_path):
    import io
    import tarfile

    entry = _entrypoint()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in [("kassensturz-main/pyproject.toml", "[project]\ndependencies = []\n"),
                           ("kassensturz-main/kassensturz/__main__.py", "")]:
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    payload = buffer.getvalue()

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(entry, "TARGET", tmp_path / "latest")
    monkeypatch.setattr(entry.urllib.request, "urlopen", lambda *a, **k: Response(payload))
    root = entry.fetch("https://example.invalid/main.tar.gz")
    assert root == tmp_path / "latest" / "kassensturz-main"
    assert entry.dependencies(root) == []
