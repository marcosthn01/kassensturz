"""Engine audit findings (contracts, salary periods, forecast, Hinweise, budgets, Kündigungsfristen).

Each test describes a household situation and the result the owner expects to see.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from kassensturz.db import Database
from kassensturz.engine import budgets, forecast, insights, recurring, reports
from kassensturz.engine.importer import ensure_account, set_balance, upsert_transactions
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.recurring import month_date
from kassensturz.engine.taxonomy import Categories, seed_categories
from kassensturz.engine.text import add_months, days_in_month, next_business_day, previous_business_day


# -- helpers ---------------------------------------------------------------------------------------------------


@pytest.fixture
def newdb():
    made = []

    def make() -> Database:
        db = Database(":memory:")
        seed_categories(db)
        made.append(db)
        return db

    yield make
    for db in made:
        db.close()


def acct(db, ext="giro", type_="giro", iban=None, name=None, **kw):
    return ensure_account(db, connection_id=None, external_id=ext, name=name or ext, institution="Testbank",
                          type=type_, iban=iban, **kw)


def add(db, account, rows, source="csv"):
    return upsert_transactions(db, account, rows, source, replace_pending=False)


def tx(day, cents, cp, purpose="", **kw):
    row = {"booking_date": day if isinstance(day, str) else day.isoformat(), "amount_cents": cents, "counterparty": cp,
           "purpose": purpose}
    row.update(kw)
    return row


def ins(db, today):
    return insights.generate(db, today)


def contracts(db):
    return [recurring.effective(c) for c in db.all("SELECT * FROM contracts ORDER BY id")]


def _lastbd(y, m):
    return previous_business_day(date(y, m, days_in_month(y, m)))


# -- contracts (B01) -------------------------------------------------------------------------------------------


def test_E01_bonus_month_salary_is_still_the_salary(newdb):
    """Weihnachtsgeld paid with the November salary in one booking (5.600 instead of 3.200)."""
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 560000 if m == 11 else 320000, "Muster GmbH", "Lohn/Gehalt") for m in range(1, 12)]
        + [tx(date(2026, m, 3), -95000, "Hausverwaltung Meier", "Miete") for m in range(1, 13)])
    set_balance(db, a, 700000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    f = forecast.build_forecast(db, today)
    assert f["period"]["start"] == "2026-11-30"
    assert f["period"]["days_left"] > 20
    assert f["fixed_out"] == 95000
    salary = forecast.salary_contract(db)
    assert salary["amount_cents"] == 320000          # the normal months, not the bonus month
    titles = [i["title"] for i in ins(db, date(2026, 12, 10))]
    assert "Gehalt noch nicht da" not in titles


def test_E03_price_increase_above_25pct_stays_one_contract(newdb):
    """Strom-Abschlag 80 € -> 120 € from October (mandate)."""
    rows = [tx(month_date(2026, m, 1), -8000 if m < 10 else -12000, "Stadtwerke Muenchen GmbH", "Abschlag Strom",
               creditor_id="DE22ZZZ00000012345", mandate_ref="SWM-1") for m in range(1, 12)]
    db = newdb(); a = acct(db)
    add(db, a, rows); set_balance(db, a, 300000, "2026-11-02")
    today = date(2026, 11, 2)
    refresh(db, today)
    cs = [c for c in db.all("SELECT * FROM contracts") if c["status"] != "ended"]
    assert len(cs) == 1 and cs[0]["amount_cents"] == -12000
    assert json.loads(cs[0]["price_history"]) == [{"date": "2026-10-01", "old": -8000, "new": -12000}]
    assert cs[0]["status"] == "active"
    f = forecast.build_forecast(db, today)
    assert sum(e["amount"] for e in f["upcoming"] if e["date"] <= "2026-12-02") == -12000
    titles = [i["title"] for i in ins(db, today)]
    assert "Nicht abgebucht" not in titles and "Teurer geworden" in titles
    assert "Neuer Vertrag erkannt" not in titles


def test_E07_paypal_one_off_purchases_are_no_contract(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx("2026-10-14", -2499, "PayPal Europe S.a.r.l. et Cie S.C.A", "1039 PP.1234.PP . PayPal Zahlung",
                   creditor_id="LU96ZZZ0000000000000000058", mandate_ref="4ZJ2"),
                tx("2026-11-13", -2650, "PayPal Europe S.a.r.l. et Cie S.C.A", "1040 PP.1234.PP . PayPal Zahlung",
                   creditor_id="LU96ZZZ0000000000000000058", mandate_ref="4ZJ2")])
    set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    assert db.all("SELECT * FROM contracts") == []


def test_E08_two_subscriptions_of_one_merchant(newdb):
    db = newdb(); a = acct(db)
    rows = []
    for m in range(5, 12):
        rows += [tx(date(2026, m, 7), -299, "APPLE.COM/BILL", "iCloud+ 50 GB"), tx(date(2026, m, 21), -499, "APPLE.COM/BILL", "App-Abo")]
    add(db, a, rows); set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    assert sorted(c["amount_cents"] for c in db.all("SELECT * FROM contracts")) == [-499, -299]


def test_E09_two_mandates_same_amount_are_two_contracts(newdb):
    db = newdb(); a = acct(db)
    rows = []
    for m in range(1, 12):
        d = next_business_day(date(2026, m, 5))
        rows += [tx(d, -18000, "Landeshauptstadt Muenchen", "Kita Kind 1", creditor_id="DE77ZZZ00000000099", mandate_ref="KITA-LENA"),
                 tx(d, -18000, "Landeshauptstadt Muenchen", "Kita Kind 2", creditor_id="DE77ZZZ00000000099", mandate_ref="KITA-PAUL")]
    add(db, a, rows); set_balance(db, a, 300000, "2026-11-20")
    today = date(2026, 11, 20)
    refresh(db, today)
    assert len(db.all("SELECT * FROM contracts")) == 2
    f = forecast.build_forecast(db, today)
    assert sum(e["amount"] for e in f["upcoming"]) == -36000
    # A second refresh keeps both contracts (and their ids).
    ids = sorted(c["id"] for c in db.all("SELECT id FROM contracts"))
    refresh(db, today)
    assert sorted(c["id"] for c in db.all("SELECT id FROM contracts")) == ids


def test_card_subscription_price_increase_is_one_contract(newdb):
    """Netflix by card 9,99 € -> 13,99 € (+40 %) from September: one contract with a price history."""
    db = newdb(); a = acct(db)
    add(db, a, [tx(month_date(2026, m, 12), -999 if m < 9 else -1399, "NETFLIX.COM", "Kartenzahlung") for m in range(1, 12)])
    set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    cs = contracts(db)
    assert len(cs) == 1 and cs[0]["amount_cents"] == -1399 and cs[0]["status"] == "active"
    assert json.loads(cs[0]["price_history"])[-1]["new"] == -1399


@pytest.mark.parametrize("old, new, name, purpose", [
    (-1990, -2990, "FitX Deutschland GmbH", "Mitgliedsbeitrag"),
    (-2999, -1999, "Vodafone GmbH", "Mobilfunk"),
])
def test_mandate_price_change_stays_one_contract(newdb, old, new, name, purpose):
    db = newdb(); a = acct(db)
    add(db, a, [tx(month_date(2026, m, 5), old if m < 9 else new, name, purpose, creditor_id="DE98ZZZ09999999999",
                   mandate_ref="M-1") for m in range(1, 12)])
    set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    cs = contracts(db)
    assert len(cs) == 1 and cs[0]["amount_cents"] == new
    assert json.loads(cs[0]["price_history"]) == [{"date": "2026-09-05", "old": old, "new": new}]


def test_supermarket_card_payments_by_lastschrift_are_no_contract(newdb):
    """REWE ELV weekly: every booking carries a fresh mandate reference."""
    db = newdb(); a = acct(db)
    d, rows, k = date(2026, 9, 1), [], 0
    while d < date(2026, 12, 2):
        rows.append(tx(d, -(4200 + (k * 137) % 1000), "REWE Markt GmbH", "SEPA-Lastschrift Kartenzahlung",
                       creditor_id="DE00ZZZ00099999999", mandate_ref=f"ELV{d:%m%d}"))
        d += timedelta(days=7); k += 1
    add(db, a, rows); set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    assert db.all("SELECT * FROM contracts") == []


def test_processor_subscription_needs_three_regular_bookings(newdb):
    """A subscription paid via PayPal (same mandate as every PayPal purchase) is a contract once it is regular."""
    db = newdb(); a = acct(db)
    add(db, a, [tx(month_date(2026, m, 3), -999, "PayPal Europe S.a.r.l. et Cie S.C.A",
                   f"10{m} PP.1234.PP . Spotify AB, Ihr Einkauf bei Spotify AB", creditor_id="LU96ZZZ0000000000000000058",
                   mandate_ref="4ZJ2") for m in range(6, 12)])
    set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    cs = contracts(db)
    assert len(cs) == 1 and cs[0]["amount_cents"] == -999


def test_variable_bill_without_mandate_stays_one_contract(newdb):
    """A bill whose amount varies a little every month (paid by transfer, same day)."""
    db = newdb(); a = acct(db)
    amounts = [-3012, -3544, -3010, -3321, -2987, -3400, -3012, -3290, -3550, -3105, -3200]
    add(db, a, [tx(month_date(2026, m, 15), amounts[m - 1], "Stadtwerke Wasser", "Abschlag") for m in range(1, 12)])
    set_balance(db, a, 100000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    cs = contracts(db)
    assert len(cs) == 1 and cs[0]["occurrences"] == 11 and cs[0]["variable"] == 1


SALARY_IBAN = "DE75512108001245126199"


def _salary_rows(dates, raise_from=date(2026, 4, 1)):
    """Muster Technologies: 2.950 € until March 2026, 3.038,50 € from April."""
    return [tx(d, 295000 if d < raise_from else 303850, "Muster Technologies GmbH", f"Lohn/Gehalt {d:%m/%Y}",
               counterparty_iban=SALARY_IBAN) for d in dates]


def _extra_at_the_old_amount(db):
    """One 2.950 € booking from the same payer (same IBAN, another name) on a second account."""
    add(db, acct(db, ext="giro2", name="Zweitkonto"),
        [tx(date(2026, 11, 27), 295000, "Muster GmbH", "Lohn 11/2026", counterparty_iban=SALARY_IBAN)])


def _incoming(db):
    return [c for c in contracts(db) if c["direction"] == "in"]


def test_an_extra_booking_at_an_older_salary_amount_never_splits_the_salary(newdb):
    db = newdb(); a = acct(db)
    add(db, a, _salary_rows([add_months(date(2025, 11, 27), i) for i in range(13)]))
    _extra_at_the_old_amount(db)
    set_balance(db, a, 300000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    incoming = _incoming(db)
    assert len(incoming) == 1
    salary = incoming[0]
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13 and salary["amount_cents"] == 303850
    assert salary["name"] == "Muster Technologies" and salary["status"] == "active"
    assert json.loads(salary["price_history"]) == [{"date": "2026-04-27", "old": 295000, "new": 303850}]
    extra = db.one("SELECT contract_id FROM transactions WHERE counterparty='Muster GmbH'")
    assert extra["contract_id"] is None                  # the extra booking is no salary occurrence
    assert "Gehalt noch nicht da" not in [i["title"] for i in ins(db, today)]


def test_the_extra_booking_brings_no_phantom_income_after_the_next_salary(newdb):
    """After the 24 Dec salary: one salary contract, nothing still expected, no „Gehalt noch nicht da"."""
    db = newdb(); a = acct(db)
    days = [previous_business_day(add_months(date(2025, 11, 27), i)) for i in range(13)] + [date(2026, 12, 24)]
    add(db, a, _salary_rows(days))
    _extra_at_the_old_amount(db)
    set_balance(db, a, 300000, "2026-12-30")
    today = date(2026, 12, 30)
    refresh(db, today)
    incoming = _incoming(db)
    assert len(incoming) == 1 and incoming[0]["occurrences"] == 14 and incoming[0]["last_date"] == "2026-12-24"
    f = forecast.build_forecast(db, today)
    assert f["income_in"] == 0 and f["salary_late"] is None
    assert f["period"]["start"] == "2026-12-24"
    assert "Gehalt noch nicht da" not in [i["title"] for i in ins(db, today)]


