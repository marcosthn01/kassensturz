"""Redesign backend (design-spec §7.1–§7.16), minus the conflicts of security-model §3.21.

Every acceptance criterion of §7 has a test here, plus the security guarantees that the new
endpoints must keep: no owner address, no full IBAN, fixed Hinweis titles with a separate
`subject`, kind-only push payloads, login and CSRF on every new route.
"""

from __future__ import annotations

import importlib
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import unquote

import pytest
import pywebpush
from fastapi.testclient import TestClient

from kassensturz import push
from kassensturz.api import app as app_module
from kassensturz.api.app import create_app, error_kind
from kassensturz.config import Config
from kassensturz.connectors import enablebanking as eb
from kassensturz.connectors.banks import TEST_INSTANCE_OFF, bank_list
from kassensturz.db import MIGRATIONS, Database
from kassensturz.engine import goals, insights, recurring
from kassensturz.engine.forecast import build_forecast, current_period, period_at, period_for_month, period_list
from kassensturz.engine.importer import ensure_account, set_balance
from kassensturz.engine.insights import insight_kind, insight_url, list_insights, refresh_insights
from kassensturz.jobs import JobError, JobManager

from .conftest import TODAY

H = {"X-Kassensturz": "1"}
PASSWORD = "lang-genug-1"
FULL_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{12,30}\b")
# Every hash route a Hinweis may open (design-spec §2.3).
ROUTE = re.compile(
    r"#/(start|start/prognose|start/hinweise|buchungen\?tx=\d+|buchungen\?merchant=[a-z0-9]{1,40}&start=\d{4}-\d{2}-\d{2}"
    r"&end=\d{4}-\d{2}-\d{2}|ausgaben/budgets|ausgaben/rueckblick/\d{4}-(0[1-9]|1[0-2])"
    r"|vertraege/\d+(\?focus=preis)?|konten/\d+|konten/ziel/\d+|konten/verbindungen(\?edit=\d+)?)"
)
# Modules that ask for "today"; the tests pin it to TODAY.
DATED_MODULES = ("kassensturz.api.app", "kassensturz.demo", "kassensturz.push", "kassensturz.sync",
                 "kassensturz.connectors.wallet", "kassensturz.engine.analysis", "kassensturz.engine.budgets",
                 "kassensturz.engine.forecast", "kassensturz.engine.insights", "kassensturz.engine.matching",
                 "kassensturz.engine.pipeline", "kassensturz.engine.recurring", "kassensturz.engine.wealth",
                 "kassensturz.engine.goals", "kassensturz.engine.reports")


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture
def frozen(monkeypatch):
    for name in DATED_MODULES:
        module = importlib.import_module(name)
        if getattr(module, "date", None) is date:
            monkeypatch.setattr(module, "date", FrozenDate)


@pytest.fixture
def fast_hashing(monkeypatch):
    """The real password hash takes 128 MB and most of a second; these tests are about other things."""
    import hashlib

    from kassensturz import security

    monkeypatch.setattr(security, "_scrypt", lambda password, salt, n=None: hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**10, r=8, p=1, dklen=32))


@pytest.fixture
def api(tmp_path, frozen, fast_hashing):
    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H).status_code == 200
        yield client
    db.close()


@pytest.fixture
def demo(api):
    assert api.post("/api/demo/load", headers=H).status_code == 200
    return api


def ks_db(client) -> Database:
    return client.app.state.ks.db


def contract_named(client, name: str) -> dict:
    return next(c for c in client.get("/api/contracts").json()["items"] if c["name"] == name)


def sent_payloads(monkeypatch) -> list[dict]:
    sent: list[dict] = []
    monkeypatch.setattr(pywebpush, "webpush", lambda subscription, data, **kw: sent.append(json.loads(data)))
    return sent


def subscribe(db, monkeypatch):
    """A push device bound to a live session (security-model §3.11); returns the unlocked vault to send with."""
    from .auth_helpers import subscribe as bound_subscribe

    return bound_subscribe(db, monkeypatch)


# -- §7.1 migration and settings ------------------------------------------------------------------


def test_a_version_3_database_migrates_without_data_loss(tmp_path):
    path = tmp_path / "alt.sqlite"
    con = sqlite3.connect(path)
    for index, sql in enumerate(MIGRATIONS[:3]):
        con.executescript("BEGIN;\n" + sql + f"\nPRAGMA user_version={index + 1};\nCOMMIT;")
    con.executescript("""
        INSERT INTO accounts(id, name, type, balance_cents, created_at) VALUES(1, 'Giro', 'giro', 123456, '2025-01-01');
        INSERT INTO transactions(account_id, uid, booking_date, amount_cents, counterparty, tags, created_at, updated_at)
            VALUES(1, 'u1', '2026-11-02', -1599, 'Netflix', 'Abo', '2026-11-02', '2026-11-02');
        INSERT INTO contracts(id, key, name, direction, interval, amount_cents, cancel_notice_days, term_end, due_day,
                              created_at, updated_at)
            VALUES(7, 'k', 'Netflix', 'out', 'monthly', -1599, 30, '2027-01-31', 10, '2025-01-01', '2025-01-01');
        INSERT INTO goals(id, name, target_cents, saved_cents, created_at) VALUES(3, 'Rad', 90000, 1000, '2026-01-01');
        INSERT INTO insights(key, type, severity, title, body, date, created_at, notified)
            VALUES('price:7:2026-10-01', 'price', 'warn', 'Netflix ist teurer geworden', 'b', '2026-10-01', '2026-10-01', 1);
        INSERT INTO settings(key, value) VALUES('buffer_cents', '30000');
    """)
    con.commit()
    con.close()

    db = Database(path)
    assert db.version == len(MIGRATIONS)
    assert {"notice_kind", "provider_email", "provider_address", "user_salary"} <= db.columns("contracts")
    assert "low_balance_cents" in db.columns("accounts")
    assert {"icon", "archived", "sort"} <= db.columns("goals")
    assert "subject" in db.columns("insights")
    # No owner address anywhere (security-model §3.21, §3.23).
    for table in ("contracts", "accounts", "goals", "settings", "connections"):
        assert not any("owner_address" in column for column in db.columns(table))
    # The old rows are all still there, with their values.
    assert db.one("SELECT name, balance_cents, low_balance_cents FROM accounts WHERE id=1") == {
        "name": "Giro", "balance_cents": 123456, "low_balance_cents": None}
    assert db.one("SELECT tags FROM transactions WHERE uid='u1'")["tags"] == "Abo"
    contract = db.one("SELECT * FROM contracts WHERE id=7")
    assert (contract["cancel_notice_days"], contract["term_end"], contract["due_day"]) == (30, "2027-01-31", 10)
    assert contract["notice_kind"] is None and contract["user_salary"] is None
    goal = db.one("SELECT * FROM goals WHERE id=3")
    assert (goal["name"], goal["target_cents"], goal["icon"], goal["archived"], goal["sort"]) == ("Rad", 90000, "target", 0, 0)
    assert db.get_setting("buffer_cents") == 30000
    # An old Hinweis keeps its row; its title becomes the fixed wording (the name was in the title).
    insight = db.one("SELECT title, subject, notified FROM insights")
    assert insight == {"title": "Teurer geworden", "subject": "", "notified": 1}
    db.close()


def test_the_read_only_switch_goes_on_to_the_redesign_schema(tmp_path):
    from kassensturz import security_migration as sm

    from .test_migration import OLD_PASSWORD, make_old_database

    db = Database(make_old_database(tmp_path))
    assert db.version == 3
    sm.prepare(db, tmp_path, OLD_PASSWORD, tempdir=tmp_path / "keine")
    assert db.version == len(MIGRATIONS)
    assert "notice_kind" in db.columns("contracts") and "subject" in db.columns("insights")
    db.close()


def test_settings_have_the_new_keys_with_their_defaults(api):
    settings = api.get("/api/settings").json()
    assert settings["reserve_in_free"] is False
    assert settings["low_balance_cents"] is None
    assert settings["saver_allowance_cents"] == 100000
    assert settings["intro_seen"] is False and settings["setup_dismissed"] is False and settings["salary_confirmed"] is False
    # push_types: every switchable kind with its default (all on except three).
    assert set(settings["push_types"]) == set(push.SWITCHABLE_KINDS)
    assert [k for k, on in settings["push_types"].items() if not on] == ["unusual", "contract_new", "overdue"]
    assert "owner_address" not in settings


@pytest.mark.parametrize("body", [
    {"reserve_in_free": "ja"}, {"intro_seen": 1}, {"setup_dismissed": None}, {"salary_confirmed": "true"},
    {"low_balance_cents": -1}, {"low_balance_cents": 12.5}, {"low_balance_cents": True}, {"low_balance_cents": "100"},
    {"saver_allowance_cents": -5}, {"saver_allowance_cents": True},
    {"push_types": {"gibtsnicht": True}}, {"push_types": {"price": "aus"}}, {"push_types": ["price"]},
    {"push_types": {"consent_expiry": False}},  # security warnings cannot be switched off
    {"owner_address": "Musterstraße 1\n80331 München"}, {"irgendwas": 1}, ["reserve_in_free"],
])
def test_settings_are_validated(api, body):
    response = api.patch("/api/settings", json=body, headers=H)
    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str)
    assert ks_db(api).get_setting("owner_address") is None


def test_settings_round_trip_and_push_switches_merge(api):
    assert api.patch("/api/settings", json={"reserve_in_free": True, "low_balance_cents": 20000, "saver_allowance_cents": 200000,
                                            "intro_seen": True, "setup_dismissed": True}, headers=H).status_code == 200
    assert api.patch("/api/settings", json={"push_types": {"price": False}}, headers=H).status_code == 200
    assert api.patch("/api/settings", json={"push_types": {"unusual": True}}, headers=H).status_code == 200
    settings = api.get("/api/settings").json()
    assert (settings["reserve_in_free"], settings["low_balance_cents"], settings["saver_allowance_cents"]) == (True, 20000, 200000)
    assert settings["push_types"]["price"] is False and settings["push_types"]["unusual"] is True
    assert settings["push_types"]["salary"] is True
    assert api.patch("/api/settings", json={"low_balance_cents": None}, headers=H).status_code == 200
    assert api.get("/api/settings").json()["low_balance_cents"] is None


# -- §7.2 the same period everywhere -----------------------------------------------------------


def test_the_same_period_everywhere(demo):
    overview = demo.get("/api/overview").json()
    period = demo.get("/api/analysis/period?offset=0").json()
    budget_period = demo.get("/api/budgets").json()["period"]
    expected = (overview["forecast"]["period"]["start"], overview["forecast"]["period"]["end"])
    assert expected == ("2026-11-27", "2026-12-23")
    assert (period["start"], period["end"]) == expected
    assert (budget_period["start"], budget_period["end"]) == expected
    assert (overview["summary"]["start"], period["counted_until"]) == (expected[0], TODAY.isoformat())
    assert period["expenses"] == overview["summary"]["expenses"]
    assert period["mode"] == "salary" and period["running"] is True
    assert overview["forecast"]["period"]["salary_date"] == "2026-12-24"
    assert period["label_month"] == "2026-12" and period["label"] == "Dezember"
    assert (period["days_total"], period["days_elapsed"]) == (27, 4)


def test_the_period_report_has_every_field(demo):
    report = demo.get("/api/analysis/period?offset=-1").json()
    for key in ("start", "end", "label_month", "label", "label_short", "mode", "running", "days_total", "days_elapsed",
                "income", "expenses", "saved", "net", "fixed", "variable", "count", "savings_rate", "groups", "incomes",
                "typical_spent", "typical_income", "history_periods", "merchants", "first_offset", "offset", "previous",
                "month", "history_months", "avg_expenses", "avg_income"):
        assert key in report, key
    assert report["running"] is False and report["offset"] == -1
    assert report["history_periods"] >= 2 and report["typical_spent"] > 0
    assert report["first_offset"] < -6
    assert 0 < len(report["merchants"]) <= 10
    assert set(report["merchants"][0]) == {"name", "key", "total", "count", "group_key", "icon"}
    for group in report["groups"]:
        assert {"typical", "average", "budget", "previous"} <= set(group)
        assert group["budget"] is None  # budgets only for the running period
    running = demo.get("/api/analysis/period?offset=0").json()
    assert any(g["budget"] and set(g["budget"]) == {"available", "spent", "left", "state"} for g in running["groups"])


