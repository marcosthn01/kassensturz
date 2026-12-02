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
    state = c.get("/api/auth/state").json()
    assert state["test_instance"] is True and state["setup"] is True
    # The test copy has its password from the start (build-plan §1.4): the public demo password.
    assert state["demo_password"] == "kassensturz-demo"
    assert c.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H).status_code == 403
    assert c.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H).status_code == 200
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


# -- modes (security-model §3.20) and no self-update on real data (§3.17) ------------------------------


def test_the_mode_is_picked_from_the_environment(monkeypatch, tmp_path):
    from kassensturz.config import Config, ConfigError, MAC_PORT

    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    for name in ("KASSENSTURZ_MODE", "KASSENSTURZ_TEST_INSTANCE", "KASSENSTURZ_PORT", "KASSENSTURZ_TRANSPORT"):
        monkeypatch.delenv(name, raising=False)
    assert load_config(platform="linux").mode == "dev"
    mac = load_config(platform="darwin")
    assert mac.mode == "mac" and mac.port == MAC_PORT and mac.transport == "socket" and mac.test_instance is False
    monkeypatch.setenv("KASSENSTURZ_TEST_INSTANCE", "1")
    assert load_config(platform="darwin").mode == "test-instance"  # then it refuses the Mac's data folder at start
    monkeypatch.setenv("KASSENSTURZ_MODE", "mac")  # the LaunchAgent: mac wins, never a test copy
    config = load_config(platform="linux")
    assert config.mode == "mac" and config.test_instance is False
    monkeypatch.setenv("KASSENSTURZ_MODE", "irgendwas")
    with pytest.raises(ConfigError):
        load_config()
    assert Config(data_dir=tmp_path).mode == "dev"  # code and tests default to dev
    assert Config(data_dir=tmp_path, test_instance=True).mode == "test-instance"
    assert Config(data_dir=tmp_path, mode="mac", test_instance=True).test_instance is False


def test_a_test_copy_refuses_real_data_the_macs_folder_and_the_macs_port(monkeypatch, tmp_path):
    from kassensturz.config import MAC_PORT, Config, default_data_dir, test_instance_refusal
    from kassensturz.engine.importer import ensure_account

    config = Config(data_dir=tmp_path, test_instance=True)
    db = Database(":memory:")
    assert test_instance_refusal(config, db, platform="linux") is None
    from kassensturz.demo import load_demo
    from kassensturz.engine.taxonomy import seed_categories

    seed_categories(db)
    load_demo(db)
    assert test_instance_refusal(config, db, platform="linux") is None  # demo data is fine
    ensure_account(db, connection_id=None, external_id="x", name="Echt", institution="DKB", type="giro")
    assert "echte Konten" in test_instance_refusal(config, db, platform="linux")
    db.close()
    mac_port = Config(data_dir=tmp_path, test_instance=True, port=MAC_PORT)
    assert "48484" in test_instance_refusal(mac_port, None, platform="linux")
    on_mac = Config(data_dir=default_data_dir(), test_instance=True)
    assert "Datenordner" in test_instance_refusal(on_mac, None, platform="darwin")
    assert test_instance_refusal(Config(data_dir=tmp_path), None) is None  # only test copies


def test_the_serve_command_of_a_test_copy_with_real_data_exits_2(monkeypatch, tmp_path):
    from kassensturz.__main__ import main
    from kassensturz.engine.importer import ensure_account

    monkeypatch.setattr("kassensturz.logsetup.setup", lambda *_a, **_k: None)
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_TEST_INSTANCE", "1")
    monkeypatch.delenv("KASSENSTURZ_MODE", raising=False)
    db = Database(tmp_path / "kassensturz.sqlite")
    ensure_account(db, connection_id=None, external_id="x", name="Echt", institution="DKB", type="giro")
    db.close()
    assert main(["serve", "--host", "0.0.0.0", "--port", "18999"]) == 2
    monkeypatch.setenv("KASSENSTURZ_PORT", "48484")
    assert main(["serve"]) == 2


