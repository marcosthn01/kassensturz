import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database

H = {"X-Kassensturz": "1"}


@pytest.fixture
def client(tmp_path):
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        yield c
    db.close()


def test_login_is_required_and_csrf_is_checked(client):
    assert client.get("/api/overview").status_code == 401
    # Other websites cannot log in: the custom header is required, plain form posts are refused.
    assert client.post("/api/auth/setup", json={"password": "lang-genug-1"}).status_code == 403
    assert client.post("/api/auth/setup", content="password=x", headers={**H, "Content-Type": "text/plain"}).status_code == 415
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.post("/api/auth/setup", json={"password": "kurz"}, headers=H).status_code == 400  # password policy
    assert client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H).status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.post("/api/refresh").status_code == 403
    assert client.post("/api/refresh", headers=H).status_code == 200
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/auth/login", json={"password": "falsch"}, headers=H).status_code == 401
    assert client.post("/api/auth/login", json={"password": "lang-genug-1"}, headers=H).status_code == 200


def test_demo_household_through_the_api(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    assert client.post("/api/demo/load", headers=H).status_code == 200
    overview = client.get("/api/overview").json()
    assert overview["demo"] and overview["forecast"]["period"]["mode"] == "salary"
    shared = client.get("/api/analysis/month?month=2026-10&accounts=shared").json()
    assert any(i["name"] == "Beitrag Partner/in" for i in shared["incomes"])
    contracts = client.get("/api/contracts").json()
    assert contracts["monthly_out"] > 0
    netflix = next(c for c in contracts["items"] if c["name"] == "Netflix")
    letter = client.get(f"/api/contracts/{netflix['id']}/letter").json()
    assert "Kündigung Netflix" in letter["subject"] and "NFLX-332211" in letter["text"]
    # Real accounts and demo data are never mixed.
    client.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "50"}, headers=H)
    assert client.post("/api/demo/load", headers=H).status_code == 400


def test_apple_pay_hook_needs_the_secret_link(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    # The link is shown once, after „Link erneuern“; only its hash is stored (security-model §3.15).
    assert "path" not in client.get("/api/wallet").json()
    path = client.post("/api/wallet/token", headers=H).json()["path"]
    anonymous = TestClient(client.app)
    assert anonymous.post("/api/hooks/wallet/falsch", content='{"amount":"1,00 €"}').status_code == 404
    response = anonymous.post(path, content='{"amount":"4,20 €","merchant":"Bäcker","card":"Visa"}')
    assert response.status_code == 200
    pending = client.get("/api/transactions?kind=pending").json()["items"]
    assert pending[0]["amount_cents"] == -420


def test_csv_upload_creates_the_account(client):
    from .test_connectors import DKB_GIRO

    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    result = client.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H).json()
    assert result["inserted"] == 3
    account = client.get("/api/accounts").json()[0]
    # The API shows the IBAN masked (security-model §3.23); the database keeps it for matching.
    assert account["iban"] == "DE…5678" and account["balance_cents"] == 500001
    assert client.app.state.ks.db.scalar("SELECT iban FROM accounts WHERE id=?", (account["id"],)) == "DE02120300000012345678"
    again = client.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H).json()
    assert again["inserted"] == 0


def test_csv_export_neutralises_formulas(client):
    from kassensturz import export

    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    # A manual account that is no cash book: a cash book takes no booking from before its first day (RN4-03).
    account = client.post("/api/accounts", json={"name": "Haushaltskasse", "type": "other"}, headers=H).json()["id"]
    client.post("/api/transactions", json={"account_id": account, "amount": "1,00", "date": "2026-11-01",
                                           "counterparty": '=HYPERLINK("https://evil.example")'}, headers=H)
    # No export over the network any more (security-model §3.13); only `kassensturz export` in the Terminal.
    assert client.get("/api/export/transactions.csv").status_code == 404
    assert client.get("/api/export/backup").status_code == 404
    data, count = export.render(client.app.state.ks.db)
    assert count == 1 and "'=HYPERLINK" in data.decode("utf-8-sig")


