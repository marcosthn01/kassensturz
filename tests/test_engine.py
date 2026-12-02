import json
from datetime import date, datetime, time

import pytest

from kassensturz.engine import categorize, matching
from kassensturz.engine.analysis import month_report
from kassensturz.engine.forecast import build_forecast
from kassensturz.engine.importer import ensure_account, set_balance, upsert_transactions
from kassensturz.engine.insights import list_insights
from kassensturz.engine.merchants import normalize_merchant
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.text import parse_amount, parse_date
from kassensturz.engine.taxonomy import Categories

from .conftest import TODAY


@pytest.mark.parametrize(
    "text, cents",
    [
        ("1.234,56", 123456),
        ("-12,34 €", -1234),
        ("12,34-", -1234),
        ("1,234.56", 123456),
        ("-1.080", -108000),
        ("1.000,0", 100000),
        ("-37,8 EUR", -3780),
        ("15,00 €", 1500),
        ("$12.50", 1250),
        ("(45,00)", -4500),
        ("−9,99", -999),
        ("", None),
        ("abc", None),
    ],
)
def test_parse_amount(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize(
    "text, iso",
    [("30.11.2026", "2026-11-30"), ("30.11.26", "2026-11-30"), ("2026-11-30T10:00", "2026-11-30"), ("31.02.2026", None)],
)
def test_parse_date(text, iso):
    assert parse_date(text) == iso


@pytest.mark.parametrize(
    "counterparty, purpose, name, category",
    [
        ("REWE SAGT DANKE 1234//MUENCHEN/DE", "", "REWE", "supermarkt"),
        ("PayPal Europe S.a.r.l. et Cie S.C.A", "PP.1234.PP . ZALANDO SE, Ihr Einkauf bei ZALANDO SE", "Zalando", "kleidung"),
        ("PayPal Europe S.a.r.l. et Cie S.C.A", "PP.8812.PP . PayPal Zahlung", "PayPal", "online"),
        ("AMZN Mktp DE*2X3YZ45W1", "", "Amazon", "online"),
        ("UBER *EATS", "", "Uber Eats", "lieferdienst"),
        ("UBER *TRIP HELP.UBER.COM", "", "Uber", "sharing"),
        ("Netflix International B.V.", "", "Netflix", "abos"),
        ("PIZZERIA DA MARIO MUENCHEN", "", "Pizzeria da Mario Muenchen", "restaurant"),
        ("Max Mustermann", "Miete", "Max Mustermann", None),
    ],
)
def test_merchant_normalisation(counterparty, purpose, name, category):
    merchant = normalize_merchant(counterparty, purpose)
    assert merchant.name == name
    assert merchant.category == category


def _account(db, external_id="giro", type_="giro", iban=None):
    return ensure_account(db, connection_id=None, external_id=external_id, name=external_id, institution="Testbank", type=type_, iban=iban)


def test_import_skips_duplicates_from_the_same_and_from_other_sources(db):
    account = _account(db)
    rows = [
        {"booking_date": "2026-11-02", "amount_cents": -450, "counterparty": "Bäckerei Rischart", "purpose": "Kartenzahlung"},
        {"booking_date": "2026-11-02", "amount_cents": -450, "counterparty": "Bäckerei Rischart", "purpose": "Kartenzahlung"},
    ]
    assert upsert_transactions(db, account, rows, "csv") == {"inserted": 2, "skipped": 0}
    assert upsert_transactions(db, account, rows, "csv") == {"inserted": 0, "skipped": 2}
    # The same booking delivered by FinTS later, with slightly different text.
    other = [{"booking_date": "2026-11-03", "amount_cents": -450, "counterparty": "BAECKEREI RISCHART GMBH", "purpose": "VISA Debit"}]
    assert upsert_transactions(db, account, other, "fints")["skipped"] == 1


def test_pending_bookings_are_replaced_on_each_sync(db):
    account = _account(db)
    upsert_transactions(db, account, [{"booking_date": "2026-11-28", "amount_cents": -999, "counterparty": "Shop", "status": "pending"}], "fints")
    upsert_transactions(db, account, [{"booking_date": "2026-11-29", "amount_cents": -999, "counterparty": "Shop", "status": "booked"}], "fints")
    rows = db.all("SELECT status FROM transactions")
    assert [r["status"] for r in rows] == ["booked"]


def test_transfer_to_own_account_is_neutral(db):
    giro = _account(db, "giro", iban="DE02120300000012345678")
    savings = _account(db, "tagesgeld", type_="savings", iban="DE02120300000087654321")
    upsert_transactions(db, giro, [{"booking_date": "2026-11-02", "amount_cents": -20000, "counterparty": "Max", "counterparty_iban": "DE02120300000087654321", "purpose": "Sparen"}], "csv")
    upsert_transactions(db, savings, [{"booking_date": "2026-11-02", "amount_cents": 20000, "counterparty": "Max", "purpose": "Sparen"}], "csv")
    refresh(db, TODAY)
    rows = db.all("SELECT is_transfer, transfer_peer_id FROM transactions")
    assert all(r["is_transfer"] == 1 and r["transfer_peer_id"] for r in rows)
    report = month_report(db, "2026-11")
    assert report["expenses"] == 0 and report["income"] == 0
    assert report["saved"] == 20000


def test_learning_from_a_correction_moves_all_bookings_of_the_merchant(db):
    account = _account(db)
    upsert_transactions(
        db,
        account,
        [
            {"booking_date": "2026-11-0%d" % day, "amount_cents": -1500, "counterparty": "Kiosk am Eck", "purpose": "Karte"}
            for day in (1, 3, 5)
        ],
        "csv",
    )
    refresh(db, TODAY)
    cats = Categories.load(db)
    tx = db.one("SELECT * FROM transactions ORDER BY id LIMIT 1")
    db.execute("UPDATE transactions SET category_id=?, category_src='user' WHERE id=?", (cats.id("medien"), tx["id"]))
    changed = categorize.learn_from_correction(db, tx, cats.id("medien"))
    assert changed == 2
    assert {r["category_id"] for r in db.all("SELECT category_id FROM transactions")} == {cats.id("medien")}
    # New bookings of the same merchant follow the rule too.
    upsert_transactions(db, account, [{"booking_date": "2026-11-20", "amount_cents": -800, "counterparty": "KIOSK AM ECK", "purpose": "x"}], "csv")
    refresh(db, TODAY)
    assert db.scalar("SELECT category_id FROM transactions WHERE booking_date='2026-11-20'") == cats.id("medien")


def test_apple_pay_payment_is_pending_until_the_bank_books_it(db):
    account = _account(db)
    set_balance(db, account, 100000, TODAY.isoformat())
    matching.record_wallet_event(db, merchant="REWE", amount_cents=2347, card="Visa", when=datetime.combine(TODAY, time(10)))
    forecast = build_forecast(db, TODAY)
    assert forecast["pending"] == -2347
    upsert_transactions(db, account, [{"booking_date": "2026-12-01", "amount_cents": -2347, "counterparty": "REWE Markt GmbH"}], "fints")
    refresh(db, date(2026, 12, 1))
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE source='wallet'") == 0
    assert db.scalar("SELECT tx_id FROM wallet_events") is not None


def test_demo_household_contracts(demo_db):
    contracts = {c["name"]: c for c in demo_db.all("SELECT * FROM contracts")}
    assert contracts["Muster Technologies"]["is_salary"] == 1
    netflix = contracts["Netflix"]
    assert netflix["interval"] == "monthly" and netflix["amount_cents"] == -1599
    assert json.loads(netflix["price_history"])[-1] == {"date": "2026-10-12", "old": -1399, "new": -1599}
    assert contracts["Rundfunkbeitrag"]["interval"] == "quarterly"
    assert "Sparen: DKB Tagesgeld" in contracts
    # Habits are no contracts, even when they happen often.
    assert not any("REWE" in name or "Lieferando" in name for name in contracts)


def test_demo_household_forecast_and_feed(demo_db):
    forecast = build_forecast(demo_db, TODAY)
    assert forecast["period"]["mode"] == "salary"
    assert forecast["period"]["start"] == "2026-11-27"
    # The salary is due on the 27th; 27 Dec 2026 is a Sunday and 25/26 Dec are holidays, so it comes on Thursday 24 Dec.
    assert forecast["period"]["end"] == "2026-12-23"
    assert forecast["pending"] == -780
    assert forecast["free"] == forecast["balance"] + forecast["pending"] + forecast["income_in"] - forecast["fixed_out"]
    # Titles are fixed wording; the name is the separate `subject` (security-model §3.23).
    feed = {(i["title"], i["subject"]) for i in list_insights(demo_db)}
    assert ("Teurer geworden", "Netflix") in feed
    assert ("Doppelt abgebucht?", "Urban Sports") in feed
    assert ("Kündigungsfrist läuft ab", "O2") in feed


def test_receipt_mail_names_the_shop_behind_paypal(demo_db):
    row = demo_db.one("SELECT merchant FROM transactions WHERE amount_cents=-8900")
    assert row["merchant"] == "Fahrradladen Huber"


def test_due_dates_across_month_ends_and_weekends():
    from kassensturz.engine import recurring

    monthly = recurring.BY_KEY["monthly"]
    # Salary due on the 1st, paid early on Friday 30 Oct 2026: next one is 1 Dec (a Tuesday), not 2 Nov.
    day = recurring._typical_day([date(2026, 9, 1), date(2026, 10, 1), date(2026, 10, 30)], "in")
    assert day == 1
    assert recurring.next_due(date(2026, 10, 30), monthly, day, "in") == date(2026, 12, 1)
    # A contract on the 30th whose next date moved to Monday 1 Feb still has its February payment.
    contract = {"user_state": "", "status": "active", "interval": "monthly", "next_date": "2027-02-01",
                "due_day": 30, "direction": "out", "term_end": None, "last_date": "2026-12-30"}
    dates = recurring.occurrences(contract, date(2027, 1, 15), date(2027, 4, 30), date(2027, 1, 15))
    assert dates == [date(2027, 2, 1), date(2027, 3, 1), date(2027, 3, 30), date(2027, 4, 30)]


def test_salary_on_the_last_business_day():
    from kassensturz.engine import recurring

    day = recurring._typical_day([date(2026, 8, 31), date(2026, 9, 30), date(2026, 10, 30)], "in")
    assert day == 31
    assert recurring.next_due(date(2026, 10, 30), recurring.BY_KEY["monthly"], day, "in") == date(2026, 11, 30)


def test_partner_deposit_is_not_mistaken_for_a_transfer(db):
    giro = _account(db, "giro", iban="DE02120300000012345678")
    joint = _account(db, "joint", iban="DE02120300000055667788")
    db.set_setting("partner_name", "Lena Schneider")
    upsert_transactions(db, joint, [{"booking_date": "2026-11-25", "amount_cents": 115000, "counterparty": "Lena Schneider",
                                     "counterparty_iban": "DE91500105175407324931", "purpose": "Einzahlung Haushalt"}], "csv")
    upsert_transactions(db, giro, [{"booking_date": "2026-11-27", "amount_cents": -115000, "counterparty": "Max",
                                    "counterparty_iban": "DE02120300000055667788", "purpose": "Haushalt"}], "csv")
    upsert_transactions(db, joint, [{"booking_date": "2026-11-27", "amount_cents": 115000, "counterparty": "Max",
                                     "counterparty_iban": "DE02120300000012345678", "purpose": "Haushalt"}], "csv")
    refresh(db, TODAY)
    lena = db.one("SELECT is_transfer FROM transactions WHERE counterparty='Lena Schneider'")
    assert lena["is_transfer"] == 0
    report = month_report(db, "2026-11")
    assert any(i["name"] == "Beitrag Partner/in" and i["total"] == 115000 for i in report["incomes"])


def test_identical_purchases_are_not_swallowed_by_another_source(db):
    account = _account(db)
    upsert_transactions(db, account, [{"booking_date": "2026-11-10", "amount_cents": -320, "counterparty": "Bäckerei Ziegler"}], "csv")
    later = [{"booking_date": f"2026-11-1{d}", "amount_cents": -320, "counterparty": "BAECKEREI ZIEGLER"} for d in (0, 1, 2)]
    assert upsert_transactions(db, account, later, "enablebanking") == {"inserted": 2, "skipped": 1}


def test_bank_holidays_move_due_dates():
    from kassensturz.engine.recurring import roll
    from kassensturz.engine.text import is_business_day, next_business_day

    assert not is_business_day(date(2026, 4, 3))  # Karfreitag
    assert not is_business_day(date(2026, 10, 3))
    # Rent due on Good Friday 2026 is booked on Tuesday after Easter Monday.
    assert next_business_day(date(2026, 4, 3)) == date(2026, 4, 7)
    # Income due on Sunday 27 Dec 2026 comes before the Christmas holidays.
    assert roll(date(2026, 12, 27), "in") == date(2026, 12, 24)
    assert roll(date(2026, 12, 27), "out") == date(2026, 12, 28)