def test_a_test_copy_takes_no_real_data(test_client):
    from .test_connectors import DKB_GIRO

    c = test_client
    c.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H)
    r = c.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H)
    assert r.status_code == 403 and "Testversion" in r.json()["detail"]
    r = c.post("/api/accounts", json={"name": "Giro", "type": "giro", "iban": "DE02120300000012345678"}, headers=H)
    assert r.status_code == 403
    assert c.post("/api/accounts", json={"name": "Bargeld", "type": "cash"}, headers=H).status_code == 200
    assert c.post("/api/wallet/token", headers=H).status_code == 403
    db = c.app.state.ks.db
    db.set_setting("wallet_token_hash", __import__("hashlib").sha256(b"geheim").hexdigest())
    assert TestClient(c.app).post("/api/hooks/wallet/geheim", content='{"amount": "1,00"}').status_code == 404
    assert c.get("/api/wallet").json()["available"] is False


def test_the_demo_is_never_loaded_on_the_mac(monkeypatch, tmp_path):
    from kassensturz.config import Config

    monkeypatch.setenv("KASSENSTURZ_DEMO", "1")
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "irgendein-passwort-1")
    assert prepare_hosted(Config(data_dir=tmp_path / "mac", mode="mac")) == ["KASSENSTURZ_DEMO wird auf dem Mac nicht beachtet."]
    assert not (tmp_path / "mac").exists()


def test_no_self_update_on_the_mac_or_on_real_data(monkeypatch, tmp_path):
    from kassensturz.engine.importer import ensure_account

    entry = _entrypoint()
    monkeypatch.setenv("KASSENSTURZ_AUTO_UPDATE", "1")
    monkeypatch.setenv("KASSENSTURZ_MODE", "mac")
    assert entry.wanted() is False  # mac mode ignores KASSENSTURZ_AUTO_UPDATE
    monkeypatch.delenv("KASSENSTURZ_MODE")
    assert entry.wanted() is True
    assert entry.holds_real_data(tmp_path) is False  # no database yet
    db = Database(tmp_path / "kassensturz.sqlite")
    from kassensturz.demo import load_demo
    from kassensturz.engine.taxonomy import seed_categories

    seed_categories(db)
    load_demo(db)
    db.close()
    assert entry.holds_real_data(tmp_path) is False
    db = Database(tmp_path / "kassensturz.sqlite")
    ensure_account(db, connection_id=None, external_id="x", name="Echt", institution="DKB", type="giro")
    db.close()
    assert entry.holds_real_data(tmp_path) is True
    broken = tmp_path / "kaputt"
    broken.mkdir()
    (broken / "kassensturz.sqlite").write_bytes(b"keine datenbank")
    assert entry.holds_real_data(broken) is True  # unreadable counts as real (fail closed)

    started = []

    def start(code_dir):
        started.append(code_dir)
        raise SystemExit(0)

    monkeypatch.setattr(entry, "start", start)
    monkeypatch.setattr(entry, "fetch", lambda _url: (_ for _ in ()).throw(AssertionError("must not download")))
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    with pytest.raises(SystemExit):
        entry.main()
    assert started == [entry.BUILT_IN]


def test_compose_dockerfile_and_render_are_demo_only():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.yml").read_text()
    assert '"127.0.0.1:8585:8484"' in compose and 'KASSENSTURZ_AUTO_UPDATE: "0"' in compose
    assert 'KASSENSTURZ_TEST_INSTANCE: "1"' in compose and "8484:8484" not in compose.replace("8585:8484", "")
    dockerfile = (root / "Dockerfile").read_text()
    assert "KASSENSTURZ_TEST_INSTANCE=1" in dockerfile
    render = (root / "render.yaml").read_text()
    assert "KASSENSTURZ_TEST_INSTANCE" in render and "48484" not in render


