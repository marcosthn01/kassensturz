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
    assert client.post("/api/auth/setup", json={"password": "kurz"}, headers=H).status_code == 401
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
    path = client.get("/api/wallet").json()["path"]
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
    assert account["iban"] == "DE02120300000012345678" and account["balance_cents"] == 500001
    again = client.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H).json()
    assert again["inserted"] == 0


def test_changing_the_server_of_a_connection_needs_the_password_again(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    created = client.post("/api/connections", json={"type": "fints", "name": "DKB", "values": {
        "user": "max", "pin": "geheim", "product_id": "ABC"}}, headers=H).json()
    moved = client.patch(f"/api/connections/{created['id']}", json={"values": {"server": "https://evil.example/fints"}}, headers=H)
    assert moved.status_code == 400
    plain = client.patch(f"/api/connections/{created['id']}", json={"values": {"server": "http://evil.example"}, "pin": "x"}, headers=H)
    assert plain.status_code == 400
    renamed = client.patch(f"/api/connections/{created['id']}", json={"name": "DKB privat", "values": {}}, headers=H)
    assert renamed.status_code == 200


def test_csv_export_neutralises_formulas(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    account = client.post("/api/accounts", json={"name": "Bargeld", "type": "cash"}, headers=H).json()["id"]
    client.post("/api/transactions", json={"account_id": account, "amount": "1,00", "date": "2026-11-01",
                                           "counterparty": '=HYPERLINK("https://evil.example")'}, headers=H)
    text = client.get("/api/export/transactions.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text


def test_contract_note_can_be_cleared(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers=H)
    created = client.post("/api/contracts", json={"name": "Fitnessstudio", "amount": "29,90", "interval": "monthly",
                                                  "next_date": "2026-12-01"}, headers=H).json()
    assert client.patch(f"/api/contracts/{created['id']}", json={"note": "Kündigen?"}, headers=H).status_code == 200
    assert client.patch(f"/api/contracts/{created['id']}", json={"note": "", "term_end": ""}, headers=H).status_code == 200
    contract = client.get(f"/api/contracts/{created['id']}").json()
    assert contract["note"] == "" and contract["term_end"] is None