def test_extra_payments_of_the_salary_payer_never_join_the_salary(newdb):
    """A separate Weihnachtsgeld a week before the salary, and a second part of 500 € every month."""
    db = newdb(); a = acct(db)
    days = [add_months(date(2025, 11, 27), i) for i in range(13)]
    add(db, a, _salary_rows(days)
        + [tx(date(2025, 11, 20), 180000, "Muster Technologies GmbH", "Weihnachtsgeld", counterparty_iban=SALARY_IBAN),
           tx(date(2026, 11, 20), 180000, "Muster Technologies GmbH", "Weihnachtsgeld", counterparty_iban=SALARY_IBAN)]
        + [tx(d, 50000, "Muster Technologies GmbH", "Lohn Teil 2", counterparty_iban=SALARY_IBAN) for d in days])
    set_balance(db, a, 300000, "2026-12-02")
    refresh(db, date(2026, 12, 2))
    incoming = sorted(_incoming(db), key=lambda c: -c["amount_cents"])
    assert [(c["amount_cents"], c["occurrences"], c["is_salary"]) for c in incoming] == [(303850, 13, 1), (50000, 13, 0)]
    assert forecast.salary_contract(db)["id"] == incoming[0]["id"]


def test_a_salary_that_came_late_still_belongs_to_it(newdb):
    """The November salary came 9 days late (6 Dec): it is the salary, nothing is missing."""
    db = newdb(); a = acct(db)
    days = [previous_business_day(add_months(date(2025, 11, 27), i)) for i in range(12)] + [date(2026, 12, 6)]
    add(db, a, _salary_rows(days, raise_from=date(2030, 1, 1)))
    set_balance(db, a, 300000, "2026-12-07")
    today = date(2026, 12, 7)
    refresh(db, today)
    incoming = _incoming(db)
    assert len(incoming) == 1 and incoming[0]["occurrences"] == 13 and incoming[0]["last_date"] == "2026-12-06"
    assert forecast.build_forecast(db, today)["salary_late"] is None
    assert "Gehalt noch nicht da" not in [i["title"] for i in ins(db, today)]


