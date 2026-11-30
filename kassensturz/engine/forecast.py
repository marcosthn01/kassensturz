"""How much is freely available, will it last until the next salary, and for how long.

The forecast starts from the balances of the everyday accounts, subtracts card payments
that are not booked yet, adds the expected incomes and subtracts the expected contract
payments of the period. What remains is free to spend. Spending at the usual pace on top
of that gives the projected balance per day, and from it the date the money runs out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from . import recurring
from .analysis import Classifier, load_transactions, variable_daily_spending
from .analysis import first_booking as analysis_first_booking
from .taxonomy import Categories
from .text import add_months, days_in_month, month_bounds, to_date


@dataclass
class Period:
    start: date
    end: date
    mode: str  # salary, calendar, day

    @property
    def label(self) -> str:
        return {"salary": "bis zum nächsten Gehalt", "calendar": "bis Monatsende", "day": "bis zum Stichtag"}[self.mode]


def current_period(db: Database, today: date) -> Period:
    mode = db.get_setting("period_mode", "salary")
    if mode == "salary":
        salary = db.one(
            """SELECT * FROM contracts WHERE is_salary=1 AND direction='in' AND user_state<>'ignored'
               AND status<>'ended' AND interval='monthly' ORDER BY amount_cents DESC LIMIT 1"""
        )
        if salary and salary["last_date"] and salary["next_date"]:
            last, upcoming = to_date(salary["last_date"]), to_date(salary["next_date"])
            if (today - last).days <= 45:
                return Period(last, max(upcoming - timedelta(days=1), today), "salary")
        mode = "calendar"
    if mode.startswith("day:"):
        day = max(1, min(28, int(mode.split(":", 1)[1] or 1)))
        start = date(today.year, today.month, day)
        if today.day < day:
            start = add_months(start, -1)
        return Period(start, add_months(start, 1) - timedelta(days=1), "day")
    start, end = month_bounds(today.strftime("%Y-%m"))
    return Period(start, end, "calendar")


def _liquid_accounts(db: Database) -> list[dict]:
    return db.all("SELECT * FROM accounts WHERE include_liquid=1 AND hidden=0 ORDER BY sort, id")


def expected_events(db: Database, start: date, end: date, today: date) -> list[dict]:
    """Expected contract bookings in [start, end] on everyday accounts."""
    categories = Categories.load(db)
    accounts = {a["id"]: a for a in db.all("SELECT id, include_liquid, hidden FROM accounts")}
    events = []
    for row in db.all("SELECT * FROM contracts WHERE user_state<>'ignored'"):
        contract = recurring.effective(row)
        account = accounts.get(contract["account_id"]) if contract["account_id"] else None
        if account is not None and (not account["include_liquid"] or account["hidden"]):
            continue
        for day in recurring.occurrences(contract, start, end, today):
            events.append(
                {
                    "date": day.isoformat(),
                    "amount": contract["amount_cents"],
                    "name": contract["name"],
                    "contract_id": contract["id"],
                    "category_id": contract["category_id"],
                    "category": categories.name(contract["category_id"]),
                    "is_salary": bool(contract["is_salary"]),
                    "variable": bool(contract["variable"]),
                    "overdue": contract["status"] == "overdue" or to_date(contract["next_date"]) <= today,
                }
            )
    events.sort(key=lambda e: (e["date"], e["amount"]))
    return events


def build_forecast(db: Database, today: Optional[date] = None, horizon_days: int = 365) -> dict:
    today = today or date.today()
    period = current_period(db, today)
    accounts = _liquid_accounts(db)
    balance = sum(a["balance_cents"] or 0 for a in accounts)
    liquid_ids = [a["id"] for a in accounts]
    pending = 0
    if liquid_ids:
        pending = db.scalar(
            f"SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE status='pending' AND excluded=0 AND account_id IN ({','.join('?' * len(liquid_ids))})",
            liquid_ids,
        )
    start_balance = balance + pending
    buffer = int(db.get_setting("buffer_cents", 0) or 0)

    events = expected_events(db, today, today + timedelta(days=horizon_days), today)
    in_period = [e for e in events if e["date"] <= period.end.isoformat()]
    fixed_out = -sum(e["amount"] for e in in_period if e["amount"] < 0)
    income_in = sum(e["amount"] for e in in_period if e["amount"] > 0)
    free = start_balance + income_in - fixed_out - buffer

    days_left = (period.end - today).days + 1
    pace = variable_daily_spending(db, today)

    # What was spent outside contracts since the period began (shown next to the allowance).
    classifier = Classifier(db)
    spent_variable = 0
    for tx in load_transactions(db, period.start, today):
        account = classifier.accounts.get(tx["account_id"])
        if account and account["include_liquid"] and not tx["contract_id"] and classifier.kind(tx) == "expense":
            spent_variable -= tx["amount_cents"]

    # Day-by-day projection: usual spending every day, contract bookings on their dates.
    by_day: dict[str, int] = {}
    for event in events:
        by_day[event["date"]] = by_day.get(event["date"], 0) + event["amount"]
    curve = [{"date": today.isoformat(), "balance": start_balance}]
    running = start_balance
    runway_date = None
    lowest = (start_balance, today)
    period_lowest = (start_balance, today)
    for offset in range(1, horizon_days + 1):
        day = today + timedelta(days=offset)
        running += by_day.get(day.isoformat(), 0) - pace
        if offset <= 120:
            curve.append({"date": day.isoformat(), "balance": running})
        if running < lowest[0]:
            lowest = (running, day)
        if day <= period.end and running < period_lowest[0]:
            period_lowest = (running, day)
        if runway_date is None and running < 0:
            runway_date = day

    projected_end = start_balance + income_in - fixed_out - pace * max(0, days_left - 1)
    if projected_end < 0:
        status = "short"
    elif projected_end < max(pace * 7, 5000):
        status = "tight"
    else:
        status = "ok"

    monthly_in = sum(e["amount"] for e in events if e["amount"] > 0 and e["date"] < (today + timedelta(days=365)).isoformat()) / 12
    monthly_fixed = -sum(e["amount"] for e in events if e["amount"] < 0 and e["date"] < (today + timedelta(days=365)).isoformat()) / 12
    monthly_net = int(monthly_in - monthly_fixed - pace * 30.44)

    upcoming = [e for e in events if e["date"] <= (today + timedelta(days=30)).isoformat()]
    return {
        "today": today.isoformat(),
        "period": {
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "mode": period.mode,
            "label": period.label,
            "days_total": (period.end - period.start).days + 1,
            "days_left": days_left,
        },
        "balance": balance,
        "pending": pending,
        "buffer": buffer,
        "fixed_out": fixed_out,
        "income_in": income_in,
        "free": free,
        "per_day": int(free / days_left) if days_left > 0 else free,
        "pace": pace,
        "spent_variable": spent_variable,
        "projected_end": projected_end,
        "shortfall": -projected_end if projected_end < 0 else 0,
        "status": status,
        "period_lowest": {"balance": period_lowest[0], "date": period_lowest[1].isoformat()},
        "runway": {
            "date": runway_date.isoformat() if runway_date else None,
            "days": (runway_date - today).days if runway_date else None,
            "horizon_days": horizon_days,
        },
        "monthly_net": monthly_net,
        "lowest": {"balance": lowest[0], "date": lowest[1].isoformat()},
        "curve": curve,
        "upcoming": upcoming,
        "has_salary": any(e["is_salary"] for e in events),
        "accounts": [{"id": a["id"], "name": a["name"], "balance": a["balance_cents"]} for a in accounts],
    }


def emergency_fund(db: Database, today: Optional[date] = None) -> dict:
    """How many months the money on everyday and savings accounts covers the usual spending."""
    today = today or date.today()
    reserves = db.scalar(
        "SELECT COALESCE(SUM(balance_cents), 0) FROM accounts WHERE hidden=0 AND type IN ('giro', 'cash', 'savings', 'credit')"
    )
    classifier = Classifier(db)
    start = add_months(today.replace(day=1), -6)
    end = today.replace(day=1) - timedelta(days=1)
    first = analysis_first_booking(db)
    if first is not None:
        first_full = first if first.day == 1 else add_months(first.replace(day=1), 1)
        start = max(start, first_full)
    if start > end:
        return {"reserves": reserves, "monthly_expenses": 0, "months": None,
                "target_months": int(db.get_setting("emergency_months", 3))}
    spent = 0
    for tx in load_transactions(db, start, end):
        if classifier.kind(tx) == "expense":
            spent -= tx["amount_cents"]
    months = max(1, (end.year - start.year) * 12 + end.month - start.month + 1)
    monthly = int(spent / months)
    return {
        "reserves": reserves,
        "monthly_expenses": monthly,
        "months": round(reserves / monthly, 1) if monthly > 0 else None,
        "target_months": int(db.get_setting("emergency_months", 3)),
        "basis_months": months,
    }


__all__ = ["Period", "current_period", "build_forecast", "expected_events", "emergency_fund", "days_in_month"]
