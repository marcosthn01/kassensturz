"""Review round 3, backend (F-backend_1): one test group per item of the brief."""
from __future__ import annotations

import importlib
import json
import re
import sqlite3
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from kassensturz.api.app import _legal_form, _same_line, create_app
from kassensturz.config import Config
from kassensturz.connectors.csv_import import parse_csv, parse_csv_parts
from kassensturz.db import MIGRATIONS, Database
from kassensturz.demo import IBAN_JOINT, PARTNER, Builder, load_demo
from kassensturz.engine import budgets, recurring
from kassensturz.engine.forecast import Period, build_forecast, current_period, period_list, reserve_held_now
from kassensturz.engine.goals import compute
from kassensturz.engine.importer import ensure_account, set_balance, upsert_transactions
from kassensturz.engine.insights import generate
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.taxonomy import Categories, seed_categories
from kassensturz.engine.text import MINUS, account_label, add_months, format_eur, format_eur_whole, search_amount

from .conftest import TODAY
from .test_api import add_eb, client, fake_eb, owner  # noqa: F401 - fixtures
from .test_redesign import DATED_MODULES, H, PASSWORD, api, demo, fast_hashing, frozen, ks_db  # noqa: F401 - fixtures

FULL_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{12,30}\b")
RLO = chr(0x202E)  # built from its code point: no direction mark in this file (update_scan)


def freeze(monkeypatch, day: date) -> None:
    """Pin `date.today()` of every dated module to `day`."""

    class Frozen(date):
        @classmethod
        def today(cls):
            return day

    for name in DATED_MODULES:
        module = importlib.import_module(name)
        current = getattr(module, "date", None)
        if isinstance(current, type) and issubclass(current, date):
            monkeypatch.setattr(module, "date", Frozen)


@pytest.fixture
def plain(tmp_path, fast_hashing):
    """An app without demo data; tests freeze the date themselves."""
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
        yield client
    db.close()


def upload(client, data: bytes, account_id=None, name="export.csv"):
    form = {"account_id": str(account_id)} if account_id else None
    return client.post("/api/import/csv", files={"file": (name, data, "text/csv")}, data=form, headers=H)


def giro(db, name="Girokonto", balance=500000, iban=None) -> int:
    account = ensure_account(db, connection_id=None, external_id=f"csv:{name}", name=name, institution="Bank", type="giro",
                             iban=iban)
    set_balance(db, account, balance, TODAY.isoformat())
    return account


def book(db, account, day, cents, counterparty, purpose="", source="csv", **extra) -> None:
    upsert_transactions(db, account, [{"booking_date": str(day), "value_date": str(day), "amount_cents": cents,
                                       "counterparty": counterparty, "purpose": purpose, **extra}], source,
                        replace_pending=False)


def category_id(db, key: str) -> int:
    return Categories.load(db).id(key)


# -- SW-01 Finanzguru import -----------------------------------------------------------------------------------

FG_HEADER = ("Buchungstag;Referenzkonto;Name Referenzkonto;Betrag;Kontostand;Waehrung;Beguenstigter/Auftraggeber;"
             "IBAN Beguenstigter/Auftraggeber;Verwendungszweck;E-Ref;Mandatsreferenz;Glaeubiger-ID;Analyse-Hauptkategorie;"
             "Analyse-Unterkategorie;Analyse-Vertrag;Analyse-Vertragsturnus;Analyse-Vertrags-ID;Analyse-Umbuchung;"
             "Analyse-Vom frei verfuegbaren Einkommen ausgeschlossen;Analyse-Umsatzart;Analyse-Betrag;Analyse-Woche;"
             "Analyse-Monat;Analyse-Quartal;Analyse-Jahr")
ING_GIRO = "DE89370400440532013000"
ING_EXTRA = "DE12500105170648489890"


def fg_row(day, iban, name, amount, balance, payee, payee_iban, purpose, main, sub, transfer="nein"):
    return (f"{day};{iban};{name};{amount};{balance};EUR;{payee};{payee_iban};{purpose};;;;{main};{sub};;;;{transfer};nein;"
            f"Ausgabe;{amount};46;11;4;2026")