def test_gehalt_noch_nicht_da_follows_the_forecast(newdb):
    """Only the salary contract of the forecast is „Gehalt noch nicht da", and only while `salary_late` says so.
    A second salary-like income (the partner's, on the 15th) that is overdue is „Noch nicht eingegangen"."""
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)]
        + [tx(previous_business_day(date(2026, m, 15)), 150000, "Partner AG", "Gehalt") for m in range(1, 11)])
    set_balance(db, a, 300000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    assert forecast.build_forecast(db, today)["salary_late"] is None
    found = {(i["title"], i["subject"]) for i in ins(db, today) if i["type"] == "overdue"}
    assert found == {("Noch nicht eingegangen", "Partner")}
    # Now the main salary is late as well: exactly one „Gehalt noch nicht da", about the salary contract.
    db2 = newdb(); _late_salary_household(db2)
    refresh(db2, today)
    late = forecast.build_forecast(db2, today)["salary_late"]
    hints = [i for i in ins(db2, today) if i["title"] == "Gehalt noch nicht da"]
    assert late and len(hints) == 1
    assert hints[0]["data"]["contract_id"] == forecast.salary_contract(db2)["id"] and hints[0]["date"] == late["expected"]


# -- round 3: a smaller booking of the salary payer never joins or starts the salary (B01) ---------------------------


def _salary_household(db, start, months, extra=(), today=date(2026, 12, 2), amounts=None):
    """3.038,50 € from Muster Technologies on the 27th (the business day before when it falls on a weekend), plus
    `extra` bookings (day, cents, purpose) from the same IBAN."""
    a = acct(db)
    days = [previous_business_day(add_months(start, i)) for i in range(months)]
    amounts = amounts or {}
    add(db, a, [tx(d, amounts.get(d, 303850), "Muster Technologies GmbH", f"Lohn/Gehalt {d:%m/%Y}",
                   counterparty_iban=SALARY_IBAN) for d in days]
        + [tx(d, cents, "Muster Technologies GmbH", purpose, counterparty_iban=SALARY_IBAN) for d, cents, purpose in extra])
    set_balance(db, a, 300000, today.isoformat())
    refresh(db, today)
    return a


_BONUS = [(date(2026, 11, 20), 100000, "Bonus")]


def test_a_bonus_a_week_before_the_salary_is_no_salary(newdb):
    """A bonus of 1.000 € on 20 Nov, a week before the salary of 3.038,50 € is due (27 Nov): on 22 Nov the salary
    has not come yet – no „Dein Gehalt ist da", no new period, no price change to 1.000 €."""
    today = date(2026, 11, 22)
    plain = newdb(); _salary_household(plain, date(2025, 10, 27), 13, today=today)
    db = newdb(); _salary_household(db, date(2025, 10, 27), 13, _BONUS, today=today)
    (salary,) = _incoming(db)
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13 and salary["amount_cents"] == 303850
    assert salary["last_date"] == "2026-10-27" == previous_business_day(date(2026, 10, 27)).isoformat()
    assert salary["next_date"] == "2026-11-27" and json.loads(salary["price_history"]) == []
    assert db.one("SELECT contract_id FROM transactions WHERE purpose='Bonus'")["contract_id"] is None
    f = forecast.build_forecast(db, today)
    assert f["period"]["start"] == forecast.build_forecast(plain, today)["period"]["start"] == "2026-10-27"
    assert f["salary_late"] is None
    titles = [i["title"] for i in ins(db, today)]
    assert "Dein Gehalt ist da" not in titles and "Gehalt noch nicht da" not in titles


def test_a_bonus_does_not_hide_a_salary_that_has_not_come(newdb):
    """1 Dec, the November salary (27 Nov) has not come, only the bonus of 20 Nov: „Gehalt noch nicht da", once."""
    today = date(2026, 12, 1)
    db = newdb(); _salary_household(db, date(2025, 10, 27), 13, _BONUS, today=today)
    (salary,) = _incoming(db)
    assert salary["last_date"] == "2026-10-27" and salary["occurrences"] == 13
    f = forecast.build_forecast(db, today)
    assert f["salary_late"] == {"expected": "2026-11-27"}
    assert f["period"]["start"] == "2026-10-27"
    hints = [i for i in ins(db, today) if i["title"] == "Gehalt noch nicht da"]
    assert len(hints) == 1 and hints[0]["data"]["contract_id"] == salary["id"]
    assert "Dein Gehalt ist da" not in [i["title"] for i in ins(db, today)]


def test_a_bonus_next_to_the_salary_stays_apart_and_a_late_salary_still_counts(newdb):
    """The bonus on 20 Nov and the salary on 27 Nov; and in another household the salary 10 days late (7 Dec)."""
    db = newdb(); _salary_household(db, date(2025, 10, 27), 14, _BONUS)
    (salary,) = _incoming(db)
    assert salary["last_date"] == "2026-11-27" and salary["occurrences"] == 14 and json.loads(salary["price_history"]) == []
    assert db.one("SELECT contract_id FROM transactions WHERE purpose='Bonus'")["contract_id"] is None
    late = newdb()
    _salary_household(late, date(2025, 10, 27), 13, _BONUS + [(date(2026, 12, 7), 303850, "Lohn/Gehalt 11/2026")],
                      today=date(2026, 12, 8))
    (salary,) = _incoming(late)
    assert salary["last_date"] == "2026-12-07" and salary["occurrences"] == 14
    assert forecast.build_forecast(late, date(2026, 12, 8))["salary_late"] is None


def test_an_erstattung_before_the_first_salary_does_not_start_it(newdb):
    """150 € „Erstattung" on 22 Oct 2025 from the employer; the salaries begin on 27 Nov 2025."""
    db = newdb(); _salary_household(db, date(2025, 11, 27), 13, [(date(2025, 10, 22), 15000, "Erstattung")])
    (salary,) = _incoming(db)
    assert salary["occurrences"] == 13 and salary["first_date"] == "2025-11-27"
    assert json.loads(salary["price_history"]) == [] and salary["amount_cents"] == 303850
    assert db.one("SELECT contract_id FROM transactions WHERE purpose='Erstattung'")["contract_id"] is None


def test_a_partial_first_month_of_half_the_salary_stays_in(newdb):
    """The job began mid-month: 1.519,25 € (half) on 27 Nov 2025, then the full salary."""
    db = newdb()
    _salary_household(db, date(2025, 11, 27), 13, amounts={date(2025, 11, 27): 151925})
    (salary,) = _incoming(db)
    assert salary["occurrences"] == 13 and salary["first_date"] == "2025-11-27" and salary["amount_cents"] == 303850


@pytest.mark.parametrize("salary_cents", [303850, 304500])
def test_a_13th_salary_a_week_early_does_not_replace_the_salary(newdb, salary_cents):
    """A 13th salary of the same amount (3.038,50 €) on 20 Nov, the November salary on 27 Nov (also when that one
    is a few euros more): the salary is the booking on the expected day."""
    db = newdb()
    _salary_household(db, date(2025, 11, 27), 13, [(date(2026, 11, 20), 303850, "13. Gehalt")],
                      amounts={date(2026, 11, 27): salary_cents})
    (salary,) = _incoming(db)
    assert salary["last_date"] == "2026-11-27" and salary["occurrences"] == 13 and salary["next_date"] == "2026-12-24"
    assert db.one("SELECT contract_id FROM transactions WHERE purpose='13. Gehalt'")["contract_id"] is None
    assert forecast.build_forecast(db, date(2026, 12, 2))["period"]["start"] == "2026-11-27"


def test_one_large_bonus_month_does_not_raise_the_bar(newdb):
    """November 2025 brought salary and bonus in one booking (7.000 €, more than twice the salary): the months
    after it are the salary all the same."""
    db = newdb()
    _salary_household(db, date(2025, 10, 27), 14, amounts={date(2025, 11, 27): 700000})
    (salary,) = _incoming(db)
    assert salary["occurrences"] == 14 and salary["last_date"] == "2026-11-27" and salary["amount_cents"] == 303850
    assert json.loads(salary["price_history"]) == []


# -- round 4: one rule for the same salary from the same payer -----------------------------------------------------
# It comes around the same day every month at its level. An amount far from that level is a one-off until it repeats:
# below half a bonus or an Erstattung beside the salary, above +25 % a bonus month; repeated, it is the new level
# (a drop such as Elternteilzeit, Azubi months at the start, a raise).


def _salary_days(start, months, amount=303850, changes=None, skip=()):
    """(day, cents) of a salary on the 27th (the business day before on weekends and holidays) for `months` months
    from `start`: `amount`, other amounts in `changes` {month number from 0: cents}, no booking in the months `skip`."""
    changes = changes or {}
    return [(previous_business_day(add_months(start, i)), changes.get(i, amount)) for i in range(months) if i not in skip]


def _payer_household(db, salaries, extra=(), today=date(2026, 12, 2)):
    """Muster Technologies pays `salaries` [(day, cents)] and `extra` [(day, cents, purpose)] from the same IBAN."""
    a = acct(db)
    add(db, a, [tx(d, cents, "Muster Technologies GmbH", f"Lohn/Gehalt {d:%m/%Y}", counterparty_iban=SALARY_IBAN)
                for d, cents in salaries]
        + [tx(d, cents, "Muster Technologies GmbH", purpose, counterparty_iban=SALARY_IBAN) for d, cents, purpose in extra])
    set_balance(db, a, 300000, today.isoformat())
    refresh(db, today)


def _contract_of(db, day, cents):
    return db.one("SELECT contract_id FROM transactions WHERE booking_date=? AND amount_cents=?", (day, cents))["contract_id"]


@pytest.mark.parametrize("changes", [
    pytest.param({12: 531738}, id="+75 % in November (Weihnachtsgeld)"),
    pytest.param({7: 455775}, id="+50 % in June (Urlaubsgeld)"),
    pytest.param({0: 455775, 1: 455775}, id="Weihnachtsgeld split over November and December 2025"),
    pytest.param({11: 455775, 12: 455775}, id="Weihnachtsgeld split over October and November 2026"),
])
def test_bonus_months_are_the_salary_but_not_its_amount(newdb, changes):
    """One or two months in a row more than 25 % above the salary: the salary all the same, the amount stays."""
    db = newdb(); _payer_household(db, _salary_days(date(2025, 11, 27), 13, changes=changes))
    (salary,) = _incoming(db)
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13 and salary["last_date"] == "2026-11-27"
    assert salary["amount_cents"] == 303850 and json.loads(salary["price_history"]) == []
    assert forecast.build_forecast(db, date(2026, 12, 2))["period"]["start"] == "2026-11-27"


@pytest.mark.parametrize("old, new, first_raised", [
    pytest.param(228000, 303850, "2026-09-25", id="Teilzeit to Vollzeit, +33 %"),
    pytest.param(95000, 280000, "2026-09-25", id="Übernahme after the Ausbildung, x2.9"),
])
def test_a_raise_of_more_than_25_percent_counts_from_the_third_month(newdb, old, new, first_raised):
    """The salary rose for good: from the third raised month in a row the amount follows it, and the price change is
    dated to the first one. With two raised months they are still bonus months."""
    raised = {i: new for i in (10, 11, 12)}
    db = newdb(); _payer_household(db, _salary_days(date(2025, 11, 27), 13, amount=old, changes=raised))
    (salary,) = _incoming(db)
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13
    assert salary["amount_cents"] == new
    assert json.loads(salary["price_history"]) == [{"date": first_raised, "old": old, "new": new}]
    two = newdb(); _payer_household(two, _salary_days(date(2025, 11, 27), 13, amount=old, changes={11: new, 12: new}))
    (salary,) = _incoming(two)
    assert salary["amount_cents"] == old and json.loads(salary["price_history"]) == []


def test_a_weihnachtsgeld_month_after_a_raise_is_still_a_bonus_month(newdb):
    """Vollzeit from September (+33 %), November with Weihnachtsgeld in it: the amount is the new salary."""
    changes = {9: 303850, 10: 303850, 11: 303850, 12: 607700}
    db = newdb(); _payer_household(db, _salary_days(date(2025, 11, 27), 13, amount=228000, changes=changes))
    (salary,) = _incoming(db)
    assert salary["amount_cents"] == 303850
    assert json.loads(salary["price_history"]) == [{"date": "2026-08-27", "old": 228000, "new": 303850}]


def test_an_erstattung_before_the_first_salary_does_not_lower_the_bar(newdb):
    """150 € Erstattung on 22 Oct 2025, the first salary on 27 Nov, the December salary late on 5 Jan and a bonus of
    800 € on 20 Dec: the bar for December is half the salary, not half the median of Erstattung and salary."""
    salaries = _salary_days(date(2025, 11, 27), 13, skip=(1,)) + [(date(2026, 1, 5), 303850)]
    db = newdb(); _payer_household(db, sorted(salaries), [(date(2025, 10, 22), 15000, "Erstattung"),
                                                           (date(2025, 12, 20), 80000, "Bonus")])
    (salary,) = _incoming(db)
    assert salary["occurrences"] == 13 and salary["first_date"] == "2025-11-27" and salary["amount_cents"] == 303850
    assert json.loads(salary["price_history"]) == []
    assert _contract_of(db, "2025-12-20", 80000) is None
    assert _contract_of(db, "2026-01-05", 303850) == salary["id"]
    assert _contract_of(db, "2025-10-22", 15000) is None


@pytest.mark.parametrize("reduced", [2, 4])
def test_a_lasting_drop_below_half_stays_the_salary(newdb, reduced):
    """Elternteilzeit: 3.038,50 € → 1.215,40 € (40 %) for the last `reduced` months. One salary contract with the new
    amount and the change in its price history; no „Gehalt noch nicht da", the Gehaltsmonat goes on."""
    first = 13 - reduced
    salaries = _salary_days(date(2025, 11, 27), 13, changes={i: 121540 for i in range(first, 13)})
    db = newdb(); _payer_household(db, salaries)
    (salary,) = _incoming(db)
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13 and salary["status"] == "active"
    assert salary["amount_cents"] == 121540 and salary["last_date"] == "2026-11-27"
    assert json.loads(salary["price_history"]) == [{"date": salaries[first][0].isoformat(), "old": 303850, "new": 121540}]
    today = date(2026, 12, 2)
    f = forecast.build_forecast(db, today)
    assert f["salary_late"] is None and f["period"]["mode"] == "salary" and f["period"]["start"] == "2026-11-27"
    assert "Gehalt noch nicht da" not in [i["title"] for i in ins(db, today)]


def test_the_first_reduced_month_alone_is_a_missing_salary(newdb):
    """One reduced month (1.215,40 € on 27 Nov) looks like a bonus while the salary has not come: still expected."""
    db = newdb(); _payer_household(db, _salary_days(date(2025, 11, 27), 13, changes={12: 121540}))
    (salary,) = _incoming(db)
    assert salary["amount_cents"] == 303850 and salary["last_date"] == "2026-10-27"
    assert forecast.build_forecast(db, date(2026, 12, 2))["salary_late"] == {"expected": "2026-11-27"}


def test_two_bonuses_before_the_salary_day_are_no_drop(newdb):
    """The November salary is missing; 1.000 € bonuses on 20 Nov and 20 Dec. On 22 Dec the December salary (24 Dec)
    has not come yet: the salary is still 3.038,50 € and the November salary is still expected."""
    today = date(2026, 12, 22)
    db = newdb(); _payer_household(db, _salary_days(date(2025, 10, 27), 13),
                                   [(date(2026, 11, 20), 100000, "Bonus"), (date(2026, 12, 20), 100000, "Bonus")], today=today)
    (salary,) = _incoming(db)
    assert salary["amount_cents"] == 303850 and salary["last_date"] == "2026-10-27"
    assert json.loads(salary["price_history"]) == []
    assert _contract_of(db, "2026-12-20", 100000) is None
    assert forecast.build_forecast(db, today)["salary_late"] == {"expected": "2026-11-27"}


@pytest.mark.parametrize("today, occurrences, late", [
    (date(2026, 4, 22), 4, {"expected": "2026-03-27"}),
    (date(2026, 12, 2), 12, None),
])
def test_monthly_reisekosten_never_stand_in_for_a_missing_salary(newdb, today, occurrences, late):
    """85 € Reisekosten every 20th from the same payer; the March salary is missing. On 22 April (the April salary is
    due on the 27th) the March salary is still expected; the Reisekosten stay a contract of their own."""
    salaries = [(d, c) for d, c in _salary_days(date(2025, 11, 27), 13, skip=(4,)) if d <= today]
    reisekosten = [(previous_business_day(add_months(date(2025, 11, 20), i)), 8500, "Reisekosten") for i in range(13)]
    db = newdb(); _payer_household(db, salaries, [r for r in reisekosten if r[0] <= today], today=today)
    salary = forecast.salary_contract(db)
    assert salary["amount_cents"] == 303850 and salary["occurrences"] == occurrences
    assert db.one("SELECT COUNT(*) AS n FROM transactions WHERE purpose='Reisekosten' AND contract_id=?",
                  (salary["id"],))["n"] == 0
    assert forecast.build_forecast(db, today)["salary_late"] == late


@pytest.mark.parametrize("azubi, change", [(6, "2026-05-27"), (9, "2026-08-27")])
def test_azubi_months_at_the_start_are_part_of_the_salary(newdb, azubi, change):
    """950 € for the Ausbildung, then 2.800 € after the Übernahme, from the same IBAN: one salary contract with the
    change in its price history, whichever amount has the most months."""
    db = newdb()
    _payer_household(db, _salary_days(date(2025, 11, 27), 13, amount=280000, changes={i: 95000 for i in range(azubi)}))
    (salary,) = _incoming(db)
    assert salary["is_salary"] == 1 and salary["occurrences"] == 13 and salary["first_date"] == "2025-11-27"
    assert salary["amount_cents"] == 280000
    assert json.loads(salary["price_history"]) == [{"date": change, "old": 95000, "new": 280000}]


def test_two_small_erstattungen_before_the_first_salary_are_no_start_phase(newdb):
    """150 € and 140 € Erstattung in September and October 2025 (less than a fifth of the salary): not part of it."""
    db = newdb()
    _payer_household(db, _salary_days(date(2025, 11, 27), 13), [(date(2025, 9, 22), 15000, "Erstattung"),
                                                                (date(2025, 10, 22), 14000, "Erstattung")])
    (salary,) = _incoming(db)
    assert salary["occurrences"] == 13 and salary["first_date"] == "2025-11-27" and json.loads(salary["price_history"]) == []


def _settings(db):
    return {c["id"]: (c["name"], c["user_name"], c["note"], c["notice_kind"], c["cancel_notice_days"], c["term_end"],
                      c["user_state"], c["user_category_id"]) for c in db.all("SELECT * FROM contracts ORDER BY id")}


def _household_with_settings(db):
    a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)]
        + [tx(month_date(2026, m, 12), -1799, "NETFLIX.COM", "Netflix Abo") for m in range(1, 12)]
        + [tx(month_date(2026, m, 5), -2999, "Vodafone GmbH", "Mobilfunk", creditor_id="DE1", mandate_ref="V") for m in range(1, 12)]
        + [tx(month_date(2026, m, 20), -1290, "MVG", "Deutschlandticket", creditor_id="DE2", mandate_ref="M") for m in range(1, 12)]
        + [tx(date(y, 1, 15), -48000, "Allianz Versicherungs-AG", "Kfz-Versicherung", creditor_id="DE3", mandate_ref="K")
           for y in (2024, 2025, 2026)])
    set_balance(db, a, 300000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    by_name = {c["name"]: c["id"] for c in db.all("SELECT id, name FROM contracts")}
    db.execute("UPDATE contracts SET note='Familienabo' WHERE id=?", (by_name["Netflix"],))
    db.execute("UPDATE contracts SET user_name='Kfz-Versicherung', notice_kind='term_end', cancel_notice_days=30, "
               "term_end='2026-12-31' WHERE id=?", (by_name["Allianz Versicherungs-AG"],))
    db.execute("UPDATE contracts SET user_state='ignored' WHERE id=?", (by_name["MVG"],))
    refresh(db, today)
    return a, today, by_name


def test_hiding_an_account_keeps_its_contracts_and_the_owners_settings(newdb):
    db = newdb(); a, today, by_name = _household_with_settings(db)
    before = _settings(db)
    links = db.all("SELECT id, contract_id FROM transactions ORDER BY id")
    assert len(before) == 5
    db.execute("UPDATE accounts SET hidden=1 WHERE id=?", (a,))
    refresh(db, today)
    assert _settings(db) == before                       # untouched while hidden …
    assert db.all("SELECT id, contract_id FROM transactions ORDER BY id") == links
    assert forecast.salary_contract(db) is None          # … but it counts nowhere
    assert recurring.reserve(db)["items"] == []
    assert not [i for i in ins(db, today) if i["data"].get("contract_id")]
    db.execute("UPDATE accounts SET hidden=0 WHERE id=?", (a,))
    refresh(db, today)
    assert _settings(db) == before                       # same ids, names, notes, notice settings, still ignored
    assert db.all("SELECT id, contract_id FROM transactions ORDER BY id") == links
    assert forecast.salary_contract(db)["id"] == by_name["Muster"]


def test_a_contract_with_the_owners_settings_ends_instead_of_being_deleted(newdb):
    db = newdb(); a, today, by_name = _household_with_settings(db)
    netflix = by_name["Netflix"]
    db.execute("UPDATE transactions SET excluded=1 WHERE counterparty='NETFLIX.COM'")
    refresh(db, today)
    row = db.one("SELECT * FROM contracts WHERE id=?", (netflix,))
    assert row["status"] == "ended" and row["note"] == "Familienabo"
    db.execute("UPDATE transactions SET excluded=0 WHERE counterparty='NETFLIX.COM'")
    refresh(db, today)
    row = db.one("SELECT * FROM contracts WHERE id=?", (netflix,))
    assert row["status"] == "active" and row["note"] == "Familienabo" and row["occurrences"] == 11
    # Without anything the owner set, a contract that is not found again is deleted (Vodafone: no settings).
    db.execute("UPDATE transactions SET excluded=1 WHERE counterparty='Vodafone GmbH'")
    refresh(db, today)
    assert db.one("SELECT id FROM contracts WHERE id=?", (by_name["Vodafone"],)) is None


def test_owner_settings_tell_the_automatic_subscription_notice_apart():
    cats = Categories.load(_seeded())
    abos = cats.id("abos")
    plain = {"user_state": "", "note": "", "notice_kind": None, "cancel_notice_days": None, "category_id": abos}
    assert not recurring.owner_settings(plain, cats)
    assert not recurring.owner_settings({**plain, "notice_kind": "monthly", "cancel_notice_days": 30}, cats)
    assert recurring.owner_settings({**plain, "notice_kind": "term_end", "cancel_notice_days": 30}, cats)
    assert recurring.owner_settings({**plain, "notice_kind": "monthly", "cancel_notice_days": 30, "category_id": None}, cats)
    for key, value in (("user_name", "Kfz"), ("note", "x"), ("user_category_id", 3), ("user_salary", 0),
                       ("cancelled_at", "2026-11-02"), ("provider_email", "a@b.de"), ("provider_address", "Weg 1"),
                       ("term_end", "2027-01-31"), ("user_state", "ignored")):
        assert recurring.owner_settings({**plain, key: value}, cats), key


def _seeded() -> Database:
    db = Database(":memory:")
    seed_categories(db)
    return db


def test_refresh_without_news_writes_nothing(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)]
        + [tx(month_date(2026, m, 5), -2999, "Vodafone GmbH", "Mobilfunk", creditor_id="DE1", mandate_ref="V") for m in range(1, 12)])
    set_balance(db, a, 100000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    refresh(db, today)
    con = db.conn()
    before = con.total_changes
    recurring.detect_contracts(db, today)
    assert con.total_changes == before
    refresh(db, today)                                   # the whole evaluation: no row written either
    assert con.total_changes == before


def test_the_new_indexes_are_used(newdb):
    db = newdb()
    plan = " ".join(str(tuple(r)) for r in db.conn().execute("EXPLAIN QUERY PLAN SELECT id FROM wallet_events WHERE tx_id=?", (1,)))
    assert "idx_wallet_tx" in plan
    plan = " ".join(str(tuple(r)) for r in db.conn().execute("EXPLAIN QUERY PLAN SELECT id FROM wallet_events WHERE pending_tx_id=?", (1,)))
    assert "idx_wallet_pending" in plan
    plan = " ".join(str(tuple(r)) for r in db.conn().execute(
        "EXPLAIN QUERY PLAN SELECT id FROM transactions WHERE account_id=? AND status<>'booked'", (1,)))
    assert "idx_tx_pending" in plan or "idx_tx_account_date" in plan
    assert db.conn().execute("PRAGMA journal_size_limit").fetchone()[0] == 4194304


# -- salary periods (B02) --------------------------------------------------------------------------------------


def test_E02_salary_periods_have_distinct_month_labels(newdb):
    """Salary on the 16th: 16 Feb – 15 Mar is Februar, 16 Mar – 15 Apr is März; Februar has a Rückblick."""
    db = newdb(); a = acct(db)
    days = [previous_business_day(month_date(y, m, 16)) for y in (2025, 2026) for m in range(1, 13) if date(y, m, 1) <= date(2026, 6, 1)]
    add(db, a, [tx(d, 300000, "Muster GmbH", "Gehalt") for d in days]
        + [tx(date(d.year, d.month, 5), -4000, "REWE Markt", "Einkauf") for d in days])
    set_balance(db, a, 500000, "2026-06-20")
    today = date(2026, 6, 20)
    refresh(db, today)
    periods = forecast.period_list(db, today, 8)
    labels = [p.label_month for p in periods]
    assert len(labels) == len(set(labels))
    assert labels[:3] == ["2026-06", "2026-05", "2026-04"]
    assert reports.review_report(db, "2026-02", today) is not None


def test_consecutive_labels_always_differ(newdb):
    """Every label month of the whole history comes before the next one (also around a job change)."""
    db = newdb(); a = acct(db)
    rows = [tx(previous_business_day(date(y, m, 27)), 280000, "Alte Firma AG", "Gehalt") for y in (2025, 2026) for m in range(1, 13)
            if date(2025, 6, 1) <= date(y, m, 1) <= date(2026, 5, 1)]
    rows += [tx(next_business_day(date(2026, m, 3)), 330000, "Neue Firma GmbH", "Gehalt") for m in range(6, 13)]
    rows += [tx(date(2025, 2, 10), -3000, "REWE", "Einkauf")]
    add(db, a, rows); set_balance(db, a, 500000, "2026-12-02")
    today = date(2026, 12, 4); refresh(db, today)
    labels = [p.label_month for p in forecast.period_list(db, today)]
    assert all(newer > older for newer, older in zip(labels, labels[1:]))
    assert labels[-1] == "2025-02"


def test_E06_next_salary_last_business_day(newdb):
    db = newdb(); a = acct(db)
    sal = [_lastbd(y, m) for y in (2026, 2027) for m in range(1, 13) if date(y, m, 1) <= date(2027, 2, 1)]
    add(db, a, [tx(d, 300000, "Muster GmbH", "Gehalt") for d in sal]); set_balance(db, a, 250000, "2027-03-01")
    refresh(db, date(2027, 3, 1))
    assert forecast.current_period(db, date(2027, 3, 1)).salary_date == date(2027, 3, 31)
    db2 = newdb(); a2 = acct(db2)
    add(db2, a2, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)])
    set_balance(db2, a2, 250000, "2026-12-01")
    refresh(db2, date(2026, 12, 1))
    assert forecast.current_period(db2, date(2026, 12, 1)).salary_date == date(2026, 12, 31)