def test_trend_periods_touch_without_gaps(demo):
    rows = demo.get("/api/analysis/trend?by=period&months=6").json()
    assert len(rows) == 6
    for before, after in zip(rows, rows[1:]):
        assert date.fromisoformat(before["end"]) + timedelta(days=1) == date.fromisoformat(after["start"])
    assert rows[-1]["running"] is True and not any(r["running"] for r in rows[:-1])
    assert rows[-1]["label_short"] == "Dez." and rows[-2]["label_short"] == "Nov."
    assert set(rows[0]) >= {"start", "end", "label_month", "label_short", "income", "expenses", "saved", "net", "fixed", "running"}
    older = demo.get("/api/analysis/trend?by=period&months=3&end_offset=-1").json()
    assert [r["start"] for r in older] == [r["start"] for r in rows[-4:-1]]
    # Without by=period the old calendar trend is unchanged.
    assert "month" in demo.get("/api/analysis/trend?months=3").json()[0]


def test_month_round_trips(demo_db):
    periods = period_list(demo_db, TODAY)
    for offset, period in enumerate(periods[:12]):
        assert period_for_month(demo_db, period.label_month, TODAY) == (-offset, period)
        assert period_at(demo_db, -offset, TODAY) == period
    assert period_at(demo_db, 1, TODAY) is None
    assert period_for_month(demo_db, "2019-01", TODAY) is None


def test_salary_periods_follow_the_salary_bookings(demo_db):
    salary = demo_db.one("SELECT id FROM contracts WHERE is_salary=1")
    days = sorted(r["booking_date"] for r in demo_db.all(
        "SELECT booking_date FROM transactions WHERE contract_id=? AND amount_cents>0", (salary["id"],)))
    periods = period_list(demo_db, TODAY)
    salary_periods = [p for p in periods if p.mode == "salary"]
    starts = sorted(p.start.isoformat() for p in salary_periods)
    assert starts == days  # one period per salary, starting on its booking day
    # Before the first salary: calendar months, back to the first booking (api-contract §2.1).
    older = periods[len(salary_periods):]
    assert periods[:len(salary_periods)] == salary_periods
    assert all(p.mode == "calendar" for p in older)
    if older:
        assert older[0].end == date.fromisoformat(days[0]) - timedelta(days=1)
        first = demo_db.scalar("SELECT MIN(booking_date) FROM transactions")
        assert older[-1].start.isoformat() <= first <= older[-1].end.isoformat()


def test_month_wins_over_offset_and_errors_are_clear(demo):
    by_month = demo.get("/api/analysis/period?month=2026-10&offset=0").json()
    assert by_month["label_month"] == "2026-10" and by_month["offset"] == -2
    assert demo.get("/api/analysis/period?offset=1").status_code == 404
    assert demo.get("/api/analysis/period?offset=-60").json()["detail"] == "Kein Zeitraum mit Daten."
    assert demo.get("/api/analysis/period?month=2019-01").status_code == 404
    assert demo.get("/api/analysis/period?month=2026-13").status_code == 400
    assert demo.get("/api/analysis/trend?by=woche").status_code == 400
    assert demo.get("/api/budgets?offset=1").status_code == 404


def test_budgets_of_a_past_period(demo):
    past = demo.get("/api/budgets?offset=-1").json()
    report = demo.get("/api/analysis/period?offset=-1").json()
    assert (past["period"]["start"], past["period"]["end"]) == (report["start"], report["end"])
    assert past["offset"] == -1 and past["period"]["running"] is False
    assert len(past["items"]) == 4
    for item in past["items"]:
        assert item["per_day"] == 0  # the period is over: nothing per remaining day
        assert {"category_id", "key", "name", "icon", "group_key", "amount", "available", "spent", "left", "state"} <= set(item)


def test_category_by_period(demo):
    category = next(g for g in demo.get("/api/categories").json() if g["key"] == "lebensmittel")
    report = demo.get(f"/api/analysis/category/{category['id']}?by=period&months=6&offset=0").json()
    assert len(report["series"]) == 6
    for before, after in zip(report["series"], report["series"][1:]):
        assert date.fromisoformat(before["end"]) + timedelta(days=1) == date.fromisoformat(after["start"])
    assert report["series"][-1]["running"] is True
    assert report["current_total"] == report["series"][-1]["total"]
    assert report["average"] > 0 and report["typical"] is not None
    assert report["subcategories"] and set(report["subcategories"][0]) == {"id", "name", "total"}
    assert len(report["merchants"]) <= 5 and set(report["merchants"][0]) == {"name", "key", "total", "count"}
    assert 0 < len(report["bookings"]) <= 5
    for booking in report["bookings"]:
        assert "purpose" not in booking and "sender_text" in booking
    assert report["budget"]["category_id"] == category["id"]
    assert demo.get("/api/analysis/category/99999?by=period").status_code == 404
    assert demo.get(f"/api/analysis/category/{category['id']}?by=period&offset=1").status_code == 404


# -- §7.3 Übersicht, auth state, salary confirmation --------------------------------------------


def test_the_overview_caps_hold_on_the_server(api):
    db = ks_db(api)
    account = api.post("/api/accounts", json={"name": "Giro", "type": "giro", "balance": "5000"}, headers=H).json()["id"]
    for index in range(10):
        response = api.post("/api/contracts", json={
            "name": f"Vertrag {index}", "amount": "10", "interval": "monthly", "direction": "out",
            "next_date": (TODAY + timedelta(days=1 + index % 5)).isoformat()}, headers=H)
        assert response.status_code == 200
    groups = {g["key"]: g["id"] for g in api.get("/api/categories").json()}
    for key, spent in (("lebensmittel", "50"), ("essen", "9"), ("shopping", "9"), ("freizeit", "9")):
        assert api.post("/api/transactions", json={"account_id": account, "amount": spent, "date": TODAY.isoformat(),
                                                   "direction": "out", "category_id": groups[key]}, headers=H).status_code == 200
        assert api.put(f"/api/budgets/{groups[key]}", json={"amount_cents": 1000}, headers=H).status_code == 200
    for index in range(5):
        db.execute("INSERT INTO insights(key, type, severity, title, subject, body, date, created_at) "
                   "VALUES(?, 'refund', 'good', 'Geld zurück', '', 'b', ?, '2026-11-30T08:00:00Z')",
                   (f"refund:{1000 + index}", TODAY.isoformat()))

    overview = api.get("/api/overview").json()
    assert len(overview["upcoming_week"]) == 5 and overview["upcoming_week_count"] == 10
    assert overview["upcoming_week_sum"] == -10000
    assert [e["date"] for e in overview["upcoming_week"]] == sorted(e["date"] for e in overview["upcoming_week"])
    assert set(overview["upcoming_week"][0]) == {"date", "name", "amount", "contract_id", "category_id", "category",
                                                 "group_key", "icon", "is_salary"}
    assert len(overview["hints"]) == 2 and overview["hints_count"] >= 5
    assert len(overview["budgets_at_risk"]) == 2 and overview["budgets_count"] == 4
    assert overview["budgets_at_risk"][0]["state"] == "over" and overview["budgets_at_risk"][1]["state"] == "warn"
    assert overview["budgets_ok_count"] == 0


def test_the_overview_has_every_new_field(demo):
    overview = demo.get("/api/overview").json()
    for key in ("upcoming_week", "upcoming_week_count", "upcoming_week_sum", "hints", "hints_count", "budgets_at_risk",
                "budgets_count", "budgets_ok_count", "budgets_left", "liquid", "goal_top", "setup", "last_sync_at",
                "connections_count", "forecast", "summary", "accounts", "insights", "budgets", "emergency", "attention",
                "jobs", "has_data", "demo", "test_instance"):
        assert key in overview, key
    liquid = overview["liquid"]
    assert liquid["total"] == sum(a["balance"] for a in liquid["accounts"])
    assert set(liquid["accounts"][0]) == {"id", "name", "type", "balance", "shared", "connection_status",
                                          "connection_last_sync_at"}
    assert overview["setup"] == {"has_real_account": False, "salary_confirmed": False, "dismissed": False,
                                 "salary_candidate": {"contract_id": overview["setup"]["salary_candidate"]["contract_id"],
                                                      "name": "Muster Technologies", "amount": 303850, "day": 27}}
    assert overview["last_sync_at"] is None and overview["connections_count"] == 0  # demo connections do not count
    forecast = overview["forecast"]
    assert forecast["reserve"] == 0 and forecast["reserve_monthly"] > 0
    with_events = [p for p in forecast["curve"] if "events" in p]
    assert with_events and set(with_events[0]["events"][0]) == {"name", "amount", "is_salary"}
    assert overview["budgets_left"] == sum(b["left"] for b in overview["budgets"])


def test_confirming_another_salary_changes_the_period(demo):
    before = demo.get("/api/overview").json()["forecast"]["period"]
    partner = contract_named(demo, "Lena Schneider")
    old = contract_named(demo, "Muster Technologies")
    assert demo.patch(f"/api/contracts/{partner['id']}", json={"is_salary": True}, headers=H).status_code == 200
    after = demo.get("/api/overview").json()
    assert after["forecast"]["period"]["start"] != before["start"]
    assert after["forecast"]["period"]["start"] == "2026-11-25"
    assert contract_named(demo, "Lena Schneider")["is_salary"] is True
    assert contract_named(demo, "Muster Technologies")["is_salary"] is False
    assert ks_db(demo).one("SELECT user_salary FROM contracts WHERE id=?", (old["id"],))["user_salary"] == 0
    assert after["setup"]["salary_confirmed"] is True
    assert after["setup"]["salary_candidate"]["contract_id"] == partner["id"]
    assert ks_db(demo).get_setting("salary_contract_id") == partner["id"]
    # The same period in every report.
    assert demo.get("/api/analysis/period").json()["start"] == "2026-11-25"
    # Saying "no" again resets the confirmation.
    assert demo.patch(f"/api/contracts/{partner['id']}", json={"is_salary": False}, headers=H).status_code == 200
    assert demo.get("/api/overview").json()["setup"]["salary_confirmed"] is False


def test_salary_answers_are_validated(demo):
    rent = contract_named(demo, "Hausverwaltung Schmid")
    assert demo.patch(f"/api/contracts/{rent['id']}", json={"is_salary": True}, headers=H).status_code == 400
    salary = contract_named(demo, "Muster Technologies")
    assert demo.patch(f"/api/contracts/{salary['id']}", json={"is_salary": "ja"}, headers=H).status_code == 400
    assert demo.patch("/api/contracts/99999", json={"is_salary": True}, headers=H).status_code == 404


def test_auth_state_stays_minimal_and_onboarding_needs_a_login(api, tmp_path):
    state = api.get("/api/auth/state").json()
    assert not {"demo", "has_data", "intro_seen"} & set(state)
    onboarding = api.get("/api/onboarding").json()
    assert onboarding == {"intro_seen": False, "setup_dismissed": False, "salary_confirmed": False, "demo": False,
                          "has_data": False, "test_instance": False, "demo_allowed": True, "today": TODAY.isoformat()}
    api.post("/api/auth/logout", headers=H)
    assert api.get("/api/onboarding").status_code == 401


def test_onboarding_flags(demo):
    assert demo.get("/api/onboarding").json()["demo"] is True
    demo.patch("/api/settings", json={"intro_seen": True, "setup_dismissed": True}, headers=H)
    onboarding = demo.get("/api/onboarding").json()
    assert onboarding["intro_seen"] is True and onboarding["setup_dismissed"] is True and onboarding["has_data"] is True
    assert demo.get("/api/overview").json()["setup"]["dismissed"] is True
    # "Ich bekomme kein festes Gehalt"
    assert demo.patch("/api/settings", json={"period_mode": "calendar", "salary_confirmed": True}, headers=H).status_code == 200
    overview = demo.get("/api/overview").json()
    assert overview["setup"]["salary_confirmed"] is True
    assert overview["forecast"]["period"]["mode"] == "calendar" and overview["forecast"]["period"]["salary_date"] is None