def test_contract_note_can_be_cleared(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    created = client.post("/api/contracts", json={"name": "Fitnessstudio", "amount": "29,90", "interval": "monthly",
                                                  "next_date": "2026-12-01"}, headers=H).json()
    assert client.patch(f"/api/contracts/{created['id']}", json={"note": "Kündigen?"}, headers=H).status_code == 200
    assert client.patch(f"/api/contracts/{created['id']}", json={"note": "", "term_end": ""}, headers=H).status_code == 200
    contract = client.get(f"/api/contracts/{created['id']}").json()
    assert contract["note"] == "" and contract["term_end"] is None


# ---------------------------------------------------------------- read-only bank access (security-model §3.2–§3.4, §3.16)

import json  # noqa: E402
import time  # noqa: E402

from kassensturz.connectors import enablebanking as eb  # noqa: E402

from .eb_fake import FakeEB, FakeResponse, in_days, signing_key  # noqa: E402

PASSWORD = "lang-genug-1"


@pytest.fixture
def owner(client):
    client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
    return client


@pytest.fixture
def fake_eb(monkeypatch):
    fake = FakeEB({
        ("GET", "/aspsps"): FakeResponse(200, {"aspsps": [{"name": "DKB", "country": "DE", "maximum_consent_validity": 180 * 86400}]}),
        ("POST", "/auth"): FakeResponse(200, {"url": "https://tilisy.enablebanking.com/welcome?sessionid=1"}),
        ("POST", "/sessions"): FakeResponse(200, {"session_id": "sess-1", "accounts": [
            {"uid": "acc-1", "account_id": {"iban": "DE02120300000012345678"}, "cash_account_type": "CACC", "name": "Max Mustermann"}],
            "access": {"valid_until": in_days(180)}}),
        ("GET", "/accounts/acc-1/transactions"): FakeResponse(200, {"transactions": []}),
        ("GET", "/accounts/acc-1/balances"): FakeResponse(200, {"balances": [{"balance_type": "CLBD", "balance_amount": {"amount": "100.00"}}]}),
        ("DELETE", "/sessions/sess-1"): FakeResponse(200, {}),
    })
    monkeypatch.setattr("kassensturz.net.session", lambda: fake)
    return fake


def add_eb(client, state=None, **config):
    """An Enable Banking connection as `kassensturz bank` leaves it (tests cannot create one over the API)."""
    ks = client.app.state.ks
    state = state or {}
    blob = ks.security.encrypt({"secrets": {"private_key": signing_key()}, "state": state})
    settings = {"app_id": "app-1", "bank": "DKB", "country": "DE", "checked_at": "2026-11-01T00:00:00+00:00", **config}
    consent = state.get("valid_until") if state.get("session_id") else None
    return ks.db.execute(
        "INSERT INTO connections(type, name, config, vault_blob, consent_until, status, created_at) "
        "VALUES('enablebanking', 'DKB', ?, ?, ?, 'ok', '2026-11-01T00:00:00Z')",
        (json.dumps(settings), blob, consent)).lastrowid


def vault_state(client, connection_id):
    ks = client.app.state.ks
    row = ks.db.one("SELECT vault_blob FROM connections WHERE id=?", (connection_id,))
    return ks.security.decrypt(row["vault_blob"])["state"]


def wait_for(client, job_id, seconds=10):
    job = client.app.state.ks.jobs.get(job_id)
    deadline = time.time() + seconds
    while job.finished_at is None and time.time() < deadline:
        time.sleep(0.02)
    return job


def test_no_connection_can_be_created_over_the_network(owner):
    for body in ({"type": "fints", "name": "DKB", "values": {"user": "max", "pin": "geheim"}},
                 {"type": "enablebanking", "values": {"app_id": "x", "private_key": "-----BEGIN PRIVATE KEY-----"}}):
        assert owner.post("/api/connections", json=body, headers=H).status_code in (404, 405)
    assert owner.app.state.ks.db.scalar("SELECT COUNT(*) FROM connections") == 0
    connectors = owner.get("/api/connectors").json()
    assert [c["type"] for c in connectors] == ["enablebanking"]
    assert connectors[0]["fields"] == [] and connectors[0]["setup"] == "terminal"


def test_connection_settings_accept_no_credentials(owner):
    connection_id = add_eb(owner)
    for body in ({"values": {"app_id": "other"}}, {"values": {}}, {"private_key": "x"}, {"app_id": "x"},
                 {"name": "DKB", "redirect_url": "https://evil.example/cb"}, {"pin": "1234"}):
        response = owner.patch(f"/api/connections/{connection_id}", json=body, headers=H)
        assert response.status_code == 400, body
        # One calm sentence; the command `kassensturz bank` is shown in the app's own command block.
        assert response.json()["detail"].endswith("Den Bankzugang richtest du am Mac ein.")
    assert owner.patch(f"/api/connections/{connection_id}", json=[1], headers=H).status_code == 400
    assert owner.patch(f"/api/connections/{connection_id}", json={"name": "x" * 61}, headers=H).status_code == 400
    assert owner.patch(f"/api/connections/{connection_id}", json={"auto_sync": "ja"}, headers=H).status_code == 400
    assert owner.patch(f"/api/connections/{connection_id}", json={"name": " DKB privat ", "auto_sync": False}, headers=H).status_code == 200
    row = owner.app.state.ks.db.one("SELECT name, auto_sync, config FROM connections WHERE id=?", (connection_id,))
    assert row["name"] == "DKB privat" and row["auto_sync"] == 0 and json.loads(row["config"])["app_id"] == "app-1"


def test_manual_consent_completion_and_job_answers_are_gone(owner):
    connection_id = add_eb(owner)
    assert owner.post(f"/api/connections/{connection_id}/authorize/complete", json={"url": "https://x?code=1"},
                      headers=H).status_code == 404
    assert owner.post("/api/jobs/abc/answer", json={"value": "123456"}, headers=H).status_code == 404
    assert owner.get("/api/nirgends").status_code == 404
    assert owner.post("/api/nirgends", headers=H).json() == {"detail": "Nicht gefunden."}
    paths = {route.path for route in owner.app.routes}
    assert not any("answer" in p or "authorize/complete" in p for p in paths)


def test_jobs_have_no_prompt(owner, fake_eb):
    connection_id = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
    job = owner.post(f"/api/connections/{connection_id}/sync", headers=H).json()
    assert "prompt" not in job
    assert wait_for(owner, job["id"]).status == "done"
    listed = owner.get(f"/api/jobs/{job['id']}").json()
    assert "prompt" not in listed and listed["status"] == "done"


def test_consent_can_be_renewed_only_in_its_last_14_days(owner, fake_eb):
    valid = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(60)})
    response = owner.post(f"/api/connections/{valid}/authorize", headers=H)
    assert response.status_code == 409 and response.json()["renewal_allowed"] is False
    assert fake_eb.calls == []  # not even Enable Banking was asked
    listed = {c["id"]: c for c in owner.get("/api/connections").json()}
    assert listed[valid]["renewal_allowed"] is False

    ending = add_eb(owner, {"session_id": "sess-2", "accounts": [{"uid": "acc-2"}], "valid_until": in_days(10)})
    expired = add_eb(owner, {"session_id": "sess-3", "accounts": [{"uid": "acc-3"}], "valid_until": in_days(-3)})
    fresh = add_eb(owner)
    for connection_id in (ending, expired, fresh):
        response = owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
        assert response.status_code == 200, response.json()
        assert response.json()["url"].startswith("https://tilisy.enablebanking.com/")
    listed = {c["id"]: c for c in owner.get("/api/connections").json()}
    assert listed[ending]["renewal_allowed"] and listed[expired]["renewal_allowed"] and listed[fresh]["renewal_allowed"]


