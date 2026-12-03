"""Spending limits per category and period (Gehaltsmonat), with optional carry-over of what was left."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from . import recurring
from .analysis import Classifier, UnusualSpending, first_booking, load_transactions, summarize
from .forecast import Period, comparable_periods, current_period, period_list, periods_before
from .text import to_date


def _subtree(classifier: Classifier, category_id: int) -> set[int]:
    return {category_id} | {row["id"] for row in classifier.categories.rows if row["parent_id"] == category_id}


def _spent(classifier: Classifier, txs: list[dict], ids: set[int]) -> int:
    total = 0
    for tx in txs:
        if tx["category_id"] in ids and classifier.kind(tx) == "expense":
            total -= tx["amount_cents"]
    return total


# „Wird knapp“ only when the projection goes clearly over: more than 10 % and at least 20 € (and in the first
# week of a period only when more than half is already spent).
WARN_SHARE = 1.10
WARN_MIN_CENTS = 2000
EARLY_DAYS = 7


def _amount_history(db: Database) -> dict[int, list[tuple[str, int]]]:
    """Per budget the amounts with the day they apply from, oldest first."""
    history: dict[int, list[tuple[str, int]]] = {}
    for row in db.all("SELECT category_id, amount_cents, valid_from FROM budget_amounts ORDER BY category_id, valid_from"):
        history.setdefault(row["category_id"], []).append((row["valid_from"], row["amount_cents"]))
    return history


def amount_at(budget: dict, history: list[tuple[str, int]], start: date) -> int:
    """The amount valid on the first day of a period: the current one from its latest change on (also when it was
    changed without a history row), before that the amount in force then."""
    day = start.isoformat()
    if not history or day >= history[-1][0]:
        return budget["amount_cents"]
    valid = [amount for since, amount in history if since <= day]
    return valid[-1] if valid else history[0][1]


def set_budget(db: Database, category_id: int, amount_cents: int, rollover: bool, today: Optional[date] = None) -> None:
    """Create or change a budget (PUT /api/budgets). A changed amount applies from the current period's start; the
    periods before keep the amount they had (`budget_amounts`)."""
    today = today or date.today()
    start = current_period(db, today).start.isoformat()
    row = db.one("SELECT * FROM budgets WHERE category_id=?", (category_id,))
    with db.transaction():
        if row is None:
            db.execute("INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, ?, ?, ?)",
                       (category_id, amount_cents, int(rollover), start))
            return
        if row["amount_cents"] != amount_cents:
            if not db.scalar("SELECT 1 FROM budget_amounts WHERE category_id=?", (category_id,)):
                db.execute("INSERT INTO budget_amounts(category_id, amount_cents, valid_from) VALUES(?, ?, ?)",
                           (category_id, row["amount_cents"], str(row["created_at"])[:10]))
            db.execute("DELETE FROM budget_amounts WHERE category_id=? AND valid_from>?", (category_id, start))
            db.execute("INSERT OR REPLACE INTO budget_amounts(category_id, amount_cents, valid_from) VALUES(?, ?, ?)",
                       (category_id, amount_cents, start))
        db.execute("UPDATE budgets SET amount_cents=?, rollover=? WHERE category_id=?",
                   (amount_cents, int(rollover), category_id))


def _in(txs: list[dict], start: date, end: date) -> list[dict]:
    first, last = start.isoformat(), end.isoformat()
    return [tx for tx in txs if first <= tx["booking_date"] <= last]


def _contracts_left(db: Database, period: Period, today: date) -> list[tuple[Optional[int], int, Optional[str]]]:
    """(category, amount, merchant key) of every contract payment still expected in the running period."""
    if today > period.end:
        return []
    out = []
    for row in db.all("SELECT * FROM contracts WHERE direction='out' AND user_state<>'ignored' AND status<>'ended' "
                      f"AND {recurring.SHOWN_CONTRACT_SQL}"):
        contract = recurring.effective(row)
        for _ in recurring.occurrences(contract, max(today, period.start), period.end, today):
            out.append((contract["category_id"], abs(int(contract["amount_cents"])), contract.get("merchant_key")))
    return out


def _created(budget: dict) -> date:
    return to_date(str(budget["created_at"])[:10])


def _future_left(classifier: Classifier, future: list[dict], contracts_left: list[tuple]) -> tuple[list[dict], list[tuple]]:
    """Future-dated bookings of the period (vorgemerkte direct debits with a later date) and the expected contract
    payments, each payment once: a future booking of the contract's merchant within ±20 % stands for it (QA-04)."""
    left = list(contracts_left)
    for tx in future:
        if classifier.kind(tx) != "expense" or tx["amount_cents"] >= 0:
            continue
        for index, (category_id, amount, merchant_key) in enumerate(left):
            if merchant_key and tx["merchant_key"] == merchant_key and abs(-tx["amount_cents"] - amount) <= amount * 0.2:
                del left[index]
                break
    return future, left


