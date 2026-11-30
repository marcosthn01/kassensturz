"""Monthly spending limits per category, with optional carry-over of what was left."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from .analysis import Classifier, load_transactions, trend
from .forecast import Period, current_period
from .text import add_months, to_date


def _subtree(classifier: Classifier, category_id: int) -> set[int]:
    return {category_id} | {row["id"] for row in classifier.categories.rows if row["parent_id"] == category_id}


def _spent(classifier: Classifier, txs: list[dict], ids: set[int]) -> int:
    total = 0
    for tx in txs:
        if tx["category_id"] in ids and classifier.kind(tx) == "expense":
            total -= tx["amount_cents"]
    return total


def budget_status(db: Database, today: Optional[date] = None, period: Optional[Period] = None) -> list[dict]:
    today = today or date.today()
    period = period or current_period(db, today)
    classifier = Classifier(db)
    budgets = db.all("SELECT * FROM budgets")
    if not budgets:
        return []
    txs = load_transactions(db, period.start, period.end)
    history = load_transactions(db, period.start - timedelta(days=90), period.start - timedelta(days=1))
    days_left = max(0, (period.end - min(today, period.end)).days)
    out = []
    for budget in budgets:
        category = classifier.categories.by_id.get(budget["category_id"])
        if category is None:
            continue
        ids = _subtree(classifier, budget["category_id"])
        spent = _spent(classifier, txs, ids)
        carry = 0
        if budget["rollover"]:
            created = to_date(budget["created_at"])
            for back in range(1, 13):
                start = add_months(period.start, -back)
                end = add_months(period.start, -back + 1) - timedelta(days=1)
                if start < created:
                    break
                carry += budget["amount_cents"] - _spent(classifier, load_transactions(db, start, end), ids)
        available = budget["amount_cents"] + carry
        # Spent so far plus the usual daily spending of the last three months for the days left.
        usual_per_day = _spent(classifier, history, ids) / 90
        projected = int(spent + usual_per_day * days_left)
        ratio = spent / available if available > 0 else (1.0 if spent > 0 else 0.0)
        out.append(
            {
                "category_id": budget["category_id"],
                "name": category["name"],
                "icon": category["icon"],
                "amount": budget["amount_cents"],
                "rollover": bool(budget["rollover"]),
                "carry": carry,
                "available": available,
                "spent": spent,
                "left": available - spent,
                "projected": projected,
                "ratio": round(ratio, 3),
                "state": "over" if spent > available else ("warn" if ratio >= 0.8 or projected > available else "ok"),
            }
        )
    out.sort(key=lambda b: b["ratio"], reverse=True)
    return out


def suggestions(db: Database, today: Optional[date] = None) -> list[dict]:
    """Budget proposals for the largest spending groups without a budget: their recent average."""
    today = today or date.today()
    last_full = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    months = trend(db, last_full, 3)
    months = [m for m in months if m["expenses"] > 0]
    if not months:
        return []
    existing = {row["category_id"] for row in db.all("SELECT category_id FROM budgets")}
    classifier = Classifier(db)
    totals: dict[str, int] = {}
    for month in months:
        for key, value in month["groups"].items():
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
                "name": category["name"],
                "icon": category["icon"],
                "average": int(average),
                "suggested": int(math.ceil(average / 1000.0) * 1000),
            }
        )
    return out[:6]