def test_consent_is_completed_only_by_the_callback_with_a_fresh_single_use_state(owner, fake_eb):
    connection_id = add_eb(owner)
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    auth = next(c for c in fake_eb.calls if c["path"] == "/auth")
    assert auth["body"]["redirect_url"] == "http://localhost:8484/api/eb/callback"
    token = auth["body"]["state"]
    anonymous = TestClient(owner.app)  # Safari after the bank: no Kassensturz cookie
    assert anonymous.get("/api/eb/callback?state=falsch-falsch-falsch&code=abc").status_code == 400
    page = anonymous.get(f"/api/eb/callback?state={token}&code=abc")
    assert page.status_code == 200 and "verbunden." in page.text and "<a href" not in page.text
    assert vault_state(owner, connection_id)["session_id"] == "sess-1"
    again = anonymous.get(f"/api/eb/callback?state={token}&code=abc")
    assert again.status_code == 400 and "schon benutzt" in again.text
    assert [c["path"] for c in fake_eb.calls].count("/sessions") == 1
    row = owner.app.state.ks.db.one("SELECT consent_until, status FROM connections WHERE id=?", (connection_id,))
    assert row["consent_until"] and row["status"] in ("authorized", "ok")


def test_an_old_or_refused_consent_state_does_nothing(owner, fake_eb, monkeypatch):
    monkeypatch.setattr(eb, "STATE_LIFETIME", -1)
    connection_id = add_eb(owner)
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    token = next(c for c in fake_eb.calls if c["path"] == "/auth")["body"]["state"]
    page = owner.get(f"/api/eb/callback?state={token}&code=abc")
    assert page.status_code == 400 and "30 Minuten" in page.text
    assert "session_id" not in vault_state(owner, connection_id) and "/sessions" not in [c["path"] for c in fake_eb.calls]

    monkeypatch.setattr(eb, "STATE_LIFETIME", 1800)
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    token = [c for c in fake_eb.calls if c["path"] == "/auth"][-1]["body"]["state"]
    page = owner.get(f"/api/eb/callback?state={token}&error=access_denied&error_description=Ruf+sofort+0800+123+an")
    assert page.status_code == 400 and "abgelehnt" in page.text and "0800" not in page.text
    assert "auth_state" not in vault_state(owner, connection_id)  # used up
    page = owner.get("/api/eb/callback?state=x&error=%3Cscript%3E&error_description=%3Cscript%3Ealert(1)%3C/script%3E")
    assert "<script" not in page.text and "Die Bank hat die Freigabe nicht erteilt." in page.text


