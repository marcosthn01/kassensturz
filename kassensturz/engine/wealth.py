"""Net worth now and over time, split by account type."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from ..db import Database
from .text import add_months, month_bounds

TYPE_LABELS = {
    "giro": "Girokonten",
    "credit": "Kreditkarten",
    "cash": "Bargeld",
    "savings": "Sparkonten",
    "depot": "Depots",
    "other": "Sonstiges",
}


def _balance_at(db: Database, account: dict, day: date) -> Optional[int]:
    """Balance of an account at the end of `day`.

    Accounts with bookings are reconstructed backwards from today's balance; accounts without
    (depots) use the last stored snapshot on or before that day.
    """
    if account["balance_cents"] is None:
        return None
    has_bookings = db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND status='booked' LIMIT 1", (account["id"],))
    if has_bookings and account["type"] != "depot":
        later = db.scalar(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE account_id=? AND status='booked' AND booking_date>?",
            (account["id"], day.isoformat()),
        )
        first = db.scalar("SELECT MIN(booking_date) FROM transactions WHERE account_id=?", (account["id"],))
        if first and day.isoformat() < first:
            return None
        return account["balance_cents"] - later
    snapshot = db.one(
        "SELECT balance_cents FROM balance_snapshots WHERE account_id=? AND date<=? ORDER BY date DESC LIMIT 1",
        (account["id"], day.isoformat()),
    )
    return snapshot["balance_cents"] if snapshot else None


def networth(db: Database, today: Optional[date] = None, months: int = 12) -> dict:
    today = today or date.today()
    accounts = db.all("SELECT * FROM accounts WHERE hidden=0 AND include_networth=1 ORDER BY sort, id")
    groups: dict[str, dict] = {}
    total = 0
    for account in accounts:
        value = account["balance_cents"] or 0
        total += value
        group = groups.setdefault(
            account["type"], {"type": account["type"], "label": TYPE_LABELS.get(account["type"], "Sonstiges"), "total": 0, "accounts": []}
        )
        group["total"] += value
        group["accounts"].append(account)

    history = []
    first_month = add_months(today.replace(day=1), -(months - 1))
    for index in range(months):
        month_start = add_months(first_month, index)
        point_day = min(month_bounds(month_start.strftime("%Y-%m"))[1], today)
        value = 0
        known = False
        for account in accounts:
            balance = _balance_at(db, account, point_day)
            if balance is not None:
                value += balance
                known = True
        if known:
            history.append({"date": point_day.isoformat(), "value": value})

    positions = db.all(
        """SELECT p.*, a.name AS account_name FROM positions p JOIN accounts a ON a.id = p.account_id
           WHERE a.hidden=0 ORDER BY p.value_cents DESC"""
    )
    change_30 = None
    month_ago = _sum_at(db, accounts, today - timedelta(days=30))
    if month_ago is not None:
        change_30 = total - month_ago
    return {
        "total": total,
        "groups": sorted(groups.values(), key=lambda g: list(TYPE_LABELS).index(g["type"]) if g["type"] in TYPE_LABELS else 99),
        "history": history,
        "positions": positions,
        "change_30": change_30,
    }


def _sum_at(db: Database, accounts: list[dict], day: date) -> Optional[int]:
    values = [_balance_at(db, a, day) for a in accounts]
    known = [v for v in values if v is not None]
    return sum(known) if known else None