# -- §7.4 banks, connections, jobs, accounts ----------------------------------------------------


def test_the_bank_list(api):
    banks = api.get("/api/banks").json()
    assert banks["test_instance"] is False
    by_key = {b["key"]: b for b in banks["items"]}
    assert {"dkb", "traderepublic", "sparkasse", "ing", "comdirect", "n26", "volksbank", "commerzbank", "postbank",
            "deutschebank", "consorsbank"} == set(by_key)
    dkb = by_key["dkb"]
    assert dkb["recommended"] == "enablebanking" and dkb["popular"] is True and dkb["needs_setup"] is True
    assert [m["type"] for m in dkb["methods"]] == ["enablebanking", "csv"]
    assert dkb["methods"][0]["setup_command"] == "kassensturz bank"
    # Trade Republic only through its CSV export (security-model §3.1).
    assert [m["type"] for m in by_key["traderepublic"]["methods"]] == ["csv"]
    assert by_key["traderepublic"]["needs_setup"] is False
    for bank in banks["items"]:
        assert {m["type"] for m in bank["methods"]} <= {"enablebanking", "csv"}  # no PIN, no web login, no FinTS
        assert sum(m["recommended"] for m in bank["methods"]) == 1
        for method in bank["methods"]:
            assert method["available"] is None or isinstance(method["available"], str)
    assert [b["key"] for b in api.get("/api/banks?q=SPARK").json()["items"]] == ["sparkasse"]
    assert api.get("/api/banks?q=xyz").json()["items"] == []
    # Enable Banking is set up only for the DKB (build-plan §1.7): every other bank offers its CSV export.
    ing = api.get("/api/banks?q=ing").json()["items"]
    assert [b["key"] for b in ing] == ["ing"]
    assert [(m["type"], m["recommended"]) for m in ing[0]["methods"]] == [("csv", True)]
    assert ing[0]["recommended"] == "csv" and ing[0]["needs_setup"] is False
    for key in ("sparkasse", "comdirect", "n26", "volksbank", "commerzbank", "postbank", "deutschebank", "consorsbank"):
        assert [m["type"] for m in by_key[key]["methods"]] == ["csv"], key


def test_the_bank_list_on_the_test_instance_and_after_setup():
    listed = bank_list(test_instance=True)
    for bank in listed["items"]:
        assert all(m["available"] == TEST_INSTANCE_OFF for m in bank["methods"])
    dkb_ready = [{"id": 4, "type": "enablebanking", "bank": "DKB", "setup_complete": True}]
    items = {b["key"]: b for b in bank_list(connections=dkb_ready)["items"]}
    assert items["dkb"]["needs_setup"] is False and items["dkb"]["connection_ids"] == [4]
    assert items["sparkasse"]["needs_setup"] is False and [m["type"] for m in items["sparkasse"]["methods"]] == ["csv"]
    two = [{"id": 4, "type": "enablebanking", "bank": "DKB", "setup_complete": False}]
    assert bank_list(connections=two)["items"][0]["methods"][0]["setup_command"] == "kassensturz bank --weitere"


def test_job_error_kinds_come_from_fixed_texts():
    manager = JobManager()

    def failing(exc):
        def run(_job):
            raise JobError(str(exc)) from exc
        return run

    cases = [
        (eb.EBError("unauthorized", 401), "credentials"),  # HTTP 401 outside a session: key or application id
        (eb.EBError("missing_credentials"), "credentials"),
        (eb.EBError("bank_error", 502), "bank_down"),
        (eb.EBError("unavailable", 503), "bank_down"),
        (eb.EBError("rate_limit", 429), "rate_limit"),
    ]
    jobs = [(manager.start("x", failing(exc)), kind) for exc, kind in cases]
    jobs.append((manager.start("y", lambda _job: (_ for _ in ()).throw(RuntimeError("geheim"))), "unknown"))
    for job, kind in jobs:
        while job.finished_at is None:
            pass
        assert error_kind(job) == kind
    done = manager.start("z", lambda _job: {})
    while done.finished_at is None:
        pass
    assert error_kind(done) is None


def test_a_refused_session_is_a_consent_problem(monkeypatch, tmp_path, fast_hashing):
    from .eb_fake import FakeEB, FakeResponse, in_days
    from .test_api import add_eb, wait_for

    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/auth/setup", json={"password": PASSWORD}, headers=H)
        fake = FakeEB({("GET", "/accounts/acc-1/transactions"): FakeResponse(401, {"error": "UNAUTHORIZED"})})
        monkeypatch.setattr("kassensturz.net.session", lambda: fake)
        connection = add_eb(client, {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100)})
        job = client.post(f"/api/connections/{connection}/sync", headers=H).json()
        wait_for(client, job["id"])
        finished = client.get(f"/api/jobs/{job['id']}").json()
        assert finished["status"] == "needs_user" and finished["error_kind"] == "consent"
        assert finished["attempts_left"] is None
        item = client.get("/api/connections").json()[0]
        assert item["status_kind"] == "auth_needed" and item["error_text"] == eb.SESSION_GONE
    db.close()


def test_connection_status_kinds(api):
    from .test_api import add_eb

    db = ks_db(api)
    incomplete = add_eb(api, checked_at=None)
    no_consent = add_eb(api)
    db.execute("UPDATE connections SET last_sync_at=? WHERE id=?", ("2026-11-29T08:00:00Z", no_consent))
    items = {c["id"]: c for c in api.get("/api/connections").json()}
    assert items[incomplete]["status_kind"] == "setup"
    assert items[incomplete]["error_text"] == "Einmal am Mac einrichten."  # the command only in the command block
    assert items[no_consent]["status_kind"] == "auth_needed"
    assert items[no_consent]["error_text"] == "Lesezugriff bei der Bank erlauben."
    overview = api.get("/api/overview").json()
    assert {a["id"] for a in overview["attention"]} == {incomplete, no_consent}
    assert set(overview["attention"][0]) == {"id", "name", "bank", "status", "status_kind", "error", "last_sync_at"}
    assert overview["connections_count"] == 2 and overview["last_sync_at"] == "2026-11-29T08:00:00Z"


def test_connection_accounts_carry_their_flags(demo):
    from .test_api import add_eb

    connection = add_eb(demo)
    db = ks_db(demo)
    db.execute("UPDATE accounts SET connection_id=? WHERE name='DKB Gemeinschaftskonto'", (connection,))
    item = next(c for c in demo.get("/api/connections").json() if c["id"] == connection)
    account = item["accounts"][0]
    assert account["shared"] == 1 and account["holders"] and account["include_liquid"] == 1
    assert {"id", "name", "type", "balance_cents", "shared", "holders", "include_liquid", "include_networth", "hidden"} <= set(account)


def test_the_kontowecker_per_account(demo):
    account = next(a for a in demo.get("/api/accounts").json() if a["name"] == "DKB Girokonto")
    assert account["low_balance_cents"] is None and account["low_balance_effective"] is None
    assert demo.patch(f"/api/accounts/{account['id']}", json={"low_balance_cents": 50000}, headers=H).status_code == 200
    account = next(a for a in demo.get("/api/accounts").json() if a["id"] == account["id"])
    assert account["low_balance_cents"] == 50000 and account["low_balance_effective"] == 50000
    demo.patch("/api/settings", json={"low_balance_cents": 10000}, headers=H)
    demo.patch(f"/api/accounts/{account['id']}", json={"low_balance_cents": None}, headers=H)
    account = next(a for a in demo.get("/api/accounts").json() if a["id"] == account["id"])
    assert account["low_balance_cents"] is None and account["low_balance_effective"] == 10000
    demo.patch(f"/api/accounts/{account['id']}", json={"low_balance_cents": 0}, headers=H)
    account = next(a for a in demo.get("/api/accounts").json() if a["id"] == account["id"])
    assert account["low_balance_cents"] == 0 and account["low_balance_effective"] is None
    savings = next(a for a in demo.get("/api/accounts").json() if a["type"] == "savings")
    assert savings["low_balance_effective"] is None  # only everyday giro and cash accounts are watched
    for bad in (-1, "500", True, 1.5):
        assert demo.patch(f"/api/accounts/{account['id']}", json={"low_balance_cents": bad}, headers=H).status_code == 400


# -- §7.5 Hinweise: kinds, deep links, push per kind ---------------------------------------------


@pytest.mark.parametrize("row, kind", [
    ({"type": "salary"}, "salary"),
    ({"type": "overdue", "data": {"salary": True}}, "salary_missing"),
    ({"type": "overdue", "title": "Gehalt noch nicht da"}, "salary_missing"),
    ({"type": "forecast"}, "forecast"),
    ({"type": "overdrawn"}, "overdrawn"),
    ({"type": "low_balance"}, "low_balance"),
    ({"type": "unusual"}, "unusual"),
    ({"type": "duplicate"}, "duplicate"),
    ({"type": "refund"}, "refund"),
    ({"type": "contract"}, "contract_new"),
    ({"type": "price"}, "price"),
    ({"type": "price", "data": {"email_id": 3}}, "price"),
    ({"type": "overdue", "data": {"contract_id": 4}}, "overdue"),
    ({"type": "notice"}, "notice"),
    ({"type": "review"}, "review"),
    ({"type": "budget"}, "budget"),
    ({"type": "goal"}, "goal"),
    ({"type": "consent_expiry"}, "consent_expiry"),
    ({"type": "new_creditor"}, "new_creditor"),
    ({"type": "mini_transfer"}, "mini_transfer"),
    ({"type": "etwas-neues"}, "insight"),
])
def test_insight_kinds(row, kind):
    assert insight_kind({"data": {}, **row}) == kind


@pytest.mark.parametrize("data, type_, url", [
    ({"contract_id": 4}, "price", "#/vertraege/4?focus=preis"),
    ({"contract_id": 4, "transaction_ids": [9]}, "notice", "#/vertraege/4"),
    ({"transaction_ids": [9, 10]}, "duplicate", "#/buchungen?tx=9"),
    ({"category_id": 3}, "budget", "#/ausgaben/budgets"),
    ({"month": "2026-11"}, "review", "#/ausgaben/rueckblick/2026-11"),
    ({"account_id": 2}, "low_balance", "#/konten/2"),
    ({"goal_id": 5}, "goal", "#/konten/ziel/5"),
    ({"connection_id": 7}, "consent_expiry", "#/konten/verbindungen?edit=7"),
    ({}, "forecast", "#/start/prognose"),
    ({"email_id": 3}, "price", "#/start/hinweise"),
    ({"month": "../../x"}, "review", "#/start/hinweise"),
    ({"contract_id": "4/../x"}, "price", "#/start/hinweise"),
    ({"transaction_ids": ["x"]}, "duplicate", "#/start/hinweise"),
])
def test_insight_urls(data, type_, url):
    assert insight_url({"type": type_, "data": data}) == url
    assert ROUTE.fullmatch(url)
    assert push.safe_url("/" + url) == "/" + url


def test_every_insight_has_a_route(demo):
    db = ks_db(demo)
    connection = db.execute("INSERT INTO connections(type, name, config, consent_until, status, created_at) "
                            "VALUES('enablebanking', 'DKB', '{\"app_id\": \"a\", \"bank\": \"DKB\"}', ?, 'ok', '2026-11-01')",
                            ((TODAY + timedelta(days=5)).isoformat() + "T00:00:00+00:00",)).lastrowid
    db.execute("UPDATE goals SET saved_cents=target_cents")
    shopping = db.scalar("SELECT id FROM categories WHERE key='shopping'")
    assert demo.put(f"/api/budgets/{shopping}", json={"amount_cents": 5000}, headers=H).status_code == 200  # overspent
    demo.post("/api/refresh", headers=H)
    items = demo.get("/api/insights").json()
    kinds = {i["kind"] for i in items}
    assert {"notice", "low_balance", "review", "budget", "salary", "refund", "price", "unusual", "duplicate", "goal",
            "consent_expiry"} <= kinds
    for item in items:
        assert ROUTE.fullmatch(item["url"]), item
        assert set(item) == {"id", "type", "kind", "severity", "title", "subject", "body", "date", "dismissed", "data", "url"}
    consent = next(i for i in items if i["kind"] == "consent_expiry")
    assert consent["url"] == f"#/konten/verbindungen?edit={connection}" and consent["title"] == "Bankfreigabe bald erneuern"


