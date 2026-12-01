"""Income, spending and saving per period, category and merchant.

Every booking is classified once: income, expense, saving (money moving from everyday
accounts into savings or investments), or transfer (ignored). Refunds stay in their
category and lower its spending, as they should.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from .taxonomy import Categories
from .text import add_months, month_bounds

TX_COLUMNS = """t.id, t.account_id, t.booking_date, t.amount_cents, t.merchant, t.merchant_key, t.category_id,
                t.is_transfer, t.transfer_account_id, t.contract_id, t.status, t.purpose, t.counterparty"""


class Classifier:
    def __init__(self, db: Database):
        self.categories = Categories.load(db)
        self.accounts = {a["id"]: a for a in db.all("SELECT * FROM accounts")}

    def kind(self, tx: dict) -> Optional[str]:
        account = self.accounts.get(tx["account_id"])
        if account is None or account["hidden"]:
            return None
        liquid = bool(account["include_liquid"])
        if tx["is_transfer"]:
            peer = self.accounts.get(tx["transfer_account_id"])
            if peer is None:
                return "transfer"
            if liquid and not peer["include_liquid"]:
                return "saving"
            return None if (not liquid and peer["include_liquid"]) else "transfer"
        key = self.categories.key(tx["category_id"])
        if key == "sparen":
            return "saving" if liquid else None
        if key == "kreditkartenabrechnung":
            # A card statement without its card account connected is the only trace of that spending.
            return "expense"
        kind = self.categories.kind(tx["category_id"])
        if kind == "neutral":
            return "transfer"
        return "income" if kind == "income" else "expense"


def load_transactions(db: Database, start: date, end: date, account_ids: Optional[list[int]] = None) -> list[dict]:
    """Bookings in [start, end]; optionally only those of some accounts (e.g. only the joint account)."""
    where = ""
    params: list = [start.isoformat(), end.isoformat()]
    if account_ids:
        where = f" AND t.account_id IN ({','.join('?' * len(account_ids))})"
        params.extend(account_ids)
    return db.all(
        f"""SELECT {TX_COLUMNS} FROM transactions t
            WHERE t.excluded=0 AND t.status IN ('booked', 'pending', 'reserved')
              AND t.booking_date BETWEEN ? AND ?{where}
            ORDER BY t.booking_date""",
        params,
    )


def summarize(db: Database, start: date, end: date, classifier: Optional[Classifier] = None,
              account_ids: Optional[list[int]] = None) -> dict:
    classifier = classifier or Classifier(db)
    cats = classifier.categories
    income = expenses = saved = fixed = 0
    groups: dict[int, dict] = {}
    incomes: dict[int, int] = defaultdict(int)
    count = 0
    for tx in load_transactions(db, start, end, account_ids):
        kind = classifier.kind(tx)
        amount = tx["amount_cents"]
        if kind == "income":
            income += amount
            incomes[tx["category_id"]] += amount
        elif kind == "saving":
            saved -= amount
        elif kind == "expense":
            spend = -amount
            expenses += spend
            count += 1
            if tx["contract_id"]:
                fixed += spend
            group = cats.group(tx["category_id"])
            group_id = group["id"] if group else 0
            entry = groups.setdefault(
                group_id,
                {
                    "id": group_id,
                    "key": group["key"] if group else "ohne",
                    "name": group["name"] if group else "Ohne Kategorie",
                    "icon": group["icon"] if group else "dots",
                    "total": 0,
                    "fixed": 0,
                    "variable": 0,
                    "count": 0,
                    "categories": defaultdict(int),
                    "merchants": defaultdict(int),
                },
            )
            entry["total"] += spend
            # Contract bookings (rent, insurance, subscriptions) are the group's fixed part, the rest is flexible.
            entry["fixed" if tx["contract_id"] else "variable"] += spend
            entry["count"] += 1
            entry["categories"][tx["category_id"]] += spend
            entry["merchants"][tx["merchant"] or "Unbekannt"] += spend

    group_list = []
    for entry in sorted(groups.values(), key=lambda g: g["total"], reverse=True):
        entry["categories"] = sorted(
            ({"id": cid, "name": cats.name(cid), "total": total} for cid, total in entry["categories"].items()),
            key=lambda c: c["total"],
            reverse=True,
        )
        entry["merchants"] = sorted(
            ({"name": name, "total": total} for name, total in entry["merchants"].items()),
            key=lambda m: m["total"],
            reverse=True,
        )[:8]
        group_list.append(entry)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "income": income,
        "expenses": expenses,
        "saved": saved,
        "net": income - expenses - saved,
        "fixed": fixed,
        "variable": expenses - fixed,
        "count": count,
        "savings_rate": round((saved / income) * 100, 1) if income > 0 else None,
        "groups": group_list,
        "incomes": sorted(
            ({"id": cid, "name": cats.name(cid), "total": total} for cid, total in incomes.items()),
            key=lambda c: c["total"],
            reverse=True,
        ),
    }


def month_list(end_month: str, count: int) -> list[str]:
    first, _ = month_bounds(end_month)
    return [add_months(first, -offset).strftime("%Y-%m") for offset in range(count - 1, -1, -1)]


def trend(db: Database, end_month: str, months: int = 12, account_ids: Optional[list[int]] = None) -> list[dict]:
    classifier = Classifier(db)
    out = []
    for month in month_list(end_month, months):
        start, end = month_bounds(month)
        summary = summarize(db, start, end, classifier, account_ids)
        out.append(
            {
                "month": month,
                "income": summary["income"],
                "expenses": summary["expenses"],
                "saved": summary["saved"],
                "net": summary["net"],
                "fixed": summary["fixed"],
                "groups": {g["key"]: g["total"] for g in summary["groups"]},
            }
        )
    return out


def first_booking(db: Database) -> Optional[date]:
    value = db.scalar("SELECT MIN(booking_date) FROM transactions WHERE excluded=0")
    return date.fromisoformat(value) if value else None


def month_report(db: Database, month: str, account_ids: Optional[list[int]] = None) -> dict:
    """Summary of one calendar month with comparison to the months before."""
    start, end = month_bounds(month)
    classifier = Classifier(db)
    summary = summarize(db, start, end, classifier, account_ids)
    history = trend(db, (start - timedelta(days=1)).strftime("%Y-%m"), 6, account_ids)
    begin = first_booking(db)
    # Only months that lie fully inside the imported history are a fair comparison.
    history = [h for h in history if begin and month_bounds(h["month"])[0] >= begin.replace(day=1) and (h["expenses"] or h["income"])]
    if begin and begin.day > 1:
        history = [h for h in history if h["month"] != begin.strftime("%Y-%m")]
    averages: dict[str, float] = {}
    if history:
        for key in {k for h in history for k in h["groups"]}:
            averages[key] = sum(h["groups"].get(key, 0) for h in history) / len(history)
    previous = history[-1] if history and history[-1]["month"] == add_months(start, -1).strftime("%Y-%m") else None
    for group in summary["groups"]:
        group["average"] = int(averages.get(group["key"], 0)) if history else None
        group["previous"] = previous["groups"].get(group["key"], 0) if previous else None
    summary["month"] = month
    summary["history_months"] = len(history)
    summary["avg_expenses"] = int(sum(h["expenses"] for h in history) / len(history)) if history else None
    summary["avg_income"] = int(sum(h["income"] for h in history) / len(history)) if history else None
    summary["previous"] = (
        {"income": previous["income"], "expenses": previous["expenses"], "saved": previous["saved"]} if previous else None
    )
    return summary


def category_report(db: Database, category_id: int, end_month: str, months: int = 12,
                    account_ids: Optional[list[int]] = None) -> dict:
    """Monthly spending of one category (group or leaf), its merchants and recent bookings."""
    classifier = Classifier(db)
    cats = classifier.categories
    ids = {category_id} | {row["id"] for row in cats.rows if row["parent_id"] == category_id}
    month_keys = month_list(end_month, months)
    start = month_bounds(month_keys[0])[0]
    end = month_bounds(month_keys[-1])[1]
    series = {m: 0 for m in month_keys}
    merchants: dict[str, int] = defaultdict(int)
    bookings = []
    for tx in load_transactions(db, start, end, account_ids):
        if tx["category_id"] not in ids:
            continue
        kind = classifier.kind(tx)
        if kind not in ("expense", "income"):
            continue
        value = -tx["amount_cents"] if kind == "expense" else tx["amount_cents"]
        series[tx["booking_date"][:7]] += value
        merchants[tx["merchant"] or "Unbekannt"] += value
        bookings.append(tx)
    current = date.today().strftime("%Y-%m")
    begin = first_booking(db)
    complete = [v for m, v in series.items() if m < current and (begin is None or m > begin.strftime("%Y-%m") or begin.day == 1)]
    filled = complete or [v for v in series.values()]
    accounts = classifier.accounts
    for booking in bookings:
        account = accounts.get(booking["account_id"]) or {}
        booking["account_name"] = account.get("name")
        booking["account_shared"] = account.get("shared", 0)
    return {
        "category": cats.by_id.get(category_id),
        "series": [{"month": m, "total": v} for m, v in series.items()],
        "average": int(sum(filled) / len(filled)) if filled else 0,
        "merchants": sorted(({"name": n, "total": t} for n, t in merchants.items()), key=lambda x: x["total"], reverse=True)[:15],
        "bookings": list(reversed(bookings))[:50],
    }


def variable_daily_spending(db: Database, today: date, days: int = 90) -> int:
    """Average daily spending outside contracts on everyday accounts (cents per day)."""
    classifier = Classifier(db)
    begin = first_booking(db)
    if begin is None:
        return 0
    start = max(today - timedelta(days=days), begin)
    span = max(14, (today - start).days)
    total = 0
    for tx in load_transactions(db, start, today - timedelta(days=1)):
        account = classifier.accounts.get(tx["account_id"])
        if not account or not account["include_liquid"] or tx["contract_id"]:
            continue
        if classifier.kind(tx) == "expense":
            total -= tx["amount_cents"]
    return max(0, int(total / span))