def test_enable_bankings_own_words_never_reach_the_owner(owner, fake_eb):
    fake_eb.routes[("GET", "/accounts/acc-1/transactions")] = FakeResponse(
        500, {"message": "Ihr Konto ist gesperrt. Rufen Sie sofort +49 30 999 an.", "error": "INTERNAL"})
    connection_id = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
    job = owner.post(f"/api/connections/{connection_id}/sync", headers=H).json()
    finished = wait_for(owner, job["id"])
    assert finished.status == "error" and finished.error == eb.MESSAGES["unavailable"]
    connection = next(c for c in owner.get("/api/connections").json() if c["id"] == connection_id)
    assert connection["last_error"] == eb.MESSAGES["unavailable"]
    db = owner.app.state.ks.db
    texts = json.dumps([connection, owner.get(f"/api/jobs/{job['id']}").json(), db.all("SELECT * FROM sync_log"),
                        owner.get("/api/overview").json()["attention"]])
    assert "+49" not in texts and "gesperrt" not in texts


def test_unexpected_errors_show_a_generic_text(owner, fake_eb):
    fake_eb.routes[("GET", "/accounts/acc-1/transactions")] = RuntimeError("/home/max/geheimer/pfad acc-1 kaputt")
    connection_id = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
    job = owner.post(f"/api/connections/{connection_id}/sync", headers=H).json()
    finished = wait_for(owner, job["id"])
    assert finished.status == "error" and "geheimer" not in finished.error and "geheimer" not in json.dumps(finished.log)
    assert "geheimer" not in owner.app.state.ks.db.scalar("SELECT last_error FROM connections WHERE id=?", (connection_id,))