def budget_status(db: Database, today: Optional[date] = None, period: Optional[Period] = None) -> list[dict]:
    """Every budget for one period (api-contract §2.8). `today` is the real date: for a past period the days left are
    clamped to 0 here (so `projected == spent` and `per_day == 0`).

    A budget exists from the period that contains its `created_at` on: a period that ends before that day leaves it
    out, and the carry starts with that period (ST-02). Only money that has gone counts (`spent`: bookings up to
    min(today, period end), QA-04); future-dated bookings of the period go into `projected`. One rule for refunds
    (D01): `spent` is clamped at 0 (`refunded` holds the rest), also for each earlier period of the carry. Each period
    uses the amount valid at its start. The carry of a rollover budget never goes below minus one period's amount, so
    `available` is never negative. All bookings are loaded once and split into periods here."""
    today = today or date.today()
    period = period or current_period(db, today)
    classifier = Classifier(db)
    budgets = [b for b in db.all("SELECT * FROM budgets") if _created(b) <= period.end]
    if not budgets:
        return []
    amounts = _amount_history(db)
    previous: list[Period] = []
    rolling = [b for b in budgets if b["rollover"]]
    if rolling:
        oldest = min(_created(b) for b in rolling)
        previous = [p for p in periods_before(db, period, 100000, today) if p.end >= oldest]
    history_start = period.start - timedelta(days=90)
    load_from = min([history_start] + [p.start for p in previous])
    everything = load_transactions(db, load_from, period.end)
    cut = min(today, period.end)
    txs = _in(everything, period.start, cut)
    future = _in(everything, cut + timedelta(days=1), period.end) if cut < period.end else []
    # The usual spending outside contracts (a contract's payments are counted by their dates instead).
    # The 90 days before the period on purpose: `spent` already holds the running period (no day counted twice).
    history = [tx for tx in _in(everything, history_start, period.start - timedelta(days=1)) if not tx["contract_id"]]
    by_period = {p.start: _in(everything, p.start, p.end) for p in previous}
    days_left = max(0, (period.end - min(today, period.end)).days)
    if days_left and history:
        # One-off big purchases are no usual spending (RN4-01): the „Größere Ausgabe“ rule, as for the pace.
        unusual = UnusualSpending(db, today, classifier)
        history = [tx for tx in history if not (tx["amount_cents"] < 0 and classifier.kind(tx) == "expense"
                                                and unusual.check(tx) is not None)]
    contracts_left = _contracts_left(db, period, today) if days_left else []
    future, contracts_left = _future_left(classifier, future, contracts_left)
    elapsed = period.days_elapsed(today)
    with_budget = {b["category_id"] for b in budgets if b["category_id"] in classifier.categories.by_id}
    out = []
    for budget in budgets:
        category = classifier.categories.by_id.get(budget["category_id"])
        if category is None:
            continue
        # A sub-category whose main category has a budget too: the main budget already counts its spending.
        parent = category["parent_id"]
        nested_in = parent if parent is not None and parent in with_budget else None
        ids = _subtree(classifier, budget["category_id"])
        own = amounts.get(budget["category_id"], [])
        amount = amount_at(budget, own, period.start)
        raw = _spent(classifier, txs, ids)
        spent, refunded = max(0, raw), max(0, -raw)
        carry = 0
        if budget["rollover"]:
            created = _created(budget)
            for before in reversed(previous):  # oldest first, from the period that contains created_at
                if before.end < created:
                    continue
                carry += amount_at(budget, own, before.start) - max(0, _spent(classifier, by_period[before.start], ids))
                carry = max(carry, -amount)  # never more than one period's amount in debt
        available = amount + carry
        # Spent so far, plus the usual daily spending outside contracts of the last three months for the days left,
        # plus the contract payments of this category still expected in the period and its future-dated bookings.
        usual_per_day = _spent(classifier, history, ids) / 90
        expected = sum(value for category_id, value, _key in contracts_left if category_id in ids)
        coming = max(0, _spent(classifier, future, ids))
        projected = int(spent + max(0.0, usual_per_day) * days_left + expected + coming)
        ratio = spent / available if available > 0 else (1.0 if spent > 0 else 0.0)
        group = classifier.categories.group(budget["category_id"])
        remaining_days = days_left + 1 if today <= period.end else 0
        going_over = (projected > available * WARN_SHARE and projected - available >= WARN_MIN_CENTS
                      and (elapsed > EARLY_DAYS or spent > available * 0.5))
        if spent > available:
            state = "over"
        elif ratio >= 0.8 or going_over:
            state = "warn"
        else:
            state = "ok"
        room = available - spent - expected - coming
        out.append(
            {
                "category_id": budget["category_id"],
                "key": category["key"],
                "name": category["name"],
                "icon": category["icon"],
                "group_key": group["key"] if group else category["key"],
                "amount": amount,
                "rollover": bool(budget["rollover"]),
                "carry": carry,
                "available": available,
                "spent": spent,
                "refunded": refunded,
                "left": available - spent,
                "projected": projected,
                # What may still be spent per remaining day, leaving room for the contract payments (and the
                # future-dated bookings) of the category still to come in the period (ST-16).
                "per_day": int(room / remaining_days) if remaining_days and room > 0 else 0,
                "ratio": round(ratio, 3),
                "state": state,
                "nested_in": nested_in,
            }
        )
    out.sort(key=lambda b: b["ratio"], reverse=True)
    return out