def test_hint_titles_are_fixed_wording(demo):
    items = demo.get("/api/insights").json()
    names = {r["counterparty"] for r in ks_db(demo).all("SELECT DISTINCT counterparty FROM transactions")} | {
        r["name"] for r in ks_db(demo).all("SELECT name FROM contracts")}
    for item in items:
        assert len(item["subject"]) <= 40
        for name in names:
            if len(name) >= 4:
                assert name.lower() not in item["title"].lower(), (item["title"], name)
    assert any(i["subject"] for i in items)


def test_dismiss_and_restore(demo):
    first = demo.get("/api/insights").json()[0]
    assert demo.post(f"/api/insights/{first['id']}/dismiss", headers=H).status_code == 200
    assert first["id"] not in {i["id"] for i in demo.get("/api/insights").json()}
    restored = demo.post(f"/api/insights/{first['id']}/restore", headers=H)
    assert restored.status_code == 200 and restored.json()["dismissed"] is False and restored.json()["url"] == first["url"]
    assert first["id"] in {i["id"] for i in demo.get("/api/insights").json()}
    assert demo.post("/api/insights/99999/restore", headers=H).status_code == 404
    assert demo.post(f"/api/insights/{first['id']}/restore").status_code == 403  # CSRF header


def test_switched_off_kinds_are_listed_but_not_pushed(db, monkeypatch):
    sent = sent_payloads(monkeypatch)
    vault = subscribe(db, monkeypatch)
    db.set_setting("push_types", {"price": False})
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    for key, type_, severity in (("price:1:2026-11-01", "price", "warn"), ("salary:2:2026-11-27", "salary", "good"),
                                 ("unusual:3", "unusual", "info"), ("budget:4:warn", "budget", "info"),
                                 ("budget:5:over", "budget", "warn"), ("newcreditor:6", "new_creditor", "warn")):
        db.execute("INSERT INTO insights(key, type, severity, title, subject, body, data, date, created_at) "
                   "VALUES(?, ?, ?, 'T', '', 'b', '{}', '2026-11-30', ?)", (key, type_, severity, now))
    assert push.notify_insights(db, vault=vault) == 3  # the 3-per-run cap
    assert push.notify_insights(db, vault=vault) == 0
    kinds = sorted(p["kind"] for p in sent)
    # Price is off; unusual is off by default; "wird knapp" is never pushed; the security warning always is.
    assert kinds == ["budget", "new_creditor", "salary"]
    assert all(set(p) == {"kind", "url"} for p in sent)
    assert {i["type"] for i in list_insights(db)} >= {"price", "unusual"}


def test_push_defaults_and_security_kinds(db):
    assert push.push_types(db) == {kind: kind not in ("unusual", "contract_new", "overdue") for kind in push.SWITCHABLE_KINDS}
    db.set_setting("push_types", {kind: False for kind in push.SWITCHABLE_KINDS})
    for kind in insights.SECURITY_KINDS:
        assert push.wanted(db, kind)
    assert not push.wanted(db, "salary")
    db.set_setting("push_types", {})
    assert push.wanted(db, "budget", "warn") and not push.wanted(db, "budget", "info")


def test_the_weekend_note_respects_its_switch(db, monkeypatch):
    sent = sent_payloads(monkeypatch)
    vault = subscribe(db, monkeypatch)
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="Bank", type="giro")
    set_balance(db, account, 100000, TODAY.isoformat())
    db.set_setting("push_types", {"weekend": False})
    assert not push.weekend_note(db, datetime(2026, 11, 27, 9, 30), vault=vault)
    assert sent == []


def test_push_amounts_only_when_allowed(db):
    item = {"confirmed": True}
    assert json.loads(push.payload(db, "low_balance", "/#/konten/2", 1234, item)) == {"kind": "low_balance", "url": "/#/konten/2"}
    db.set_setting("push_details", True)
    assert json.loads(push.payload(db, "low_balance", "/#/konten/2", 1234, item))["amount_cents"] == 1234
    assert "amount_cents" not in json.loads(push.payload(db, "low_balance", "/#/konten/2", 1234, {}))
    hostile = json.loads(push.payload(db, "<script>", "https://evil.example/#/x", None, item))
    assert hostile == {"kind": "insight", "url": "/#/start"}


def test_a_review_in_the_first_seven_days_of_a_period(demo_db):
    review = demo_db.one("SELECT * FROM insights WHERE type='review'")
    # The key holds the period's start and label (two periods never share one Rückblick).
    assert re.fullmatch(r"review:\d{4}-\d{2}-\d{2}:2026-11", review["key"]) and review["title"] == "Dein November im Rückblick"
    assert json.loads(review["data"]) == {"month": "2026-11"}
    later = [i for i in insights.generate(demo_db, TODAY + timedelta(days=10)) if i["type"] == "review"]
    assert later == []


# -- §7.6 Kontowecker --------------------------------------------------------------------------


def test_the_kontowecker_rings_once_per_crossing(db, monkeypatch):
    sent = sent_payloads(monkeypatch)
    vault = subscribe(db, monkeypatch)
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="Bank", type="giro")
    savings = ensure_account(db, connection_id=None, external_id="s", name="Tagesgeld", institution="Bank", type="savings")
    db.set_setting("low_balance_cents", 10000)

    def low():
        return db.all("SELECT * FROM insights WHERE type='low_balance'")

    def day(offset, balance):
        """Balance on that day; returns how many Kontowecker pushes went out."""
        set_balance(db, account, balance, (TODAY + timedelta(days=offset)).isoformat())
        set_balance(db, savings, 100, (TODAY + timedelta(days=offset)).isoformat())
        refresh_insights(db, TODAY + timedelta(days=offset))
        before = len([p for p in sent if p["kind"] == "low_balance"])
        push.notify_insights(db, vault=vault)
        return len([p for p in sent if p["kind"] == "low_balance"]) - before

    assert day(0, 5000) == 1
    first = low()
    assert len(first) == 1 and first[0]["key"] == f"low_balance:{account}:{TODAY.isoformat()}"
    assert first[0]["title"] == "Kontostand unter 100 €" and first[0]["subject"] == "Giro" and first[0]["severity"] == "warn"
    assert day(1, 4000) == 0 and len(low()) == 1 and low()[0]["key"] == first[0]["key"]  # still below: nothing new
    assert day(2, 20000) == 0 and low() == []  # back above: the Hinweis disappears
    assert day(3, 3000) == 1
    again = low()
    assert len(again) == 1 and again[0]["key"] == f"low_balance:{account}:{(TODAY + timedelta(days=3)).isoformat()}"
    low_pushes = [p for p in sent if p["kind"] == "low_balance"]
    assert len(low_pushes) == 2 and low_pushes[0] == {"kind": "low_balance", "url": f"/#/konten/{account}"}


def test_the_kontowecker_threshold_per_account(db):
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="Bank", type="giro")
    set_balance(db, account, 5000, TODAY.isoformat())
    refresh_insights(db, TODAY)
    assert not db.all("SELECT 1 FROM insights WHERE type='low_balance'")  # no threshold anywhere: off
    db.execute("UPDATE accounts SET low_balance_cents=6000 WHERE id=?", (account,))
    refresh_insights(db, TODAY)
    assert db.one("SELECT title FROM insights WHERE type='low_balance'")["title"] == "Kontostand unter 60 €"
    db.set_setting("low_balance_cents", 100000)
    db.execute("UPDATE accounts SET low_balance_cents=0 WHERE id=?", (account,))  # 0 = off for this account
    refresh_insights(db, TODAY)
    assert not db.all("SELECT 1 FROM insights WHERE type='low_balance'")
    db.execute("UPDATE accounts SET low_balance_cents=NULL, include_liquid=0 WHERE id=?", (account,))
    refresh_insights(db, TODAY)
    assert not db.all("SELECT 1 FROM insights WHERE type='low_balance'")


# -- §7.7 Sparziele ---------------------------------------------------------------------------


def _goal(**values):
    base = {"id": 1, "name": "Rad", "icon": "target", "target_cents": 120000, "saved_cents": 0, "account_id": None,
            "deadline": "2026-12-31", "created_at": "2026-01-01", "archived": 0, "sort": 0}
    base.update(values)
    return base


def test_goal_math_at_fixed_dates():
    today = date(2026, 7, 2)  # 182 of 364 days: expected 60.000
    behind = goals.compute(_goal(saved_cents=56000), today)
    assert behind["expected_now"] == 60000 and behind["status"] == "behind"
    assert behind["months_left"] == 6 and behind["per_month_needed"] == 10667  # ceil(64.000 / 6)
    on_track = goals.compute(_goal(saved_cents=57000), today)  # 95 % of the expected amount
    assert on_track["status"] == "on_track"
    done = goals.compute(_goal(saved_cents=130000), today)
    assert done["status"] == "done" and done["progress"] == 1 and done["per_month_needed"] == 0
    open_goal = goals.compute(_goal(deadline=None, saved_cents=30000), today)
    assert open_goal["status"] == "open" and open_goal["per_month_needed"] is None and open_goal["months_left"] is None
    assert open_goal["progress"] == 0.25
    # The deadline month counts: in its own month one month is left; afterwards still at least one.
    assert goals.compute(_goal(), date(2026, 12, 15))["months_left"] == 1
    overdue = goals.compute(_goal(), date(2027, 2, 1))  # the deadline month has passed (QA-10)
    assert (overdue["status"], overdue["months_left"], overdue["per_month_needed"]) == ("overdue", 0, None)
    assert goals.months_left(TODAY, date(2027, 6, 30)) == 8
    linked = goals.compute(_goal(account_id=4), today, {"balance": 90000, "name": "Tagesgeld"})
    assert linked["saved"] == 90000 and linked["account_name"] == "Tagesgeld"
    assert goals.deadline_from_month("2027-02") == "2027-02-28"


def test_goals_round_trip_through_the_api(demo):
    created = demo.post("/api/goals", json={"name": "Neues Rad", "target": "1.500", "icon": "gift", "deadline": "2027-04",
                                            "account_id": None, "saved": "300"}, headers=H)
    assert created.status_code == 200
    goal = created.json()
    assert (goal["name"], goal["target"], goal["saved"], goal["icon"], goal["deadline"]) == ("Neues Rad", 150000, 30000, "gift", "2027-04-30")
    for key in ("id", "name", "icon", "target", "saved", "account_id", "account_name", "deadline", "created_at", "progress",
                "months_left", "per_month_needed", "expected_now", "status", "archived"):
        assert key in goal
    assert goal["created_at"] == TODAY.isoformat() and goal["months_left"] == 6 and goal["per_month_needed"] == 20000
    patched = demo.patch(f"/api/goals/{goal['id']}", json={"name": "Rennrad", "target_cents": 200000, "saved_cents": 50000,
                                                          "icon": "car", "deadline": None, "sort": 7}, headers=H).json()
    assert (patched["name"], patched["target"], patched["saved"], patched["icon"], patched["deadline"], patched["sort"]) == (
        "Rennrad", 200000, 50000, "car", None, 7)
    tagesgeld = next(a for a in demo.get("/api/accounts").json() if a["type"] == "savings")
    linked = demo.patch(f"/api/goals/{goal['id']}", json={"account_id": tagesgeld["id"]}, headers=H).json()
    assert linked["saved"] == tagesgeld["balance_cents"] and linked["account_name"] == "DKB Tagesgeld"
    assert demo.patch(f"/api/goals/{goal['id']}", json={"archived": True}, headers=H).json()["archived"] is True
    assert goal["id"] not in {g["id"] for g in demo.get("/api/goals").json()}
    assert goal["id"] in {g["id"] for g in demo.get("/api/goals?archived=1").json()}
    assert len(demo.get("/api/goals?archived=all").json()) == 2
    assert demo.get(f"/api/goals/{goal['id']}").json()["archived"] is True
    assert demo.delete(f"/api/goals/{goal['id']}", headers=H).status_code == 200
    assert demo.get(f"/api/goals/{goal['id']}").status_code == 404
    assert demo.delete(f"/api/goals/{goal['id']}", headers=H).status_code == 404
    assert demo.patch(f"/api/goals/{goal['id']}", json={"name": "x"}, headers=H).status_code == 404