def test_ending_the_consent(owner, fake_eb):
    connection_id = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
    response = owner.post(f"/api/connections/{connection_id}/revoke", headers=H)
    assert response.json() == {"result": "revoked"}
    assert "DELETE /sessions/sess-1" in fake_eb.paths()
    assert "session_id" not in vault_state(owner, connection_id)
    assert owner.app.state.ks.db.scalar("SELECT consent_until FROM connections WHERE id=?", (connection_id,)) is None
    assert owner.post(f"/api/connections/{connection_id}/revoke", headers=H).json() == {"result": "no_session"}

    fake_eb.routes[("DELETE", "/sessions/sess-9")] = FakeResponse(503, {"message": "später"})
    other = add_eb(owner, {"session_id": "sess-9", "accounts": [{"uid": "acc-9"}], "valid_until": in_days(100)})
    response = owner.post(f"/api/connections/{other}/revoke", headers=H)
    assert response.status_code == 502 and response.json()["result"] == "not_revoked"
    assert "im Control Panel von Enable Banking" in response.json()["detail"]
    assert vault_state(owner, other)["session_id"] == "sess-9"

    deleted = owner.delete(f"/api/connections/{connection_id}", headers=H).json()
    assert deleted == {"ok": True, "bank": "no_session"}


def test_the_connection_list_has_no_secret_and_no_raw_config(owner):
    add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
    item = owner.get("/api/connections").json()[0]
    assert set(item) == {"id", "type", "name", "label", "bank", "status", "last_sync_at", "last_error", "auto_sync",
                         "created_at", "needs_authorization", "auto_hours", "setup_complete", "valid_until",
                         "consent_max_days", "renewal_allowed", "accounts", "job", "status_kind", "error_text"}
    text = json.dumps(item)
    assert "PRIVATE" not in text and "app-1" not in text and "sess-1" not in text
    assert item["setup_complete"] is True and item["auto_hours"] >= 6


def test_unattended_syncs_are_at_most_every_six_hours(owner):
    ks = owner.app.state.ks
    connection_id = add_eb(owner)
    ks.db.set_setting("sync_hours", 1)
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?",
                  (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 3600)), connection_id))
    assert ks.sync.due() == []
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?",
                  (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7 * 3600)), connection_id))
    assert ks.sync.due() == [connection_id]


def test_the_redirect_url_follows_the_pinned_host(owner, fake_eb):
    owner.app.state.ks.db.set_setting("tailnet", {"host": "mbp-7f3a.tail1234.ts.net"})
    connection_id = add_eb(owner)
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    auth = next(c for c in fake_eb.calls if c["path"] == "/auth")
    assert auth["body"]["redirect_url"] == "https://mbp-7f3a.tail1234.ts.net/api/eb/callback"
    owner.app.state.ks.db.set_setting("tailnet", {"host": "evil.example/x?"})
    from kassensturz.sync import eb_redirect_url

    with pytest.raises(ValueError):
        eb_redirect_url(owner.app.state.ks.db, mac_mode=True)


def test_request_bodies_are_capped_before_reading(owner):
    assert owner.post("/api/auth/login", content=b'{"password": "' + b"x" * 5000 + b'"}',
                      headers={**H, "Content-Type": "application/json"}).status_code == 413
    big = json.dumps({"name": "x" * (300 * 1024)})
    assert owner.post("/api/accounts", content=big, headers={**H, "Content-Type": "application/json"}).status_code == 413
    assert owner.post("/api/hooks/wallet/abc", content=b"x" * (21 * 1024)).status_code == 413

    def chunks():  # no Content-Length: the stream itself is counted
        for _ in range(300):
            yield b"x" * 1024

    assert owner.post("/api/accounts", content=chunks(), headers={**H, "Content-Type": "application/json"}).status_code == 413
    assert owner.post("/api/accounts", json={"name": "Bargeld", "type": "cash"}, headers=H).status_code == 200
    response = owner.post("/api/auth/login", content=b"x" * 5000, headers={**H, "Content-Type": "application/json"})
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_a_database_with_old_credentials_serves_nothing(tmp_path):
    from .test_migration import make_old_database

    path = make_old_database(tmp_path)
    db = Database(path)
    assert db.security_migration_pending
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        for url in ("/api/overview", "/api/accounts", "/api/connections", "/api/eb/callback?state=x&code=y"):
            response = c.get(url)
            assert response.status_code == 503 and response.json()["blocked"] == "migration", url
        assert c.post("/api/auth/login", json={"password": "alt-passwort-1"}, headers=H).status_code == 503
        assert c.get("/api/health").json() == {"ok": True}
        assert c.get("/api/auth/state").json()["blocked"] == "migration"
        assert c.get("/").status_code == 200  # the app shell explains it
    db.close()


