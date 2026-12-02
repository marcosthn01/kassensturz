"""Spending limits per category and period (Gehaltsmonat), with optional carry-over of what was left."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from .analysis import Classifier, first_booking, load_transactions, summarize
from .forecast import Period, current_period, period_list, periods_before
from .text import to_date


def _subtree(classifier: Classifier, category_id: int) -> set[int]:
    return {category_id} | {row["id"] for row in classifier.categories.rows if row["parent_id"] == category_id}


def _spent(classifier: Classifier, txs: list[dict], ids: set[int]) -> int:
    total = 0
    for tx in txs:
        if tx["category_id"] in ids and classifier.kind(tx) == "expense":
            total -= tx["amount_cents"]
    return total


def budget_status(db: Database, today: Optional[date] = None, period: Optional[Period] = None) -> list[dict]:
    """Every budget for one period. `today` is the real date: for a past period the days left are
    clamped to 0 here (so `projected == spent` and `per_day == 0`)."""
    today = today or date.today()
    period = period or current_period(db, today)
    classifier = Classifier(db)
    budgets = db.all("SELECT * FROM budgets")
    if not budgets:
        return []
    txs = load_transactions(db, period.start, period.end)
    history = load_transactions(db, period.start - timedelta(days=90), period.start - timedelta(days=1))
    days_left = max(0, (period.end - min(today, period.end)).days)
    previous = periods_before(db, period, 12, today) if any(b["rollover"] for b in budgets) else []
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
        spent = _spent(classifier, txs, ids)
        carry = 0
        if budget["rollover"]:
            created = to_date(budget["created_at"])
            for before in previous:  # the periods before this one, newest first
                if before.start < created:
                    break
                carry += budget["amount_cents"] - _spent(classifier, load_transactions(db, before.start, before.end), ids)
        available = budget["amount_cents"] + carry
        # Spent so far plus the usual daily spending of the last three months for the days left.
        usual_per_day = _spent(classifier, history, ids) / 90
        projected = int(spent + usual_per_day * days_left)
        ratio = spent / available if available > 0 else (1.0 if spent > 0 else 0.0)
        group = classifier.categories.group(budget["category_id"])
        remaining_days = days_left + 1 if today <= period.end else 0
        out.append(
            {
                "category_id": budget["category_id"],
                "key": category["key"],
                "name": category["name"],
                "icon": category["icon"],
                "group_key": group["key"] if group else category["key"],
                "amount": budget["amount_cents"],
                "rollover": bool(budget["rollover"]),
                "carry": carry,
                "available": available,
                "spent": spent,
                "left": available - spent,
                "projected": projected,
                # What may still be spent per remaining day of the period (0 when nothing is left).
                "per_day": int((available - spent) / remaining_days) if remaining_days and available > spent else 0,
                "ratio": round(ratio, 3),
                "state": "over" if spent > available else ("warn" if ratio >= 0.8 or projected > available else "ok"),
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
    for period in period_list(db, today, SUGGESTION_PERIODS)[1:SUGGESTION_PERIODS + 1]:
        if period.start < first:
            break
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
