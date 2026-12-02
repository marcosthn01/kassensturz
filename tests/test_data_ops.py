"""B4 data & ops: Apple-Pay link hardening (security-model §3.15), data minimisation (§3.23), Trade Republic
holdings from the CSV export (§3.1, `tr-csv-holdings`) and the German command line."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.connectors.csv_import import parse_csv
from kassensturz.db import Database
from kassensturz.engine.wealth import tr_holdings

from .auth_helpers import fast_scrypt

H = {"X-Kassensturz": "1"}
PASSWORD = "lang-genug-1"
FULL_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")


@pytest.fixture
def owner(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        assert c.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
        yield c
    db.close()


# -- Apple Pay link -----------------------------------------------------------------------------------


def test_only_the_hash_is_stored_and_the_link_is_shown_once(owner):
    db = owner.app.state.ks.db
    wallet = owner.get("/api/wallet").json()
    assert "path" not in wallet and "file" not in wallet and wallet["has_link"] is False
    assert db.get_setting("wallet_token") is None  # a GET creates nothing
    first = owner.post("/api/wallet/token", headers=H).json()
    token = first["path"].rsplit("/", 1)[1]
    assert "nur einmal" in first["detail"]
    assert db.get_setting("wallet_token") is None
    assert db.get_setting("wallet_token_hash") == hashlib.sha256(token.encode()).hexdigest()
    assert token not in json.dumps({row["key"]: row["value"] for row in db.all("SELECT key, value FROM settings")})
    assert owner.get("/api/wallet").json()["has_link"] is True
    assert "path" not in owner.get("/api/wallet").text and token not in owner.get("/api/wallet").text
    anonymous = TestClient(owner.app)
    assert anonymous.post(first["path"], content='{"amount": "2,50 €", "merchant": "Kiosk"}').status_code == 200
    second = owner.post("/api/wallet/token", headers=H).json()
    assert anonymous.post(first["path"], content='{"amount": "2,50 €"}').status_code == 404  # the old link is dead
    assert anonymous.post(second["path"], content='{"amount": "2,50 €"}').status_code == 200


def test_the_hook_is_rate_limited(owner):
    path = owner.post("/api/wallet/token", headers=H).json()["path"]
    anonymous = TestClient(owner.app)
    codes = [anonymous.post(path, content='{"amount": "1,00 €"}').status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    # Wrong links never count against the owner's quota and never tell anything.
    assert anonymous.post("/api/hooks/wallet/" + "x" * 300, content="{}").status_code in (404, 413)


def test_an_old_plain_token_is_hashed_at_start(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    db.set_setting("wallet_token", "alter-token-aus-der-vorigen-version")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    assert db.get_setting("wallet_token") is None
    assert db.get_setting("wallet_token_hash") == hashlib.sha256(b"alter-token-aus-der-vorigen-version").hexdigest()
    with TestClient(app) as c:
        # The Shortcut the owner already has keeps working.
        assert c.post("/api/hooks/wallet/alter-token-aus-der-vorigen-version", content='{"amount": "1,00 €"}').status_code == 200
    db.close()


def test_no_payment_file_path_over_the_network(owner):
    assert owner.patch("/api/wallet", json={"file": "/Users/max/.ssh/id_ed25519"}, headers=H).status_code == 400
    assert owner.patch("/api/settings", json={"wallet_file": "/tmp/x.txt"}, headers=H).status_code == 400
    assert owner.app.state.ks.db.get_setting("wallet_file") is None
    assert owner.patch("/api/wallet", json={"default_account": None}, headers=H).status_code == 200
    assert "wallet_file" not in owner.get("/api/settings").json()


def test_the_link_needs_step_up(tmp_path, monkeypatch):
    from kassensturz import security

    fast_scrypt(monkeypatch)
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
        info = db.get_setting("sessions")
        for record in info.values():
            record["step_up_at"] = 0
            record["last_auth"] = 0
        db.set_setting("sessions", info)
        app.state.ks.security._seen.clear()
        r = c.post("/api/wallet/token", headers={**H, "X-Kassensturz-Activity": "1"})
        assert r.status_code == 403 and r.json().get("step_up") is True
        assert db.get_setting("wallet_token_hash") is None
    db.close()
    assert security.STEP_UP_SECONDS == 120


# -- data minimisation -----------------------------------------------------------------------------------


@pytest.fixture
def household(owner):
    from .test_connectors import DKB_GIRO

    db = owner.app.state.ks.db
    assert owner.post("/api/demo/load", headers=H).status_code == 200
    db.execute("UPDATE accounts SET demo=0")  # pretend these are real, then add a real CSV import
    owner.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H)
    tx = db.scalar("SELECT id FROM transactions WHERE amount_cents<0 ORDER BY id LIMIT 1")
    db.execute("INSERT INTO emails(tx_id, date, sender_name, sender_addr, subject, amounts, kind, message_id, created_at) "
               "VALUES(?, '2026-11-01', 'Shop', 'rechnung@shop.example', 'Deine Rechnung', '[420]', 'receipt', 'm1', "
               "'2026-11-01')", (tx,))
    assert db.scalar("SELECT tx_id FROM emails WHERE message_id='m1'") == tx
    return owner


def get_routes(app) -> list[str]:
    paths = []
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if path.startswith("/api/") and "GET" in methods and "{" not in path and path != "/api/eb/callback":
            paths.append(path)
    return sorted(paths)


def test_no_full_iban_in_any_api_response(household):
    db = household.app.state.ks.db
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE iban IS NOT NULL") > 0
    texts = {path: household.get(path).text for path in get_routes(household.app)}
    for tx in db.all("SELECT id FROM transactions ORDER BY counterparty_iban IS NULL, id LIMIT 20"):
        texts[f"/api/transactions/{tx['id']}"] = household.get(f"/api/transactions/{tx['id']}").text
    for contract in db.all("SELECT id FROM contracts LIMIT 10"):
        texts[f"/api/contracts/{contract['id']}"] = household.get(f"/api/contracts/{contract['id']}").text
    for account in db.all("SELECT id FROM accounts"):
        texts[f"/api/accounts?{account['id']}"] = household.get("/api/accounts").text
    assert len(texts) > 30
    for path, text in texts.items():
        found = FULL_IBAN.search(text)
        assert not found, (path, found.group(0) if found else None)


def test_no_mac_user_name_and_no_mail_address_in_responses(household, tmp_path):
    settings = household.get("/api/settings").json()
    assert not settings["data_dir"].startswith("/") or str(Path.home()) not in settings["data_dir"]
    tx = household.app.state.ks.db.scalar("SELECT tx_id FROM emails WHERE message_id='m1'")
    detail = household.get(f"/api/transactions/{tx}").json()
    assert detail["emails"] and "sender_addr" not in detail["emails"][0]
    assert "rechnung@shop.example" not in household.get(f"/api/transactions/{tx}").text


def test_hinweis_titles_never_contain_a_counterparty_name(household):
    db = household.app.state.ks.db
    names = {r["counterparty"] for r in db.all("SELECT DISTINCT counterparty FROM transactions WHERE length(counterparty) > 3")}
    names |= {r["merchant"] for r in db.all("SELECT DISTINCT merchant FROM transactions WHERE length(merchant) > 3")}
    insights = household.get("/api/insights").json()
    assert insights
    for item in insights:
        for name in names:
            assert name not in item["title"], (item["title"], name)


def test_explicit_fields_for_rules_and_categories(household):
    household.post("/api/rules", json={"pattern": "kiosk", "category_id": 2}, headers=H)
    rule = household.get("/api/rules").json()[0]
    assert set(rule) == {"id", "field", "op", "pattern", "category_id", "amount_sign", "source", "created_at", "category",
                         "merchant"}
    group = household.get("/api/categories").json()[0]
    assert set(group) == {"id", "key", "parent_id", "name", "kind", "icon", "color", "sort", "builtin", "children"}


# -- Trade Republic holdings from the CSV export ---------------------------------------------------------

TR_HEADER = ("datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,"
             "original_amount,original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,"
             "payment_reference,mcc_code\n")


def tr_row(when, category, kind, name, isin, shares, price, amount, tx_id):
    return f"{when}T10:00:00Z,{when},CASH,{category},{kind},ETF,{name},{isin},{shares},{price},{amount},,,EUR,,,,,{tx_id},,,,\n"


TR_FILE = TR_HEADER + "".join([
    tr_row("2026-01-05", "TRADING", "BUY", "MSCI World", "IE00B4L5Y983", "10", "80.00", "-801.00", "t1"),
    tr_row("2026-02-04", "TRADING", "SAVINGS_PLAN", "MSCI World", "IE00B4L5Y983", "1.234567", "81.0", "-100.00", "t2"),
    tr_row("2026-03-04", "TRADING", "SELL", "MSCI World", "IE00B4L5Y983", "5", "90.00", "449.00", "t3"),
    tr_row("2026-04-01", "TRADING", "BUY", "Apple", "US0378331005", "2", "150.00", "-300.00", "t4"),
    tr_row("2026-04-15", "CORPORATE_ACTION", "DIVIDEND", "Apple", "US0378331005", "2", "", "1.10", "t5"),
    tr_row("2026-05-01", "TRADING", "SAVINGS_PLAN", "MSCI World", "IE00B4L5Y983", "1", "95.50", "-95.50", "t6"),
    "2026-05-02T09:00:00Z,2026-05-02,CASH,CARD,CARD_TRANSACTION,,,,,,-12.50,,,EUR,,,,REWE,t7,REWE,,,5411\n",
    tr_row("2026-05-03", "TRADING", "GIFT", "Geschenk", "DE0007164600", "1", "", "0", "t8"),
])


def test_trades_keep_their_security_details():
    parsed = parse_csv(TR_FILE.encode())
    assert parsed.format == "traderepublic" and parsed.trades == 5
    by_uid = {t["uid"]: t for t in parsed.transactions}
    trade = by_uid["t1"]["raw"]["tr"]
    assert trade == {"isin": "IE00B4L5Y983", "name": "MSCI World", "shares": "10", "price": "80.00", "side": "buy",
                     "at": "2026-01-05T10:00:00Z", "gross": trade["gross"], "fee": trade["fee"], "tax": trade["tax"]}
    # The cash booking is what moved on the account: amount + fee + tax (the fee always a cost).
    assert by_uid["t1"]["amount_cents"] == trade["gross"] + trade["fee"] + trade["tax"] and trade["fee"] <= 0
    assert by_uid["t3"]["raw"]["tr"]["side"] == "sell"
    assert "raw" not in by_uid["t5"]  # a dividend is no trade, even with a share count
    assert "raw" not in by_uid["t7"]
    assert any("ohne Geldbetrag" in w for w in parsed.warnings)  # the gift


def test_tr_holdings_from_the_import_and_a_second_import_adds_nothing(owner):
    db = owner.app.state.ks.db
    first = owner.post("/api/import/csv", files={"file": ("tr.csv", TR_FILE.encode(), "text/csv")}, headers=H).json()
    assert first["inserted"] == 7 and first["depot_account_id"]
    depot = db.one("SELECT * FROM accounts WHERE id=?", (first["depot_account_id"],))
    assert depot["type"] == "depot" and depot["institution"] == "Trade Republic" and depot["include_liquid"] == 0
    positions = {p["isin"]: p for p in db.all("SELECT * FROM positions WHERE account_id=?", (depot["id"],))}
    assert set(positions) == {"IE00B4L5Y983", "US0378331005"}
    world = positions["IE00B4L5Y983"]
    assert world["quantity"] == pytest.approx(10 + 1.234567 - 5 + 1)  # buys minus sells, the dividend not counted
    assert world["price"] == pytest.approx(95.5)  # the last known price
    assert world["value_cents"] == round((10 + 1.234567 - 5 + 1) * 95.5 * 100)
    # Average cost: (801 + 100) × (1 − 5 / 11.234567) + 95.50
    assert world["cost_cents"] == round(90100 * (1 - 5 / 11.234567) + 9550)
    assert positions["US0378331005"]["quantity"] == 2 and positions["US0378331005"]["value_cents"] == 30000
    assert depot["balance_cents"] == world["value_cents"] + 30000
    before = db.all("SELECT * FROM positions ORDER BY isin")
    again = owner.post("/api/import/csv", files={"file": ("tr.csv", TR_FILE.encode(), "text/csv")}, headers=H).json()
    assert again["inserted"] == 0 and again["depot_account_id"] == depot["id"]
    assert db.all("SELECT * FROM positions ORDER BY isin") == before
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE institution='Trade Republic'") == 2
    wealth = owner.get("/api/wealth").json()
    assert {p["isin"] for p in wealth["positions"]} == {"IE00B4L5Y983", "US0378331005"}


def test_the_depot_price_date_is_the_time_of_the_price_not_of_the_import(owner):
    """B16: the prices of a TR export are its last trade prices; `updated_at` says when that price was paid."""
    db = owner.app.state.ks.db
    first = owner.post("/api/import/csv", files={"file": ("tr.csv", TR_FILE.encode(), "text/csv")}, headers=H).json()
    stamps = {p["isin"]: p["updated_at"] for p in owner.get("/api/wealth").json()["positions"]}
    assert stamps == {"IE00B4L5Y983": "2026-05-01T10:00:00Z", "US0378331005": "2026-04-01T10:00:00Z"}
    owner.post("/api/import/csv", files={"file": ("tr.csv", TR_FILE.encode(), "text/csv")}, headers=H)
    assert {p["isin"]: p["updated_at"] for p in db.all("SELECT isin, updated_at FROM positions WHERE account_id=?",
                                                      (first["depot_account_id"],))} == stamps
    from kassensturz.engine.wealth import price_time

    assert price_time("2026-05-01", None) == "2026-05-01"  # an export without a time: the date
    assert price_time("2026-05-01 12:30:00", None) == "2026-05-01T12:30:00Z"
    assert price_time("kaputt", "2026-03-02") == "2026-03-02"


def test_a_later_export_adds_to_the_history_and_a_full_sale_removes_the_position(owner):
    db = owner.app.state.ks.db
    owner.post("/api/import/csv", files={"file": ("tr.csv", TR_FILE.encode(), "text/csv")}, headers=H)
    later = TR_HEADER + tr_row("2026-06-01", "TRADING", "SELL", "Apple", "US0378331005", "2", "160.00", "319.00", "t9")
    result = owner.post("/api/import/csv", files={"file": ("tr2.csv", later.encode(), "text/csv")}, headers=H).json()
    assert result["inserted"] == 1
    assert {p["isin"] for p in db.all("SELECT isin FROM positions WHERE account_id=?", (result["depot_account_id"],))} == \
        {"IE00B4L5Y983"}


# -- a CSV import never lands in the sample household (lead decision 10, api-contract §3.13, §3.15) ------------


def _import(client, name: str, text: str, **form):
    return client.post("/api/import/csv", files={"file": (name, text.encode(), "text/csv")}, data=form, headers=H)


def test_with_the_demo_loaded_a_trade_republic_export_gets_its_own_real_account(owner):
    db = owner.app.state.ks.db
    assert owner.post("/api/demo/load", headers=H).status_code == 200
    demo_tr = db.scalar("SELECT id FROM accounts WHERE demo=1 AND institution='Trade Republic' AND type='giro'")
    result = _import(owner, "tr.csv", TR_FILE).json()
    assert result["inserted"] == 7 and result["account_id"] != demo_tr
    assert db.scalar("SELECT demo FROM accounts WHERE id=?", (result["account_id"],)) == 0
    assert db.scalar("SELECT demo FROM accounts WHERE id=?", (result["depot_account_id"],)) == 0
    assert db.scalar("SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id=t.account_id "
                     "WHERE a.demo=1 AND t.source='csv'") == 0
    assert owner.post("/api/demo/remove", headers=H).status_code == 200
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE source='csv'") == 7  # nothing real was deleted
    assert db.scalar("SELECT COUNT(*) FROM positions WHERE account_id=?", (result["depot_account_id"],)) == 2


def test_with_the_demo_loaded_a_dkb_export_with_a_sample_iban_is_not_put_into_the_sample_account(owner):
    from .test_connectors import DKB_GIRO

    db = owner.app.state.ks.db
    owner.post("/api/demo/load", headers=H)
    demo_giro = db.one("SELECT id, iban FROM accounts WHERE demo=1 AND name='DKB Girokonto'")
    assert demo_giro["iban"] == "DE02120300000012345678"  # the same IBAN as in the export
    result = _import(owner, "dkb.csv", DKB_GIRO).json()
    assert result["account_id"] != demo_giro["id"] and result["inserted"] == 3
    assert db.scalar("SELECT demo FROM accounts WHERE id=?", (result["account_id"],)) == 0
    owner.post("/api/demo/remove", headers=H)
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE account_id=?", (result["account_id"],)) == 3


def test_an_import_into_a_sample_account_is_refused(owner):
    db = owner.app.state.ks.db
    owner.post("/api/demo/load", headers=H)
    demo_tr = db.scalar("SELECT id FROM accounts WHERE demo=1 AND institution='Trade Republic' AND type='giro'")
    before = db.scalar("SELECT COUNT(*) FROM transactions")
    answer = _import(owner, "tr.csv", TR_FILE, account_id=str(demo_tr))
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Beispielkonten nehmen keine echten Umsätze auf. Wähl „Automatisch erkennen“ "
                                       "oder ein eigenes Konto.")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == before


def test_a_booking_typed_into_a_sample_account_survives_the_demo_removal(owner):
    db = owner.app.state.ks.db
    owner.post("/api/demo/load", headers=H)
    demo_giro = db.scalar("SELECT id FROM accounts WHERE demo=1 AND name='DKB Girokonto'")
    demo_visa = db.scalar("SELECT id FROM accounts WHERE demo=1 AND name='DKB Visa Kreditkarte'")
    typed = owner.post("/api/transactions", json={"account_id": demo_giro, "amount": "12,34", "counterparty": "Bäcker"},
                       headers=H).json()["id"]
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE account_id=? AND source='demo'", (demo_giro,)) > 50
    assert owner.post("/api/demo/remove", headers=H).status_code == 200
    kept = db.one("SELECT * FROM accounts WHERE id=?", (demo_giro,))
    assert kept is not None and kept["demo"] == 0 and kept["connection_id"] is None
    assert db.one("SELECT amount_cents FROM transactions WHERE id=?", (typed,))["amount_cents"] == -1234
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE source='demo'") == 0
    assert kept["balance_cents"] == -1234  # the sum of what stays
    assert db.one("SELECT 1 FROM accounts WHERE id=?", (demo_visa,)) is None  # untouched sample accounts are gone
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE demo=1") == 0
    assert owner.get("/api/onboarding").json()["demo"] is False


def test_a_sale_without_its_purchase_is_reported_not_stored(db):
    from kassensturz.engine.importer import ensure_account, upsert_transactions

    account = ensure_account(db, connection_id=None, external_id="tr", name="TR", institution="Trade Republic", type="giro")
    parsed = parse_csv((TR_HEADER + tr_row("2026-06-01", "TRADING", "SELL", "Apple", "US0378331005", "2", "160", "319", "x")).encode())
    upsert_transactions(db, account, parsed.transactions, "csv")
    result = tr_holdings(db, account)
    assert result["positions"] == 0 and "fehlen ältere Käufe" in result["warnings"][0]
    assert db.scalar("SELECT COUNT(*) FROM positions") == 0
    assert tr_holdings(db, ensure_account(db, connection_id=None, external_id="leer", name="Leer", institution="X",
                                          type="giro"))["account_id"] is None


# -- the German command line ----------------------------------------------------------------------------


def test_help_lists_every_command_in_german():
    result = subprocess.run([sys.executable, "-m", "kassensturz", "--help"], capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parent.parent, timeout=60)
    assert result.returncode == 0
    text = result.stdout
    for command in ("serve", "check", "export", "sicherung", "wiederherstellen", "bank", "umstieg", "demo",
                    "reset-password", "refresh", "passwort", "auto-entsperren", "notfall", "entsperren", "setup",
                    "geraete", "update", "update-pruefen", "alte-kopien", "deinstallieren"):
        assert re.search(rf"^\s+{re.escape(command)}\s", text, re.M), command
    assert "Aufruf:" in text and "Befehle:" in text and "Diese Hilfe zeigen" in text
    for english in ("usage:", "show this help", "positional arguments", "options:"):
        assert english not in text
    wrong = subprocess.run([sys.executable, "-m", "kassensturz", "gibtsnicht"], capture_output=True, text=True,
                           cwd=Path(__file__).resolve().parent.parent, timeout=60)
    assert wrong.returncode == 2 and "nicht verstanden" in wrong.stderr and "invalid choice" not in wrong.stderr


def test_the_setup_commands_are_dispatched(monkeypatch):
    from kassensturz import __main__ as cli
    from kassensturz import cli_setup

    seen = []
    monkeypatch.setattr(cli_setup, "dispatch", lambda args: seen.append(getattr(args, cli_setup.ATTR, None)) or 0)
    assert cli.main(["geraete", "entfernen", "iphone"]) == 0
    assert seen == ["geraete"]