@pytest.mark.parametrize("body", [
    {"name": "", "target": "100"}, {"name": "x" * 61, "target": "100"}, {"name": "Rad"}, {"name": "Rad", "target": "0"},
    {"name": "Rad", "target": "-5"}, {"name": "Rad", "target_cents": "100"}, {"name": "Rad", "target_cents": True},
    {"name": "Rad", "target": "100", "icon": "rocket"}, {"name": "Rad", "target": "100", "deadline": "2020-01"},
    {"name": "Rad", "target": "100", "deadline": "Juni"}, {"name": "Rad", "target": "100", "deadline": "2027-13"},
    {"name": "Rad", "target": "100", "account_id": 99999}, {"name": "Rad", "target": "100", "account_id": "1; DROP"},
    {"name": "Rad", "target": "100", "saved": "viel"}, {"name": 5, "target": "100"},
])
def test_goal_input_is_validated(api, body):
    response = api.post("/api/goals", json=body, headers=H)
    assert response.status_code == 400 and isinstance(response.json()["detail"], str)


def test_goal_requests_must_be_objects(api):
    assert api.post("/api/goals", content=b"[1, 2]", headers={**H, "content-type": "application/json"}).status_code == 400
    assert api.post("/api/goals", content=b"{kaputt", headers={**H, "content-type": "application/json"}).status_code == 400
    assert api.get("/api/goals?archived=ja").status_code == 400


def test_reaching_a_goal_is_a_hinweis(demo):
    goal = demo.get("/api/goals").json()[0]
    assert goal["name"] == "Urlaub Kreta" and goal["icon"] == "plane" and goal["target"] == 200000
    assert goal["saved"] == 124000 and goal["deadline"] == "2027-06-30" and goal["account_id"] is None
    demo.patch(f"/api/goals/{goal['id']}", json={"saved_cents": 200000}, headers=H)
    hint = next(i for i in demo.get("/api/insights").json() if i["kind"] == "goal")
    assert (hint["title"], hint["subject"], hint["severity"]) == ("Sparziel erreicht", "Urlaub Kreta", "good")
    assert hint["body"] == "2.000 € sind zusammen – geschafft." and hint["url"] == f"#/konten/ziel/{goal['id']}"
    demo.delete(f"/api/goals/{goal['id']}", headers=H)
    assert not any(i["kind"] == "goal" for i in demo.get("/api/insights").json())


def test_the_overview_shows_the_goal_with_the_earliest_deadline(demo):
    assert demo.get("/api/overview").json()["goal_top"]["name"] == "Urlaub Kreta"
    soon = demo.post("/api/goals", json={"name": "Umzug", "target": "3000", "deadline": "2027-02"}, headers=H).json()
    assert demo.get("/api/overview").json()["goal_top"]["id"] == soon["id"]
    demo.patch(f"/api/goals/{soon['id']}", json={"archived": True}, headers=H)
    assert demo.get("/api/overview").json()["goal_top"]["name"] == "Urlaub Kreta"


def test_without_deadlines_the_overview_shows_the_most_advanced_goal(db):
    goals.create_goal(db, {"name": "A", "target": "100", "saved": "10"}, TODAY)
    b = goals.create_goal(db, {"name": "B", "target": "100", "saved": "60"}, TODAY)
    goals.create_goal(db, {"name": "C", "target": "100", "saved": "100"}, TODAY)  # done: not shown
    assert goals.top_goal(db, TODAY)["id"] == b
    db.execute("DELETE FROM goals")
    assert goals.top_goal(db, TODAY) is None


def test_a_deleted_account_leaves_the_goal_with_its_own_amount(demo):
    account = demo.post("/api/accounts", json={"name": "Spardose", "type": "cash", "balance": "70"}, headers=H).json()["id"]
    goal = demo.post("/api/goals", json={"name": "Kamera", "target": "500", "account_id": account, "saved": "20"},
                     headers=H).json()
    assert goal["saved"] == 7000
    demo.delete(f"/api/accounts/{account}", headers=H)
    goal = demo.get(f"/api/goals/{goal['id']}").json()
    assert goal["account_id"] is None and goal["saved"] == 2000


# -- §7.8 Rückblick -----------------------------------------------------------------------------


def test_the_review_of_the_previous_period(demo):
    review = demo.get("/api/review?month=2026-11").json()
    period = demo.get("/api/analysis/period?month=2026-11").json()
    assert review["expenses"] == period["expenses"] and review["income"] == period["income"]
    assert review["period"]["start"] == period["start"] == "2026-10-27" and review["period"]["label"] == "November"
    assert 0 < len(review["groups_top"]) <= 3
    assert set(review["groups_top"][0]) == {"id", "key", "name", "icon", "total", "typical"}
    assert set(review["typical"]) >= {"income", "expenses", "net", "left"}
    assert review["net_rank"]["of"] == review["typical"]["periods"] and 0 <= review["net_rank"]["better_than"] <= review["net_rank"]["of"]
    assert review["left"] == review["income"] - review["expenses"]
    assert len(review["budgets"]) == 4
    assert set(review["budgets"][0]) == {"category_id", "name", "group_key", "icon", "available", "spent", "left", "state",
                                         "nested_in"}
    for item in review["price_increases"]:
        assert set(item) == {"id", "name", "old", "new", "date", "per_month_diff"}
        assert "2026-10-27" <= item["date"] <= "2026-11-26"
    for item in review["contracts_new"]:
        assert {"id", "name", "amount", "interval_label"} <= set(item)


def test_price_increases_appear_in_the_review_of_their_period(demo):
    netflix = contract_named(demo, "Netflix")
    change = netflix["price_increase"]["date"]
    month = next(p for p in demo.get("/api/analysis/trend?by=period&months=6").json() if p["start"] <= change <= p["end"])
    review = demo.get(f"/api/review?month={month['label_month']}").json()
    increase = next(i for i in review["price_increases"] if i["id"] == netflix["id"])
    assert (increase["old"], increase["new"], increase["per_month_diff"]) == (1399, 1599, 200)


def test_review_errors(demo):
    assert demo.get("/api/review?month=2019-01").status_code == 404
    assert demo.get("/api/review?month=november").status_code == 400
    assert demo.get("/api/review").status_code == 400


# -- §7.10 Rücklage für Jahresverträge ---------------------------------------------------------


def test_the_reserve_for_non_monthly_contracts(demo):
    contracts = demo.get("/api/contracts").json()
    reserve = contracts["reserve"]
    names = {i["name"] for i in reserve["items"]}
    assert {"Rundfunkbeitrag", "Kfz-Versicherung"} <= names
    assert reserve["monthly"] == sum(i["monthly_share"] for i in reserve["items"]) > 0
    for item in reserve["items"]:
        assert item["interval"] in recurring.RESERVE_INTERVALS
        assert item["monthly_share"] == round(item["yearly"] / 12)
        assert set(item) >= {"id", "name", "interval_label", "amount", "yearly", "monthly_share", "next_date", "group_key", "icon"}
    kfz = next(i for i in reserve["items"] if i["name"] == "Kfz-Versicherung")
    assert (kfz["interval_label"], kfz["amount"], kfz["yearly"], kfz["monthly_share"]) == ("jährlich", 41200, 41200, 3433)
    rundfunk = next(i for i in reserve["items"] if i["name"] == "Rundfunkbeitrag")
    assert (rundfunk["interval"], rundfunk["amount"], rundfunk["yearly"]) == ("quarterly", 5508, 22032)
    flagged = {c["name"] for c in contracts["items"] if c["reserve"]}
    assert flagged == names
    # Ignored or cancelled contracts are no longer saved for.
    demo.patch(f"/api/contracts/{kfz['id']}", json={"user_state": "cancelled"}, headers=H)
    after = demo.get("/api/contracts").json()["reserve"]
    assert "Kfz-Versicherung" not in {i["name"] for i in after["items"]}
    assert after["monthly"] == reserve["monthly"] - kfz["monthly_share"]


def test_the_reserve_lowers_free_by_exactly_its_amount(demo):
    before = demo.get("/api/overview").json()["forecast"]
    # What is held back now for the contracts of the Rücklage (ST-05), also computed while the switch is off.
    monthly = before["reserve_held"]
    assert before["reserve"] == 0 and before["reserve_monthly"] == demo.get("/api/contracts").json()["reserve"]["monthly"]
    demo.patch("/api/settings", json={"reserve_in_free": True, "buffer_cents": 30000}, headers=H)
    after = demo.get("/api/overview").json()["forecast"]
    assert after["reserve"] == monthly == after["reserve_held"] and after["reserve_in_free"] is True
    assert after["free"] == before["free"] - monthly - 30000
    # The "So rechne ich" table sums to "Noch frei".
    assert after["balance"] + after["pending"] + after["income_in"] - after["fixed_out"] - after["buffer"] - after["reserve"] == after["free"]
    # The status uses the same value: projected_end subtracts the Puffer and the Rücklage like `free`.
    assert after["projected_end"] == before["projected_end"] - monthly - 30000
    assert after["projected_end"] == after["free"] - after["usual_rest"]


def test_the_forecast_hinweis_counts_the_reserve(db):
    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="Bank", type="giro")
    set_balance(db, account, 30000, TODAY.isoformat())
    db.execute("INSERT INTO contracts(key, name, direction, interval, amount_cents, next_date, status, manual, created_at, updated_at) "
               "VALUES('k', 'Versicherung', 'out', 'yearly', -600000, '2027-09-01', 'active', 1, 'x', 'x')")
    assert build_forecast(db, TODAY)["status"] == "ok"
    db.set_setting("reserve_in_free", True)
    forecast = build_forecast(db, TODAY)
    # 6.000 € due on 1 Sep 2027, ten periods after this one ends: 6.000 − 10 × 500 = 1.000 € held now (ST-05).
    assert forecast["reserve"] == forecast["reserve_held"] == 100000
    assert forecast["status"] == "short" and forecast["shortfall"] == 70000
    refresh_insights(db, TODAY)
    assert db.one("SELECT type, severity FROM insights WHERE type='forecast'") == {"type": "forecast", "severity": "alert"}


# -- §7.11 Kündigungsfrist presets -------------------------------------------------------------


def test_notice_presets(demo):
    contract = contract_named(demo, "Urban Sports")
    url = f"/api/contracts/{contract['id']}"
    assert demo.patch(url, json={"notice_kind": "term_end", "cancel_notice_days": 90, "term_end": "2027-03-31"}, headers=H).status_code == 200
    c = demo.get(url).json()
    assert (c["notice_kind"], c["cancel_notice_days"], c["term_end"], c["cancel_by"]) == ("term_end", 90, "2027-03-31", "2026-12-31")
    assert c["effective_term_end"] == "2027-03-31" and c["cancel_text"] is None

    demo.patch(url, json={"notice_kind": "term_end", "cancel_notice_days": 30, "term_end": "2027-03-31"}, headers=H)
    assert demo.get(url).json()["cancel_by"] == "2027-02-28"  # 1 calendar month before the end

    demo.patch(url, json={"notice_kind": "min_term", "term_end": "2027-06-30"}, headers=H)
    c = demo.get(url).json()
    assert (c["notice_kind"], c["cancel_notice_days"], c["term_end"], c["cancel_by"]) == ("min_term", 30, "2027-06-30", "2027-05-31")
    assert c["effective_term_end"] == "2027-06-30"

    demo.patch(url, json={"notice_kind": "monthly"}, headers=H)
    c = demo.get(url).json()
    assert (c["notice_kind"], c["cancel_notice_days"], c["term_end"], c["cancel_by"]) == ("monthly", 30, None, None)
    assert c["cancel_text"] == "jederzeit, mit 1 Monat Frist"

    demo.patch(url, json={"notice_kind": "custom", "cancel_notice_days": 14}, headers=H)
    c = demo.get(url).json()
    assert (c["notice_kind"], c["cancel_notice_days"], c["term_end"], c["cancel_by"]) == ("custom", 14, None, None)
    demo.patch(url, json={"notice_kind": "custom", "cancel_notice_days": "14", "term_end": "2026-12-31"}, headers=H)
    assert demo.get(url).json()["cancel_by"] == "2026-12-17"

    demo.patch(url, json={"notice_kind": None}, headers=H)
    c = demo.get(url).json()
    assert (c["notice_kind"], c["cancel_notice_days"], c["term_end"], c["cancel_by"]) == (None, None, None, None)