def test_a_mac_installation_waits_for_kassensturz_setup(tmp_path):
    from kassensturz import security_migration

    from .gate_helpers import AllClear, gate_client, pins

    config = Config(data_dir=tmp_path)
    config.mode = "mac"
    db = Database(":memory:")
    db.set_setting("tailnet", pins())
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    with gate_client(app) as c:
        assert c.get("/api/overview").status_code == 503
        assert c.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 503
        security_migration.prepare(db, tmp_path, tempdir=tmp_path / "tmp-none")
        security_migration.finish(db, "ein-langes-neues-passwort", old_vault_key=None)
        assert c.get("/api/auth/state").json()["blocked"] is None
        assert c.get("/api/overview").status_code == 401  # served again, after login
    db.close()


def test_a_running_sync_never_undoes_a_new_consent(owner, fake_eb):
    from kassensturz.jobs import Job

    ks = owner.app.state.ks
    connection_id = add_eb(owner, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(10)})
    ctx = ks.sync._context(connection_id, Job("sync", interactive=False))  # a sync starts with the old state
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)  # meanwhile: a renewal starts
    ctx.state["history_loaded"] = True
    ks.sync._merge_sync_state(connection_id, ctx)
    state = vault_state(owner, connection_id)
    assert state["auth_state"] and state["history_loaded"] is True  # both kept

    token = state["auth_state"]
    TestClient(owner.app).get(f"/api/eb/callback?state={token}&code=abc")  # the new consent arrives (sess-1 again in the fake)
    running = ks.jobs.running_for(connection_id)  # the callback starts a sync; the direct _save below takes no lock
    if running is not None:
        # On a busy machine the sync can take a while: it must be over before the test writes on its own.
        assert wait_for(owner, running.id, seconds=120).finished_at is not None
    secrets, current = ks.sync._vault(ks.db.one("SELECT * FROM connections WHERE id=?", (connection_id,)))
    current["session_id"] = "sess-2"
    ks.sync._save(connection_id, secrets, current)
    ctx.state["session_invalid"] = True  # the old sync ends with "consent gone" for the OLD session
    ks.sync._merge_sync_state(connection_id, ctx)
    state = vault_state(owner, connection_id)
    assert state["session_id"] == "sess-2" and "session_invalid" not in state


def test_the_server_never_reads_a_key_file(tmp_path):
    from cryptography.fernet import Fernet

    (tmp_path / ".vaultkey").write_bytes(Fernet.generate_key())
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    assert app.state.ks.security.unlocked is False and not hasattr(app.state.ks.security, "keyfile")
    db.close()


# -- the public test copy: no visitor can affect another (lead decision 3, api-contract §3.1) ----------------------


@pytest.fixture
def test_copy(tmp_path, monkeypatch):
    from .auth_helpers import fast_scrypt

    fast_scrypt(monkeypatch)
    monkeypatch.delenv("KASSENSTURZ_INITIAL_PASSWORD", raising=False)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path, test_instance=True), db=db, scheduler=False)
    with TestClient(app) as first, TestClient(app) as second:
        for visitor in (first, second):
            assert visitor.post("/api/auth/login", json={"password": "kassensturz-demo"}, headers=H).status_code == 200
        yield first, second
    db.close()