def test_rotating_forwarded_addresses_do_not_escape_the_throttle(test_client, monkeypatch):
    """Render appends the real client on the right; the left entries are the visitor's own (B18)."""
    from kassensturz import security

    monkeypatch.setattr(security, "_scrypt", lambda password, salt, n=None: __import__("hashlib").scrypt(
        password.encode("utf-8"), salt=salt, n=2**10, r=8, p=1, dklen=32))
    answers = []
    for i in range(12):
        response = test_client.post("/api/auth/login", json={"password": f"falsch-{i}"},
                                    headers={"X-Kassensturz": "1", "X-Forwarded-For": f"81.2.69.{i}, 10.1.2.3, 93.184.216.34, 10.0.0.5"})
        answers.append(response.json().get("detail", ""))
    assert any("Zu viele Fehlversuche" in a for a in answers[5:])
    # Another visitor (another rightmost address) is not locked out by the first one.
    other = test_client.post("/api/auth/login", json={"password": "falsch"},
                             headers={"X-Kassensturz": "1", "X-Forwarded-For": "93.184.216.99"})
    assert "Zu viele Fehlversuche" not in other.json().get("detail", "")


def test_one_client_cannot_fill_the_global_cap():
    from kassensturz.security import GLOBAL_FAILURE_CAP, Throttle

    throttle = Throttle()
    for _ in range(GLOBAL_FAILURE_CAP * 2):
        throttle.failed("mallory")
    throttle.check("someone-else")  # raises when the global cap were full


def test_the_sample_data_stays_on_a_test_copy(test_client):
    ks = test_client.app.state.ks
    if not ks.security.is_set_up():
        ks.security.set_password("kassensturz-demo", policy=False)
    assert test_client.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers={"X-Kassensturz": "1"}).status_code == 200
    response = test_client.post("/api/demo/remove", headers={"X-Kassensturz": "1"})
    assert response.status_code == 403
    assert response.json()["detail"] == "In der Testversion bleiben die Beispieldaten für alle Besucher."


def test_the_test_copy_reloads_the_sample_household_every_day(tmp_path):
    from kassensturz.demo import load_demo
    from kassensturz.engine.taxonomy import seed_categories
    from kassensturz.jobs import JobManager
    from kassensturz.sync import SyncService

    db = Database(":memory:")
    seed_categories(db)
    load_demo(db)
    giro = db.scalar("SELECT id FROM accounts WHERE demo=1 ORDER BY id LIMIT 1")
    db.execute("UPDATE accounts SET name='Ruf 0800 an' WHERE id=?", (giro,))
    db.execute("INSERT INTO goals(name, target_cents, created_at) VALUES('<b>Hotline</b>', 100, 'x')")
    db.execute("UPDATE categories SET name='Gewinnspiel' WHERE key='miete'")
    db.set_setting("owner_name", "Mallory")
    service = SyncService(db, Security(db), JobManager(), tmp_path, test_instance=True)
    service.daily_demo_reset()
    names = {r["name"] for r in db.all("SELECT name FROM accounts")}
    assert "Ruf 0800 an" not in names and "DKB Girokonto" in names
    assert not db.scalar("SELECT 1 FROM goals WHERE name LIKE '%Hotline%'")
    assert db.scalar("SELECT name FROM categories WHERE key='miete'") == "Miete"
    assert db.get_setting("owner_name") != "Mallory"
    db.execute("UPDATE accounts SET name='wieder' WHERE demo=1")
    service.daily_demo_reset()                      # once a day only
    assert db.scalar("SELECT 1 FROM accounts WHERE name='wieder'")
    mac = SyncService(db, Security(db), JobManager(), tmp_path)
    db.set_setting("demo_reset_day", "2000-01-01")
    mac.daily_demo_reset()                          # never outside a test copy
    assert db.scalar("SELECT 1 FROM accounts WHERE name='wieder'")
    db.close()