def test_E15_job_change_keeps_older_periods(newdb):
    db = newdb(); a = acct(db)
    rows = [tx(previous_business_day(date(y, m, 27)), 280000, "Alte Firma AG", "Gehalt") for y in (2025, 2026) for m in range(1, 13)
            if date(2025, 6, 1) <= date(y, m, 1) <= date(2026, 5, 1)]
    rows += [tx(_lastbd(2026, m), 330000, "Neue Firma GmbH", "Gehalt") for m in range(6, 12)]
    rows += [tx(date(y, m, 10), -30000, "REWE", "Einkauf") for y in (2025, 2026) for m in range(1, 13) if date(2025, 6, 1) <= date(y, m, 1) <= date(2026, 11, 1)]
    add(db, a, rows); set_balance(db, a, 500000, "2026-12-02")
    today = date(2026, 12, 2); refresh(db, today)
    assert reports.review_report(db, "2026-03", today) is not None


def _late_salary_household(db):
    """Salary on the last business day until October; the November salary (due Mon 30 Nov) has not come."""
    a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 11)]
        + [tx(date(2026, m, 3), -95000, "Hausverwaltung Meier", "Miete", creditor_id="DE44ZZZ1", mandate_ref="M1") for m in range(1, 12)])
    set_balance(db, a, 150000, "2026-12-02")
    return a


