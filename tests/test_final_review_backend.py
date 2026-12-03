"""Final review, backend round 1 (F-backend): Hinweis texts and links (B07), the verbatim merchant rename (B08),
IBANs in free text (B12), the 6-period budget suggestions (B13), the Vermögen history (B14), the e-mailed price
notice (B15), the depot price date (B16), `transfers_in` (B17), „Als Vertrag markieren“ (B18), the merchant ranking
(B19), the group name „Sparen & eigene Konten“ (B20), the self-check wording, and „Buchung aufteilen“."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from kassensturz.engine.text import format_day_de

from .conftest import TODAY
from .test_redesign import H, api, contract_named, demo, fast_hashing, frozen, ks_db  # noqa: F401 - fixtures

FULL_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
NUMERIC_DATE = re.compile(r"\d{2}\.\d{2}\.\d{4}")


# -- B07: answer first, „13. Dez.“, the duplicate link ------------------------------------------------------------


def test_the_day_helper_writes_short_german_dates():
    assert format_day_de("2026-12-13", date(2026, 12, 2)) == "13. Dez."
    assert format_day_de("2027-01-03", date(2026, 12, 2)) == "3. Jan. 2027"
    assert format_day_de(date(2026, 3, 1), date(2026, 12, 2)) == "1. März"


def test_no_hinweis_body_of_the_demo_has_a_numeric_date(demo):
    items = demo.get("/api/insights").json()
    assert items
    for item in items:
        assert not NUMERIC_DATE.search(item["body"]), item
        assert ".." not in item["body"], item
        assert "Zeitraum" not in item["body"], item


def test_the_notice_and_budget_bodies_put_the_answer_first(demo):
    items = demo.get("/api/insights").json()
    notice = next(i for i in items if i["type"] == "notice")
    assert re.fullmatch(r"Bis \d{1,2}\. [A-ZÄÖÜ][a-zä]+\.? kündigen, sonst verlängert sich der Vertrag\.", notice["body"])
    # A budget that the usual spending clearly overruns (§2.8): more than 10 % and 20 € over, more than half spent.
    budget, amount = next((b, a) for b in demo.get("/api/budgets").json()["items"] for a in range(5000, 200000, 1000)
                          if b["spent"] / 0.8 < a < 2 * b["spent"] and b["projected"] > 1.1 * a and b["projected"] - a >= 2000)
    assert demo.put(f"/api/budgets/{budget['category_id']}", json={"amount_cents": amount}, headers=H).status_code == 200
    items = demo.get("/api/insights").json()
    tight = [i for i in items if i["type"] == "budget" and i["title"] == "Budget wird knapp"]
    assert tight
    for item in tight:
        # Whole euros like the budget rows (design-spec §1.5): „6 € über Plan … Noch 160 € übrig …“, never cents.
        assert re.fullmatch(r"(\d{1,3}(\.\d{3})*|weniger als 1) € über Plan, wenn du so weitermachst\. "
                            r"Noch (\d{1,3}(\.\d{3})*|weniger als 1) € übrig bis zum Gehalt\.", item["body"]), item
    for item in (i for i in items if i["type"] == "budget"):
        assert not re.search(r"\d,\d{2}\s?€", item["body"]), item


def test_the_review_and_unusual_bodies(demo):
    items = demo.get("/api/insights").json()
    review = next(i for i in items if i["type"] == "review")
    assert re.match(r"Rein [\d.]+ €, raus [\d.]+ €, gespart [\d.]+ €\.", review["body"])
    unusual = next(i for i in items if i["type"] == "unusual")
    # Compared within its category, or (hardly any bookings there) with all spending (ST-11).
    assert re.fullmatch(r"[\d.]+,\d{2} € für .+ – (deine Ausgaben liegen )?sonst meist um [\d.]+ €\.", unusual["body"])


def test_a_duplicate_opens_both_bookings_and_names_the_way_back(demo):
    db = ks_db(demo)
    item = next(i for i in demo.get("/api/insights").json() if i["type"] == "duplicate")
    first, second = item["data"]["transaction_ids"]
    rows = {r["id"]: r for r in db.all("SELECT id, booking_date, merchant_key FROM transactions WHERE id IN (?, ?)",
                                       (first, second))}
    key = rows[first]["merchant_key"]
    assert item["url"] == (f"#/buchungen?merchant={key}&start={rows[first]['booking_date']}"
                           f"&end={rows[second]['booking_date']}")
    listed = demo.get(f"/api/transactions?merchant={key}&start={rows[first]['booking_date']}"
                      f"&end={rows[second]['booking_date']}").json()["items"]
    assert {first, second} <= {b["id"] for b in listed}
    assert item["body"].startswith("Zweimal ") and "8 Wochen" in item["body"]


def test_a_stored_hinweis_gets_the_new_body_at_the_next_refresh(demo):
    db = ks_db(demo)
    row = db.one("SELECT id, key FROM insights WHERE type='notice'")
    db.execute("UPDATE insights SET body='Wer kündigen will, muss das bis 13.12.2026 tun.' WHERE id=?", (row["id"],))
    demo.post("/api/refresh", headers=H)
    assert db.scalar("SELECT body FROM insights WHERE key=?", (row["key"],)).startswith("Bis ")


# -- B08: the owner's merchant name is used verbatim ------------------------------------------------------------------


def test_a_renamed_merchant_stays_as_typed(demo):
    db = ks_db(demo)
    tx = db.one("SELECT id FROM transactions WHERE merchant='Rossmann' ORDER BY id LIMIT 1")
    assert tx is not None
    assert demo.patch(f"/api/transactions/{tx['id']}", json={"merchant": "Rossmann Drogerie"}, headers=H).status_code == 200
    detail = demo.get(f"/api/transactions/{tx['id']}").json()
    assert detail["merchant"] == "Rossmann Drogerie" and detail["merchant_key"] == "rossmanndrogerie"
    assert detail["category"] == "Drogerie"  # the brand's category guess still applies
    demo.patch(f"/api/transactions/{tx['id']}", json={"merchant": "Mein   Drogeriemarkt"}, headers=H)
    assert demo.get(f"/api/transactions/{tx['id']}").json()["merchant"] == "Mein Drogeriemarkt"
    others = db.scalar("SELECT COUNT(*) FROM transactions WHERE merchant='Rossmann' AND id<>?", (tx["id"],))
    assert others > 0  # only this booking changed
    demo.patch(f"/api/transactions/{tx['id']}", json={"merchant": ""}, headers=H)
    assert demo.get(f"/api/transactions/{tx['id']}").json()["merchant"] == "Rossmann"


def test_a_receipt_matched_paypal_booking_still_shows_the_brand(db):
    from kassensturz.engine.categorize import normalize_and_categorize
    from kassensturz.engine.importer import ensure_account, upsert_transactions
    from kassensturz.engine.matching import match_emails

    account = ensure_account(db, connection_id=None, external_id="x", name="Giro", institution="", type="giro")
    upsert_transactions(db, account, [{"booking_date": "2026-11-20", "amount_cents": -1099,
                                      "counterparty": "PayPal Europe S.a.r.l. et Cie S.C.A", "purpose": "1044 PP.4412.PP"}],
                        "csv")
    normalize_and_categorize(db)
    db.execute("INSERT INTO emails(message_id, date, sender_name, sender_addr, subject, amounts, merchant_hint, kind, "
               "created_at) VALUES('m', '2026-11-20', 'PayPal', 'service@paypal.de', 'Sie haben eine Zahlung gesendet', "
               "'[1099]', 'Spotify AB', 'paypal', 'x')")
    assert match_emails(db, date(2026, 11, 21)) == 1
    normalize_and_categorize(db)
    row = db.one("SELECT merchant, merchant_override FROM transactions")
    assert row["merchant_override"] == "Spotify" and row["merchant"] == "Spotify"  # brand-normalised hint


# -- B12: no full IBAN in any response, also inside a text -------------------------------------------------------


def test_an_iban_in_a_purpose_or_note_never_leaves_the_server(demo):
    db = ks_db(demo)
    account = db.scalar("SELECT id FROM accounts WHERE name='DKB Girokonto'")
    created = demo.post("/api/transactions", json={
        "account_id": account, "amount": "900", "date": (TODAY - timedelta(days=2)).isoformat(),
        "counterparty": "Vermieter DE91500105175407324931", "purpose": "Miete DE91500105175407324931",
        "note": "an DE91 5001 0517 5407 3249 31 überwiesen"}, headers=H).json()["id"]
    demo.patch(f"/api/transactions/{created}", json={"merchant": "Konto DE91500105175407324931"}, headers=H)
    demo.post("/api/refresh", headers=H)
    contract = db.scalar("SELECT id FROM contracts LIMIT 1")
    db.execute("UPDATE transactions SET purpose='Beitrag DE91500105175407324931' WHERE contract_id=?", (contract,))
    paths = ["/api/transactions?limit=500", f"/api/transactions/{created}", "/api/transactions?q=Miete",
             f"/api/contracts/{contract}", "/api/contracts", "/api/analysis/period", "/api/analysis/merchants",
             "/api/overview", "/api/insights", f"/api/review?month={TODAY.strftime('%Y-%m')}", "/api/tags",
             "/api/rules", f"/api/analysis/category/{db.scalar('SELECT category_id FROM transactions WHERE id=?', (created,))}"
             "?by=period"]
    for path in paths:
        text = demo.get(path).text
        found = FULL_IBAN.search(text)
        assert not found, (path, found.group(0) if found else None)
    detail = demo.get(f"/api/transactions/{created}").json()
    assert detail["sender_text"] == "Miete DE…4931" and "DE…4931" in detail["note"]
    assert detail["counterparty"] == "Vermieter DE…4931" and detail["merchant"] == "Konto DE…4931"


def test_the_csv_import_answer_masks_ibans_too(api):
    from .test_connectors import DKB_GIRO

    answer = api.post("/api/import/csv", files={"file": ("dkb.csv", DKB_GIRO.encode(), "text/csv")}, headers=H)
    assert answer.status_code == 200 and not FULL_IBAN.search(answer.text)


# -- B13: budget suggestions over the last 6 complete periods -------------------------------------------------------


def test_budget_suggestions_average_the_last_six_periods(demo):
    from kassensturz.engine.analysis import Classifier, summarize
    from kassensturz.engine.forecast import period_list

    db = ks_db(demo)
    suggestions = demo.get("/api/budgets").json()["suggestions"]
    assert suggestions
    classifier = Classifier(db)
    periods = period_list(db, TODAY, 6)[1:7]
    assert len(periods) == 6
    for item in suggestions[:3]:
        totals = [next((g["total"] for g in summarize(db, p.start, p.end, classifier)["groups"] if g["key"] == item["key"]), 0)
                  for p in periods]
        assert item["average"] == int(sum(totals) / 6), item


# -- B14: Vermögen history on the same day of month ----------------------------------------------------------------


def test_the_wealth_history_is_today_minus_k_months(demo):
    from kassensturz.engine.wealth import same_day_months_back

    history = demo.get("/api/wealth").json()["history"]
    assert len(history) == 12 and history[-1]["date"] == TODAY.isoformat()
    assert [h["date"] for h in history] == [same_day_months_back(TODAY, 11 - k).isoformat() for k in range(12)]
    assert history[-2]["date"] == "2026-10-30"
    assert same_day_months_back(date(2027, 3, 31), 1) == date(2027, 2, 28)
    assert same_day_months_back(date(2028, 3, 31), 1) == date(2028, 2, 29)


# -- B15: the price change announced by e-mail is on the contract ---------------------------------------------------


def test_the_contract_carries_the_mailed_price_notice(demo):
    db = ks_db(demo)
    mail = db.one("SELECT id, date, subject FROM emails WHERE kind='price_change'")
    swm = contract_named(demo, "Stadtwerke München")
    notice = swm["price_notice"]
    assert notice == {"date": mail["date"], "sender_domain": "swm.de", "subject_text": mail["subject"]}
    assert "@" not in str(notice)
    assert demo.get(f"/api/contracts/{swm['id']}").json()["price_notice"] == notice
    assert contract_named(demo, "Netflix")["price_notice"] is None
    hint = next(i for i in demo.get("/api/insights").json() if i["data"].get("email_id") == mail["id"])
    assert hint["url"] == f"#/vertraege/{swm['id']}?focus=preis"
    assert hint["body"] == ("Für diesen Vertrag wurde per E-Mail eine Preisänderung angekündigt. Bis die neuen Preise "
                            "gelten, darfst du meist kündigen.")
    db.execute("UPDATE emails SET date=? WHERE id=?", ((TODAY - timedelta(days=61)).isoformat(), mail["id"]))
    assert contract_named(demo, "Stadtwerke München")["price_notice"] is None  # only the last 60 days


# -- B17: money from the owner's other accounts into a scope -----------------------------------------------------


def test_transfers_into_the_joint_account(demo):
    shared = demo.get("/api/analysis/period?accounts=shared").json()
    assert shared["transfers_in"] == 115000 and shared["income"] == 0
    assert demo.get("/api/analysis/period").json()["transfers_in"] is None


# -- B18: „Als Vertrag markieren“ ----------------------------------------------------------------------------------


def test_a_contract_from_a_booking_collects_its_later_bookings(demo):
    db = ks_db(demo)
    rows = db.all("""SELECT id, booking_date, amount_cents, account_id, merchant_key FROM transactions
                     WHERE merchant_key='rewe' AND contract_id IS NULL ORDER BY booking_date""")
    first = rows[0]
    later = next(r for r in rows[1:] if r["account_id"] == first["account_id"]
                 and abs(abs(r["amount_cents"]) - abs(first["amount_cents"])) <= abs(first["amount_cents"]) * 0.2)
    far = next((r for r in rows[1:] if r["account_id"] == first["account_id"]
                and abs(abs(r["amount_cents"]) - abs(first["amount_cents"])) > abs(first["amount_cents"]) * 0.2), None)
    answer = demo.post("/api/contracts", json={"from_transaction": first["id"], "interval": "weekly"}, headers=H)
    assert answer.status_code == 200, answer.text
    contract_id = answer.json()["id"]
    contract = demo.get(f"/api/contracts/{contract_id}").json()
    assert contract["manual"] == 1 and contract["merchant_key"] == "rewe" and contract["name"] == "REWE"
    assert contract["account_id"] == first["account_id"] and contract["direction"] == "out"
    linked = {b["id"] for b in contract["bookings"]}
    assert {first["id"], later["id"]} <= linked
    if far is not None:
        assert far["id"] not in linked
    assert contract["occurrences"] == len(linked) and contract["last_date"] >= later["booking_date"]
    demo.post("/api/refresh", headers=H)
    assert {first["id"], later["id"]} <= {b["id"] for b in demo.get(f"/api/contracts/{contract_id}").json()["bookings"]}


def test_a_contract_from_a_booking_is_refused_for_transfers_and_excluded_ones(demo):
    db = ks_db(demo)
    transfer = db.scalar("SELECT id FROM transactions WHERE is_transfer=1 LIMIT 1")
    answer = demo.post("/api/contracts", json={"from_transaction": transfer}, headers=H)
    assert answer.status_code == 400 and "zwischen deinen Konten" in answer.json()["detail"]
    booking = db.scalar("SELECT id FROM transactions WHERE is_transfer=0 AND contract_id IS NULL LIMIT 1")
    demo.patch(f"/api/transactions/{booking}", json={"excluded": True}, headers=H)
    assert demo.post("/api/contracts", json={"from_transaction": booking}, headers=H).status_code == 400
    assert demo.post("/api/contracts", json={"from_transaction": 999999}, headers=H).status_code == 404
    income = db.scalar("SELECT id FROM transactions WHERE amount_cents>0 AND is_transfer=0 AND excluded=0 "
                       "AND contract_id IS NULL LIMIT 1")
    answer = demo.post("/api/contracts", json={"from_transaction": income}, headers=H)
    assert answer.status_code == 400 and "Einnahme" in answer.json()["detail"]  # income only when said so
    expense = db.scalar("SELECT id FROM transactions WHERE amount_cents<0 AND is_transfer=0 AND excluded=0 "
                        "AND contract_id IS NULL LIMIT 1")
    assert demo.post("/api/contracts", json={"from_transaction": expense, "direction": "in"}, headers=H).status_code == 400
    made = demo.post("/api/contracts", json={"from_transaction": income, "direction": "in"}, headers=H)
    assert made.status_code == 200 and demo.get(f"/api/contracts/{made.json()['id']}").json()["direction"] == "in"


# -- B19: the full merchant ranking -------------------------------------------------------------------------------


def test_the_merchant_ranking_lists_every_merchant_of_the_period(demo):
    from kassensturz.engine import reports
    from kassensturz.engine.analysis import Classifier, load_transactions
    from kassensturz.engine.forecast import period_list

    db = ks_db(demo)
    ranking = demo.get("/api/analysis/merchants?offset=-1").json()
    period = demo.get("/api/analysis/period?offset=-1").json()
    assert ranking["period"]["start"] == period["start"] and ranking["offset"] == -1
    items = ranking["items"]
    assert len(items) > len(period["merchants"]) >= 5 and all(i["total"] > 0 for i in items)
    assert [i["total"] for i in items] == sorted((i["total"] for i in items), reverse=True)
    assert ranking["total"] == sum(i["total"] for i in items)
    assert set(items[0]) == {"name", "key", "total", "count", "group_key", "icon"}
    # Every merchant, refunds included: the totals add up to the period's spending exactly.
    previous = period_list(db, TODAY)[1]
    classifier = Classifier(db)
    booked = load_transactions(db, previous.start, previous.end)
    everything = reports._top_merchants(classifier, booked, 10_000)
    # Cash withdrawals are spending but no merchant (FR4-08): the merchants plus the withdrawals are the spending.
    withdrawn = sum(-t["amount_cents"] for t in booked
                    if classifier.kind(t) == "expense" and classifier.categories.key(t["category_id"]) == "abhebung")
    assert withdrawn > 0 and all(m["key"] != "geldautomat" for m in everything)
    assert sum(m["total"] for m in everything) + withdrawn == period["expenses"]
    assert [m["key"] for m in period["merchants"]] == [m["key"] for m in items[:len(period["merchants"])]]
    month = demo.get(f"/api/analysis/merchants?month={period['label_month']}").json()
    assert month["items"] == items
    shared = demo.get("/api/analysis/merchants?offset=-1&accounts=shared").json()
    assert 0 < shared["total"] < ranking["total"]
    assert demo.get("/api/analysis/merchants?offset=1").status_code == 404


# -- B20 and the self-check wording ----------------------------------------------------------------------------------


def test_the_neutral_group_is_called_sparen_und_eigene_konten(api):
    from kassensturz.engine.taxonomy import seed_categories

    db = ks_db(api)
    groups = {g["key"]: g["name"] for g in api.get("/api/categories").json()}
    assert groups["umbuchungen"] == "Sparen & eigene Konten"
    db.execute("UPDATE categories SET name='Sparen & Umbuchungen' WHERE key='umbuchungen'")
    seed_categories(db)
    assert db.scalar("SELECT name FROM categories WHERE key='umbuchungen'") == "Sparen & eigene Konten"
    db.execute("UPDATE categories SET name='Mein Sparen' WHERE key='umbuchungen'")
    seed_categories(db)
    assert db.scalar("SELECT name FROM categories WHERE key='umbuchungen'") == "Mein Sparen"  # the owner's name stays


def test_the_consent_check_names_the_page_bankverbindungen(db):
    from kassensturz import selfcheck
    from kassensturz.config import Config

    db.execute("INSERT INTO connections(type, name, config, status, created_at, consent_until) "
               "VALUES('enablebanking', 'DKB', '{}', 'ok', 'x', '2020-01-01T00:00:00+00:00')")
    env = selfcheck.Env(config=Config(data_dir="/tmp"), db=db, tools=None, home=None)
    result = selfcheck.check_eb_consent(env)
    assert result.status == "warn" and "Bankverbindungen" in result.fix


# -- „Buchung aufteilen“ ---------------------------------------------------------------------------------------------


def _expense(db, minimum=5000):
    """A recent ordinary expense (an everyday account, a spending category, no contract, 50–300 €)."""
    return db.one("""SELECT t.id, t.amount_cents, t.category_id, t.booking_date FROM transactions t
                     JOIN accounts a ON a.id=t.account_id JOIN categories c ON c.id=t.category_id
                     LEFT JOIN categories g ON g.id=c.parent_id
                     WHERE t.amount_cents<=? AND t.amount_cents>=-30000 AND t.is_transfer=0 AND t.excluded=0
                       AND t.status='booked' AND t.contract_id IS NULL AND a.include_liquid=1 AND t.booking_date>=?
                       AND c.kind='expense' AND COALESCE(g.key, c.key) NOT IN ('umbuchungen', 'finanzen', 'wohnen')
                     ORDER BY t.booking_date DESC, t.id LIMIT 1""", (-minimum, (TODAY - timedelta(days=20)).isoformat()))


def _cat(api, key):
    for group in api.get("/api/categories").json():
        for row in [group] + group["children"]:
            if row["key"] == key:
                return row["id"]
    raise KeyError(key)


def test_a_split_booking_counts_by_its_parts_everywhere(demo):
    db = ks_db(demo)
    tx = _expense(db)
    amount = tx["amount_cents"]
    drogerie, kleidung = _cat(demo, "drogerie"), _cat(demo, "kleidung")
    before = demo.get("/api/analysis/period").json()
    groups_before = {g["key"]: g["total"] for g in before["groups"]}
    first = amount // 3  # e.g. -1666 of -5000 (the rest goes into the second part)
    answer = demo.put(f"/api/transactions/{tx['id']}/split",
                      json={"parts": [{"category_id": drogerie, "amount_cents": first},
                                      {"category_id": kleidung, "amount_cents": amount - first}]}, headers=H)
    assert answer.status_code == 200, answer.text
    parts = answer.json()["splits"]
    assert [p["amount_cents"] for p in parts] == [first, amount - first]
    assert [p["category"] for p in parts] == ["Drogerie", "Kleidung & Schuhe"]
    after = demo.get("/api/analysis/period").json()
    assert after["expenses"] == before["expenses"]  # the whole stays the same
    group_of = {}
    for group in demo.get("/api/categories").json():
        for row in [group] + group["children"]:
            group_of[row["id"]] = group["key"]
    expected: dict = {}  # spending (positive) moves from the former category to the parts' categories
    for category_id, spending in ((tx["category_id"], amount), (drogerie, -first), (kleidung, -(amount - first))):
        expected[group_of[category_id]] = expected.get(group_of[category_id], 0) + spending
    groups_after = {g["key"]: g["total"] for g in after["groups"]}
    for key in set(groups_after) | set(groups_before):
        assert groups_after.get(key, 0) - groups_before.get(key, 0) == expected.get(key, 0), key
    # The booking list, the detail and a category filter.
    detail = demo.get(f"/api/transactions/{tx['id']}").json()
    assert detail["split"] is True and len(detail["splits"]) == 2 and detail["can_split"] is True
    listed = demo.get(f"/api/transactions?category={drogerie}&start={tx['booking_date']}&end={tx['booking_date']}").json()
    row = next(r for r in listed["items"] if r["id"] == tx["id"])
    assert row["split"] is True and row["part_amount_cents"] == first and row["amount_cents"] == amount
    old = demo.get(f"/api/transactions?category={tx['category_id']}&start={tx['booking_date']}&end={tx['booking_date']}").json()
    if tx["category_id"] not in (drogerie, kleidung):
        assert tx["id"] not in {r["id"] for r in old["items"]}  # not by its former category any more
    report = demo.get(f"/api/analysis/category/{drogerie}?by=period").json()
    booking = next((b for b in report["bookings"] if b["id"] == tx["id"]), None)
    assert booking is not None and booking["part_amount_cents"] == first and booking["amount_cents"] == amount
    # A category of a split booking is changed only through the split.
    refused = demo.patch(f"/api/transactions/{tx['id']}", json={"category_id": drogerie}, headers=H)
    assert refused.status_code == 400 and "aufgeteilt" in refused.json()["detail"]
    # Removing the split restores the booking.
    assert demo.delete(f"/api/transactions/{tx['id']}/split", headers=H).json() == {"ok": True}
    restored = demo.get("/api/analysis/period").json()
    assert {g["key"]: g["total"] for g in restored["groups"]} == groups_before
    assert demo.get(f"/api/transactions/{tx['id']}").json()["splits"] == []


def test_split_validation_sums_rounding_and_sign(demo):
    db = ks_db(demo)
    tx = _expense(db)
    amount = tx["amount_cents"]
    a, b, c = _cat(demo, "drogerie"), _cat(demo, "kleidung"), _cat(demo, "supermarkt")
    url = f"/api/transactions/{tx['id']}/split"

    def put(parts):
        return demo.put(url, json={"parts": parts}, headers=H)

    third = -(abs(amount) // 3)
    rest = amount - 2 * third
    ok = put([{"category_id": a, "amount_cents": third}, {"category_id": b, "amount_cents": third},
              {"category_id": c, "amount_cents": rest}])
    assert ok.status_code == 200 and sum(p["amount_cents"] for p in ok.json()["splits"]) == amount
    off_by_one = put([{"category_id": a, "amount_cents": third}, {"category_id": b, "amount_cents": third},
                      {"category_id": c, "amount_cents": rest + 1}])
    assert off_by_one.status_code == 400 and "ergeben zusammen" in off_by_one.json()["detail"]
    assert put([{"category_id": a, "amount_cents": amount}]).status_code == 400  # one part is no split
    assert put([{"category_id": a, "amount_cents": -1}] * 11).status_code == 400  # at most 10
    sign = put([{"category_id": a, "amount_cents": amount - 100}, {"category_id": b, "amount_cents": 100}])
    assert sign.status_code == 400 and "Vorzeichen" in sign.json()["detail"]
    assert put([{"category_id": a, "amount_cents": amount}, {"category_id": b, "amount_cents": 0}]).status_code == 400
    assert put([{"category_id": a, "amount_cents": amount / 2}, {"category_id": b, "amount_cents": amount / 2}]
               ).status_code == 400  # floats are no cents
    assert put([{"category_id": 99999, "amount_cents": third}, {"category_id": b, "amount_cents": amount - third}]
               ).status_code == 400
    assert demo.put("/api/transactions/999999/split", json={"parts": []}, headers=H).status_code == 404
    # The last valid split is still the one stored (a refused request changes nothing).
    assert [p["amount_cents"] for p in demo.get(f"/api/transactions/{tx['id']}").json()["splits"]] == [third, third, rest]
    transfer = db.scalar("SELECT id FROM transactions WHERE is_transfer=1 LIMIT 1")
    refused = demo.put(f"/api/transactions/{transfer}/split", json={"parts": [
        {"category_id": a, "amount_cents": -1}, {"category_id": b, "amount_cents": -1}]}, headers=H)
    assert refused.status_code == 400 and "zwischen deinen Konten" in refused.json()["detail"]
    # Marking it as a transfer removes the split.
    demo.patch(f"/api/transactions/{tx['id']}", json={"transfer": True}, headers=H)
    assert db.scalar("SELECT COUNT(*) FROM splits WHERE tx_id=?", (tx["id"],)) == 0


def test_a_split_moves_spending_between_budgets_and_the_export(demo):
    from kassensturz import export

    db = ks_db(demo)
    tx = _expense(db)
    amount = tx["amount_cents"]
    lebensmittel = _cat(demo, "lebensmittel")
    shopping = _cat(demo, "shopping")
    supermarkt, kleidung = _cat(demo, "supermarkt"), _cat(demo, "kleidung")
    budgets_before = {b["category_id"]: b["spent"] for b in demo.get("/api/budgets").json()["items"]}
    demo.put(f"/api/transactions/{tx['id']}/split", json={"parts": [
        {"category_id": supermarkt, "amount_cents": amount + 1000}, {"category_id": kleidung, "amount_cents": -1000}]},
        headers=H)
    budgets_after = {b["category_id"]: b["spent"] for b in demo.get("/api/budgets").json()["items"]}
    old_group = db.scalar("SELECT COALESCE(c.parent_id, c.id) FROM categories c WHERE c.id=?", (tx["category_id"],))
    expected_food = budgets_before[lebensmittel] + (-(amount + 1000)) - (-amount if old_group == lebensmittel else 0)
    expected_shopping = budgets_before[shopping] + 1000 - (-amount if old_group == shopping else 0)
    assert budgets_after[lebensmittel] == expected_food
    assert budgets_after[shopping] == expected_shopping
    lines = [line for line in export.rows(db) if line[-1].startswith("Teil ")]
    assert len(lines) == 2 and lines[0][-1].startswith("Teil 1 von 2") and lines[1][-1].startswith("Teil 2 von 2")
    assert export.HEADER[13] == "Zwischen deinen Konten" and "Umbuchung" not in export.HEADER
    period = demo.get("/api/analysis/period").json()
    review = demo.get(f"/api/review?month={period['label_month']}").json()
    assert review["expenses"] == period["expenses"]  # the Rückblick counts the same parts


# -- Final review, round 2: calm server texts without a command, whole euros, „das Belege-Programm“ --------------

COMMAND_IN_TEXT = re.compile(r"\bkassensturz [a-z]")


def test_the_server_texts_the_app_shows_carry_no_command(api):
    """W03/W06: a sentence or row meta never carries a Terminal command; the web shows it in its own block."""
    import importlib

    from .test_api import add_eb

    module = importlib.import_module("kassensturz.api.app")
    assert module.DEVICES_NOT_SET_UP == "Noch keine Geräte zugelassen."
    assert module.DEVICES_NONE == "Kein Gerät zugelassen."
    assert module.ONLY_NAME_AND_AUTO_SYNC.endswith("Den Bankzugang richtest du am Mac ein.")
    incomplete = add_eb(api, checked_at=None)
    no_consent = add_eb(api)
    items = {c["id"]: c for c in api.get("/api/connections").json()}
    assert items[incomplete]["error_text"] == "Einmal am Mac einrichten."
    assert items[no_consent]["error_text"] == "Lesezugriff bei der Bank erlauben."
    attention = {a["id"]: a for a in api.get("/api/overview").json()["attention"]}
    assert attention[incomplete]["error"] == "Einmal am Mac einrichten."
    refused = api.patch(f"/api/connections/{incomplete}", json={"app_id": "x"}, headers=H)
    assert refused.status_code == 400 and refused.json()["detail"] == module.ONLY_NAME_AND_AUTO_SYNC
    shown = [module.DEVICES_NOT_SET_UP, module.DEVICES_NONE, module.ONLY_NAME_AND_AUTO_SYNC,
             items[incomplete]["error_text"], items[no_consent]["error_text"]]
    for text in shown:
        assert not COMMAND_IN_TEXT.search(text) and "freigeben" not in text and "freigegeben" not in text, text


def test_the_budget_sentence_uses_whole_euros():
    from kassensturz.engine import insights

    assert insights._eur_sentence(581) == "6 €"
    assert insights._eur_sentence(15950) == "160 €"  # half up, like eurWhole
    assert insights._eur_sentence(149) == "1 €"
    assert insights._eur_sentence(99) == "weniger als 1 €"
    assert insights._eur_sentence(1) == "weniger als 1 €"
    assert insights._eur_sentence(123456) == "1.235 €"


def test_the_mail_texts_name_the_belege_programm():
    """One word for the fetcher everywhere the owner meets it (app, self-check, Terminal): „das Belege-Programm“;
    a setup sentence says „Richte die E-Mail-Belege am Mac neu ein.“ and never carries the command."""
    from kassensturz import cli_yahoo, mail_import, selfcheck, update_scan

    texts = list(mail_import.TEXTS.values()) + [mail_import.UNKNOWN_TEXT]
    for text in texts:
        assert "Abholer" not in text and not COMMAND_IN_TEXT.search(text), text
    for code in mail_import.SETUP_CODES:
        assert "Richte die E-Mail-Belege am Mac" in mail_import.TEXTS[code], code
    assert mail_import.TEXTS["internal"] == "Im Belege-Programm ist ein unerwarteter Fehler aufgetreten."
    sources = [cli_yahoo, selfcheck, update_scan, mail_import]
    for module in sources:
        source = open(module.__file__, encoding="utf-8").read()
        # Only the folder name on disk keeps the old word (renaming it would strand an installed app password).
        assert source.replace("Kassensturz-Abholer", "").count("Abholer") == 0, module.__name__