def test_the_test_copy_refuses_the_notfall_sperre_and_logout_everywhere(test_copy):
    first, second = test_copy
    answer = first.post("/api/emergency", headers=H)
    assert answer.status_code == 403
    assert answer.json()["detail"] == ("In der Testversion ausgeschaltet. In deinem Kassensturz am Mac beendet die "
                                       "Notfall-Sperre sofort alle Anmeldungen.")
    assert first.post("/api/emergency/bank", json={"password": "kassensturz-demo"}, headers=H).status_code == 403
    answer = first.post("/api/logout-everywhere", json={"rotate_wallet": True}, headers=H)
    assert answer.status_code == 403
    assert answer.json()["detail"] == ("In der Testversion ausgeschaltet. In deinem Kassensturz am Mac meldet das alle "
                                       "Geräte ab.")
    for visitor in (first, second):
        state = visitor.get("/api/auth/state").json()
        assert state["blocked"] is None and state["logged_in"] is True
        assert visitor.get("/api/overview").status_code == 200  # nobody was locked or logged out


def test_on_the_test_copy_each_visitor_sees_and_ends_only_his_own_session(test_copy):
    first, second = test_copy
    mine = first.get("/api/sessions").json()
    theirs = second.get("/api/sessions").json()
    assert len(mine) == 1 and mine[0]["current"] is True
    assert len(theirs) == 1 and theirs[0]["current"] is True and theirs[0]["id"] != mine[0]["id"]
    assert first.delete(f"/api/sessions/{theirs[0]['id']}", headers=H).status_code == 404
    assert second.get("/api/overview").status_code == 200  # still logged in
    assert first.delete(f"/api/sessions/{mine[0]['id']}", headers=H).json() == {"ok": True, "current": True}
    assert first.get("/api/overview").status_code == 401
    assert second.get("/api/overview").status_code == 200


def test_on_the_mac_the_session_list_still_shows_every_session(tmp_path, monkeypatch):
    from .auth_helpers import fast_scrypt

    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as first, TestClient(app) as second:
        first.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
        second.post("/api/auth/login", json={"password": "lang-genug-1"}, headers=H)
        listed = first.get("/api/sessions").json()
        assert len(listed) == 2
        other = next(s for s in listed if not s["current"])
        assert first.delete(f"/api/sessions/{other['id']}", headers=H).json() == {"ok": True, "current": False}
        assert second.get("/api/overview").status_code == 401
    db.close()


def test_a_letter_for_a_contract_paid_through_paypal_goes_to_the_provider(client):
    """B05: the demo Spotify subscription is paid through PayPal; the letter must neither go to PayPal nor revoke
    PayPal's mandate (which would stop every other PayPal debit). Netflix (a direct debit) keeps both."""
    from urllib.parse import unquote

    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    client.post("/api/demo/load", headers=H)
    items = client.get("/api/contracts").json()["items"]
    spotify = next(c for c in items if c["name"] == "Spotify")
    netflix = next(c for c in items if c["name"] == "Netflix")
    client.patch(f"/api/contracts/{spotify['id']}", json={"provider_email": "kuendigung@spotify.example"}, headers=H)
    letter = client.get(f"/api/contracts/{spotify['id']}/letter").json()
    lines = letter["text"].splitlines()
    recipient = lines[lines.index("[PLZ Ort]") + 2]
    assert recipient == "Spotify"
    assert "PayPal" not in letter["text"] and "Mandatsreferenz" not in letter["text"]
    assert letter["mailto"] and "PayPal" not in unquote(letter["mailto"]) and "Mandatsreferenz" not in unquote(letter["mailto"])
    assert unquote(letter["mailto"]).replace("\r\n", "\n").endswith(letter["text"])
    client.patch(f"/api/contracts/{spotify['id']}", json={"user_name": "Spotify Premium"}, headers=H)
    lines = client.get(f"/api/contracts/{spotify['id']}/letter").json()["text"].splitlines()
    assert lines[lines.index("[PLZ Ort]") + 2] == "Spotify Premium"  # the owner's own name for it
    letter = client.get(f"/api/contracts/{netflix['id']}/letter").json()
    lines = letter["text"].splitlines()
    assert lines[lines.index("[PLZ Ort]") + 2] == "Netflix International B.V."
    assert "Das SEPA-Lastschriftmandat (Mandatsreferenz NFLX-332211) widerrufe ich zum Vertragsende." in letter["text"]