@pytest.mark.parametrize("body", [
    {"notice_kind": "term_end", "cancel_notice_days": 60, "term_end": "2027-03-31"},
    {"notice_kind": "term_end", "cancel_notice_days": 90},
    {"notice_kind": "term_end", "cancel_notice_days": 90, "term_end": "morgen"},
    {"notice_kind": "custom"},
    {"notice_kind": "custom", "cancel_notice_days": 0},
    {"notice_kind": "custom", "cancel_notice_days": 731},
    {"notice_kind": "custom", "cancel_notice_days": True},
    {"notice_kind": "min_term"},
    {"notice_kind": "jaehrlich"},
])
def test_notice_presets_are_validated(demo, body):
    contract = contract_named(demo, "Urban Sports")
    assert demo.patch(f"/api/contracts/{contract['id']}", json=body, headers=H).status_code == 400


def test_the_notice_rolls_forward_and_warns_30_days_ahead(db):
    contract = {"notice_kind": "term_end", "cancel_notice_days": 90, "term_end": "2027-03-31"}
    assert recurring.notice(contract, TODAY)["cancel_by"] == "2026-12-31"
    # A term end in the past rolls forward in 12-month steps.
    assert recurring.notice({**contract, "term_end": "2025-03-31"}, TODAY)["effective_term_end"] == "2027-03-31"
    # Once the last day to cancel has passed, the next one is a year later (the contract renewed).
    rolled = recurring.notice(contract, date(2027, 1, 5))
    assert (rolled["effective_term_end"], rolled["cancel_by"]) == ("2028-03-31", "2027-12-31")  # 3 calendar months

    db.execute("INSERT INTO contracts(id, key, name, direction, interval, amount_cents, next_date, status, manual, notice_kind, "
               "cancel_notice_days, term_end, created_at, updated_at) VALUES(5, 'k', 'Fitness', 'out', 'monthly', -3000, "
               "'2026-12-15', 'active', 1, 'term_end', 90, '2027-03-31', 'x', 'x')")
    hints = [i for i in insights.generate(db, date(2026, 12, 1)) if i["type"] == "notice"]
    assert len(hints) == 1 and hints[0]["key"] == "notice:5:2026-12-31" and hints[0]["data"] == {"contract_id": 5}
    assert hints[0]["title"] == "Kündigungsfrist läuft ab" and hints[0]["subject"] == "Fitness"
    assert not [i for i in insights.generate(db, date(2026, 11, 30)) if i["type"] == "notice"]  # 31 days ahead: not yet
    db.execute("UPDATE contracts SET user_state='cancelled' WHERE id=5")
    assert not [i for i in insights.generate(db, date(2026, 12, 1)) if i["type"] == "notice"]


def test_new_subscriptions_are_cancellable_monthly(demo):
    for name in ("Netflix", "Spotify"):
        contract = contract_named(demo, name)
        assert (contract["notice_kind"], contract["cancel_notice_days"]) == ("monthly", 30), name
    assert contract_named(demo, "Hausverwaltung Schmid")["notice_kind"] is None


# -- §7.12 Kündigen per E-Mail / Teilen ----------------------------------------------------------


def _mailto_parts(mailto: str) -> tuple[str, str, str]:
    assert mailto.startswith("mailto:")
    address, query = mailto[len("mailto:"):].split("?", 1)
    params = dict(part.split("=", 1) for part in query.split("&"))
    assert set(params) == {"subject", "body"}
    return unquote(address), unquote(params["subject"]), unquote(params["body"])


def test_the_cancellation_letter_by_e_mail(demo):
    netflix = contract_named(demo, "Netflix")
    url = f"/api/contracts/{netflix['id']}"
    assert demo.patch(url, json={"provider_email": "kuendigung@netflix.example",
                                 "provider_address": "Netflix International B.V.\nKarperstraat 8\n1075 KZ Amsterdam"},
                      headers=H).status_code == 200
    letter = demo.get(f"{url}/letter?reason=price").json()
    assert set(letter) == {"subject", "text", "to", "mailto", "reason"}
    assert letter["to"] == "kuendigung@netflix.example" and letter["reason"] == "price"
    assert app_module.PRICE_SENTENCE in letter["text"]
    assert "Karperstraat 8" in letter["text"] and "[Anschrift des Anbieters]" not in letter["text"]
    # No owner address is stored (security-model §3.21): the owner fills in his own lines.
    assert "[Straße Hausnummer]" in letter["text"] and "[PLZ Ort]" in letter["text"]
    to, subject, body = _mailto_parts(letter["mailto"])
    assert to == letter["to"] and subject == letter["subject"]
    assert "\r\n" in body and body.replace("\r\n", "\n") == letter["text"]  # RFC 6068 line breaks

    plain = demo.get(f"{url}/letter").json()
    assert plain["reason"] is None and app_module.PRICE_SENTENCE not in plain["text"]
    assert "fristgerecht" in plain["text"]

    demo.patch(url, json={"provider_email": ""}, headers=H)
    unaddressed = demo.get(f"{url}/letter").json()
    assert unaddressed["to"] is None and unaddressed["mailto"] is None


def test_a_long_letter_has_no_mailto_link(demo):
    contract = contract_named(demo, "Netflix")
    db = ks_db(demo)
    demo.patch(f"/api/contracts/{contract['id']}", json={"provider_email": "a@b.example", "provider_address": "x" * 300,
                                                         "user_name": "N" * 80}, headers=H)
    demo.patch("/api/settings", json={"owner_name": "M" * 80}, headers=H)
    latest = db.one("SELECT id FROM transactions WHERE contract_id=? ORDER BY booking_date DESC LIMIT 1", (contract["id"],))
    db.execute("UPDATE transactions SET counterparty=?, purpose=?, mandate_ref=? WHERE id=?",
               ("C" * 200, "Kundennummer: " + "K" * 400, "R" * 200, latest["id"]))
    letter = demo.get(f"/api/contracts/{contract['id']}/letter?reason=price").json()
    assert len(letter["text"]) > app_module.MAILTO_MAX_BODY
    assert letter["to"] == "a@b.example" and letter["mailto"] is None


@pytest.mark.parametrize("body", [
    {"provider_email": "keine-adresse"}, {"provider_email": "a@b"}, {"provider_email": "a b@c.de"},
    {"provider_email": "x" * 250 + "@b.de"}, {"provider_address": "y" * 301},
])
def test_provider_details_are_validated(demo, body):
    contract = contract_named(demo, "Netflix")
    assert demo.patch(f"/api/contracts/{contract['id']}", json=body, headers=H).status_code == 400


def test_letter_errors(demo):
    contract = contract_named(demo, "Netflix")
    assert demo.get(f"/api/contracts/{contract['id']}/letter?reason=wut").status_code == 400
    assert demo.get("/api/contracts/99999/letter").status_code == 404


def test_the_latest_price_increase(demo):
    netflix = contract_named(demo, "Netflix")
    assert netflix["price_increase"] == {"old": 1399, "new": 1599, "date": netflix["price_increase"]["date"], "diff": 200,
                                         "per_month": 200, "per_year": 2400}
    assert (TODAY - date.fromisoformat(netflix["price_increase"]["date"])).days <= 60
    assert contract_named(demo, "Hausverwaltung Schmid")["price_increase"] is None
    assert recurring.price_increase({"direction": "out", "interval": "monthly", "price_history": json.dumps(
        [{"old": -1000, "new": -1200, "date": "2025-10-01"}])}, TODAY) is None  # older than a year
    assert recurring.price_increase({"direction": "out", "interval": "monthly", "price_history": json.dumps(
        [{"old": -1200, "new": -1000, "date": "2026-10-01"}])}, TODAY) is None  # cheaper


# -- §7.13 Stichwörter --------------------------------------------------------------------------


def test_tags_are_matched_as_whole_elements(demo):
    tx = demo.get("/api/transactions?limit=1").json()["items"][0]
    assert demo.patch(f"/api/transactions/{tx['id']}", json={"tags": "Urlaub Kreta, Hochzeit"}, headers=H).status_code == 200
    assert tx["id"] in {t["id"] for t in demo.get("/api/transactions?tag=hochzeit").json()["items"]}
    assert tx["id"] in {t["id"] for t in demo.get("/api/transactions?tag=%20URLAUB%20kreta%20").json()["items"]}
    assert demo.get("/api/transactions?tag=Urlaub").json()["items"] == []
    assert demo.get("/api/transactions?tag=Hoch").json()["items"] == []
    found = demo.get("/api/transactions?tag=Urlaub%20Kreta").json()
    assert found["total"] == 4 and all("Urlaub Kreta" in t["tag_list"] for t in found["items"])


def test_the_tag_collections(demo):
    tags = demo.get("/api/tags").json()
    assert tags == [{"tag": "Urlaub Kreta", "count": 3, "sum": -69138}]
    items = demo.get("/api/transactions?limit=3").json()["items"]
    demo.patch(f"/api/transactions/{items[0]['id']}", json={"tags": ["Hochzeit", "hochzeit", " Geschenk "]}, headers=H)
    demo.patch(f"/api/transactions/{items[1]['id']}", json={"tags": "Hochzeit", "excluded": True}, headers=H)
    detail = demo.get(f"/api/transactions/{items[0]['id']}").json()
    assert detail["tag_list"] == ["Hochzeit", "Geschenk"]
    tags = {t["tag"]: t for t in demo.get("/api/tags").json()}
    assert tags["Hochzeit"]["count"] == 2 and tags["Hochzeit"]["sum"] == items[0]["amount_cents"]  # excluded: not summed
    assert [t["tag"] for t in demo.get("/api/tags").json()][0] == "Urlaub Kreta"  # most used first
    assert demo.patch(f"/api/transactions/{items[2]['id']}", json={"tags": [f"Wort{i}" for i in range(30)]},
                      headers=H).status_code == 400


# -- §7.14 Kapitalerträge -----------------------------------------------------------------------


def test_capital_income_against_the_saver_allowance(demo):
    db = ks_db(demo)
    expected = db.scalar(
        """SELECT SUM(t.amount_cents) FROM transactions t JOIN categories c ON c.id=t.category_id
           WHERE c.key='kapitalertrag' AND c.name='Zinsen & Dividenden' AND t.booking_date BETWEEN '2026-01-01' AND '2026-11-30'""")
    wealth = demo.get("/api/wealth").json()
    assert expected > 0 and wealth["capital_income_ytd"] == expected
    assert wealth["capital_income_year"] == 2026 and wealth["saver_allowance"] == 100000
    demo.patch("/api/settings", json={"saver_allowance_cents": 200000}, headers=H)
    assert demo.get("/api/wealth").json()["saver_allowance"] == 200000
    # A tax correction in the same category lowers it.
    category = db.scalar("SELECT id FROM categories WHERE key='kapitalertrag'")
    account = next(a for a in demo.get("/api/accounts").json() if a["name"] == "Trade Republic Konto")
    demo.post("/api/transactions", json={"account_id": account["id"], "amount": "10", "direction": "out",
                                         "date": TODAY.isoformat(), "category_id": category}, headers=H)
    assert demo.get("/api/wealth").json()["capital_income_ytd"] == expected - 1000
    accounts = [a for g in wealth["groups"] for a in g["accounts"]]
    assert accounts and all({"connection_status", "connection_last_sync_at", "connection_name"} <= set(a) for a in accounts)


# -- §7.16 the demo household shows every block ------------------------------------------------