def test_late_salary_keeps_the_period_and_the_rent(newdb):
    db = newdb(); _late_salary_household(db)
    today = date(2026, 12, 2)
    refresh(db, today)
    f = forecast.build_forecast(db, today)
    assert f["fixed_out"] == 95000                       # the rent on 3 Dec still counts
    assert f["free"] == 55000
    assert f["period"]["days_left"] >= 7 and f["per_day"] < f["free"]
    assert f["salary_late"] == {"expected": "2026-11-30"}
    assert f["status"] in ("tight", "short")
    salary_events = [p for p in f["curve"] if any(e["is_salary"] for e in p.get("events", []))]
    assert salary_events[0]["date"] == f["period"]["salary_date"]
    assert "Gehalt noch nicht da" in [i["title"] for i in ins(db, today)]


def test_salary_is_late_from_the_second_business_day(newdb):
    db = newdb(); _late_salary_household(db)
    refresh(db, date(2026, 12, 1))
    f = forecast.build_forecast(db, date(2026, 12, 1))
    assert f["salary_late"] is None
    assert "Gehalt noch nicht da" not in [i["title"] for i in ins(db, date(2026, 12, 1))]
    assert f["period"]["days_left"] >= 7                 # the period does not collapse on the late day either


def test_six_years_of_salary_periods(newdb):
    db = newdb(); a = acct(db)
    rows = []
    for y in range(2021, 2027):
        for m in range(1, 13):
            if date(y, m, 1) <= date(2026, 11, 1):
                rows.append(tx(_lastbd(y, m), 300000, "Muster GmbH", "Gehalt"))
                rows.append(tx(date(y, m, 12), -5000, "REWE Markt", "Einkauf"))
    add(db, a, rows); set_balance(db, a, 500000, "2026-12-02")
    today = date(2026, 12, 2); refresh(db, today)
    assert forecast.period_at(db, -60, today) is not None
    assert reports.review_report(db, "2021-12", today) is not None
    assert forecast.period_for_month(db, "2021-06", today) is not None


