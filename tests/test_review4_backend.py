"""Review round 4, backend: the CSV import's own-account rules (SEC4-01 … SEC4-04), the IBAN mask of account names
(SEC4-06), the budget projection without one-off purchases (RN4-01), cash purchases before the cash book (RN4-03) and
the Geldautomat merchant (FR4-08)."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from kassensturz.api import app as app_module
from kassensturz.api.app import (FINANZGURU_SAME_ACCOUNT, FINANZGURU_TOO_MANY, OTHER_ACCOUNT_REFUSED)
from kassensturz.connectors.csv_import import IMPLAUSIBLE_BALANCE, parse_csv, parse_csv_parts
from kassensturz.engine import budgets
from kassensturz.engine.analysis import Classifier, load_transactions
from kassensturz.engine.importer import ensure_account, set_balance
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.reports import _top_merchants
from kassensturz.engine.text import _IBAN_IN_TEXT, account_label

from .test_review3_backend import (DKB_FILE, FG_HEADER, FULL_IBAN, ING_GIRO, book, category_id, fg_row,
                                   finanzguru_file, freeze, giro, plain, upload)  # noqa: F401 - fixtures
from .test_redesign import H, fast_hashing, ks_db  # noqa: F401 - fixtures

DKB_IBAN = "DE02120300000012345678"
TAGESGELD_IBAN = "DE12500105170648489890"


def fg_file(*rows: str) -> bytes:
    return (FG_HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


def counts(db) -> tuple[int, int]:
    return db.scalar("SELECT COUNT(*) FROM accounts"), db.scalar("SELECT COUNT(*) FROM transactions")


def tagesgeld(db, iban=TAGESGELD_IBAN) -> int:
    account = ensure_account(db, connection_id=None, external_id=f"csv:{iban or 'tg'}", name="DKB Tagesgeld",
                             institution="DKB", type="savings", iban=iban)
    set_balance(db, account, 1200000, "2026-11-20")
    return account


# -- SEC4-01 Finanzguru accounts without IBAN -------------------------------------------------------------------


def test_a_card_and_a_tagesgeld_with_the_same_last_digits_stay_two_accounts(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    data = fg_file(
        fg_row("20.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-49,90", "-312,40", "Amazon", "", "Bestellung 1",
               "Shopping", "Online"),
        fg_row("18.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-19,99", "", "Spotify", "", "Abo", "Freizeit",
               "Streaming"),
        fg_row("21.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "250,00", "8400,00", "Zinsen", "",
               "Zinsgutschrift", "Einnahmen", "Zinsen"),
        fg_row("15.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "-1000,00", "", "Max Muster", "",
               "Umbuchung", "Sonstiges", "Sonstiges"),
    )
    card, savings = parse_csv_parts(data)
    assert (card.account_type, card.card_last4) == ("credit", "7311")
    assert (savings.account_type, savings.card_last4) == ("savings", None)  # only a card is keyed by its digits
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    ids = [a["id"] for a in body["accounts"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    db = ks_db(plain)
    accounts = {a["id"]: a for a in plain.get("/api/accounts").json()}
    assert accounts[ids[0]]["balance_cents"] == -31240 and accounts[ids[0]]["type"] == "credit"
    assert accounts[ids[1]]["balance_cents"] == 840000 and accounts[ids[1]]["type"] == "savings"
    booked = {row["account_id"]: sorted(row["amounts"].split(",")) for row in db.all(
        "SELECT account_id, GROUP_CONCAT(amount_cents) AS amounts FROM transactions GROUP BY account_id")}
    assert booked == {ids[0]: sorted(["-4990", "-1999"]), ids[1]: sorted(["25000", "-100000"])}
    assert db.scalar("SELECT external_id FROM accounts WHERE id=?", (ids[1],)) == "csv:finanzguru:scalablecapitaltagesgeld"
    # The same file again finds both accounts.
    again = upload(plain, data).json()
    assert [a["id"] for a in again["accounts"]] == ids and again["inserted"] == 0


def test_two_accounts_that_cannot_be_told_apart_are_refused_and_nothing_is_stored(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    giro(db)
    before = counts(db)
    data = fg_file(
        fg_row("20.11.2026", "Depot 111", "Tagesgeld 1", "10,00", "100,00", "Zinsen", "", "x", "Einnahmen", "Zinsen"),
        fg_row("20.11.2026", "Depot 222", "Tagesgeld-1", "20,00", "200,00", "Zinsen", "", "y", "Einnahmen", "Zinsen"),
    )
    answer = upload(plain, data)
    assert answer.status_code == 400
    assert answer.json()["detail"] == FINANZGURU_SAME_ACCOUNT == (
        "Zwei Konten in dieser Datei lassen sich nicht auseinanderhalten. Exportiere sie in Finanzguru einzeln und "
        "importiere sie nacheinander.")
    assert counts(db) == before


def test_two_parts_that_would_land_in_one_existing_account_are_refused(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    # An earlier import made the account by name; now a card of a second Referenzkonto has the same key.
    ensure_account(db, connection_id=None, external_id="csv:card:7311", name="Amazon Visa", institution="Import",
                   type="credit")
    before = counts(db)
    data = fg_file(
        fg_row("20.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-1,00", "", "A", "", "x", "Shopping", "Online"),
        fg_row("20.11.2026", "5100 XXXX XXXX 7311", "Lufthansa Kreditkarte", "-2,00", "", "B", "", "y", "Shopping", "Online"),
    )
    answer = upload(plain, data)
    assert answer.status_code == 400 and answer.json()["detail"] == FINANZGURU_SAME_ACCOUNT
    assert counts(db) == before


# -- SEC4-02 a file of another account --------------------------------------------------------------------------


def test_a_finanzguru_file_of_another_iban_never_goes_into_the_chosen_account(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    target = tagesgeld(db)
    before = counts(db)
    data = fg_file(fg_row("26.11.2026", ING_GIRO, "ING Girokonto", "-37,70", "381,31", "REWE", "", "REWE SAGT DANKE",
                          "Lebensmittel", "Supermarkt"))
    answer = upload(plain, data, account_id=target)
    assert answer.status_code == 400
    detail = answer.json()["detail"]
    assert detail == OTHER_ACCOUNT_REFUSED.format(masked="DE…3000") == (
        "Diese Datei gehört zu einem anderen Konto (DE…3000). Wähl „Automatisch erkennen“ oder das passende Konto.")
    assert not FULL_IBAN.search(detail)
    assert counts(db) == before
    row = db.one("SELECT balance_cents, balance_date FROM accounts WHERE id=?", (target,))
    assert (row["balance_cents"], row["balance_date"]) == (1200000, "2026-11-20")


def test_a_bank_csv_of_another_iban_is_refused_and_its_own_account_takes_it(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    target = tagesgeld(db)
    answer = upload(plain, DKB_FILE, account_id=target)
    assert answer.status_code == 400 and answer.json()["detail"].startswith("Diese Datei gehört zu einem anderen Konto (DE…5678).")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (target,)) == 1200000
    # Its own account (same IBAN) takes the file and its dated balance.
    own = ensure_account(db, connection_id=None, external_id="csv:own", name="DKB Giro", institution="DKB", type="giro",
                         iban=DKB_IBAN)
    answer = upload(plain, DKB_FILE, account_id=own)
    assert answer.status_code == 200, answer.text
    assert answer.json()["accounts"][0]["id"] == own and answer.json()["inserted"] == 2
    row = db.one("SELECT balance_cents, balance_date FROM accounts WHERE id=?", (own,))
    assert (row["balance_cents"], row["balance_date"]) == (500001, "2026-11-30")


def test_a_chosen_account_without_iban_is_refused_when_another_account_has_the_files_iban(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    ensure_account(db, connection_id=None, external_id="csv:own", name="DKB Giro", institution="DKB", type="giro",
                   iban=DKB_IBAN)
    plain_account = giro(db, name="Haushaltskonto")  # no IBAN
    answer = upload(plain, DKB_FILE, account_id=plain_account)
    assert answer.status_code == 400 and "(DE…5678)" in answer.json()["detail"]
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    # Nobody else has the IBAN: an account without IBAN takes the file as before.
    db.execute("UPDATE accounts SET iban=NULL WHERE external_id='csv:own'")
    answer = upload(plain, DKB_FILE, account_id=plain_account)
    assert answer.status_code == 200, answer.text
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (plain_account,)) == 500001


# -- SEC4-03 implausible balances, all or nothing ---------------------------------------------------------------


@pytest.mark.parametrize("balance", ["99999999999999999999999,00", "9000000000000000,00", "-10000000,01"])
def test_an_implausible_finanzguru_balance_is_not_taken(plain, monkeypatch, balance):
    freeze(monkeypatch, date(2026, 11, 30))
    data = fg_file(fg_row("26.11.2026", ING_GIRO, "ING Giro", "-37,70", balance, "REWE", "", "x", "Lebensmittel",
                          "Supermarkt"))
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["warnings"] == [IMPLAUSIBLE_BALANCE] == ["Ein Kontostand in der Datei ist unplausibel und wurde nicht "
                                                         "übernommen."]
    account = next(a for a in plain.get("/api/accounts").json() if a["id"] == body["account_id"])
    assert account["balance_cents"] is None
    assert plain.get("/api/overview").status_code == 200


def test_an_older_plausible_finanzguru_balance_is_used_instead():
    data = fg_file(
        fg_row("26.11.2026", ING_GIRO, "ING Giro", "-37,70", "9000000000000000,00", "REWE", "", "x", "", ""),
        fg_row("20.11.2026", ING_GIRO, "ING Giro", "-10,00", "1234,56", "REWE", "", "y", "", ""),
    )
    part, = parse_csv_parts(data)
    assert (part.balance_cents, part.balance_date) == (123456, "2026-11-20")
    assert part.warnings.count(IMPLAUSIBLE_BALANCE) == 1


def test_an_implausible_balance_of_a_bank_csv_is_not_taken():
    data = DKB_FILE.replace("5.000,01 EUR".encode(), "99.999.999.999,00 EUR".encode())
    parsed = parse_csv(data)
    assert parsed.transactions and (parsed.balance_cents, parsed.balance_date) == (None, None)
    assert IMPLAUSIBLE_BALANCE in parsed.warnings


def test_a_failing_part_leaves_nothing_of_the_file(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    before = counts(db)
    calls = []
    real = app_module.set_balance

    def failing(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise ValueError("Testfehler im zweiten Konto.")
        return real(*args, **kwargs)

    monkeypatch.setattr(app_module, "set_balance", failing)
    answer = upload(plain, finanzguru_file())
    assert answer.status_code == 400 and answer.json()["detail"] == "Testfehler im zweiten Konto."
    assert len(calls) == 2
    assert counts(db) == before  # no account and no booking of the first part either


# -- SEC4-04 at most 20 accounts per file -----------------------------------------------------------------------


@pytest.mark.parametrize("many, status", [(21, 400), (20, 200)])
def test_a_finanzguru_file_creates_at_most_20_accounts(plain, monkeypatch, many, status):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    rows = [fg_row("20.11.2026", f"DE{index:020d}", f"Konto {index}", "-1,00", "", "REWE", "", "x", "", "")
            for index in range(1, many + 1)]
    answer = upload(plain, fg_file(*rows))
    assert answer.status_code == status, answer.text
    if status == 400:
        assert answer.json()["detail"] == FINANZGURU_TOO_MANY == (
            "Diese Datei enthält mehr als 20 Konten. Exportiere in Finanzguru nur deine eigenen Konten.")
        assert counts(db) == (0, 0)
    else:
        assert len({a["id"] for a in answer.json()["accounts"]}) == 20
        assert db.scalar("SELECT COUNT(*) FROM accounts") == 20


# -- SEC4-06 account names: squash, then mask -------------------------------------------------------------------


def test_an_iban_split_by_invisible_characters_is_masked_in_one_pass(plain):
    zw = chr(0x200B)
    name = f"Giro DE89{zw} 3704{zw} 0044{zw} 0532{zw} 0130{zw} 00"
    label = account_label(name)
    assert label == "Giro DE…3000"
    assert _IBAN_IN_TEXT.search(label) is None  # the module's own full-IBAN pattern finds nothing
    assert not FULL_IBAN.search(label.replace(" ", ""))
    for text in (name, "Mein Girokonto"):
        assert account_label(account_label(text)) == account_label(text)
    db = ks_db(plain)
    account = giro(db)
    assert plain.patch(f"/api/accounts/{account}", json={"name": name}, headers=H).status_code == 200
    stored = db.scalar("SELECT name FROM accounts WHERE id=?", (account,))
    assert stored == "Giro DE…3000"
    assert not FULL_IBAN.search(json.dumps(plain.get("/api/accounts").json()).replace(" ", ""))


# -- RN4-01 budget projection without one-off big purchases -----------------------------------------------------


def test_the_budget_projection_leaves_one_off_big_purchases_out(plain, monkeypatch):
    today = date(2026, 11, 10)
    freeze(monkeypatch, today)
    db = ks_db(plain)
    account = giro(db)
    shopping = category_id(db, "shopping")
    normal = [4100, 4300, 4500, 4650, 4700, 4824, 5000, 5050]  # 8 ordinary purchases, 37124 ct together
    assert sum(normal) == 37124
    for index, cents in enumerate(normal):
        book(db, account, date(2026, 8, 10) + timedelta(days=9 * index), -cents, f"Laden {index}", "Einkauf")
    book(db, account, date(2026, 10, 1), -64900, "Elektromarkt", "Fernseher")  # ≥ 4 × median and ≥ 100 €
    book(db, account, date(2026, 11, 5), -2000, "Laden 9", "Einkauf")  # this period
    refresh(db)
    db.execute("UPDATE transactions SET category_id=?, category_src='user'", (shopping,))
    budgets.set_budget(db, shopping, 30000, False, today=today)
    item = next(b for b in budgets.budget_status(db, today) if b["category_id"] == shopping)
    days_left = (date(2026, 11, 30) - today).days
    assert item["spent"] == 2000
    assert item["projected"] == int(2000 + 37124 / 90 * days_left)  # the 649 € TV is no usual spending
    # Without the rule the TV would count: the projection would be far higher.
    assert item["projected"] < int(2000 + (37124 + 64900) / 90 * days_left)


# -- RN4-03 cash purchases before the cash account's first day --------------------------------------------------


def test_a_cash_purchase_before_the_cash_account_existed_is_refused(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    cash = plain.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "60,00"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-30T09:00:00Z' WHERE id=?", (cash,))
    balance = lambda: db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (cash,))  # noqa: E731
    answer = plain.post("/api/transactions", json={"account_id": cash, "amount": "20,00", "date": "2026-11-29",
                                                    "counterparty": "Wochenmarkt"}, headers=H)
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Dein Bargeld-Konto gibt es erst seit dem 30. Nov. 2026. Was du davor bar "
                                       "bezahlt hast, zählt schon über die Abhebung.")
    assert balance() == 6000 and db.scalar("SELECT COUNT(*) FROM transactions") == 0
    answer = plain.post("/api/transactions", json={"account_id": cash, "amount": "20,00", "date": "2026-11-30",
                                                    "counterparty": "Wochenmarkt"}, headers=H)
    assert answer.status_code == 200, answer.text
    assert balance() == 4000
    # Another manual account takes an older booking as before.
    other = plain.post("/api/accounts", json={"name": "Spardose", "type": "giro"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-30T09:00:00Z' WHERE id=?", (other,))
    answer = plain.post("/api/transactions", json={"account_id": other, "amount": "5,00", "date": "2026-11-01"}, headers=H)
    assert answer.status_code == 200, answer.text


# -- FR4-08 a cash withdrawal is no merchant --------------------------------------------------------------------


def test_a_withdrawal_gets_the_geldautomat_and_is_no_merchant(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    account = giro(db)
    book(db, account, "2026-11-20", -6000, "DKB AG", "Bargeldauszahlung Geldautomat")
    book(db, account, "2026-11-21", -3500, "REWE Markt GmbH", "REWE SAGT DANKE inkl. Bargeld")  # cash back at the till
    refresh(db)
    withdrawal = db.one("SELECT merchant, merchant_key, category_id FROM transactions WHERE amount_cents=-6000")
    assert (withdrawal["merchant"], withdrawal["merchant_key"]) == ("Geldautomat", "geldautomat")
    assert withdrawal["category_id"] == category_id(db, "abhebung")
    rewe = db.one("SELECT merchant, category_id FROM transactions WHERE amount_cents=-3500")
    assert rewe["merchant"] != "Geldautomat" and rewe["category_id"] != category_id(db, "abhebung")
    classifier = Classifier(db)
    names = [m["name"] for m in _top_merchants(classifier, load_transactions(db, date(2026, 11, 1), date(2026, 11, 30)), None)]
    assert "Geldautomat" not in names and "DKB" not in names and names
    ranking = plain.get("/api/analysis/merchants").json()
    assert all(item["key"] != "geldautomat" and item["name"] != "DKB" for item in ranking["items"])
    assert all(m["name"] not in ("DKB", "Geldautomat") for m in plain.get("/api/analysis/period").json()["merchants"])