def budget_total(items: list[dict]) -> dict:
    """The budgets together, every booking counted once: a sub-category budget inside a main-category budget
    (`nested_in`) is left out, because the main budget already contains its spending and its amount."""
    top = [b for b in items if b.get("nested_in") is None]
    available = sum(b["available"] for b in top)
    spent = sum(b["spent"] for b in top)
    return {"available": available, "spent": spent, "left": available - spent, "count": len(top)}


SUGGESTION_PERIODS = 6  # the one window for „üblich“ everywhere (lead decision 8): Ausgaben, Hilfe, budget sheet


def suggestions(db: Database, today: Optional[date] = None) -> list[dict]:
    """Budget proposals for the largest spending groups without a budget: their average over the
    last six complete periods (Gehaltsmonate) inside the imported history (fewer when the history is shorter) –
    the same window as „üblich“ everywhere else."""
    today = today or date.today()
    first = first_booking(db)
    if first is None:
        return []
    classifier = Classifier(db)
    months = []
    for period in comparable_periods(db, period_list(db, today, SUGGESTION_PERIODS), 0, SUGGESTION_PERIODS):
        summary = summarize(db, period.start, period.end, classifier)
        if summary["expenses"] > 0:
            months.append({g["key"]: g["total"] for g in summary["groups"]})
    if not months:
        return []
    existing = {row["category_id"] for row in db.all("SELECT category_id FROM budgets")}
    totals: dict[str, int] = {}
    for month in months:
        for key, value in month.items():
            totals[key] = totals.get(key, 0) + value
    out = []
    for key, total in sorted(totals.items(), key=lambda kv: kv[1], reverse=True):
        category = classifier.categories.by_key.get(key)
        if category is None or category["id"] in existing or key in ("wohnen", "versicherungen", "finanzen"):
            continue
        average = total / len(months)
        if average < 3000:
            continue
        out.append(
            {
                "category_id": category["id"],
                "key": category["key"],
                "name": category["name"],
                "icon": category["icon"],
                "group_key": category["key"],
                "average": int(average),
                "suggested": int(math.ceil(average / 1000.0) * 1000),
            }
        )
    return out[:6]