# -- forecast sums (B03) ---------------------------------------------------------------------------------------


def test_E04_pending_debit_of_a_contract_is_not_counted_twice(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)]
        + [tx(next_business_day(date(2026, m, 3)), -95000, "Hausverwaltung Meier GmbH", "Miete Whg 3",
              creditor_id="DE44ZZZ00000000011", mandate_ref="MIETE1") for m in range(1, 12)])
    set_balance(db, a, 280000, "2026-12-02")
    today = date(2026, 12, 2)
    refresh(db, today)
    before = forecast.build_forecast(db, today)
    assert before["free"] == 185000 and before["fixed_out"] == 95000
    upsert_transactions(db, a, [tx("2026-12-03", -95000, "Hausverwaltung Meier GmbH", "Miete Whg 3", status="pending",
                                   creditor_id="DE44ZZZ00000000011", mandate_ref="MIETE1")], "enablebanking")
    refresh(db, today)
    after = forecast.build_forecast(db, today)
    assert after["free"] == 185000 and after["fixed_out"] == 0
    assert not [e for e in after["upcoming"] if e["amount"] == -95000 and e["date"] <= "2026-12-30"]


def test_E14_status_not_ok_when_free_is_negative(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 300000, "Muster GmbH", "Gehalt") for m in range(1, 12)])
    set_balance(db, a, 80000, "2026-12-02"); db.set_setting("buffer_cents", 100000)
    refresh(db, date(2026, 12, 2))
    f = forecast.build_forecast(db, date(2026, 12, 2))
    assert f["free"] < 0 and f["status"] != "ok"
    assert f["projected_end"] == f["free"] - f["usual_rest"]


# -- Hinweise (B04) --------------------------------------------------------------------------------------------