def finanzguru_file() -> bytes:
    rows = [
        fg_row("26.11.2026", ING_GIRO, "ING Girokonto", "-37,70", "3801,31", "REWE", "", "REWE SAGT DANKE", "Lebensmittel",
               "Supermarkt"),
        fg_row("10.11.2026", ING_GIRO, "ING Girokonto", "-100,00", "", "Max Muster", ING_EXTRA, "Sparen", "Sparen",
               "Umbuchung", "ja"),
        fg_row("10.11.2026", ING_EXTRA, f"ING Extra-Konto {ING_EXTRA}", "100,00", "5100,00", "Max Muster", ING_GIRO,
               "Sparen", "Sparen", "Umbuchung", "ja"),
        fg_row("05.11.2026", ING_GIRO, "ING Girokonto", "-12,99", "", "Netflix", "", "Netflix Abo", "Freizeit", "Streaming"),
        fg_row("03.11.2026", ING_GIRO, "ING Girokonto", "-950,00", "", "Vonovia", "DE11111111111111111111", "Miete",
               "Wohnen", "Miete"),
        fg_row("02.11.2026", ING_GIRO, "ING Girokonto", "2950,00", "", "Muster GmbH", "DE75512108001245126199",
               "Lohn 11/2026", "Einnahmen", "Gehalt"),
    ]
    return (FG_HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


DKB_FILE = ("﻿\"Girokonto\";\"DE02120300000012345678\"\n\"\"\n\"Kontostand vom 30.11.2026:\";\"5.000,01 EUR\"\n\"\"\n"
            "\"Buchungsdatum\";\"Wertstellung\";\"Status\";\"Zahlungspflichtige*r\";\"Zahlungsempfänger*in\";"
            "\"Verwendungszweck\";\"Umsatztyp\";\"IBAN\";\"Betrag (€)\";\"Gläubiger-ID\";\"Mandatsreferenz\";\"Kundenreferenz\"\n"
            "\"28.11.26\";\"28.11.26\";\"Gebucht\";\"Max Mustermann\";\"REWE Markt GmbH\";\"VISA Debitkartenumsatz\";\"Ausgang\";"
            "\"DE12500105170648489890\";\"-23,45\";\"\";\"\";\"\"\n"
            "\"27.11.26\";\"27.11.26\";\"Gebucht\";\"Muster GmbH\";\"Max Mustermann\";\"Lohn 11/2026\";\"Eingang\";"
            "\"DE75512108001245126199\";\"2.950\";\"\";\"\";\"\"\n").encode("utf-8")
FG_DKB = (FG_HEADER + "\n"
          "28.11.2026;DE02120300000012345678;DKB Girokonto;-23,45;5000,01;EUR;REWE Markt GmbH;DE12500105170648489890;"
          "VISA Debitkartenumsatz;;;;Lebensmittel;Supermarkt;;;;nein;nein;Ausgabe;-23,45;48;11;4;2026\n"
          "27.11.2026;DE02120300000012345678;DKB Girokonto;2950,00;5023,46;EUR;Muster GmbH;DE75512108001245126199;"
          "Lohn 11/2026;;;;Einnahmen;Gehalt;Gehalt;monatlich;1;nein;nein;Einnahme;2950,00;48;11;4;2026\n"
          "27.11.2026;DE12500105170648489890;DKB Tagesgeld;200,00;6200,00;EUR;Max Mustermann;DE02120300000012345678;"
          "Sparen;;;;Sparen;Umbuchung;;;;ja;ja;Umbuchung;200,00;48;11;4;2026\n"
          "27.11.2026;DE02120300000012345678;DKB Girokonto;-200,00;2073,46;EUR;Max Mustermann;DE12500105170648489890;"
          "Sparen;;;;Sparen;Umbuchung;;;;ja;ja;Umbuchung;-200,00;48;11;4;2026\n").encode("utf-8")


def test_a_finanzguru_export_is_split_into_its_accounts():
    parts = parse_csv_parts(finanzguru_file())
    assert [(p.format, p.label, p.iban, p.account_type, p.bank) for p in parts] == [
        ("finanzguru", "Finanzguru (CSV)", ING_GIRO, "giro", "ING"),
        ("finanzguru", "Finanzguru (CSV)", ING_EXTRA, "savings", "ING")]
    giro_part, extra = parts
    assert len(giro_part.transactions) == 5 and len(extra.transactions) == 1
    # The balance of the newest row that has one, dated by that row.
    assert (giro_part.balance_cents, giro_part.balance_date) == (380131, "2026-11-26")
    assert (extra.balance_cents, extra.balance_date) == (510000, "2026-11-10")
    by_payee = {t["counterparty"]: t for t in giro_part.transactions}
    assert by_payee["Vonovia"]["category_hint"] == "miete" and by_payee["Netflix"]["category_hint"] == "abos"
    assert by_payee["REWE"]["category_hint"] == "supermarkt" and by_payee["Muster GmbH"]["category_hint"] == "gehalt"
    assert by_payee["Max Muster"]["category_hint"] == "sparen"  # Umbuchung = ja, Hauptkategorie Sparen
    assert by_payee["Vonovia"]["counterparty_iban"] == "DE11111111111111111111"
    # parse_csv keeps one account per file: the first one, with a warning.
    assert parse_csv(finanzguru_file()).iban == ING_GIRO
    # The generic reader knows the column name too.
    from kassensturz.connectors.csv_import import GENERIC

    assert "beguenstigter/auftraggeber" in GENERIC["counterparty"]


def test_the_finanzguru_import_puts_every_booking_into_its_own_account(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    # The owner's rule beats Finanzguru's category: Netflix is „Bücher & Zeitungen“ for him.
    assert plain.post("/api/rules", json={"pattern": "netflix", "category_id": category_id(db, "medien")},
                      headers=H).status_code == 200
    answer = upload(plain, finanzguru_file())
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["format"] == "Finanzguru (CSV)" and body["inserted"] == 6 and body["skipped"] == 0
    assert [(a["created"], a["inserted"]) for a in body["accounts"]] == [(True, 5), (True, 1)]
    assert body["account_id"] == body["accounts"][0]["id"]
    names = [a["name"] for a in body["accounts"]]
    assert names[0] == "ING Girokonto" and names[1] == "ING Extra-Konto DE…9890"
    assert not FULL_IBAN.search(json.dumps(body))
    accounts = {a["id"]: a for a in plain.get("/api/accounts").json()}
    extra = accounts[body["accounts"][1]["id"]]
    assert extra["type"] == "savings" and extra["include_liquid"] == 0 and extra["balance_cents"] == 510000
    assert accounts[body["accounts"][0]["id"]]["balance_cents"] == 380131
    items = plain.get("/api/transactions?limit=50").json()["items"]
    assert {t["source"] for t in items} == {"finanzguru"}
    by_name = {t["merchant"]: t for t in items}
    assert "Vonovia" in by_name and "Miete" not in by_name  # the payee, never Finanzguru's category word
    assert by_name["Vonovia"]["category"] == "Miete"
    assert by_name["Netflix"]["category"] == "Bücher & Zeitungen"  # the owner's rule wins
    # The transfer Girokonto → Extra-Konto is neither income nor spending.
    period = plain.get("/api/analysis/period").json()
    assert period["income"] == 295000
    assert period["expenses"] == 95000 + 1299 + 3770
    assert period["saved"] == 10000
    # The same file again: nothing new.
    again = upload(plain, finanzguru_file()).json()
    assert again["inserted"] == 0 and [a["created"] for a in again["accounts"]] == [False, False]
    # A Finanzguru booking can be deleted like a CSV booking.
    rewe = next(t for t in items if t["merchant"] == "REWE")
    assert plain.delete(f"/api/transactions/{rewe['id']}", headers=H).status_code == 200


def test_finanzguru_after_a_bank_export_adds_only_the_new_bookings(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    first = upload(plain, DKB_FILE).json()
    assert first["inserted"] == 2 and len(first["accounts"]) == 1 and first["accounts"][0]["inserted"] == 2
    answer = upload(plain, FG_DKB).json()
    assert answer["accounts"][0]["id"] == first["account_id"]  # the DKB account, by its IBAN
    assert [(a["inserted"], a["skipped"]) for a in answer["accounts"]] == [(1, 2), (1, 0)]
    db = ks_db(plain)
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE amount_cents=295000") == 1  # the salary once
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE amount_cents=-2345") == 1


def test_a_finanzguru_file_with_several_accounts_refuses_a_chosen_account(plain):
    db = ks_db(plain)
    target = giro(db)
    answer = upload(plain, finanzguru_file(), account_id=target)
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Diese Finanzguru-Datei enthält mehrere Konten. Wähl „Automatisch erkennen“, dann "
                                       "landet jede Buchung in ihrem Konto.")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    # One Referenzkonto: the chosen account is fine.
    single = FG_HEADER + "\n" + fg_row("26.11.2026", ING_GIRO, "ING Girokonto", "-37,70", "", "REWE", "", "x",
                                       "Lebensmittel", "Supermarkt") + "\n"
    answer = upload(plain, single.encode(), account_id=target)
    assert answer.status_code == 200 and answer.json()["accounts"] == [
        {"id": target, "name": "Girokonto", "created": False, "inserted": 1, "skipped": 0}]


# -- RT3-02 Trade Republic import ------------------------------------------------------------------------------

TR_HEAD = ("datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,"
           "original_amount,original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,"
           "payment_reference,mcc_code\n")


def tr_card(day: str, amount: str, uid: str) -> str:
    return f"{day}T10:00:00Z,{day},CASH,CARD,CARD_TRANSACTION,,,,,,{amount},,,EUR,,,,REWE,{uid},REWE,,,5411\n"


def test_a_trade_republic_export_never_goes_into_another_account(plain):
    created = plain.post("/api/accounts", json={"name": "Haushaltskonto", "type": "giro", "balance": "2500,00"}, headers=H)
    target = created.json()["id"]
    answer = upload(plain, (TR_HEAD + tr_card("2026-11-03", "-12.50", "abc-1")).encode(), account_id=target)
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Diese Datei ist ein Trade-Republic-Export. Wähl „Automatisch erkennen“ oder dein "
                                       "Trade-Republic-Konto.")
    account = next(a for a in plain.get("/api/accounts").json() if a["id"] == target)
    assert account["balance_cents"] == 250000
    assert ks_db(plain).scalar("SELECT COUNT(*) FROM transactions") == 0


def test_a_first_trade_republic_export_never_shows_a_negative_cash_balance(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    data = (TR_HEAD + tr_card("2026-11-03", "-12.50", "abc-1") + tr_card("2026-11-04", "-30.00", "abc-2")).encode()
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert any(w.startswith("Exportiere den ganzen Zeitraum") for w in body["warnings"])
    account = next(a for a in plain.get("/api/accounts").json() if a["id"] == body["account_id"])
    assert account["balance_cents"] is None  # no balance rather than a wrong, negative one
    hints = plain.get("/api/insights").json()
    assert not any(h["title"] == "Konto im Minus" for h in hints)
    # The Trade Republic account itself may be chosen.
    again = upload(plain, (TR_HEAD + tr_card("2026-11-05", "-1.00", "abc-3")).encode(), account_id=body["account_id"])
    assert again.status_code == 200 and again.json()["inserted"] == 1


# -- SW-02 Bargeld with a cash account -------------------------------------------------------------------------


def test_withdrawals_go_into_the_cash_book_once_it_exists(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    account = giro(db)
    book(db, account, "2026-11-10", -5000, "DKB AG", "Bargeldauszahlung Geldautomat")  # before the cash book: Bargeld
    cash = plain.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "60,00"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-20T09:00:00Z' WHERE id=?", (cash,))
    plain.post("/api/refresh", headers=H)
    expenses_before = plain.get("/api/analysis/period").json()["expenses"]
    assert expenses_before == 5000
    book(db, account, "2026-11-25", -6000, "DKB AG", "Bargeldauszahlung Geldautomat")
    plain.post("/api/refresh", headers=H)
    plain.post("/api/refresh", headers=H)  # two evaluations credit the withdrawal once
    balance = lambda: next(a for a in plain.get("/api/accounts").json() if a["id"] == cash)["balance_cents"]  # noqa: E731
    assert balance() == 12000
    period = plain.get("/api/analysis/period").json()
    assert period["expenses"] == expenses_before  # the 60 € moved into the cash book, it is no spending
    withdrawal = db.one("SELECT category_id, cash_credited FROM transactions WHERE amount_cents=-6000")
    assert withdrawal["category_id"] == category_id(db, "abhebung") and withdrawal["cash_credited"] == 1
    # A cash purchase counts once: in the Ausgaben and in the Lebensmittel budget.
    lebensmittel = category_id(db, "lebensmittel")
    assert plain.put(f"/api/budgets/{lebensmittel}", json={"amount_cents": 30000}, headers=H).status_code == 200
    created = plain.post("/api/transactions", json={"account_id": cash, "amount": "20,00", "date": "2026-11-28",
                                                     "counterparty": "Wochenmarkt", "category_id": category_id(db, "supermarkt")},
                         headers=H)
    assert created.status_code == 200, created.text
    assert balance() == 10000
    assert plain.get("/api/analysis/period").json()["expenses"] == expenses_before + 2000
    budget = next(b for b in plain.get("/api/budgets").json()["items"] if b["category_id"] == lebensmittel)
    assert budget["spent"] == 2000
    # The Buchungen filter follows the same rule (ST-15).
    listed = plain.get("/api/transactions?kind=expense&start=2026-11-01&end=2026-11-30").json()
    assert listed["sum"] == -(expenses_before + 2000)


def test_without_a_cash_account_withdrawals_stay_bargeld(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    book(db, giro(db), "2026-11-25", -6000, "DKB AG", "Bargeldauszahlung Geldautomat")
    plain.post("/api/refresh", headers=H)
    assert plain.get("/api/analysis/period").json()["expenses"] == 6000
    item = plain.get("/api/transactions?kind=expense").json()["items"][0]
    assert item["cash_book"] is False and item["transfer_account_name"] is None


def test_a_withdrawal_into_the_cash_book_is_listed_between_own_accounts(plain, monkeypatch):
    """SW-02 round 2 (api-contract §2.4, §2.7, §3.4): the withdrawal the cash book took over is under kind=transfer
    with `cash_book` and the cash account as the other side, not under kind=expense and not in `sum`; one from before
    the cash account stays an expense."""
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    account = giro(db, name="DKB")
    book(db, account, "2026-11-10", -5000, "DKB AG", "Bargeldauszahlung Geldautomat")  # before the cash account
    cash = plain.post("/api/accounts", json={"name": "Bargeld", "type": "cash"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-20T09:00:00Z' WHERE id=?", (cash,))
    book(db, account, "2026-11-25", -6000, "DKB AG", "Bargeldauszahlung Geldautomat")
    book(db, account, "2026-11-26", -1500, "Bäckerei Schmidt", "Kartenzahlung")
    plain.post("/api/refresh", headers=H)
    ids = {row["amount_cents"]: row["id"] for row in db.all("SELECT id, amount_cents FROM transactions")}
    month = "start=2026-11-01&end=2026-11-30"

    transfers = plain.get(f"/api/transactions?kind=transfer&{month}").json()
    moved = next(i for i in transfers["items"] if i["id"] == ids[-6000])
    assert moved["cash_book"] is True and moved["is_transfer"] == 0 and moved["category_kind"] == "expense"
    assert moved["transfer_account_id"] == cash and moved["transfer_account_name"] == "Bargeld"
    assert ids[-5000] not in {i["id"] for i in transfers["items"]}
    assert transfers["sum"] == 0  # not counted as spending in the list either

    expenses = plain.get(f"/api/transactions?kind=expense&{month}").json()
    listed = {i["id"]: i for i in expenses["items"]}
    assert ids[-6000] not in listed
    assert listed[ids[-5000]]["cash_book"] is False and listed[ids[-5000]]["transfer_account_name"] is None
    assert expenses["sum"] == -6500 == -plain.get("/api/analysis/period").json()["expenses"]

    everything = plain.get(f"/api/transactions?{month}").json()
    assert {i["id"]: i["cash_book"] for i in everything["items"]} == {ids[-5000]: False, ids[-6000]: True,
                                                                       ids[-1500]: False}
    assert everything["sum"] == -6500  # the list sum leaves the cash-book withdrawal out
    assert plain.get(f"/api/transactions?account={cash}&{month}").json()["sum"] == 0

    detail = plain.get(f"/api/transactions/{ids[-6000]}").json()
    assert detail["cash_book"] is True and detail["transfer_account_id"] == cash
    assert detail["transfer_account_name"] == "Bargeld"
    before = plain.get(f"/api/transactions/{ids[-5000]}").json()
    assert before["cash_book"] is False and before["transfer_account_id"] is None and before["transfer_account_name"] is None
    # A hidden cash account takes nothing over.
    db.execute("UPDATE accounts SET hidden=1 WHERE id=?", (cash,))
    assert plain.get(f"/api/transactions/{ids[-6000]}").json()["cash_book"] is False
    assert ids[-6000] in {i["id"] for i in plain.get(f"/api/transactions?kind=expense&{month}").json()["items"]}


def test_the_terminal_says_the_wallet_link_was_ended():
    """OWN-02 round 2: Notfall-Sperre and „Überall abmelden“ end the Apple-Pay link; no new one exists."""
    from kassensturz.emergency import summary_lines

    ended = summary_lines({"steps": {"wallet": "rotated"}})
    assert "Apple-Pay-Link: beendet, der alte funktioniert nicht mehr. Einen neuen erstellst du in der App unter " \
           "Apple Pay." in ended
    assert "Apple-Pay-Link: nicht beendet!" in summary_lines({"steps": {"wallet": "failed"}})
    assert not any("erneuert" in line for line in ended + summary_lines({"steps": {}}))


# -- SW-03 cancellation letter ---------------------------------------------------------------------------------


def test_the_same_company_is_recognised_across_spellings():
    assert _same_line("Telefonica Germany GmbH + Co. OHG", "Telefónica Germany GmbH & Co. OHG")
    assert _same_line("TELEFONICA GERMANY GMBH UND CO OHG", "Telefónica Germany GmbH & Co. OHG")
    assert not _same_line("Vodafone GmbH", "Telefónica Germany GmbH & Co. OHG")
    assert not _same_line("", "Telefónica")
    assert _legal_form("Allianz Versicherungs-AG") and _legal_form("ADAC e.V.") and _legal_form("Apple Inc.")
    assert not _legal_form("Kundenservice") and not _legal_form("Postfach 1234")


def test_the_letter_names_the_company_once(demo):
    o2 = next(c for c in demo.get("/api/contracts").json()["items"] if c["merchant_key"] == "o2")
    text = demo.get(f"/api/contracts/{o2['id']}/letter").json()["text"]
    lines = text.splitlines()
    index = lines.index("Telefónica Germany GmbH & Co. OHG")
    assert lines[index + 1] == "Kundenbetreuung"
    assert "Telefonica Germany GmbH + Co. OHG" not in text
    # An address without a company line: the company line of the booking stays.
    demo.patch(f"/api/contracts/{o2['id']}", json={"provider_address": "Kundenservice\nPostfach 1\n90345 Nürnberg"},
               headers=H)
    lines = demo.get(f"/api/contracts/{o2['id']}/letter").json()["text"].splitlines()
    assert lines[lines.index("Kundenservice") - 1] == "Telefonica Germany GmbH + Co. OHG"
    # A saved company line (legal form) of another company: the bank's creditor name is never added on top.
    demo.patch(f"/api/contracts/{o2['id']}", json={"provider_address": "Vodafone GmbH\nFerdinand-Braun-Platz 1"}, headers=H)
    text = demo.get(f"/api/contracts/{o2['id']}/letter").json()["text"]
    assert "Telefonica Germany GmbH + Co. OHG" not in text and "Vodafone GmbH" in text


# -- SW-04 rhythm and amount of a contract ---------------------------------------------------------------------


def test_the_owner_corrects_rhythm_and_amount(demo):
    netflix = next(c for c in demo.get("/api/contracts").json()["items"] if c["merchant_key"] == "netflix")
    before = demo.get("/api/contracts").json()
    assert netflix["interval"] == "monthly" and netflix["interval_auto"] == "monthly" and netflix["user_interval"] is None
    assert demo.patch(f"/api/contracts/{netflix['id']}", json={"user_interval": "yearly"}, headers=H).status_code == 200
    after = demo.get("/api/contracts").json()
    item = next(c for c in after["items"] if c["id"] == netflix["id"])
    amount = abs(item["amount_cents"])
    assert item["interval"] == "yearly" and item["interval_auto"] == "monthly" and item["user_interval"] == "yearly"
    assert item["monthly"] == round(amount / 12) and item["yearly"] == amount
    assert after["monthly_out"] == before["monthly_out"] - netflix["monthly"] + item["monthly"]
    assert any(r["id"] == netflix["id"] for r in after["reserve"]["items"])  # now a yearly contract: in the Rücklage
    db = ks_db(demo)
    from kassensturz.engine.forecast import expected_events

    events = [e for e in expected_events(db, TODAY, TODAY + timedelta(days=364), TODAY) if e["contract_id"] == netflix["id"]]
    assert len(events) == 1
    # The amount.
    assert demo.patch(f"/api/contracts/{netflix['id']}", json={"user_amount_cents": 2000}, headers=H).status_code == 200
    item = demo.get(f"/api/contracts/{netflix['id']}").json()
    assert item["amount_cents"] == -2000 and item["amount_auto"] == netflix["amount_cents"]
    assert item["user_amount_cents"] == -2000
    demo.post("/api/refresh", headers=H)  # detection never overwrites the owner's values
    item = demo.get(f"/api/contracts/{netflix['id']}").json()
    assert (item["interval"], item["amount_cents"]) == ("yearly", -2000)
    # null resets.
    demo.patch(f"/api/contracts/{netflix['id']}", json={"user_interval": None, "user_amount_cents": None}, headers=H)
    item = demo.get(f"/api/contracts/{netflix['id']}").json()
    assert (item["interval"], item["amount_cents"]) == ("monthly", netflix["amount_cents"])


@pytest.mark.parametrize("body, detail", [
    ({"user_interval": "taeglich"}, "Unbekannter Rhythmus."),
    ({"user_amount_cents": 0}, "Bitte einen Betrag zwischen 0,01 € und 1.000.000 € angeben."),
    ({"user_amount_cents": 100_000_001}, "Bitte einen Betrag zwischen 0,01 € und 1.000.000 € angeben."),
    ({"user_amount_cents": "12"}, "Bitte einen Betrag zwischen 0,01 € und 1.000.000 € angeben."),
])
def test_corrections_are_validated(demo, body, detail):
    contract = demo.get("/api/contracts").json()["items"][0]
    answer = demo.patch(f"/api/contracts/{contract['id']}", json=body, headers=H)
    assert answer.status_code == 400 and answer.json()["detail"] == detail


# -- SW-07 search ----------------------------------------------------------------------------------------------


def test_the_search_finds_what_the_owner_types(demo):
    db = ks_db(demo)
    restaurant = category_id(db, "restaurant")
    in_category = demo.get(f"/api/transactions?category={restaurant}&limit=500").json()["total"]
    found = demo.get("/api/transactions?q=Restaurant&limit=500").json()
    assert in_category > 0 and found["total"] >= in_category
    assert sum(1 for t in found["items"] if t["category_id"] == restaurant) == in_category
    totals = {q: demo.get(f"/api/transactions?q={q}&limit=1").json()["total"] for q in ("MÜNCHEN", "münchen", "muenchen")}
    assert len(set(totals.values())) == 1 and totals["muenchen"] > 0
    giro_id = next(a["id"] for a in demo.get("/api/accounts").json() if a["name"] == "DKB Girokonto")
    for counterparty, cents in (("Händler Meier", -1111), ("Ökomarkt am Platz", -2222), ("Elektro Groß", -123456),
                                ("Kiosk", -1249)):
        book(db, giro_id, TODAY, cents, counterparty, source="manual")
    assert demo.get("/api/transactions?q=HÄNDLER").json()["total"] == demo.get("/api/transactions?q=Händler").json()["total"] == 1
    assert demo.get("/api/transactions?q=öko").json()["items"][0]["counterparty"] == "Ökomarkt am Platz"
    assert demo.get("/api/transactions?q=gross").json()["total"] >= 1
    assert [t["amount_cents"] for t in demo.get("/api/transactions?q=1.234,56").json()["items"]] == [-123456]
    for term in (f"{MINUS}12,49", "-12,49", "12,49 €"):
        items = demo.get(f"/api/transactions?q={term}").json()["items"]
        assert "Kiosk" in {t["counterparty"] for t in items} and {abs(t["amount_cents"]) for t in items} == {1249}


def test_search_amounts_are_normalised():
    assert search_amount("1.234,56") == (123456, False)
    assert search_amount(f"{MINUS}12,49") == (-1249, False)
    assert search_amount("12,49 €") == (1249, False)
    assert search_amount("2051") == (205100, True)
    assert search_amount("Miete") is None and search_amount("12,3,4") is None


# -- SW-09 undo „Für alle N“ -----------------------------------------------------------------------------------


def test_learning_can_be_taken_back(demo):
    db = ks_db(demo)
    drogerie, restaurant = category_id(db, "drogerie"), category_id(db, "restaurant")
    rewe = db.all("SELECT id, category_id, category_src FROM transactions WHERE merchant_key='rewe' ORDER BY id")
    first, others = rewe[0], rewe[1:]
    before = {r["id"]: (r["category_id"], r["category_src"]) for r in others}
    learnable = [r for r in others if r["category_src"] in (None, "auto", "rule")]
    answer = demo.patch(f"/api/transactions/{first['id']}", json={"category_id": drogerie, "learn": True}, headers=H).json()
    assert answer["changed_others"] == len(learnable) > 10 and isinstance(answer["undo_id"], str)
    assert db.scalar("SELECT COUNT(*) FROM rules WHERE field='merchant' AND pattern='rewe'") == 1
    # The owner changes one of them by hand in between: it stays his.
    mine = learnable[0]["id"]
    demo.patch(f"/api/transactions/{mine}", json={"category_id": restaurant}, headers=H)
    undo = demo.post("/api/transactions/learn-undo", json={"undo_id": answer["undo_id"]}, headers=H)
    assert undo.status_code == 200 and undo.json() == {"restored": len(learnable) - 1}
    now = {r["id"]: (r["category_id"], r["category_src"]) for r in db.all(
        "SELECT id, category_id, category_src FROM transactions WHERE merchant_key='rewe'")}
    for tx_id, old in before.items():
        assert now[tx_id] == (old if tx_id != mine else (restaurant, "user"))
    assert db.scalar("SELECT COUNT(*) FROM rules WHERE field='merchant' AND pattern='rewe'") == 0
    gone = demo.post("/api/transactions/learn-undo", json={"undo_id": answer["undo_id"]}, headers=H)
    assert gone.status_code == 404 and gone.json()["detail"] == "Rückgängig geht nicht mehr."
    assert demo.post("/api/transactions/learn-undo", json={}, headers=H).status_code == 404
    # Without the write header: refused like every other change.
    assert demo.post("/api/transactions/learn-undo", json={"undo_id": "x"}).status_code == 403


def test_undo_expires_after_15_minutes_and_restores_a_replaced_rule(demo):
    db = ks_db(demo)
    clock = [1000.0]
    demo.app.state.learn_undo.clock = lambda: clock[0]
    rewe = db.one("SELECT id FROM transactions WHERE merchant_key='rewe' ORDER BY id LIMIT 1")["id"]
    first = demo.patch(f"/api/transactions/{rewe}", json={"category_id": category_id(db, "drogerie"), "learn": True},
                       headers=H).json()
    second = demo.patch(f"/api/transactions/{rewe}", json={"category_id": category_id(db, "restaurant"), "learn": True},
                        headers=H).json()
    clock[0] += 15 * 60 + 1
    assert demo.post("/api/transactions/learn-undo", json={"undo_id": first["undo_id"]}, headers=H).status_code == 404
    clock[0] -= 10
    assert demo.post("/api/transactions/learn-undo", json={"undo_id": second["undo_id"]}, headers=H).status_code == 200
    # The rule the second learning replaced (REWE → Drogerie) is back.
    rule = db.one("SELECT category_id FROM rules WHERE field='merchant' AND pattern='rewe'")
    assert rule["category_id"] == category_id(db, "drogerie")


def test_only_the_last_20_undos_are_kept():
    from kassensturz.api.app import LearnUndo

    store = LearnUndo()
    ids = [store.remember({"n": n}) for n in range(25)]
    assert store.take(ids[0]) is None and store.take(ids[4]) is None and store.take(ids[5]) == {"n": 5}


# -- SW-12 the other account of a transfer ---------------------------------------------------------------------


def test_transfers_name_their_other_account(demo):
    db = ks_db(demo)
    joint = next(a["id"] for a in demo.get("/api/accounts").json() if a["name"] == "DKB Gemeinschaftskonto")
    db.execute("UPDATE accounts SET name=? WHERE id=?", (f"Gemeinschaft {IBAN_JOINT}", joint))
    items = demo.get("/api/transactions?kind=transfer&limit=500").json()["items"]
    out_leg = next(t for t in items if t["amount_cents"] == -115000 and t["is_transfer"])
    in_leg = next(t for t in items if t["amount_cents"] == 115000 and t["is_transfer"] and t["booking_date"] == out_leg["booking_date"])
    assert out_leg["transfer_account_id"] == joint and out_leg["transfer_account_name"] == "Gemeinschaft DE…7788"
    assert in_leg["transfer_account_id"] == out_leg["account_id"] and in_leg["transfer_account_name"] == "DKB Girokonto"
    plain_item = next(t for t in demo.get("/api/transactions?limit=50").json()["items"] if not t["is_transfer"])
    assert plain_item["transfer_account_id"] is None and plain_item["transfer_account_name"] is None
    detail = demo.get(f"/api/transactions/{out_leg['id']}").json()
    assert detail["transfer_account_name"] == "Gemeinschaft DE…7788" and detail["peer"]["account_name"] == "Gemeinschaft DE…7788"


# -- budgets: ST-02, D01, ST-16, QA-04 ------------------------------------------------------------------------


def test_a_budget_exists_from_its_creation_period_on(demo):
    db = ks_db(demo)
    geschenke = category_id(db, "geschenke")
    assert demo.put(f"/api/budgets/{geschenke}", json={"amount_cents": 10000}, headers=H).status_code == 200
    assert any(b["category_id"] == geschenke for b in demo.get("/api/budgets").json()["items"])
    assert not any(b["category_id"] == geschenke for b in demo.get("/api/budgets?offset=-3").json()["items"])
    previous = period_list(db, TODAY)[1]
    review = demo.get(f"/api/review?month={previous.label_month}").json()
    assert not any(b["category_id"] == geschenke for b in review["budgets"])


def test_the_lebensmittel_carry_follows_the_documented_rule(demo):
    db = ks_db(demo)
    lebensmittel = category_id(db, "lebensmittel")
    created = date.fromisoformat(db.scalar("SELECT created_at FROM budgets WHERE category_id=?", (lebensmittel,))[:10])
    periods = period_list(db, TODAY)
    assert any(p.start == created for p in periods)  # the demo budgets begin with a whole Gehaltsmonat (ST-02 c)
    item = next(b for b in demo.get("/api/budgets").json()["items"] if b["category_id"] == lebensmittel)
    carry = 0
    for offset in range(len(periods) - 1, 0, -1):  # oldest first, from the period that contains created_at
        if periods[offset].end < created:
            continue
        report = demo.get(f"/api/analysis/period?offset=-{offset}").json()
        spent = next((g["total"] for g in report["groups"] if g["key"] == "lebensmittel"), 0)
        carry = max(carry + item["amount"] - max(0, spent), -item["amount"])
    assert item["carry"] == carry and item["available"] == item["amount"] + carry
    # The history and the shown amount agree in every period (tighten_budgets writes both).
    for row in db.all("SELECT b.category_id, b.amount_cents, a.amount_cents AS history FROM budgets b "
                      "JOIN budget_amounts a ON a.category_id=b.category_id"):
        assert row["amount_cents"] == row["history"]


def test_a_refund_never_makes_spending_negative(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 8))
    db = ks_db(plain)
    account = giro(db)
    book(db, account, "2026-11-05", 5995, "Zalando SE", "Erstattung Retoure", category_hint="kleidung")
    plain.post("/api/refresh", headers=H)
    shopping = category_id(db, "shopping")
    plain.put(f"/api/budgets/{shopping}", json={"amount_cents": 30000}, headers=H)
    answer = plain.get("/api/budgets").json()
    item = next(b for b in answer["items"] if b["category_id"] == shopping)
    remaining = (date(2026, 11, 30) - date(2026, 11, 8)).days + 1
    assert (item["spent"], item["refunded"], item["left"]) == (0, 5995, 30000)
    assert item["per_day"] == 30000 // remaining and item["state"] == "ok"
    assert answer["total"]["left"] == sum(b["left"] for b in answer["items"] if b["nested_in"] is None)


def test_the_budget_total_is_the_sum_of_its_rows(demo):
    answer = demo.get("/api/budgets").json()
    top = [b for b in answer["items"] if b["nested_in"] is None]
    assert answer["total"]["left"] == sum(b["left"] for b in top)
    assert answer["total"]["spent"] == sum(b["spent"] for b in top)
    assert all(b["spent"] >= 0 and b["refunded"] >= 0 for b in answer["items"])
    assert demo.get("/api/overview").json()["budgets_left"] == answer["total"]["left"]


def test_per_day_leaves_room_for_the_contract_payments_still_due(demo):
    db = ks_db(demo)
    period = current_period(db, TODAY)
    freizeit = category_id(db, "freizeit")
    item = next(b for b in demo.get("/api/budgets").json()["items"] if b["category_id"] == freizeit)
    ids = {freizeit} | {r["id"] for r in Categories.load(db).rows if r["parent_id"] == freizeit}
    expected = sum(value for cat, value, _key in budgets._contracts_left(db, period, TODAY) if cat in ids)
    remaining = (period.end - TODAY).days + 1
    assert expected > 0
    assert item["per_day"] == int(max(0, item["available"] - item["spent"] - expected) / remaining)


def test_budgets_count_only_money_that_has_gone(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 10))
    db = ks_db(plain)
    account = giro(db)
    lebensmittel = category_id(db, "lebensmittel")
    plain.put(f"/api/budgets/{lebensmittel}", json={"amount_cents": 65000}, headers=H)
    book(db, account, "2026-11-10", -15489, "REWE Markt GmbH", "Lastschrift", status="pending")
    future = [13000 + 101 * index for index in range(13)]
    future.append(193640 - sum(future))
    for index, cents in enumerate(future):
        book(db, account, f"2026-11-{12 + index:02d}", -cents, f"EDEKA Markt {index}", "Lastschrift", status="pending")
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE booking_date>'2026-11-10'") == 14
    plain.post("/api/refresh", headers=H)
    item = next(b for b in plain.get("/api/budgets").json()["items"] if b["category_id"] == lebensmittel)
    assert item["spent"] == 15489
    assert item["projected"] >= 15489 + 193640
    assert item["state"] != "over"
    hints = plain.get("/api/insights").json()
    assert not any(h["title"] == "Budget überschritten" for h in hints)
    assert not any("1.936" in h["body"] or "2.091" in h["body"] for h in hints)


# -- the forecast: ST-01, ST-05, ST-10, ST-13, QA-08 ----------------------------------------------------------

REVIEW_DAY = date(2026, 12, 2)  # the day of the reviewers' numbers


@pytest.fixture
def demo_dec2(plain, monkeypatch):
    freeze(monkeypatch, REVIEW_DAY)
    assert plain.post("/api/demo/load", headers=H).status_code == 200
    return plain


def test_auf_dauer_counts_every_contract_with_its_rhythm(demo_dec2):
    forecast = demo_dec2.get("/api/overview").json()["forecast"]
    sums = demo_dec2.get("/api/contracts").json()
    assert forecast["monthly_net"] == int(sums["monthly_in"] - sums["monthly_out"] - sums["monthly_savings"]
                                          - forecast["pace"] * 30.44)


def test_a_contract_due_today_counts_the_same_today_and_tomorrow(db, monkeypatch):
    from kassensturz.engine import forecast as forecast_module

    monkeypatch.setattr(forecast_module, "daily_spending", lambda db, today: {"pace": 3000, "excluded_amount": 0,
                                                                                "excluded_count": 0})
    giro(db, balance=100000)
    db.execute("INSERT INTO contracts(key, name, direction, interval, amount_cents, next_date, status, manual, created_at, "
               "updated_at) VALUES('k', 'Miete', 'out', 'monthly', -90000, ?, 'active', 1, 'x', 'x')", (TODAY.isoformat(),))
    today = build_forecast(db, TODAY)["monthly_net"]
    tomorrow = build_forecast(db, TODAY + timedelta(days=1))["monthly_net"]
    assert today == tomorrow == int(0 - 90000 - 3000 * 30.44)


def test_the_reserve_builds_up_until_the_payment_is_due():
    item = {"amount": 41200, "yearly": 41200, "next_date": "2027-11-22"}

    def held(end, due="2027-11-22"):
        return reserve_held_now([dict(item, next_date=due)], Period(end - timedelta(days=30), end, "salary"))

    assert held(date(2027, 10, 26)) == 37767  # the period before the due one: 412 € − 34,33 €
    assert held(date(2027, 11, 26)) == 0  # the due period: the payment is in fixed_out
    assert held(date(2027, 11, 26), due="2028-11-22") == 0  # right after a payment
    # 13 periods in a row: „Noch frei“ moves by about −s per period for this contract, never by the whole amount.
    effects, paid = [], False
    for k in range(13):
        end = add_months(date(2027, 1, 26), k)
        due = date(2027, 11, 22) if end < date(2027, 12, 1) else date(2028, 11, 22)
        in_period = end - timedelta(days=30) < due <= end
        effects.append(-(41200 if paid else 0) - (41200 if in_period else 0) - held(end, due.isoformat()))
        paid = paid or in_period
    steps = [b - a for a, b in zip(effects, effects[1:])]
    assert all(abs(step + 3433) <= 1 for step in steps), steps


def test_the_forecast_reports_the_reserve_held(demo):
    db = ks_db(demo)
    forecast = demo.get("/api/overview").json()["forecast"]
    period = current_period(db, TODAY)
    assert forecast["reserve_held"] == reserve_held_now(recurring.reserve(db)["items"], period) > 0
    assert forecast["reserve"] == 0 and forecast["reserve_monthly"] == recurring.reserve(db)["monthly"]


def test_the_pace_leaves_out_one_off_purchases(demo_dec2):
    forecast = demo_dec2.get("/api/overview").json()["forecast"]
    assert forecast["pace_excluded"] == {"amount": 64900, "count": 1}  # MediaMarkt, 649 €
    assert forecast["pace"] == 3562  # 35,62 €/Tag instead of 42,84 €/Tag


def test_a_car_bought_once_does_not_change_the_usual_spending(db):
    account = giro(db, balance=400000)
    rows = []
    for back in range(1, 200):
        day = TODAY - timedelta(days=back)
        rows.append({"booking_date": day.isoformat(), "amount_cents": -8200 if back % 2 else -9200,
                     "counterparty": f"Laden Nummer {back}", "purpose": "Kartenzahlung"})  # every shop once: no contract
        if day.day == 1:
            rows.append({"booking_date": day.isoformat(), "amount_cents": 400000, "counterparty": "Arbeitgeber GmbH",
                         "purpose": "Lohn/Gehalt"})
    upsert_transactions(db, account, rows, "csv")
    refresh(db, TODAY, full=True)
    before = build_forecast(db, TODAY)
    book(db, account, TODAY - timedelta(days=10), -650000, "Autohaus Schmidt GmbH", "Anzahlung Gebrauchtwagen")
    refresh(db, TODAY, full=True)
    after = build_forecast(db, TODAY)
    assert abs(after["pace"] - 8700) <= 100 and abs(after["pace"] - before["pace"]) <= 100
    assert after["pace_excluded"] == {"amount": 650000, "count": 1}
    assert after["monthly_net"] > 0


def test_the_notgroschen_uses_the_usual_spending(demo_dec2):
    emergency = demo_dec2.get("/api/wealth").json()["emergency"]
    period = demo_dec2.get("/api/analysis/period").json()
    assert emergency["monthly_expenses"] == period["avg_expenses"] == 354242
    assert emergency["basis_months"] == 6


def test_the_notgroschen_is_never_negative(db):
    giro(db, balance=-3971900)
    account = db.scalar("SELECT id FROM accounts")
    for month in range(1, 8):
        book(db, account, add_months(date(2026, 4, 15), month - 1), -100000, f"Laden {month}", "Einkauf")
    refresh(db, TODAY)
    from kassensturz.engine.forecast import emergency_fund

    fund = emergency_fund(db, TODAY)
    assert fund["reserves"] == -3971900 and fund["monthly_expenses"] > 0
    assert fund["months"] == 0.0 and "-" not in str(fund["months"])


# -- reports: ST-04, ST-08, ST-09, ST-14, ST-20 ---------------------------------------------------------------


def test_scoped_views_subtract_money_sent_to_other_accounts(demo):
    private = demo.get("/api/analysis/period?offset=-1&accounts=private").json()
    shared = demo.get("/api/analysis/period?offset=-1&accounts=shared").json()
    whole = demo.get("/api/analysis/period?offset=-1").json()
    assert (private["start"], private["end"]) == ("2026-10-27", "2026-11-26")
    assert private["transfers_out"] == 115000 and shared["transfers_in"] == 115000
    assert whole["transfers_in"] is None and whole["transfers_out"] is None

    def bilanz(report):
        return report["income"] + report["transfers_in"] - report["transfers_out"] - report["expenses"]

    assert bilanz(private) + bilanz(shared) == whole["income"] - whole["expenses"]
    trend = demo.get("/api/analysis/trend?by=period&months=3&accounts=private").json()
    assert all("transfers_out" in row and "transfers_in" in row for row in trend)
    assert "transfers_out" not in demo.get("/api/analysis/trend?by=period&months=3").json()[0]


def test_a_regular_income_that_moved_is_explained(demo_dec2):
    october = demo_dec2.get("/api/review?month=2026-10").json()
    lena = next(item for item in october["income_moved"] if item["name"] == PARTNER)
    assert lena["count"] == 2 and lena["dates"] == ["2026-09-25", "2026-10-23"]
    september = demo_dec2.get("/api/review?month=2026-09").json()
    assert next(item for item in september["income_moved"] if item["name"] == PARTNER)["count"] == 0
    november = demo_dec2.get("/api/review?month=2026-11").json()
    assert november["income_moved"] == []
    assert not any(item["name"].startswith("Muster") for item in october["income_moved"])  # never the salary


def test_ueblich_leaves_out_the_stub_before_the_first_salary(demo_dec2):
    db = ks_db(demo_dec2)
    periods = period_list(db, REVIEW_DAY)
    assert periods[-1].mode == "calendar" and periods[-1].start == date(2025, 11, 1)  # the stub
    january = demo_dec2.get("/api/review?month=2026-01").json()
    assert january["typical"]["periods"] == 1  # only December's Gehaltsmonat; the delta stays hidden (< 2)
    february = demo_dec2.get("/api/review?month=2026-02").json()
    assert february["typical"]["periods"] == 2 and february["typical"]["income"] != 312942
    first_salary = demo_dec2.get("/api/review?month=2025-12").json()
    assert first_salary["typical"] is None


def test_typical_income_uses_the_fair_rule(demo):
    period = demo.get("/api/analysis/period").json()
    einnahmen = category_id(ks_db(demo), "einnahmen")
    category = demo.get(f"/api/analysis/category/{einnahmen}?by=period").json()
    assert period["typical_income"] == category["typical"]
    assert period["income_fixed"] + period["income_variable"] == period["income"]


def test_long_running_contracts_are_not_new_in_the_first_months(demo):
    db = ks_db(demo)
    first_month = period_list(db, TODAY)[-2].label_month  # the first Gehaltsmonat
    assert demo.get(f"/api/review?month={first_month}").json()["contracts_new"] == []
    january = demo.get("/api/review?month=2026-01").json()
    assert not any("Rundfunk" in c["name"] for c in january["contracts_new"])
    # A contract that really starts in the middle of the history is still listed.
    giro_id = next(a["id"] for a in demo.get("/api/accounts").json() if a["name"] == "DKB Girokonto")
    for month in (6, 7, 8, 9, 10, 11):
        book(db, giro_id, date(2026, month, 3), -2999, "Neues Fitness GmbH", "Beitrag", creditor_id="DE77ZZZ00000077777",
             mandate_ref="FIT-1", booking_text="Lastschrift")
    demo.post("/api/refresh", headers=H)
    start = next(p for p in period_list(db, TODAY) if p.start <= date(2026, 6, 3) <= p.end)
    review = demo.get(f"/api/review?month={start.label_month}").json()
    assert any(c["name"].startswith("Neues Fitness") for c in review["contracts_new"])


# -- ST-15 the Buchungen filters -------------------------------------------------------------------------------


def test_the_kind_filters_use_the_rule_of_the_reports(demo):
    past = demo.get("/api/analysis/period?offset=-1").json()
    listed = demo.get(f"/api/transactions?kind=expense&start={past['start']}&end={past['end']}&limit=1").json()
    assert listed["sum"] == -past["expenses"]
    running = demo.get("/api/analysis/period").json()
    listed = demo.get(f"/api/transactions?kind=income&start={running['start']}&end={running['counted_until']}").json()
    assert listed["sum"] == running["income"]
    assert all(t["category_kind"] == "income" for t in listed["items"])
    transfers = demo.get("/api/transactions?kind=transfer&limit=500").json()["items"]
    assert any(t["category"] == "Sparen & Investieren" and not t["is_transfer"] for t in transfers)  # the Sparplan
    assert all(t["is_transfer"] or t["category_kind"] == "neutral" for t in transfers)


# -- the sample household: ST-06, ST-07 -----------------------------------------------------------------------


@pytest.mark.parametrize("today", [TODAY, REVIEW_DAY])
def test_card_statements_settle_purchases_minus_real_refunds(today):
    builder = Builder(today)
    builder.build()
    visa = builder.books["visa"]
    settlements = [t for t in builder.books["giro"] if t["purpose"].startswith("Kreditkartenabrechnung")]
    assert settlements
    last_cut = None
    for settlement in settlements:
        settled = date.fromisoformat(settlement["booking_date"])
        cut = next(date(d.year, d.month, 21) for d in [settled - timedelta(days=k) for k in range(10)] if d.day == 21)
        begin = add_months(cut, -1) + timedelta(days=1)
        window = [t for t in visa if begin.isoformat() <= t["booking_date"] <= cut.isoformat() and t["counterparty"] != "Ausgleich"]
        assert -settlement["amount_cents"] == -sum(t["amount_cents"] for t in window)
        last_cut = cut
    since = [t for t in visa if t["booking_date"] > last_cut.isoformat() and t["counterparty"] != "Ausgleich"]
    assert sum(t["amount_cents"] for t in visa) == sum(t["amount_cents"] for t in since)  # the card's open balance


def test_the_card_balance_of_the_demo_is_the_open_window(demo_dec2):
    db = ks_db(demo_dec2)
    card = next(a for a in demo_dec2.get("/api/accounts").json() if a["type"] == "credit")
    last_settled = db.scalar("SELECT MAX(booking_date) FROM transactions WHERE account_id=? AND counterparty='Ausgleich'",
                             (card["id"],))
    settled = date.fromisoformat(last_settled)
    cut = next(d for d in (settled - timedelta(days=k) for k in range(10)) if d.day == 21)
    open_window = db.scalar("SELECT SUM(amount_cents) FROM transactions WHERE account_id=? AND counterparty<>'Ausgleich' "
                            "AND booking_date>?", (card["id"], cut.isoformat()))
    # Purchases minus refunds since the last cut (the reviewer saw −1.043,35 € before the fix, +15,80 € after it).
    assert card["balance_cents"] == open_window == 1580


@pytest.mark.parametrize("today", [TODAY, REVIEW_DAY])
def test_partner_payments_come_once_a_month(today):
    builder = Builder(today)
    builder.build()
    salaries = sorted(date.fromisoformat(t["booking_date"]) for t in builder.books["giro"] if t["counterparty"].startswith("Muster"))
    lena = [date.fromisoformat(t["booking_date"]) for t in builder.books["joint"] if t["counterparty"] == PARTNER]
    transfers = [date.fromisoformat(t["booking_date"]) for t in builder.books["giro"]
                 if t["amount_cents"] == -115000 and t.get("counterparty_iban") == IBAN_JOINT]
    months = [add_months(date(2025, 12, 1), k).strftime("%Y-%m") for k in range(12)]  # Dec 2025 … Nov 2026
    assert all(sum(1 for d in lena if d.strftime("%Y-%m") == m) == 1 for m in months), sorted(lena)
    # Max transfers on the business day after his payday: counted by the payday's month.
    paid_for = [max(s for s in salaries if s < d).strftime("%Y-%m") for d in transfers]
    assert all(paid_for.count(m) == 1 for m in months), paid_for


# -- insights: ST-11, QA-15 ------------------------------------------------------------------------------------


def test_a_larger_purchase_says_what_it_was_compared_with(db):
    account = giro(db, balance=300000)
    for back in range(20, 80, 10):
        book(db, account, TODAY - timedelta(days=back), -3000, f"Pizzeria {back}", "Kartenzahlung", category_hint="restaurant")
    book(db, account, TODAY - timedelta(days=3), -20000, "Pizzeria Festsaal", "Kartenzahlung", category_hint="restaurant")
    book(db, account, TODAY - timedelta(days=2), -64900, "MediaMarkt Muenchen", "Kartenzahlung")
    refresh(db, TODAY, full=True)
    bodies = {i["subject"]: i["body"] for i in generate(db, TODAY) if i["title"] == "Größere Ausgabe"}
    assert bodies["Pizzeria Festsaal"] == "200,00 € für Restaurant – sonst meist um 30 €."
    media = next(body for subject, body in bodies.items() if subject.startswith("MediaMarkt"))
    assert media == "649,00 € für Elektronik – deine Ausgaben liegen sonst meist um 30 €."


def test_server_amounts_use_the_real_minus_sign(db):
    assert format_eur(-3971900) == f"{MINUS}39.719,00 €" and format_eur(-5, sign=True) == f"{MINUS}0,05 €"
    assert format_eur_whole(-150) == f"{MINUS}2 €" and format_eur_whole(-10) == "0 €"
    giro(db, balance=-3971900)
    overdrawn = next(i for i in generate(db, TODAY) if i["title"] == "Konto im Minus")
    assert overdrawn["body"].startswith("Kontostand −39.719,00 €")


# -- notice periods: ST-18, ST-19 ------------------------------------------------------------------------------


@pytest.mark.parametrize("term_end, days, expected", [
    (date(2027, 3, 31), 30, date(2027, 2, 28)),
    (date(2027, 12, 31), 90, date(2027, 9, 30)),
    (date(2027, 3, 30), 30, date(2027, 2, 28)),
    (date(2027, 3, 28), 30, date(2027, 2, 28)),
    (date(2027, 4, 30), 30, date(2027, 3, 31)),
    (date(2028, 3, 31), 30, date(2028, 2, 29)),
])
def test_the_last_day_to_cancel_in_calendar_months(term_end, days, expected):
    assert recurring.cancel_deadline(term_end, "term_end", days) == expected
    assert recurring.cancel_deadline(term_end, "custom", days) == term_end - timedelta(days=days)


def test_a_custom_notice_without_term_end_reads_as_a_sentence(demo):
    contract = demo.get("/api/contracts").json()["items"][0]
    url = f"/api/contracts/{contract['id']}"
    assert demo.patch(url, json={"notice_kind": "custom", "cancel_notice_days": 60}, headers=H).status_code == 200
    item = demo.get(url).json()
    assert item["cancel_text"] == "jederzeit, mit 60 Tagen Frist" and item["cancel_by"] is None
    demo.patch(url, json={"notice_kind": "custom", "cancel_notice_days": 1}, headers=H)
    assert demo.get(url).json()["cancel_text"] == "jederzeit, mit 1 Tag Frist"


# -- QA-10 overdue goals ---------------------------------------------------------------------------------------


def test_a_goal_past_its_deadline_is_overdue():
    goal = {"id": 1, "name": "Rad", "target_cents": 100000, "saved_cents": 20000, "deadline": "2026-10-31",
            "created_at": "2026-01-01"}
    overdue = compute(goal, TODAY)
    assert (overdue["status"], overdue["months_left"], overdue["per_month_needed"]) == ("overdue", 0, None)
    this_month = compute(dict(goal, deadline="2026-11-30"), TODAY)
    assert this_month["status"] in ("behind", "on_track") and this_month["per_month_needed"] == 80000
    done = compute(dict(goal, saved_cents=100000), TODAY)
    assert done["status"] == "done"


# -- QA-11 direction marks -------------------------------------------------------------------------------------


def test_direction_marks_never_reach_a_stored_text(db):
    account = giro(db)
    hostile = f"{RLO}RLO-Override Händler"
    for month in (8, 9, 10, 11):
        book(db, account, date(2026, month, 5), -1999, hostile, f"Abo {RLO}monatlich", creditor_id="DE11ZZZ00000012345",
             mandate_ref="M-1", booking_text="Lastschrift")
    refresh(db, TODAY, full=True)
    row = db.one("SELECT counterparty, purpose, merchant FROM transactions LIMIT 1")
    assert RLO not in json.dumps(row) and row["counterparty"] == "RLO-Override Händler"
    names = [r["name"] for r in db.all("SELECT name FROM contracts")]
    assert names and not any(RLO in name for name in names)
    assert account_label(f"Konto {RLO}DE89370400440532013000") == "Konto DE…3000"


def test_the_migration_cleans_stored_texts_and_account_names(tmp_path):
    path = tmp_path / "alt.sqlite"
    con = sqlite3.connect(path)
    for index, sql in enumerate(MIGRATIONS[:9]):
        con.executescript("BEGIN;\n" + sql + f"\nPRAGMA user_version={index + 1};\nCOMMIT;")
    long_name = "Sparkasse Musterstadt Privatgirokonto Komfort mit Kreditkarte und Online-Banking"
    con.execute("INSERT INTO accounts(id, name, created_at) VALUES(1, ?, 'x'), (2, ?, 'x')",
                ("Giro DE89370400440532013000", long_name))
    con.execute("INSERT INTO transactions(account_id, uid, booking_date, amount_cents, counterparty, purpose, merchant, "
                "note, created_at, updated_at) VALUES(1, 'u', '2026-11-01', -100, ?, ?, ?, ?, 'x', 'x')",
                (f"{RLO}Händler", f"Text{RLO}", f"{RLO}Händler", f"meine {RLO}Notiz"))
    con.execute("INSERT INTO contracts(key, name, direction, interval, amount_cents, created_at, updated_at) "
                "VALUES('k', ?, 'out', 'monthly', -100, 'x', 'x'), ('s', ?, 'out', 'monthly', -100, 'x', 'x')",
                (f"{RLO}Abo", "Sparen: Tagesgeld DE02120300000087654321"))
    con.commit()
    con.close()
    db = Database(path)
    assert db.version == len(MIGRATIONS)
    names = {r["id"]: r["name"] for r in db.all("SELECT id, name FROM accounts")}
    assert names[1] == "Giro DE…3000"
    assert len(names[2]) <= 60 and names[2].endswith("…") and names[2] == "Sparkasse Musterstadt Privatgirokonto Komfort mit…"
    row = db.one("SELECT counterparty, purpose, merchant, note, cash_credited FROM transactions")
    assert (row["counterparty"], row["purpose"], row["merchant"]) == ("Händler", "Text", "Händler")
    assert row["note"] == f"meine {RLO}Notiz"  # the owner's own note stays as he wrote it
    assert row["cash_credited"] == 1  # bookings from before never credit the cash book again
    assert [r["name"] for r in db.all("SELECT name FROM contracts ORDER BY id")] == ["Abo", "Sparen: Tagesgeld DE…4321"]
    assert {"user_interval", "user_amount_cents"} <= db.columns("contracts")
    db.close()


# -- QA-12 fewer bogus contracts -------------------------------------------------------------------------------


def _irregular_shops(db, seed: int, accounts: int) -> list[str]:
    import random

    rng = random.Random(seed)
    ids = [ensure_account(db, connection_id=None, external_id=f"csv:fp{k}", name=f"Konto {k}", institution="Bank",
                          type="giro") for k in range(accounts)]
    rows: dict[int, list[dict]] = {account: [] for account in ids}
    for name, low, high, per_month in (("Trattoria Da Mario", 25, 90, 2), ("Bäckerei Ziegler", 3, 15, 6),
                                       ("Buchhandlung Hugendubel", 8, 60, 1), ("Shell Tankstelle", 40, 85, 3),
                                       ("MediaMarkt", 15, 300, 1)):
        day = REVIEW_DAY - timedelta(days=400)
        while day <= REVIEW_DAY:
            rows[rng.choice(ids) if accounts > 1 else ids[0]].append({
                "booking_date": day.isoformat(), "value_date": day.isoformat(), "amount_cents": -int(rng.uniform(low, high) * 100),
                "counterparty": name, "purpose": "Kartenzahlung girocard"})
            day += timedelta(days=max(1, int(rng.expovariate(per_month / 30.0))))
    for account, booked in rows.items():
        upsert_transactions(db, account, booked, "csv")
    refresh(db, REVIEW_DAY, full=True)
    return [row["name"] for row in db.all("SELECT name FROM contracts")]


@pytest.mark.parametrize("seed", [2, 3, 6])
@pytest.mark.parametrize("accounts", [1, 3])
def test_a_bookshop_visited_now_and_then_is_no_contract(seed, accounts):
    db = Database(":memory:")
    seed_categories(db)
    assert _irregular_shops(db, seed, accounts) == []
    db.close()


def test_the_demo_contracts_stay_the_same(monkeypatch):
    def contracts(share: float, gap: float) -> list[tuple]:
        monkeypatch.setattr(recurring, "CHAIN_MIN_SHARE", share)
        monkeypatch.setattr(recurring, "CHAIN_MIN_GAP", gap)
        db = Database(":memory:")
        seed_categories(db)
        load_demo(db, TODAY)
        out = sorted((r["name"], r["interval"], r["amount_cents"]) for r in db.all("SELECT * FROM contracts"))
        db.close()
        return out

    assert contracts(0.0, 0.0) == contracts(0.6, 0.6)


# -- QA-14 manual bookings with a sensible date, QA-19 the Mac's date ------------------------------------------


def test_manual_bookings_need_a_sensible_date(api):
    # Not a cash book: a cash book takes nothing from before its first day (RN4-03, tests/test_review4_backend.py).
    account = api.post("/api/accounts", json={"name": "Haushaltskasse", "type": "other"}, headers=H).json()["id"]
    text = "Bitte ein Datum zwischen 1. Jan. 2016 und 30. Nov. 2027 wählen."
    for day in ("1900-01-01", "9999-12-31", "2015-12-31", "2027-12-01"):
        answer = api.post("/api/transactions", json={"account_id": account, "amount": "5,00", "date": day}, headers=H)
        assert answer.status_code == 400 and answer.json()["detail"] == text, day
    for day in ((TODAY + timedelta(days=30)).isoformat(), "2016-01-01", "2027-11-30"):
        answer = api.post("/api/transactions", json={"account_id": account, "amount": "5,00", "date": day}, headers=H)
        assert answer.status_code == 200, day
    assert ks_db(api).scalar("SELECT COUNT(*) FROM transactions") == 3


def test_onboarding_tells_the_phone_the_macs_date(api):
    body = api.get("/api/onboarding").json()
    assert body["today"] == TODAY.isoformat() and body["demo_allowed"] is True


# -- RT3-01 no full IBAN in any account name -------------------------------------------------------------------

LONG_BANK = "Sparkasse Musterstadt-Beispielhausen Privatgirokonto Komfort Plus mit Karte"


def test_an_account_name_is_cut_at_a_word_boundary():
    assert len(LONG_BANK) == 75
    label = account_label(LONG_BANK)
    assert len(label) <= 60 and label.endswith("…") and label == "Sparkasse Musterstadt-Beispielhausen Privatgirokonto…"
    assert account_label("Giro DE89 3704 0044 0532 0130 00") == "Giro DE…3000"
    assert account_label("  Kurz  ") == "Kurz"


def test_no_get_route_shows_a_full_iban_in_an_account_name(demo):
    db = ks_db(demo)
    raw = "Giro DE89370400440532013000"
    created = demo.post("/api/accounts", json={"name": raw, "type": "giro", "balance": "100,00"}, headers=H).json()["id"]
    assert db.scalar("SELECT name FROM accounts WHERE id=?", (created,)) == "Giro DE…3000"  # every writer masks
    # An older database kept the full IBAN: every reader masks it again.
    db.execute("UPDATE accounts SET name=? WHERE id=?", (raw, created))
    tagesgeld = db.scalar("SELECT id FROM accounts WHERE name='DKB Tagesgeld'")
    db.execute("UPDATE accounts SET name=? WHERE id=?", (f"Tagesgeld DE02120300000087654321 {LONG_BANK}", tagesgeld))
    tx = demo.post("/api/transactions", json={"account_id": created, "amount": "12,00", "counterparty": "Kiosk"},
                   headers=H).json()["id"]
    contract = demo.post("/api/contracts", json={"from_transaction": tx, "interval": "monthly"}, headers=H).json()["id"]
    goal = demo.post("/api/goals", json={"name": "Puffer", "target": "500", "account_id": created}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET balance_cents=-5000 WHERE id=?", (created,))  # „Konto im Minus“ names it
    demo.post("/api/refresh", headers=H)
    ids = {"account_id": created, "tx_id": tx, "contract_id": contract, "goal_id": goal,
           "category_id": category_id(db, "lebensmittel"), "job_id": "0" * 16}
    from fastapi.routing import APIRoute

    checked = 0
    for route in demo.app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods or not route.path.startswith("/api/"):
            continue
        path = route.path
        for name, value in ids.items():
            path = path.replace("{" + name + "}", str(value))
        query = {"/api/review": "?month=2026-11", "/api/analysis/category/" + str(ids["category_id"]): "?by=period",
                 "/api/transactions": f"?account={created}"}.get(path, "")
        answer = demo.get(path + query)
        assert answer.status_code in (200, 400, 404), (path, answer.status_code)
        text = answer.text
        for secret in ("DE89370400440532013000", "DE02120300000087654321"):
            at = text.find(secret)
            assert at < 0, (path, text[max(0, at - 300):at + 40])
        assert not re.search(r"DE89 ?3704", text), path
        checked += 1
    assert checked >= 35
    names = [a["name"] for a in demo.get("/api/accounts").json()]
    assert "Giro DE…3000" in names and all(len(name) <= 60 for name in names)


# -- OWN-01 no sample data on the Mac --------------------------------------------------------------------------


def mac_app(tmp_path, monkeypatch, database):
    from kassensturz import security_migration

    from .auth_helpers import fast_scrypt
    from .gate_helpers import AllClear, pins

    fast_scrypt(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir()
    database.set_setting("tailnet", pins())
    app = create_app(Config(data_dir=data, mode="mac", port=48484), db=database, scheduler=False, checks=AllClear())
    security_migration.prepare(database, data, tempdir=tmp_path / "tmp-none")
    security_migration.finish(database, "ein-langes-passwort-1", old_vault_key=None)
    return app


def test_the_mac_never_loads_sample_data(tmp_path, monkeypatch):
    from .gate_helpers import gate_client

    database = Database(":memory:")
    app = mac_app(tmp_path, monkeypatch, database)
    with gate_client(app) as client:
        assert client.post("/api/auth/login", json={"password": "ein-langes-passwort-1"}, headers=H).status_code == 200
        answer = client.post("/api/demo/load", headers=H)
        assert answer.status_code == 403
        assert answer.json()["detail"] == "Auf deinem Mac gibt es keine Beispieldaten. Sie zeigt dir die Testversion."
        assert client.get("/api/onboarding").json()["demo_allowed"] is False
    assert not database.scalar("SELECT 1 FROM accounts LIMIT 1")
    database.close()


def test_old_sample_data_goes_when_the_first_real_account_comes(tmp_path, monkeypatch):
    from .gate_helpers import gate_client

    database = Database(":memory:")
    seed_categories(database)
    load_demo(database, TODAY)  # an older version left the sample household in the Mac's database
    app = mac_app(tmp_path, monkeypatch, database)
    with gate_client(app) as client:
        assert client.post("/api/auth/login", json={"password": "ein-langes-passwort-1"}, headers=H).status_code == 200
        answer = upload(client, DKB_FILE)
        assert answer.status_code == 200, answer.text
        accounts = client.get("/api/accounts").json()
        assert [(a["demo"], a["balance_cents"]) for a in accounts] == [(0, 500001)]
        assert not database.scalar("SELECT 1 FROM transactions WHERE source='demo' LIMIT 1")
        forecast = client.get("/api/overview").json()["forecast"]
        assert forecast["balance"] == 500001 and [a["name"] for a in forecast["accounts"]] == ["DKB Konto ··5678"]
        assert client.get("/api/wealth").json()["total"] == 500001
    database.close()


def test_a_development_copy_keeps_its_sample_data(api):
    assert api.get("/api/onboarding").json()["demo_allowed"] is True
    assert api.post("/api/demo/load", headers=H).status_code == 200
    api.post("/api/accounts", json={"name": "Bargeld", "type": "cash"}, headers=H)
    assert ks_db(api).scalar("SELECT COUNT(*) FROM accounts WHERE demo=1") == 6  # no Mac: nothing is removed


def test_the_terminal_refuses_sample_data_on_the_mac(tmp_path, monkeypatch, capsys):
    from kassensturz import __main__ as main

    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path))
    monkeypatch.setenv("KASSENSTURZ_MODE", "mac")
    code = main.main(["demo"])
    assert code == 2 and not Database(tmp_path / "kassensturz.sqlite").scalar("SELECT 1 FROM accounts LIMIT 1")


# -- OWN-02 a fresh install has no Apple Pay link --------------------------------------------------------------


def test_a_fresh_install_has_no_wallet_link(tmp_path):
    from kassensturz import security_migration

    database = Database(":memory:")
    security_migration.prepare(database, tmp_path, tempdir=tmp_path / "tmp-none")
    security_migration.finish(database, "ein-langes-passwort-1", old_vault_key=None)
    assert database.get_setting("wallet_token_hash") is None
    assert database.get_setting("wallet_link_revoked_at") is None
    database.close()


def test_ending_the_link_everywhere_leaves_no_hidden_link(api):
    assert api.get("/api/wallet").json()["has_link"] is False and api.get("/api/wallet").json()["revoked_at"] is None
    path = api.post("/api/wallet/token", headers=H).json()["path"]
    assert api.post(path, json={"merchant": "REWE", "amount": "12,00"}).status_code == 200
    assert api.post("/api/logout-everywhere", json={"rotate_wallet": True}, headers=H).json()["wallet"] == "rotated"
    assert api.post(path, json={"merchant": "REWE", "amount": "12,00"}).status_code == 404
    db = ks_db(api)
    assert db.get_setting("wallet_token_hash") is None and db.get_setting("wallet_link_revoked_at")
    api.post("/api/auth/login", json={"password": PASSWORD}, headers=H)
    wallet = api.get("/api/wallet").json()
    assert wallet["has_link"] is False and wallet["revoked_at"].endswith("Z")
    api.post("/api/wallet/token", headers=H)
    wallet = api.get("/api/wallet").json()
    assert wallet["has_link"] is True and wallet["revoked_at"] is None
    from kassensturz import emergency

    assert emergency.end_wallet_link(db) is True and emergency.end_wallet_link(db) is False


# -- OWN-09 which service did not answer -----------------------------------------------------------------------


def test_an_unreachable_enable_banking_is_named(owner, fake_eb):
    from kassensturz.net import EB_UNREACHABLE, NetError

    connection_id = add_eb(owner)
    fake_eb.routes[("POST", "/auth")] = NetError("network")
    answer = owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    assert answer.status_code == 502 and answer.json()["detail"] == EB_UNREACHABLE
    assert EB_UNREACHABLE.startswith("Enable Banking (der Dienst für deinen Bankzugang) antwortet gerade nicht.")
    assert all("Server" not in text for text in NetError.MESSAGES.values())
    from kassensturz.api.app import ERROR_KINDS

    assert ERROR_KINDS[EB_UNREACHABLE] == "network"


# -- OWN-10 the page after the bank ----------------------------------------------------------------------------


@pytest.mark.parametrize("accounts, title", [(1, "Fertig: 1 Konto verbunden."), (2, "Fertig: 2 Konten verbunden.")])
def test_the_page_after_the_bank_sends_him_back_to_the_app(owner, fake_eb, accounts, title):
    from .eb_fake import FakeResponse

    if accounts == 2:
        session = fake_eb.routes[("POST", "/sessions")]._data
        session["accounts"].append({"uid": "acc-2", "account_id": {"iban": "DE02120300000087654321"},
                                    "cash_account_type": "SVGS", "name": "Max Mustermann"})
        fake_eb.routes[("GET", "/accounts/acc-2/transactions")] = FakeResponse(200, {"transactions": []})
        fake_eb.routes[("GET", "/accounts/acc-2/balances")] = FakeResponse(200, {"balances": []})
    connection_id = add_eb(owner)
    owner.post(f"/api/connections/{connection_id}/authorize", headers=H)
    token = next(c for c in fake_eb.calls if c["path"] == "/auth")["body"]["state"]
    page = TestClient(owner.app).get(f"/api/eb/callback?state={token}&code=abc")
    assert page.status_code == 200
    assert f"<h1>{title}</h1>" in page.text and "Konto/Konten" not in page.text
    assert "Wechsle zurück zur Kassensturz-App auf deinem Home-Bildschirm – dort geht es von selbst weiter." in page.text
    assert "<a " not in page.text and "<script" not in page.text and "<svg" in page.text
    assert "-apple-system" in page.text and "prefers-color-scheme:dark" in page.text
    assert page.headers["content-security-policy"].startswith("default-src 'self'")
    refused = TestClient(owner.app).get("/api/eb/callback?state=x&error=access_denied")
    assert refused.status_code == 400 and "Freigabe abgebrochen" in refused.text and "<svg" not in refused.text
    assert "<a " not in refused.text and "-apple-system" in refused.text


# -- SW-06 balance history of one account ----------------------------------------------------------------------


def test_the_balance_history_of_one_account(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    account = giro(db, balance=100000)
    book(db, account, "2026-11-01", -2000, "Laden A")
    book(db, account, "2026-11-20", -3000, "Laden B")
    book(db, account, "2026-11-20", 50000, "Arbeitgeber")
    book(db, account, "2026-11-29", -4500, "Laden C", status="pending")  # vorgemerkt: ignored
    points = plain.get(f"/api/accounts/{account}/history?days=30").json()["points"]
    assert points[-1] == {"date": "2026-11-30", "balance": 100000}
    assert points[0]["date"] == "2026-11-01" and len(points) == 30  # before the first booking: no points
    by_day = {p["date"]: p["balance"] for p in points}
    assert by_day["2026-11-20"] - by_day["2026-11-19"] == 47000
    assert by_day["2026-11-29"] == by_day["2026-11-21"] == 100000
    assert plain.get(f"/api/accounts/{account}/history?days=5").json()["points"][0]["date"] == "2026-11-01"  # 30 at least
    assert len(plain.get(f"/api/accounts/{account}/history?days=1000").json()["points"]) == 30
    assert plain.get("/api/accounts/999/history").status_code == 404
    db.execute("UPDATE accounts SET hidden=1 WHERE id=?", (account,))
    answer = plain.get(f"/api/accounts/{account}/history")
    assert answer.status_code == 404 and answer.json()["detail"] == "Konto nicht gefunden."
    empty = plain.post("/api/accounts", json={"name": "Neu", "type": "giro"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET balance_cents=NULL WHERE id=?", (empty,))
    assert plain.get(f"/api/accounts/{empty}/history").json() == {"points": []}


def test_a_finanzguru_account_without_iban_keeps_its_account(plain):
    row = fg_row("20.11.2026", "max@example.de", "PayPal", "-12,00", "", "Spotify", "", "Spotify", "Freizeit", "Streaming")
    data = (FG_HEADER + "\n" + row + "\n").encode()
    first = upload(plain, data).json()
    assert first["accounts"][0]["created"] is True and first["accounts"][0]["name"] == "PayPal"
    second = upload(plain, data.replace(b"20.11.2026", b"21.11.2026")).json()
    assert second["accounts"][0]["id"] == first["accounts"][0]["id"] and second["accounts"][0]["created"] is False