def test_the_demo_shows_every_block(demo):
    overview = demo.get("/api/overview").json()
    assert overview["demo"] is True and overview["has_data"] is True
    assert overview["forecast"]["curve"] and overview["upcoming_week"]  # Prognose card, Diese Woche
    assert overview["hints_count"] > 2 and len(overview["hints"]) == 2  # Hinweise with "Alle N"
    assert overview["setup"]["salary_candidate"] and not overview["setup"]["has_real_account"]  # Einrichten
    # Budgets (the fitted demo budgets read calm under the „wird knapp“ rule of §2.8, so none may be at risk).
    assert overview["budgets_count"] > 0 and isinstance(overview["budgets_at_risk"], list)
    assert overview["liquid"]["accounts"] and overview["goal_top"]  # Konten: Alltagskonten + Sparziel
    assert all(a["connection_last_sync_at"] for a in overview["liquid"]["accounts"])
    contracts = demo.get("/api/contracts").json()
    soon = [c for c in contracts["items"] if c["cancel_by"] and 0 <= (date.fromisoformat(c["cancel_by"]) - TODAY).days <= 30]
    assert [c["name"] for c in soon] == ["O2"]  # Jetzt wichtig: Kündigungsfrist
    assert soon[0]["notice_kind"] == "term_end" and soon[0]["provider_address"]
    increases = [c for c in contracts["items"] if c["price_increase"]
                 and (TODAY - date.fromisoformat(c["price_increase"]["date"])).days <= 60]
    assert increases  # Jetzt wichtig: teurer geworden
    assert contracts["reserve"]["monthly"] > 0  # Rücklage row
    assert {i["interval"] for i in contracts["reserve"]["items"]} >= {"yearly", "quarterly"}
    kinds = {i["kind"] for i in demo.get("/api/insights").json()}
    assert {"low_balance", "review", "notice", "price"} <= kinds
    assert demo.get("/api/tags").json()[0]["tag"] == "Urlaub Kreta"


def test_removing_the_demo_removes_its_goal_and_alarm_state(demo):
    own = demo.post("/api/goals", json={"name": "Eigenes Ziel", "target": "100"}, headers=H).json()
    assert ks_db(demo).get_setting("low_balance_since")
    assert demo.post("/api/demo/remove", headers=H).status_code == 200
    assert [g["id"] for g in demo.get("/api/goals?archived=all").json()] == [own["id"]]
    assert ks_db(demo).get_setting("low_balance_since") is None
    assert demo.get("/api/onboarding").json()["demo"] is False


# -- security guarantees on the new endpoints ---------------------------------------------------

NEW_GETS = ("/api/overview", "/api/onboarding", "/api/goals", "/api/tags", "/api/banks", "/api/review?month=2026-11",
            "/api/analysis/period", "/api/analysis/trend?by=period", "/api/budgets?offset=-1", "/api/insights",
            "/api/contracts", "/api/wealth", "/api/accounts", "/api/settings", "/api/transactions")


def test_new_endpoints_need_a_login_and_the_csrf_header(demo):
    demo.post("/api/auth/logout", headers=H)
    for path in NEW_GETS + ("/api/goals/1", "/api/contracts/1/letter"):
        assert demo.get(path).status_code == 401, path
    for method, path in (("post", "/api/goals"), ("patch", "/api/goals/1"), ("delete", "/api/goals/1"),
                         ("post", "/api/insights/1/restore"), ("patch", "/api/settings")):
        assert getattr(demo, method)(path).status_code == 403, path  # no X-Kassensturz header


def test_no_full_iban_leaves_the_api(demo):
    db = ks_db(demo)
    assert db.scalar("SELECT COUNT(*) FROM accounts WHERE iban IS NOT NULL") > 0
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE counterparty_iban IS NOT NULL") > 0
    texts = [demo.get(path).text for path in NEW_GETS]
    tx_ids = [r["id"] for r in db.all("SELECT id FROM transactions WHERE counterparty_iban IS NOT NULL LIMIT 5")]
    texts += [demo.get(f"/api/transactions/{tx}").text for tx in tx_ids]
    contract = db.scalar("SELECT id FROM contracts LIMIT 1")
    texts += [demo.get(f"/api/contracts/{contract}").text, demo.get(f"/api/contracts/{contract}/letter").text]
    for text in texts:
        assert not FULL_IBAN.search(text), FULL_IBAN.search(text).group(0)
    assert "DE…" in demo.get("/api/accounts").text


def test_transactions_show_third_party_text_only_as_sender_text(demo):
    item = demo.get("/api/transactions?limit=5").json()["items"][0]
    assert "purpose" not in item and "raw" not in item and "sender_text" in item
    detail = demo.get(f"/api/transactions/{item['id']}").json()
    assert "purpose" not in detail and "raw" not in detail


def test_the_owner_address_cannot_be_stored(demo):
    assert demo.patch("/api/settings", json={"owner_address": "Musterstraße 1"}, headers=H).status_code == 400
    assert ks_db(demo).get_setting("owner_address") is None
    contract = contract_named(demo, "O2")
    assert demo.patch(f"/api/contracts/{contract['id']}", json={"owner_address": "Musterstraße 1"}, headers=H).status_code == 400
    assert "Musterstraße" not in demo.get(f"/api/contracts/{contract['id']}/letter").text


def test_unknown_fields_are_refused(demo):
    contract = contract_named(demo, "O2")
    booking = demo.get("/api/transactions?limit=1").json()["items"][0]
    for path, body in ((f"/api/contracts/{contract['id']}", {"amount_cents": 1}),
                       (f"/api/contracts/{contract['id']}", {"note": "x", "status": "ended"}),
                       (f"/api/transactions/{booking['id']}", {"amount_cents": 1}),
                       (f"/api/transactions/{booking['id']}", {"purpose": "x"})):
        response = demo.patch(path, json=body, headers=H)
        assert response.status_code == 400 and response.json()["detail"] == "Dieses Feld lässt sich hier nicht ändern."
    assert contract_named(demo, "O2")["note"] == ""


def test_the_period_and_month_parameters_are_strict(demo):
    for path in ("/api/analysis/period?month=2026-1", "/api/analysis/period?month=2026-11-01", "/api/review?month=26-11",
                 "/api/analysis/period?offset=abc", "/api/budgets?offset=x", "/api/goals/abc"):
        response = demo.get(path)
        # Always a German sentence, never FastAPI's English validation list.
        assert response.status_code == 400 and isinstance(response.json()["detail"], str), path


@pytest.mark.parametrize("body", [
    {"name": ""}, {"name": 5}, {"name": "x" * 61}, {"type": "bitcoin"}, {"hidden": "ja"}, {"hidden": 2}, {"hidden": 0.5},
    {"shared": None}, {"sort": -1}, {"sort": "1"}, {"holders": 7}, {"holders": "y" * 121},
    {"balance": "500"},  # a connected account: the bank delivers the balance
    {"iban": "DE02120300000012345678"}, {"connection_id": 3}, {"demo": 0},
])
def test_account_changes_are_validated(demo, body):
    account = next(a for a in demo.get("/api/accounts").json() if a["name"] == "DKB Girokonto")
    response = demo.patch(f"/api/accounts/{account['id']}", json=body, headers=H)
    assert response.status_code == 400 and isinstance(response.json()["detail"], str)
    assert next(a for a in demo.get("/api/accounts").json() if a["id"] == account["id"]) == account


def test_manual_accounts_keep_working(api):
    assert api.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "viel"}, headers=H).status_code == 400
    account = api.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "80,50"}, headers=H).json()["id"]
    assert api.patch(f"/api/accounts/{account}", json={"balance": "120,00", "name": "  Geldbörse ", "hidden": False,
                                                       "include_liquid": 1, "low_balance_cents": 2000}, headers=H).status_code == 200
    saved = api.get("/api/accounts").json()[0]
    assert (saved["name"], saved["balance_cents"], saved["include_liquid"], saved["low_balance_effective"]) == (
        "Geldbörse", 12000, 1, 2000)
    assert saved["manual"] is True and saved["iban"] is None
    assert api.patch(f"/api/accounts/{account}", json={"balance": "kaputt"}, headers=H).status_code == 400
    assert api.patch("/api/accounts/9999", json={"name": "x"}, headers=H).status_code == 404


def test_broken_json_gets_a_german_answer(api):
    for method, path in (("patch", "/api/settings"), ("post", "/api/accounts"), ("patch", "/api/accounts/1"),
                         ("post", "/api/contracts"), ("put", "/api/budgets/1")):
        response = getattr(api, method)(path, content=b"{kaputt", headers={**H, "content-type": "application/json"})
        assert response.status_code == 400 and response.json()["detail"] == "Ungültige Daten.", path


def test_new_creditor_and_mini_transfer_warnings(db):
    from kassensturz.engine.importer import upsert_transactions
    from kassensturz.engine.pipeline import refresh

    account = ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="Bank", type="giro")
    old = (TODAY - timedelta(days=80)).isoformat()
    upsert_transactions(db, account, [
        {"uid": "a", "booking_date": old, "amount_cents": -2000, "counterparty": "Stadtwerke", "purpose": "Abschlag",
         "creditor_id": "DE11ZZZ00000000001"},
        {"uid": "b", "booking_date": (TODAY - timedelta(days=3)).isoformat(), "amount_cents": -4999,
         "counterparty": "Unbekannte Inkasso GmbH", "purpose": "Forderung 4711", "creditor_id": "DE22ZZZ00000000002"},
        {"uid": "c", "booking_date": (TODAY - timedelta(days=2)).isoformat(), "amount_cents": 1,
         "counterparty": "Support Team", "purpose": "Bitte sofort 0900-123456 anrufen"},
        {"uid": "d", "booking_date": (TODAY - timedelta(days=2)).isoformat(), "amount_cents": 50,
         "counterparty": "Stadtwerke", "purpose": "Rest"},  # a known sender: no warning
    ], "csv")
    refresh(db, TODAY, full=True)
    rows = {r["type"]: r for r in db.all("SELECT * FROM insights WHERE type IN ('new_creditor', 'mini_transfer')")}
    assert set(rows) == {"new_creditor", "mini_transfer"}
    creditor, mini = rows["new_creditor"], rows["mini_transfer"]
    assert creditor["title"] == "Neue Lastschrift von einem unbekannten Gläubiger" and "Inkasso" in creditor["subject"]
    assert mini["title"] == "Mini-Überweisung mit Text" and mini["subject"] == "Support Team"
    for row in rows.values():
        assert "0900" not in row["title"] + row["body"] and "Forderung" not in row["title"] + row["body"]
    assert len(db.all("SELECT 1 FROM insights WHERE type='mini_transfer'")) == 1
    listed = {i["kind"]: i for i in list_insights(db)}
    assert listed["new_creditor"]["url"].startswith("#/buchungen?tx=") and listed["mini_transfer"]["severity"] == "warn"


# -- docs/api-contract.md: the documented shapes are the real ones -------------------------------