def test_E09_two_mandates_raise_no_duplicate_alarm(newdb):
    db = newdb(); a = acct(db)
    rows = []
    for m in range(1, 12):
        d = next_business_day(date(2026, m, 5))
        rows += [tx(d, -18000, "Landeshauptstadt Muenchen", "Kita Kind 1", creditor_id="DE77ZZZ00000000099", mandate_ref="KITA-LENA"),
                 tx(d, -18000, "Landeshauptstadt Muenchen", "Kita Kind 2", creditor_id="DE77ZZZ00000000099", mandate_ref="KITA-PAUL")]
    add(db, a, rows); set_balance(db, a, 300000, "2026-11-20")
    today = date(2026, 11, 20)
    refresh(db, today)
    assert not [i for i in ins(db, today) if i["type"] == "duplicate"]


def test_E10_interest_credit_is_no_mini_transfer_alarm(newdb):
    db = newdb(); g = acct(db); s = acct(db, "tagesgeld", "savings", name="Tagesgeld")
    add(db, g, [tx("2026-08-01", -1000, "REWE", "Einkauf")])
    add(db, s, [tx("2026-08-01", 100000, "Max Muster", "Einzahlung"),
                tx("2026-11-30", 37, "", "Abschluss per 30.11.2026 Habenzinsen", booking_text="Zinsen")])
    refresh(db, date(2026, 12, 2))
    assert not [i for i in ins(db, date(2026, 12, 2)) if i["type"] == "mini_transfer"]


def test_mini_transfer_from_a_stranger_still_warns(newdb):
    db = newdb(); g = acct(db)
    add(db, g, [tx("2026-08-01", -1000, "REWE", "Einkauf"), tx("2026-11-30", 1, "Fremder Absender", "Rueckruf unter 0800 123")])
    refresh(db, date(2026, 12, 2))
    assert [i for i in ins(db, date(2026, 12, 2)) if i["type"] == "mini_transfer"]


def test_E11_salary_hinweis_states_the_amount_that_came_in(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(_lastbd(2026, m), 360000 if m == 11 else 300000, "Muster GmbH", "Lohn/Gehalt") for m in range(1, 12)])
    set_balance(db, a, 500000, "2026-12-01")
    refresh(db, date(2026, 12, 1))
    salary = [i for i in ins(db, date(2026, 12, 1)) if i["type"] == "salary"][0]
    assert salary["body"] == "3.600,00 € sind eingegangen." and salary["data"]["amount_cents"] == 360000


def test_E16_triple_debit_is_one_hinweis(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(d, -4999, "Vodafone GmbH", "Rechnung 11/2026", creditor_id="DE11ZZZ1", mandate_ref="V1")
                for d in ("2026-11-30", "2026-12-01", "2026-12-02")])
    set_balance(db, a, 100000, "2026-12-02"); refresh(db, date(2026, 12, 2))
    dups = [i for i in ins(db, date(2026, 12, 2)) if i["type"] == "duplicate"]
    assert len(dups) == 1
    assert dups[0]["body"].startswith("Dreimal 49,99 €, am ")
    assert len(dups[0]["data"]["transaction_ids"]) == 3
    first = db.scalar("SELECT MIN(id) FROM transactions")
    assert dups[0]["key"] == f"dup:{first}"


def test_double_debit_is_still_found(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(d, -4999, "Vodafone GmbH", "Rechnung 11/2026", creditor_id="DE11ZZZ1", mandate_ref="V1")
                for d in ("2026-12-01", "2026-12-02")])
    set_balance(db, a, 100000, "2026-12-02"); refresh(db, date(2026, 12, 2))
    dups = [i for i in ins(db, date(2026, 12, 2)) if i["type"] == "duplicate"]
    assert len(dups) == 1 and dups[0]["body"].startswith("Zweimal 49,99 €, am ")


def test_consent_warning_uses_the_real_utc_moment(newdb):
    """2 Dec 00:30 in Berlin is 1 Dec 23:30 UTC; the consent ends 2 Dec 10:00 UTC: not expired yet."""
    db = newdb()
    db.execute("INSERT INTO connections(type, name, created_at, consent_until) "
               "VALUES('enablebanking', 'DKB', '2026-01-01', '2026-12-02T10:00:00Z')")
    found = [i for i in insights.generate(db, date(2026, 12, 2), now=datetime(2026, 12, 1, 23, 30, tzinfo=timezone.utc))
             if i["type"] == "consent_expiry"]
    assert [(i["severity"], i["title"]) for i in found] == [("warn", "Bankfreigabe bald erneuern")]
    expired = [i for i in insights.generate(db, date(2026, 12, 2), now=datetime(2026, 12, 2, 10, 1, tzinfo=timezone.utc))
               if i["type"] == "consent_expiry"]
    assert [i["title"] for i in expired] == ["Bankfreigabe abgelaufen"]


def test_overdrawn_account_gets_no_kontowecker_as_well(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx("2026-11-20", -1000, "REWE", "Einkauf")]); set_balance(db, a, -12000, "2026-12-02")
    db.execute("UPDATE accounts SET low_balance_cents=50000 WHERE id=?", (a,))
    found = [i["type"] for i in ins(db, date(2026, 12, 2)) if i["type"] in ("overdrawn", "low_balance")]
    assert found == ["overdrawn"]
    set_balance(db, a, 20000, "2026-12-02")
    found = [i["type"] for i in ins(db, date(2026, 12, 2)) if i["type"] in ("overdrawn", "low_balance")]
    assert found == ["low_balance"]


# -- Kündigungsfristen (B06) -----------------------------------------------------------------------------------


@pytest.mark.parametrize("term_end, days, cancel_by", [
    ("2027-12-31", 90, "2027-09-30"),
    ("2027-12-31", 30, "2027-11-30"),
    ("2027-03-31", 30, "2027-02-28"),
    ("2027-03-31", 90, "2026-12-31"),
    ("2028-02-29", 90, "2027-11-30"),
    ("2028-03-31", 30, "2028-02-29"),
    ("2027-06-30", 30, "2027-05-31"),
])
def test_E05_term_end_deadline_uses_calendar_months(term_end, days, cancel_by):
    c = {"notice_kind": "term_end", "cancel_notice_days": days, "term_end": term_end, "user_state": ""}
    assert recurring.notice(c, date(2026, 12, 2))["cancel_by"] == cancel_by


def test_custom_notice_keeps_plain_days():
    c = {"notice_kind": "custom", "cancel_notice_days": 30, "term_end": "2027-03-31", "user_state": ""}
    assert recurring.notice(c, date(2026, 12, 2))["cancel_by"] == "2027-03-01"


def test_term_end_rolls_from_the_original_date():
    """29 Feb 2024 rolls to 28 Feb 2025, 2026, 2027 and back to 29 Feb 2028."""
    c = {"notice_kind": "term_end", "cancel_notice_days": 90, "term_end": "2024-02-29", "user_state": ""}
    assert recurring.notice(c, date(2026, 11, 1))["effective_term_end"] == "2027-02-28"
    late = recurring.notice(c, date(2026, 12, 2))
    assert (late["effective_term_end"], late["cancel_by"]) == ("2028-02-29", "2027-11-30")


def test_min_term_before_and_after_its_end():
    c = {"notice_kind": "min_term", "cancel_notice_days": 30, "term_end": "2027-03-31", "user_state": ""}
    before = recurring.notice(c, date(2026, 12, 2))
    assert (before["cancel_by"], before["effective_term_end"], before["cancel_text"]) == ("2027-02-28", "2027-03-31", None)
    assert recurring.notice(c, date(2027, 2, 28))["cancel_by"] == "2027-02-28"
    after = recurring.notice(c, date(2027, 3, 1))
    assert (after["cancel_by"], after["effective_term_end"], after["cancel_text"]) == (None, None, "jederzeit, mit 1 Monat Frist")


