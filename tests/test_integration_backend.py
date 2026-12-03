"""Backend integration (task I2): what the rebuilt pages needed from the API, each documented in
docs/api-contract.md. Session lock, booking note, a fair „üblich“, budget totals, contract fixes, settings,
rule masking, pinned devices, attention and forecast fields, the neutral self-check flag, automatic fetching,
the Tailnet-Lock decision in `kassensturz check` and the bank's longest consent."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import kassensturz
from kassensturz import security
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import MIGRATIONS, Database
from kassensturz.demo import TIGHT_BUDGETS, load_demo, tight_amount
from kassensturz.engine import recurring, reports
from kassensturz.engine.analysis import Classifier
from kassensturz.engine.budgets import budget_status, budget_total
from kassensturz.engine.forecast import current_period, period_list
from kassensturz.engine.importer import ensure_account, upsert_transactions
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.taxonomy import seed_categories
from kassensturz.engine.text import add_months, mask_ibans_in_text

from .auth_helpers import fast_scrypt
from .eb_fake import in_days
from .gate_helpers import AllClear, gate_client
from .test_api import add_eb, fake_eb  # noqa: F401 - fixture
from .test_redesign import FULL_IBAN, H, PASSWORD, TODAY, api, contract_named, demo, fast_hashing, frozen, ks_db  # noqa: F401

A = {**H, "X-Kassensturz-Activity": "1"}


class Clock:
    """Stands in for the `time` module inside kassensturz.security."""

    def __init__(self):
        self.now = time.time()

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(security, "time", fake)
    return fake


def demo_db(day: date) -> Database:
    db = Database(":memory:")
    seed_categories(db)
    load_demo(db, day)
    return db


# -- 1. POST /api/auth/lock ------------------------------------------------------------------------


def test_the_client_can_lock_its_own_session(api, clock):
    assert api.get("/api/overview").status_code == 200
    assert api.post("/api/auth/lock").status_code == 403  # CSRF header like every other POST
    assert api.get("/api/overview").status_code == 200  # nothing happened
    response = api.post("/api/auth/lock", headers=H)
    assert response.status_code == 200 and response.json() == {"ok": True}
    locked = api.get("/api/overview", headers=A)
    assert locked.status_code == 401 and locked.json()["locked"] is True and "login" not in locked.json()
    auth = api.get("/api/auth/state").json()
    assert auth["logged_in"] is True and auth["locked"] is True
    # Idempotent and harmless for a locked session; the activity header does not wake it.
    assert api.post("/api/auth/lock", headers=A).json() == {"ok": True}
    assert api.get("/api/accounts", headers=A).status_code == 401
    # A longer idle time does not open a session that was locked on purpose.
    ks_db(api).set_setting("idle_lock_minutes", 15)
    assert api.get("/api/accounts", headers=A).status_code == 401
    # Step-up is refused while locked; only the password opens it again.
    assert api.post("/api/auth/confirm", json={"password": PASSWORD}, headers=H).json()["locked"] is True
    assert api.post("/api/auth/unlock", json={"password": "falsch-falsch-1"}, headers=H).status_code == 401
    assert api.get("/api/accounts", headers=A).status_code == 401
    assert api.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H).status_code == 200
    assert api.get("/api/accounts", headers=A).status_code == 200
    assert api.get("/api/auth/state").json()["locked"] is False
    # The unlocked session follows the normal idle timer again.
    clock.now += 200
    assert api.get("/api/overview").status_code == 200


def test_locking_touches_only_the_own_session_and_keeps_protective_actions(api, clock):
    other = TestClient(api.app)
    assert other.post("/api/auth/login", json={"password": PASSWORD}, headers=H).status_code == 200
    assert api.post("/api/auth/lock", headers=H).status_code == 200
    assert other.get("/api/overview").status_code == 200  # the other device stays open
    sessions = other.get("/api/sessions").json()
    assert sorted(s["locked"] for s in sessions) == [False, True]
    # A locked session can still end itself, the session list and the Notfall-Sperre stay possible.
    assert api.post("/api/auth/logout", headers=H).status_code == 200
    assert api.post("/api/auth/lock", headers=H).json() == {"ok": True}  # no session: nothing to lock
    assert api.get("/api/overview").json()["login"] is True


def test_a_lock_ends_a_fresh_step_up(api):
    ks = api.app.state.ks
    info = ks.security.session(api.cookies.get("ks_session"))
    assert ks.security.step_up_ok(info)  # just logged in
    ks.security.lock_session(info)
    again = ks.security.session(api.cookies.get("ks_session"))
    assert again.locked and not ks.security.step_up_ok(again) and again.step_up_at == 0
    ks.security.mark_auth(again)
    assert not ks.security.session(api.cookies.get("ks_session")).locked


# -- 2. POST /api/transactions with a note ---------------------------------------------------------


def test_a_new_booking_takes_its_note(api):
    # A manual account that is no cash book (the test's frozen today lies before the account's real creation day).
    account = api.post("/api/accounts", json={"name": "Haushaltskasse", "type": "other"}, headers=H).json()["id"]
    created = api.post("/api/transactions", json={"account_id": account, "amount": "12,50", "direction": "out",
                                                  "note": "Geschenk für Lena"}, headers=H)
    assert created.status_code == 200
    assert api.get(f"/api/transactions/{created.json()['id']}").json()["note"] == "Geschenk für Lena"
    plain = api.post("/api/transactions", json={"account_id": account, "amount": "1", "note": None}, headers=H)
    assert api.get(f"/api/transactions/{plain.json()['id']}").json()["note"] == ""
    exact = api.post("/api/transactions", json={"account_id": account, "amount": "1", "note": "x" * 500}, headers=H)
    assert exact.status_code == 200
    before = api.get("/api/transactions").json()["total"]
    for note in ("x" * 501, 5, ["a"], {"a": 1}, True):
        response = api.post("/api/transactions", json={"account_id": account, "amount": "1", "note": note}, headers=H)
        assert response.status_code == 400 and isinstance(response.json()["detail"], str), note
    assert api.get("/api/transactions").json()["total"] == before  # nothing stored on a refusal


# -- 3. a fair „üblich“ for the running period ---------------------------------------------------------


def test_rent_a_day_earlier_is_not_eleven_times_as_much():
    """The demo case from the Ausgaben report: on 1 December 2026 (day 5 of 27) the rent came on day 5, in the
    period before on day 7. The old same-day cut said „üblich 183 €“ against 1.991 € and Wohnen 0 €."""
    today = date(2026, 12, 1)
    db = demo_db(today)
    periods = period_list(db, today)
    report = reports.period_report(db, periods[0], None, today, periods)
    assert (report["days_elapsed"], report["days_total"], report["history_periods"]) == (5, 27, 6)
    assert (report["expenses"], report["fixed"], report["variable"]) == (199106, 180290, 18816)
    old = reports._avg([reports._summary(db, p, today, Classifier(db), None, 5)["expenses"]
                        for p in reports._history(db, periods, 0)])
    assert old == 18305  # what the page showed: „11-mal so viel wie üblich“
    assert (report["typical_variable"], report["typical_fixed"]) == (18305, 213519)
    assert report["typical_spent"] == report["typical_variable"] + min(report["fixed"], report["typical_fixed"]) == 198595
    assert abs(report["expenses"] / report["typical_spent"] - 1) <= 0.05  # „wie üblich“
    wohnen = next(g for g in report["groups"] if g["key"] == "wohnen")
    assert (wohnen["total"], wohnen["fixed"], wohnen["variable"]) == (165000, 165000, 0)
    assert wohnen["typical"] == 165000 and wohnen["typical_variable"] == 0 and wohnen["typical_fixed"] > 165000
    for group in report["groups"]:
        assert group["fixed"] + group["variable"] == group["total"]
        assert group["typical"] == group["typical_variable"] + min(group["fixed"], group["typical_fixed"])
    category = reports.category_period_report(db, wohnen["id"], today, 6, 0, None)
    assert category["current_total"] == category["current_fixed"] == 165000 and category["typical"] == 165000
    db.close()


def test_only_fixed_costs_above_a_whole_usual_period_count_as_more():
    # Flexible spending as usual, fixed costs within a whole usual period: „wie üblich“.
    assert reports._fair_typical(10000, 150000, 120000) == 130000
    # A yearly insurance on top: more than usual, and only because of the fixed costs.
    typical = reports._fair_typical(10000, 150000, 190000)
    assert typical == 160000 and 10000 + 190000 > typical
    assert reports._fair_typical(None, 150000, 0) is None and reports._fair_typical(100, None, 0) is None


def test_past_periods_compare_whole_periods(demo):
    past = demo.get("/api/analysis/period?offset=-1").json()
    assert past["running"] is False
    assert past["typical_spent"] == past["avg_expenses"]
    assert abs(past["typical_fixed"] + past["typical_variable"] - past["typical_spent"]) <= 1  # rounding only
    for group in past["groups"]:
        assert group["typical"] == group["average"]
    running = demo.get("/api/analysis/period").json()
    assert running["typical_spent"] == running["typical_variable"] + min(running["fixed"], running["typical_fixed"])
    wohnen = next(c["id"] for c in demo.get("/api/categories").json() if c["key"] == "wohnen")
    category = demo.get(f"/api/analysis/category/{wohnen}?by=period").json()
    assert {"current_fixed", "typical_fixed", "typical_variable"} <= set(category)
    assert category["typical"] == category["typical_variable"] + min(category["current_fixed"], category["typical_fixed"])


# -- 4. budgets: one total, „wird knapp“ in the demo -------------------------------------------------


def test_a_sub_category_budget_is_not_counted_twice(api):
    cats = {c["key"]: c for c in api.get("/api/categories").json()}
    essen = cats["essen"]
    delivery = next(c for c in essen["children"] if c["key"] == "lieferdienst")
    account = api.post("/api/accounts", json={"name": "Giro", "type": "giro", "balance": "1000"}, headers=H).json()["id"]
    api.post("/api/transactions", json={"account_id": account, "amount": "30", "direction": "out",
                                        "date": TODAY.isoformat(), "category_id": delivery["id"]}, headers=H)
    assert api.put(f"/api/budgets/{essen['id']}", json={"amount_cents": 20000}, headers=H).status_code == 200
    assert api.put(f"/api/budgets/{delivery['id']}", json={"amount_cents": 5000}, headers=H).status_code == 200
    data = api.get("/api/budgets").json()
    items = {b["category_id"]: b for b in data["items"]}
    assert items[essen["id"]]["spent"] == items[delivery["id"]]["spent"] == 3000  # both see the booking …
    assert items[delivery["id"]]["nested_in"] == essen["id"] and items[essen["id"]]["nested_in"] is None
    assert data["total"] == {"available": 20000, "spent": 3000, "left": 17000, "count": 1}  # … the total once
    assert api.get("/api/overview").json()["budgets_left"] == 17000
    # Without the main budget the sub-category stands on its own.
    api.delete(f"/api/budgets/{essen['id']}", headers=H)
    data = api.get("/api/budgets").json()
    assert data["items"][0]["nested_in"] is None and data["total"]["available"] == 5000
    assert budget_total([]) == {"available": 0, "spent": 0, "left": 0, "count": 0}


@pytest.mark.parametrize("day", ["2026-11-27", "2026-11-28", "2026-12-01", "2026-12-08", "2026-12-15", "2026-12-23",
                                 "2026-12-24", "2027-02-10", "2027-06-30"])
def test_the_demo_budgets_are_fitted_on_any_day(day):
    """api-contract §3.13: the test copy loads the demo on the day it starts, also on the first day of a period. Essen &
    Trinken and Freizeit are fitted to the spending of that day; under the calm „wird knapp“ rule (§2.8: only when the
    projection is clearly over) they are never over and never a false alarm."""
    today = date.fromisoformat(day)
    db = demo_db(today)
    items = budget_status(db, today)
    for item in items:
        if item["key"] in TIGHT_BUDGETS:
            assert item["amount"] % 1000 == 0 and item["amount"] >= 5000 and item["spent"] <= item["available"]
            assert item["state"] != "over"
            if item["state"] == "warn":
                assert item["ratio"] >= 0.8 or item["projected"] > item["available"] * 1.1
    assert {b["key"] for b in items if b["rollover"]} == {"lebensmittel"}
    db.close()


def test_a_tight_amount_is_tight_or_none():
    for spent, projected in ((0, 25780), (1403, 26458), (24714, 31593), (34813, 35865), (22778, 24352), (4000, 4000)):
        amount = tight_amount(spent, projected)
        assert amount is not None and spent <= amount and (spent >= 0.8 * amount or projected > amount)
    assert tight_amount(0, 0) is None  # nothing spent, nothing usual: no believable amount


# -- 5. contracts --------------------------------------------------------------------------------------


def test_after_a_price_increase_the_new_price_counts(demo):
    netflix = contract_named(demo, "Netflix")
    assert netflix["price_increase"]["new"] == 1599
    assert (netflix["amount_cents"], netflix["monthly"], netflix["yearly"]) == (-1599, 1599, 19188)
    listed = demo.get("/api/contracts").json()
    active = [c for c in listed["items"] if c["user_state"] not in ("ignored", "cancelled") and c["status"] != "ended"]
    assert listed["monthly_out"] == sum(c["monthly"] for c in active if c["direction"] == "out"
                                        and c["category_kind"] != "neutral")
    # A cheaper price waits for the median (costs are never understated), and so does an income.
    dates = [date(2026, m, 10) for m in range(5, 12)]
    cheaper = recurring.Detected("out", "x", "X", recurring.BY_KEY["monthly"], [], dates, [-1599] * 6 + [-1399], None, 1, True,
                                 price_history=[{"date": "2026-11-10", "old": -1599, "new": -1399}])
    assert cheaper.amount == -1599
    raise_ = recurring.Detected("in", "x", "X", recurring.BY_KEY["monthly"], [], dates, [1000] * 6 + [1200], None, 1, True,
                                price_history=[{"date": "2026-11-10", "old": 1000, "new": 1200}])
    assert raise_.amount == 1000
    dearer = recurring.Detected("out", "x", "X", recurring.BY_KEY["monthly"], [], dates, [-1000] * 5 + [-1200, -1210], None, 1,
                                True, price_history=[{"date": "2026-10-10", "old": -1000, "new": -1200}])
    assert dearer.amount == -1205  # the median of the new segment only


def test_the_letter_does_not_repeat_the_company_name(demo):
    netflix = contract_named(demo, "Netflix")
    url = f"/api/contracts/{netflix['id']}"
    demo.patch(url, json={"provider_address": "NETFLIX  international b.v.\nKarperstraat 8\n1075 KZ Amsterdam"}, headers=H)
    lines = demo.get(f"{url}/letter").json()["text"].splitlines()
    assert sum(1 for line in lines if line.casefold().split() == ["netflix", "international", "b.v."]) == 1
    assert lines[lines.index("Karperstraat 8") - 1].casefold().startswith("netflix")
    demo.patch(url, json={"provider_address": "Kundenservice\nKarperstraat 8"}, headers=H)
    lines = demo.get(f"{url}/letter").json()["text"].splitlines()
    assert lines[lines.index("Kundenservice") - 1] == "Netflix International B.V."  # a different first line: kept


def test_a_cancelled_contract_has_no_payments_after_its_end(demo, monkeypatch):
    spotify = contract_named(demo, "Spotify")
    assert spotify["notice_kind"] == "monthly" and len(demo.get(f"/api/contracts/{spotify['id']}").json()["upcoming"]) == 6
    demo.patch(f"/api/contracts/{spotify['id']}", json={"user_state": "cancelled"}, headers=H)
    detail = demo.get(f"/api/contracts/{spotify['id']}").json()
    assert detail["cancelled_at"] == TODAY.isoformat() and detail["effective_term_end"] is None
    # „Monatlich kündbar“: the payments due within the month of notice still come (§3.8), then none.
    last = (add_months(TODAY, 1) + timedelta(days=4)).isoformat()
    assert len(detail["upcoming"]) <= 1 and all(d <= last for d in detail["upcoming"])
    curve = demo.get("/api/overview").json()["forecast"]["curve"]
    assert all(point["date"] <= last for point in curve for e in point.get("events", []) if e["name"] == "Spotify")
    # Back to running: the payments come back and the date of the cancellation goes.
    demo.patch(f"/api/contracts/{spotify['id']}", json={"user_state": ""}, headers=H)
    detail = demo.get(f"/api/contracts/{spotify['id']}").json()
    assert len(detail["upcoming"]) == 6 and detail["cancelled_at"] is None

    o2 = contract_named(demo, "O2")  # 1 Monat zum Laufzeitende, term end in 41 days
    running = demo.get(f"/api/contracts/{o2['id']}").json()
    assert any(d > running["effective_term_end"] for d in running["upcoming"])  # it renews unless cancelled
    demo.patch(f"/api/contracts/{o2['id']}", json={"user_state": "cancelled"}, headers=H)
    cancelled = demo.get(f"/api/contracts/{o2['id']}").json()
    end = cancelled["effective_term_end"]
    assert end == running["effective_term_end"] and cancelled["upcoming"]
    assert all(d <= end for d in cancelled["upcoming"])
    # Weeks later, after the deadline: a cancelled contract does not renew, its end stays.
    later = TODAY + timedelta(days=30)
    row = ks_db(demo).one("SELECT * FROM contracts WHERE id=?", (o2["id"],))
    assert recurring.notice(row, later)["effective_term_end"] == end
    assert recurring.notice({**row, "user_state": ""}, later)["effective_term_end"] > end  # a running one renews
    assert all(d.isoformat() <= end for d in recurring.occurrences(row, later, later + timedelta(days=400), later))
    assert recurring.occurrences(row, date(2027, 2, 1), date(2028, 1, 1), date(2027, 2, 1)) == []


def test_a_contract_by_hand_moves_its_date_forward(demo):
    created = demo.post("/api/contracts", json={"name": "Zeitung", "amount": "19,90", "interval": "monthly",
                                                "next_date": "2026-10-20"}, headers=H).json()
    contract = demo.get(f"/api/contracts/{created['id']}").json()
    assert contract["next_date"] == "2026-12-21"  # 20 December is a Sunday: the next business day
    assert contract["status"] == "active" and contract["upcoming"][0] == "2026-12-21"
    assert contract["due_day"] == 20  # the day as entered: the weekend shift never moves later dates
    db = ks_db(demo)
    db.execute("UPDATE contracts SET next_date='2026-11-20' WHERE id=?", (created["id"],))
    refresh(db, TODAY)  # the daily refresh moves a passed date on
    assert db.scalar("SELECT next_date FROM contracts WHERE id=?", (created["id"],)) == "2026-12-21"
    assert demo.get(f"/api/contracts/{created['id']}").json()["upcoming"][:2] == ["2026-12-21", "2027-01-20"]
    # One from an older version without a due day: its own day of month.
    db.execute("UPDATE contracts SET next_date='2026-11-02', due_day=NULL WHERE id=?", (created["id"],))
    assert recurring.roll_manual_contracts(db, TODAY) == 1
    assert db.scalar("SELECT next_date FROM contracts WHERE id=?", (created["id"],)) == "2026-12-02"
    assert recurring.next_on_or_after({"interval": "yearly", "next_date": "2024-03-01", "direction": "out"}, TODAY) == "2027-03-01"
    assert recurring.next_on_or_after({"interval": "weekly", "next_date": "2026-11-30", "direction": "out"}, TODAY) == "2026-11-30"
    # A contract by hand with a booking of its own is left alone.
    account = demo.get("/api/accounts").json()[0]["id"]
    booking = demo.post("/api/transactions", json={"account_id": account, "amount": "19,90"}, headers=H).json()["id"]
    db.execute("UPDATE contracts SET next_date='2026-11-02' WHERE id=?", (created["id"],))
    db.execute("UPDATE transactions SET contract_id=? WHERE id=?", (created["id"], booking))
    assert recurring.roll_manual_contracts(db, TODAY) == 0


# -- 6. settings version, accounts without the placeholder institution -----------------------------


def test_the_settings_carry_the_program_version_read_only(api):
    settings = api.get("/api/settings").json()
    assert settings["version"] == kassensturz.__version__ and re.fullmatch(r"\d+\.\d+\.\d+", settings["version"])
    response = api.patch("/api/settings", json={"version": "9.9.9"}, headers=H)
    assert response.status_code == 400 and response.json()["detail"] == "Unbekannte Einstellung."


def test_accounts_made_by_hand_have_no_placeholder_institution(api):
    plain = api.post("/api/accounts", json={"name": "Bargeld"}, headers=H).json()["id"]
    named = api.post("/api/accounts", json={"name": "Sparbuch", "type": "savings", "institution": "  Sparkasse  Ulm "},
                     headers=H).json()["id"]
    accounts = {a["id"]: a for a in api.get("/api/accounts").json()}
    assert accounts[plain]["institution"] == "" and accounts[plain]["manual"] is True
    assert accounts[named]["institution"] == "Sparkasse Ulm"
    assert api.post("/api/accounts", json={"name": "X", "iban": 12}, headers=H).status_code == 400


def test_old_manuell_rows_are_migrated(tmp_path):
    path = tmp_path / "alt.sqlite"
    con = sqlite3.connect(path)
    for index, sql in enumerate(MIGRATIONS[:5]):
        con.executescript("BEGIN;\n" + sql + f"\nPRAGMA user_version={index + 1};\nCOMMIT;")
    con.executescript("""
        INSERT INTO accounts(external_id, name, institution, type, created_at) VALUES('manual:ab12', 'Bargeld', 'Manuell', 'cash', 'x');
        INSERT INTO accounts(external_id, name, institution, type, created_at) VALUES('csv:DE12', 'Konto', 'Manuell', 'giro', 'x');
        INSERT INTO accounts(external_id, name, institution, type, created_at) VALUES('manual:cd34', 'Depot', 'Comdirect', 'depot', 'x');
    """)
    con.commit()
    con.close()
    db = Database(path)
    assert db.version == len(MIGRATIONS) == 10
    assert [r["institution"] for r in db.all("SELECT institution FROM accounts ORDER BY id")] == ["", "Manuell", "Comdirect"]
    assert "cancelled_at" in db.columns("contracts")
    assert {"tx_id", "category_id", "amount_cents", "sort"} <= db.columns("splits")
    db.close()


# -- 7. rules: IBANs only masked ------------------------------------------------------------------------


def test_rules_never_show_a_full_iban(demo):
    db = ks_db(demo)
    category = demo.get("/api/categories").json()[0]["id"]
    db.execute("INSERT INTO rules(field, op, pattern, category_id, amount_sign, source, created_at) "
               "VALUES('iban', 'equals', 'DE02120300000012345678', ?, 0, 'user', '2026-11-30')", (category,))
    assert demo.post("/api/rules", json={"pattern": "Miete de02 1203 0000 0012 3456 78", "category_id": category},
                     headers=H).status_code == 200
    text = demo.get("/api/rules").text
    assert not FULL_IBAN.search(text) and "120300000012345678" not in text and "0012 3456" not in text
    rules = demo.get("/api/rules").json()
    assert next(r["pattern"] for r in rules if r["field"] == "iban") == "DE…5678"
    assert next(r["pattern"] for r in rules if r["pattern"].startswith("Miete")) == "Miete DE…5678"
    assert mask_ibans_in_text("rewe markt") == "rewe markt" and mask_ibans_in_text("") == ""


# -- 8. pinned devices on the Sicherheit page ------------------------------------------------------------


MAC = {"stable_id": "nMAC1CNTRL", "name": "max-macbook", "label": "Max MacBook (macOS)", "os": "macOS",
       "ips": ["100.64.0.1"]}
PHONE = {"stable_id": "nIPHONE1CNTRL", "name": "iPhone von Max", "label": "iPhone (iOS)", "os": "iOS",
         "ips": ["100.101.102.103", "fd7a:115c:a1e0::1"]}


def test_the_security_page_lists_the_pinned_devices(tmp_path, monkeypatch):
    from kassensturz import security_migration

    fast_scrypt(monkeypatch)
    config = Config(data_dir=tmp_path)
    config.mode = "mac"
    db = Database(":memory:")
    security_migration.prepare(db, tmp_path, tempdir=tmp_path / "none")
    security_migration.finish(db, "ein-ganz-neues-passwort", old_vault_key=None)
    db.set_setting("tailnet", {"host": "mbp-7f3a.tail1234.ts.net", "owner_login": "max@example.com",
                               "self_ips": ["100.64.0.1"], "self_stable_id": "nMAC1CNTRL", "mac_pinned": True,
                               "devices": [PHONE, MAC]})
    app = create_app(config, db=db, scheduler=False, checks=AllClear())
    with gate_client(app, PHONE) as phone:
        assert phone.post("/api/auth/login", json={"password": "ein-ganz-neues-passwort"}, headers=H).status_code == 200
        phone.get("/api/overview", headers=A)
        status = phone.get("/api/security/status").json()
        assert status["devices_note"] is None
        devices = {d["name"]: d for d in status["devices"]}
        assert set(devices) == {"iPhone von Max", "max-macbook"}
        assert all(set(d) == {"name", "os", "this_mac", "last_seen"} for d in devices.values())
        assert devices["iPhone von Max"]["os"] == "iOS" and devices["iPhone von Max"]["this_mac"] is False
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", devices["iPhone von Max"]["last_seen"])
        assert devices["max-macbook"] == {"name": "max-macbook", "os": "macOS", "this_mac": True, "last_seen": None}
        # Read-only: there is no way to change the list over the network.
        assert phone.post("/api/security/devices", json={}, headers=H).status_code == 404
        assert phone.delete("/api/security/status", headers=H).status_code == 404
    db.close()


def test_outside_the_mac_there_are_no_pinned_devices(api):
    status = api.get("/api/security/status").json()
    assert status["devices"] == [] and status["devices_note"] == "Freigegebene Geräte gibt es nur in der Installation auf deinem Mac."


# -- 9. attention rows and forecast events --------------------------------------------------------------


def test_attention_rows_carry_the_last_fetch(api):
    db = ks_db(api)
    db.execute("INSERT INTO connections(type, name, config, status, last_sync_at, created_at) "
               "VALUES('enablebanking', 'DKB', ?, 'error', '2026-11-27T08:00:00Z', '2026-11-01T00:00:00Z')",
               (json.dumps({"app_id": "a", "checked_at": "2026-11-01"}),))
    attention = api.get("/api/overview").json()["attention"]
    assert attention and attention[0]["last_sync_at"] == "2026-11-27T08:00:00Z"


def test_the_salary_event_lands_on_the_salary_date(demo):
    forecast = demo.get("/api/overview").json()["forecast"]
    salary_date = forecast["period"]["salary_date"]
    assert salary_date == "2026-12-24"
    point = next(p for p in forecast["curve"] if p["date"] == salary_date)
    assert any(e["is_salary"] for e in point["events"])
    salaries = [p["date"] for p in forecast["curve"] for e in p.get("events", []) if e["is_salary"]]
    assert salaries[0] == salary_date  # the first salary in the curve is the one that starts the next period
    assert all(isinstance(e["is_salary"], bool) for p in forecast["curve"] for e in p.get("events", []))


# -- 11. automatic fetching: a global off, 6/12/24 hours ------------------------------------------------


def _ago(hours: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))


def test_automatic_fetching_can_be_switched_off_for_all(api):
    ks = api.app.state.ks
    connection_id = add_eb(api)
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?", (_ago(30), connection_id))
    assert api.get("/api/settings").json()["auto_sync"] is True and ks.sync.due() == [connection_id]
    assert api.get("/api/connections").json()[0]["auto_hours"] == 6
    assert api.patch("/api/settings", json={"auto_sync": False}, headers=H).status_code == 200
    assert api.get("/api/settings").json()["auto_sync"] is False
    assert ks.sync.due() == [] and api.get("/api/connections").json()[0]["auto_hours"] is None
    assert api.get("/api/connections").json()[0]["auto_sync"] is True  # the connection's own switch is unchanged
    assert api.patch("/api/settings", json={"auto_sync": True}, headers=H).status_code == 200
    assert ks.sync.due() == [connection_id]
    for bad in ("aus", 0, None, 1):
        assert api.patch("/api/settings", json={"auto_sync": bad}, headers=H).status_code == 400


def test_fetching_every_6_12_or_24_hours(api):
    ks = api.app.state.ks
    connection_id = add_eb(api)
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?", (_ago(8), connection_id))
    assert api.patch("/api/settings", json={"sync_hours": 12}, headers=H).status_code == 200
    assert api.get("/api/settings").json()["sync_hours"] == 12
    assert api.get("/api/connections").json()[0]["auto_hours"] == 12 and ks.sync.due() == []
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?", (_ago(13), connection_id))
    assert ks.sync.due() == [connection_id]
    assert api.patch("/api/settings", json={"sync_hours": 24.0}, headers=H).status_code == 200
    assert api.get("/api/settings").json()["sync_hours"] == 24 and ks.sync.due() == []
    for bad in (0, 3, 5.9, 6.5, 8, 48, "6", True, [6]):
        response = api.patch("/api/settings", json={"sync_hours": bad}, headers=H)
        assert response.status_code == 400 and response.json()["detail"] == "Automatisch abrufen: bitte alle 6, 12 oder 24 Stunden."
    assert api.patch("/api/settings", json={"sync_hours": None}, headers=H).status_code == 200  # the default: 6
    assert api.get("/api/settings").json()["sync_hours"] is None and ks.sync.due() == [connection_id]
    ks.db.set_setting("sync_hours", 3)  # an older version's value: reported as the default, never more often than 6 h
    assert api.get("/api/settings").json()["sync_hours"] is None
    ks.db.execute("UPDATE connections SET last_sync_at=? WHERE id=?", (_ago(4), connection_id))
    assert ks.sync.due() == []


# -- 13. the bank's longest consent --------------------------------------------------------------------


def test_the_longest_consent_comes_from_the_bank_list(api, fake_eb):  # noqa: F811
    from .eb_fake import FakeResponse

    connection_id = add_eb(api)
    assert api.get("/api/connections").json()[0]["consent_max_days"] is None  # not known before a consent start
    assert api.post(f"/api/connections/{connection_id}/authorize", headers=H).status_code == 200
    assert api.get("/api/connections").json()[0]["consent_max_days"] == 180
    # Kept in plain text: shown while the vault is locked too; never more than Kassensturz asks for.
    api.app.state.ks.security.lock()
    assert api.get("/api/connections").json()[0]["consent_max_days"] == 180
    api.post("/api/auth/unlock", json={"password": PASSWORD}, headers=H)
    fake_eb.routes[("GET", "/aspsps")] = FakeResponse(200, {"aspsps": [
        {"name": "DKB", "country": "DE", "maximum_consent_validity": 90 * 86400}]})
    other = add_eb(api)
    assert api.post(f"/api/connections/{other}/authorize", headers=H).status_code == 200
    listed = {c["id"]: c["consent_max_days"] for c in api.get("/api/connections").json()}
    assert listed == {connection_id: 180, other: 90}
    fake_eb.routes[("GET", "/aspsps")] = FakeResponse(200, {"aspsps": [{"name": "DKB", "country": "DE"}]})
    third = add_eb(api, {"session_id": "sess-9", "accounts": [{"uid": "a"}], "valid_until": in_days(5)})
    assert api.post(f"/api/connections/{third}/authorize", headers=H).status_code == 200
    assert {c["id"]: c["consent_max_days"] for c in api.get("/api/connections").json()}[third] is None
    text = json.dumps(api.get("/api/connections").json())
    assert "PRIVATE" not in text and "app-1" not in text