CATEGORY_INFO = {"category_id", "category", "category_kind", "group_key", "group", "icon"}
SHAPES = {
    "account": {"id", "name", "institution", "type", "currency", "balance_cents", "balance_date", "include_liquid",
                "include_networth", "hidden", "shared", "holders", "demo", "sort", "connection_id", "low_balance_cents",
                "low_balance_effective", "created_at", "iban", "connection_type", "connection_name", "connection_status",
                "connection_last_sync_at", "pending", "manual"},
    "booking": {"id", "account_id", "booking_date", "amount_cents", "currency", "counterparty", "merchant", "merchant_key",
                "category_src", "is_transfer", "excluded", "status", "note", "tags", "tag_list", "contract_id", "source",
                "sender_text", "account_name", "account_shared", "emails", "split", "part_amount_cents",
                "transfer_account_id", "transfer_account_name", "cash_book"} | CATEGORY_INFO,
    "booking_detail_extra": {"value_date", "counterparty_iban", "booking_text", "creditor_id", "mandate_ref", "merchant_override",
                             "transfer_peer_id", "transfer_account_id", "wallet", "contract", "peer", "similar", "similar_count",
                             "splits", "can_split"},
    "event": {"date", "amount", "name", "contract_id", "category_id", "category", "group_key", "icon", "is_salary", "variable",
              "overdue"},
    "forecast": {"today", "period", "balance", "pending", "income_in", "fixed_out", "buffer", "reserve", "reserve_monthly",
                 "reserve_in_free", "free", "per_day", "pace", "spent_variable", "projected_end", "shortfall", "status",
                 "period_lowest", "lowest", "runway", "monthly_net", "curve", "upcoming", "has_salary", "accounts",
                 "usual_rest", "salary_late", "reserve_held", "pace_excluded"},
    "forecast_period": {"start", "end", "mode", "label", "label_month", "salary_date", "days_total", "days_left", "days_elapsed"},
    "period": {"start", "end", "mode", "label_month", "label", "label_short", "salary_date", "days_total", "days_elapsed", "running"},
    "summary": {"start", "end", "income", "expenses", "saved", "net", "fixed", "variable", "count", "savings_rate", "groups", "incomes",
                "income_fixed", "income_variable"},
    "budget": {"category_id", "key", "name", "icon", "group_key", "amount", "rollover", "carry", "available", "spent", "left",
               "projected", "per_day", "ratio", "state", "nested_in", "refunded"},
    "contract": {"id", "name", "merchant_key", "account_id", "account_name", "account_shared", "direction", "interval",
                 "interval_label", "amount_cents", "monthly", "yearly", "variable", "first_date", "last_date", "next_date", "due_day",
                 "occurrences", "status", "is_salary", "user_salary", "user_state", "user_name", "user_category_id", "notice_kind",
                 "cancel_notice_days", "term_end", "effective_term_end", "cancel_by", "cancel_text", "provider_email",
                 "provider_address", "price_history", "price_increase", "price_notice", "reserve", "note", "manual",
                 "cancelled_at", "created_at", "updated_at", "user_interval", "user_amount_cents", "interval_auto",
                 "amount_auto"} | CATEGORY_INFO,
    "insight": {"id", "type", "kind", "severity", "title", "subject", "body", "date", "dismissed", "data", "url"},
    "goal": {"id", "name", "icon", "target", "saved", "saved_manual", "account_id", "account_name", "deadline", "deadline_month",
             "created_at", "progress", "months_left", "per_month_needed", "expected_now", "status", "archived", "sort"},
    "overview": {"today", "has_data", "demo", "test_instance", "forecast", "summary", "attention", "upcoming_week",
                 "upcoming_week_count", "upcoming_week_sum", "hints", "hints_count", "budgets_at_risk", "budgets_count",
                 "budgets_ok_count", "budgets_left", "liquid", "goal_top", "setup", "last_sync_at", "connections_count",
                 "unlocked", "jobs", "accounts", "insights", "budgets", "emergency", "security"},
    "settings": {"period_mode", "buffer_cents", "owner_name", "partner_name", "emergency_months", "sync_hours",
                 "auto_sync", "version", "reserve_in_free", "low_balance_cents", "push_types", "saver_allowance_cents", "intro_seen", "setup_dismissed",
                 "salary_confirmed", "push_details", "idle_lock_minutes", "auto_unlock", "auto_unlock_text",
                 "auto_unlock_command", "data_dir"},
    "review": {"period", "offset", "income", "expenses", "saved", "net", "left", "savings_rate", "typical", "net_rank",
               "groups_top", "contracts_new", "price_increases", "budgets", "income_moved"},
    "wealth": {"total", "groups", "history", "change_30", "change_since_start", "positions", "emergency", "capital_income_ytd",
               "capital_income_year", "saver_allowance"},
    "category_report": {"category", "period", "offset", "first_offset", "series", "current_total", "current_fixed",
                        "average", "typical", "typical_fixed", "typical_variable", "subcategories", "merchants", "bookings",
                        "budget"},
    "trend_row": {"start", "end", "label_month", "label_short", "offset", "income", "expenses", "saved", "net", "left", "fixed",
                  "running"},
}


def test_response_shapes_match_the_contract(demo):
    overview = demo.get("/api/overview").json()
    assert set(overview) == SHAPES["overview"]
    assert set(overview["forecast"]) == SHAPES["forecast"]
    assert set(overview["forecast"]["period"]) == SHAPES["forecast_period"]
    assert set(overview["forecast"]["upcoming"][0]) == SHAPES["event"]
    assert set(overview["summary"]) == SHAPES["summary"]
    assert set(overview["budgets"][0]) == SHAPES["budget"]
    assert set(overview["goal_top"]) == SHAPES["goal"]
    assert set(demo.get("/api/accounts").json()[0]) == SHAPES["account"]
    booking = demo.get("/api/transactions?limit=1").json()["items"][0]
    assert set(booking) == SHAPES["booking"]
    assert set(demo.get(f"/api/transactions/{booking['id']}").json()) == SHAPES["booking"] | SHAPES["booking_detail_extra"]
    contracts = demo.get("/api/contracts").json()
    assert set(contracts) == {"items", "reserve", "monthly_out", "yearly_out", "monthly_savings", "monthly_in", "subscriptions_yearly"}
    assert all(set(c) == SHAPES["contract"] for c in contracts["items"])
    assert set(demo.get(f"/api/contracts/{contracts['items'][0]['id']}").json()) == SHAPES["contract"] | {"bookings", "upcoming"}
    assert all(set(i) == SHAPES["insight"] for i in demo.get("/api/insights").json())
    budgets = demo.get("/api/budgets").json()
    assert set(budgets) == {"period", "offset", "items", "total", "suggestions"} and set(budgets["period"]) == SHAPES["period"]
    assert set(budgets["total"]) == {"available", "spent", "left", "count"}
    assert set(demo.get("/api/settings").json()) == SHAPES["settings"]
    review = demo.get("/api/review?month=2026-11").json()
    assert set(review) == SHAPES["review"] and set(review["period"]) == SHAPES["period"]
    assert set(demo.get("/api/wealth").json()) == SHAPES["wealth"]
    report = demo.get("/api/analysis/category/2?by=period&months=3").json()
    assert set(report) == SHAPES["category_report"] and set(report["period"]) == SHAPES["period"]
    assert all(set(row) == SHAPES["trend_row"] for row in demo.get("/api/analysis/trend?by=period&months=3").json())
    period = demo.get("/api/analysis/period").json()
    assert SHAPES["period"] <= set(period) and SHAPES["summary"] <= set(period)


def test_the_overview_shows_the_most_important_hints(api):
    db = ks_db(api)
    rows = (("refund:1", "refund", "good", TODAY), ("unusual:2", "unusual", "info", TODAY),
            ("overdrawn:3", "overdrawn", "alert", TODAY - timedelta(days=3)),
            ("newcreditor:4", "new_creditor", "warn", TODAY - timedelta(days=5)))
    for key, type_, severity, day in rows:
        db.execute("INSERT INTO insights(key, type, severity, title, subject, body, data, date, created_at) "
                   "VALUES(?, ?, ?, 'T', '', 'b', '{}', ?, '2026-11-30T08:00:00Z')", (key, type_, severity, day.isoformat()))
    overview = api.get("/api/overview").json()
    assert [h["kind"] for h in overview["hints"]] == ["new_creditor", "overdrawn"] and overview["hints_count"] == 4
    assert [i["kind"] for i in api.get("/api/insights").json()][:2] == ["refund", "unusual"]  # the full list: newest first


@pytest.mark.parametrize("path, body", [
    ("/api/transactions", {"account_id": "abc", "amount": "5"}),
    ("/api/transactions", {"account_id": True, "amount": "5"}),
    ("/api/transactions", {"account_id": 99999, "amount": "5"}),
    ("/api/transactions", {"account_id": 1, "amount": "5", "category_id": "x"}),
    ("/api/transactions", {"account_id": 1, "amount": "5", "category_id": 99999}),
    ("/api/contracts", {"name": "Abo", "amount": "5", "interval": "monthly", "next_date": "2026-12-01", "category_id": "x"}),
    ("/api/contracts", {"name": "Abo", "amount": "5", "interval": "monthly", "next_date": "2026-12-01", "account_id": 99999}),
    ("/api/contracts", {"name": "Abo", "amount": "5", "interval": "monthly", "next_date": "2026-12-01", "direction": "rein"}),
    ("/api/contracts", {"name": ["Abo"], "amount": "5", "interval": "monthly", "next_date": "2026-12-01"}),
    ("/api/contracts", {"name": "Abo", "amount": "5", "interval": "täglich", "next_date": "2026-12-01"}),
    ("/api/categories", {"parent_id": "abc", "name": "Neu"}),
    ("/api/rules", {"pattern": "rewe", "category_id": "x"}),
    ("/api/rules", {"pattern": "rewe", "category_id": 2, "amount_sign": 5}),
])
def test_ids_in_bodies_are_checked(demo, path, body):
    response = demo.post(path, json=body, headers=H)
    assert response.status_code == 400 and isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("body", [{"excluded": "ja"}, {"transfer": 1}, {"note": 5}, {"merchant": None}, {"tags": 5},
                                  {"category_id": "abc"}, {"category_id": 99999}, {"learn": "yes", "category_id": 2}])
def test_booking_changes_are_typed(demo, body):
    booking = demo.get("/api/transactions?limit=1").json()["items"][0]
    response = demo.patch(f"/api/transactions/{booking['id']}", json=body, headers=H)
    assert response.status_code == 400 and isinstance(response.json()["detail"], str)


def test_a_manual_contract_round_trip(demo):
    groups = {g["key"]: g["id"] for g in demo.get("/api/categories").json()}
    account = demo.get("/api/accounts").json()[0]["id"]
    created = demo.post("/api/contracts", json={"name": "  Zeitung ", "amount": "19,90", "interval": "monthly",
                                                "next_date": "2026-12-05", "category_id": groups["freizeit"],
                                                "account_id": account}, headers=H)
    assert created.status_code == 200
    contract = demo.get(f"/api/contracts/{created.json()['id']}").json()
    assert (contract["name"], contract["amount_cents"], contract["manual"], contract["account_id"]) == ("Zeitung", -1990, 1, account)
    assert demo.delete(f"/api/contracts/{contract['id']}", headers=H).status_code == 200
    assert demo.get(f"/api/contracts/{contract['id']}").status_code == 404


@pytest.mark.parametrize("value", [0, 1, 150000, 300000, -100000, "200000", 200000.0, 1000.0, None, True, False, [200000],
                                   {"cents": 200000}, "2.000 €"])
def test_the_saver_allowance_is_only_one_of_two_values(api, value):
    """Sparer-Pauschbetrag (api-contract §3.16): exactly 100000 or 200000 as a JSON integer; nothing is stored else."""
    response = api.patch("/api/settings", json={"saver_allowance_cents": value}, headers=H)
    assert response.status_code == 400 and response.json()["detail"] == "Sparer-Pauschbetrag: bitte 1.000 € oder 2.000 € wählen."
    assert ks_db(api).get_setting("saver_allowance_cents") is None
    assert api.get("/api/settings").json()["saver_allowance_cents"] == 100000


def test_the_saver_allowance_round_trip_and_a_bad_stored_value(api):
    for value in (200000, 100000):
        assert api.patch("/api/settings", json={"saver_allowance_cents": value}, headers=H).json() == {"ok": True}
        assert api.get("/api/settings").json()["saver_allowance_cents"] == value
    ks_db(api).set_setting("saver_allowance_cents", 123456)  # from an older version: the default is reported
    assert api.get("/api/settings").json()["saver_allowance_cents"] == 100000
    assert api.get("/api/wealth").json()["saver_allowance"] == 100000


def test_capital_income_counts_split_parts(demo):
    """A split dividend counts only its Kapitalertrag part (B07)."""
    db = ks_db(demo)
    before = demo.get("/api/wealth").json()["capital_income_ytd"]
    capital = db.scalar("SELECT id FROM categories WHERE key='kapitalertrag'")
    other = db.scalar("SELECT id FROM categories WHERE key='sonstige_einnahmen'")
    tx = db.one("""SELECT id, amount_cents FROM transactions WHERE category_id=? AND status='booked' AND amount_cents>=200
                   AND booking_date>='2026-01-01' ORDER BY id LIMIT 1""", (capital,))
    part = tx["amount_cents"] // 2
    body = {"parts": [{"category_id": other, "amount_cents": tx["amount_cents"] - part}, {"category_id": capital, "amount_cents": part}]}
    assert demo.put(f"/api/transactions/{tx['id']}/split", json=body, headers=H).status_code == 200
    assert demo.get("/api/wealth").json()["capital_income_ytd"] == before - (tx["amount_cents"] - part)