def test_min_term_hinweis_says_what_happens_afterwards(newdb):
    db = newdb()
    db.execute("INSERT INTO contracts(id, key, name, direction, interval, amount_cents, next_date, status, manual, notice_kind, "
               "cancel_notice_days, term_end, created_at, updated_at) VALUES(5, 'k', 'Handy', 'out', 'monthly', -3000, "
               "'2026-12-15', 'active', 1, 'min_term', 30, '2027-01-31', 'x', 'x')")
    hints = [i for i in insights.generate(db, date(2026, 12, 2)) if i["type"] == "notice"]
    assert len(hints) == 1 and hints[0]["key"] == "notice:5:2026-12-31"
    assert hints[0]["body"].endswith("kündigen, sonst läuft der Vertrag danach weiter – dann monatlich kündbar.")


def test_cancelled_monthly_contract_keeps_its_last_payment():
    c = {"notice_kind": "monthly", "cancel_notice_days": 30, "term_end": None, "user_state": "cancelled",
         "cancelled_at": "2026-12-02", "interval": "monthly", "next_date": "2027-01-04", "due_day": 1, "direction": "out",
         "status": "active"}
    today = date(2026, 12, 2)
    assert recurring.occurrences(c, today, date(2027, 2, 28), today) == [date(2027, 1, 4)]
    custom = {**c, "notice_kind": "custom", "cancel_notice_days": 60}
    assert recurring.occurrences(custom, today, date(2027, 4, 30), today) == [date(2027, 1, 4)]
    assert recurring.occurrences({**c, "cancelled_at": None}, today, date(2027, 2, 28), today) == []


def test_cancelled_contract_with_a_term_end_runs_until_then():
    c = {"notice_kind": "term_end", "cancel_notice_days": 30, "term_end": "2027-03-31", "user_state": "cancelled",
         "cancelled_at": "2026-12-02", "interval": "monthly", "next_date": "2027-01-04", "due_day": 1, "direction": "out",
         "status": "active"}
    today = date(2026, 12, 2)
    assert recurring.occurrences(c, today, date(2027, 6, 30), today) == [date(2027, 1, 4), date(2027, 2, 1), date(2027, 3, 1)]


# -- budgets (B05) ---------------------------------------------------------------------------------------------


def test_E12_budget_carry_does_not_jump_when_the_amount_changes(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(date(2026, m, 10), -25000, "REWE Markt", "Einkauf") for m in range(1, 13)])
    set_balance(db, a, 300000, "2026-12-02"); db.set_setting("period_mode", "calendar")
    today = date(2026, 12, 2); refresh(db, today)
    lm = Categories.load(db).id("lebensmittel")
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 30000, 1, '2026-06-01')", (lm,))
    carry = budgets.budget_status(db, today)[0]["carry"]
    assert carry == 6 * 5000
    budgets.set_budget(db, lm, 40000, True, today)          # PUT /api/budgets/{id}
    now = budgets.budget_status(db, today)[0]
    assert now["carry"] == carry and now["amount"] == 40000 and now["available"] == 40000 + carry
    june = budgets.budget_status(db, today, forecast.period_at(db, -6, today))[0]
    assert june["amount"] == 30000


def test_budget_carry_runs_over_all_periods(newdb):
    """t19: 13 months of 300 € spending on a 300 € budget since Oct 2025: the carry is the October rest."""
    db = newdb(); a = acct(db)
    rows = [tx("2025-10-10", -10000, "REWE Markt", "Einkauf")]
    rows += [tx(date(y, m, 10), -30000, "REWE Markt", "Einkauf") for y in (2025, 2026) for m in range(1, 13)
             if date(2025, 11, 1) <= date(y, m, 1) <= date(2026, 11, 1)]
    add(db, a, rows); set_balance(db, a, 300000, "2026-11-20")
    db.set_setting("period_mode", "calendar")
    refresh(db, date(2026, 11, 20))
    lm = Categories.load(db).id("lebensmittel")
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 30000, 1, '2025-10-01')", (lm,))
    for day in (date(2026, 10, 9), date(2026, 11, 9)):
        b = budgets.budget_status(db, day)[0]
        assert (b["carry"], b["available"]) == (20000, 50000), day


def test_budget_carry_never_goes_below_one_period(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(date(2026, m, 10), -60000, "REWE Markt", "Einkauf") for m in range(6, 12)])
    set_balance(db, a, 300000, "2026-12-02"); db.set_setting("period_mode", "calendar")
    today = date(2026, 12, 2); refresh(db, today)
    lm = Categories.load(db).id("lebensmittel")
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 30000, 1, '2026-06-01')", (lm,))
    b = budgets.budget_status(db, today)[0]
    assert b["carry"] == -30000 and b["available"] == 0


def test_E13_budget_projection_ignores_contract_already_paid(newdb):
    db = newdb(); a = acct(db)
    add(db, a, [tx(next_business_day(date(2026, m, 1)), -5000, "FitX Deutschland GmbH", "Mitgliedsbeitrag",
                   creditor_id="DE98ZZZ09999999999", mandate_ref="M-1") for m in range(1, 13)])
    set_balance(db, a, 300000, "2026-12-02"); db.set_setting("period_mode", "calendar")
    today = date(2026, 12, 2); refresh(db, today)
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 7500, 0, '2026-12-01')",
               (Categories.load(db).id("sport"),))
    b = budgets.budget_status(db, today)[0]
    assert b["state"] == "ok" and b["projected"] == 5000
    assert not [i for i in ins(db, today) if i["type"] == "budget"]


def test_budget_projection_counts_the_contract_still_to_come(newdb):
    """The gym fee is due on the 15th and not paid yet: it is part of the projection."""
    db = newdb(); a = acct(db)
    add(db, a, [tx(next_business_day(date(2026, m, 15)), -5000, "FitX Deutschland GmbH", "Mitgliedsbeitrag",
                   creditor_id="DE98ZZZ09999999999", mandate_ref="M-1") for m in range(1, 12)])
    set_balance(db, a, 300000, "2026-12-02"); db.set_setting("period_mode", "calendar")
    today = date(2026, 12, 2); refresh(db, today)
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 7500, 0, '2026-12-01')",
               (Categories.load(db).id("sport"),))
    assert budgets.budget_status(db, today)[0]["projected"] == 5000


@pytest.mark.parametrize("today, spent_days, state", [
    (date(2026, 11, 25), range(1, 25), "warn"),     # late in the period, clearly over: wird knapp
    (date(2026, 11, 3), (1,), "ok"),                # first week, a quarter spent: calm
])
def test_budget_warns_calmly(newdb, today, spent_days, state):
    db = newdb(); a = acct(db)
    history = [tx(date(2026, m, d), -1500, "Pizzeria Roma", "Essen") for m in (8, 9, 10) for d in range(1, 29)]
    add(db, a, history + [tx(date(2026, 11, d), -1500, "Pizzeria Roma", "Essen") for d in spent_days])
    set_balance(db, a, 300000, today.isoformat()); db.set_setting("period_mode", "calendar")
    refresh(db, today)
    cat = db.scalar("SELECT category_id FROM transactions LIMIT 1")
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 40000, 0, '2026-11-01')", (cat,))
    b = budgets.budget_status(db, today)[0]
    assert b["state"] == state, b


def test_budget_slightly_above_plan_is_no_warning(newdb):
    """Projected 3 % over the budget: no „wird knapp“."""
    db = newdb(); a = acct(db)
    history = [tx(date(2026, m, d), -1000, "Pizzeria Roma", "Essen") for m in (8, 9, 10) for d in range(1, 31) if d <= 28]
    add(db, a, history + [tx(date(2026, 11, d), -1000, "Pizzeria Roma", "Essen") for d in range(1, 11)])
    set_balance(db, a, 300000, "2026-11-11"); db.set_setting("period_mode", "calendar")
    today = date(2026, 11, 11); refresh(db, today)
    cat = db.scalar("SELECT category_id FROM transactions LIMIT 1")
    db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, 27000, 0, '2026-11-01')", (cat,))
    b = budgets.budget_status(db, today)[0]
    assert b["projected"] > b["available"] and b["projected"] < b["available"] * 1.1
    assert b["state"] == "ok"
