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
    assert client.post("/api/auth/setup", json={"password": "kurz"}).status_code == 401
    assert client.post("/api/auth/setup", json={"password": "lang-genug-1"}).status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.post("/api/refresh").status_code == 403
    assert client.post("/api/refresh", headers=H).status_code == 200
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/auth/login", json={"password": "falsch"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "lang-genug-1"}).status_code == 200


def test_demo_household_through_the_api(client):
    client.post("/api/auth/setup", json={"password": "lang-genug-1"})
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
    client.post("/api/auth/setup", json={"password": "lang-genug-1"})
    path = client.get("/api/wallet").json()["path"]
    anonymous = TestClient(client.app)
    assert anonymous.post("/api/hooks/wallet/falsch", content='{"amount":"1,00 €"}').status_code == 404
    response = anonymous.post(path, content='{"amount":"4,20 €","merchant":"Bäcker","card":"Visa"}')
    assert response.status_code == 200
    pending = client.get("/api/transactions?kind=pending").json()["items"]
    assert pending[0]["amount_cents"] == -420


def test_csv_upload_creates_the_account(client):
    from .test_connectors import DKB_GIRO

    client.post("/api/auth/setup", json={"password": "lang-genug-1"})
    result = client.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H).json()
    assert result["inserted"] == 3
    account = client.get("/api/accounts").json()[0]
    assert account["iban"] == "DE02120300000012345678" and account["balance_cents"] == 500001
    again = client.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H).json()
    assert again["inserted"] == 0
