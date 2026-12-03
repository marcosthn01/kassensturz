"""How much is freely available, will it last until the next salary, and for how long.

The forecast starts from the balances of the everyday accounts, subtracts card payments
that are not booked yet, adds the expected incomes and subtracts the expected contract
payments of the period. What remains is free to spend. Spending at the usual pace on top
of that gives the projected balance per day, and from it the date the money runs out.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from . import recurring
from .analysis import Classifier, daily_spending, load_transactions
from .analysis import first_booking as analysis_first_booking
from .taxonomy import Categories
from .text import account_label, add_months, days_in_month, month_bounds, month_name_de, month_short_de, to_date

# Calendar and Stichtag mode offer at least this many periods back (salary mode and older data: back to the first
# booking). Only `months` of trend and category is capped at 1–36 (api-contract §3.5).
MAX_PERIODS_BACK = 36
# Two salary bookings closer than this belong to the same period (a correction, a split payment).
MIN_SALARY_GAP_DAYS = 10
# While the salary is late, the period runs on at least this many days after today (it never collapses to today).
LATE_SALARY_DAYS = 6
# Pending bookings and booked ones without a contract that match an expected contract booking (±20 %).
EVENT_MATCH_SHARE = 0.2


@dataclass(frozen=True)
class Period:
    """One "Gehaltsmonat" (salary mode), calendar month, or month from a fixed Stichtag.

    The same periods are used everywhere: Übersicht, Ausgaben, Kategorie, Budgets and Rückblick.
    """

    start: date
    end: date
    mode: str  # salary, calendar, day
    # The month the period belongs to (YYYY-MM) when it is known better than from the start day (salary mode).
    month: Optional[str] = None

    @property
    def label(self) -> str:
        """Until when "Noch frei" counts (kept for the forecast's `period.label`)."""
        return {"salary": "bis zum nächsten Gehalt", "calendar": "bis Monatsende", "day": "bis zum Stichtag"}[self.mode]

    @property
    def label_month(self) -> str:
        """YYYY-MM of the month the period's salary belongs to: the start month for nominal pay days 1–24, the
        following month from the 25th (27 Okt. – 26 Nov. is "2026-11", „Dein November“). Never the middle day."""
        if self.month:
            return self.month
        return label_for(self.start, None)

    @property
    def salary_date(self) -> Optional[date]:
        """Salary mode only: the day the next salary is expected (the day after the period)."""
        return self.end + timedelta(days=1) if self.mode == "salary" else None

    @property
    def days_total(self) -> int:
        return (self.end - self.start).days + 1

    def running(self, today: date) -> bool:
        return self.start <= today <= self.end

    def days_elapsed(self, today: date) -> int:
        if today < self.start:
            return 0
        return min(self.days_total, (today - self.start).days + 1)

    def as_dict(self, today: date) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "mode": self.mode,
            "label_month": self.label_month,
            "label": month_name_de(self.label_month),
            "label_short": month_short_de(self.label_month),
            "salary_date": self.salary_date.isoformat() if self.salary_date else None,
            "days_total": self.days_total,
            "days_elapsed": self.days_elapsed(today),
            "running": self.running(today),
        }


def label_for(start: date, due_day: Optional[int]) -> str:
    """The label month of a period that starts on `start` with a salary due on `due_day` (None: `start` itself)."""
    nominal = recurring.nominal_date(start, due_day) if due_day else start
    return (add_months(nominal.replace(day=1), 1) if nominal.day >= 25 else nominal).strftime("%Y-%m")


def salary_contract(db: Database) -> Optional[dict]:
    """The contract that sets the Gehaltsmonat: the owner's confirmed salary, else the detected one."""
    return db.one(
        f"""SELECT * FROM contracts WHERE {recurring.EFFECTIVE_SALARY_SQL} AND direction='in' AND user_state<>'ignored'
            AND status<>'ended' AND interval='monthly' AND {recurring.SHOWN_CONTRACT_SQL}
            ORDER BY amount_cents DESC, id LIMIT 1"""
    )


def current_period(db: Database, today: date) -> Period:
    mode = db.get_setting("period_mode", "salary")
    if mode == "salary":
        salary = salary_contract(db)
        if salary and salary["last_date"] and salary["next_date"]:
            last, upcoming = to_date(salary["last_date"]), to_date(salary["next_date"])
            if (today - last).days <= 45:
                end = upcoming - timedelta(days=1)
                if today >= upcoming:
                    # The salary is late: the period runs on until it arrives, at least a week, so the contract
                    # payments of the next days still count and „pro Tag“ is not the whole balance.
                    end = max(end, today + timedelta(days=LATE_SALARY_DAYS))
                return Period(last, max(end, today), "salary", label_for(last, salary["due_day"]))
        mode = "calendar"
    if isinstance(mode, str) and mode.startswith("day:"):
        try:
            day = max(1, min(28, int(mode.split(":", 1)[1] or 1)))
        except ValueError:
            day = 1
        start = date(today.year, today.month, day)
        if today.day < day:
            start = add_months(start, -1)
        return Period(start, add_months(start, 1) - timedelta(days=1), "day")
    start, end = month_bounds(today.strftime("%Y-%m"))
    return Period(start, end, "calendar")


def salary_late(db: Database, today: date) -> Optional[dict]:
    """{expected: date} from the 2nd business day after the salary was expected and has not come, else None."""
    salary = salary_contract(db)
    if not salary or not salary["next_date"] or not salary["last_date"]:
        return None
    expected = to_date(salary["next_date"])
    if today < recurring.salary_overdue_from(expected):
        return None
    return {"expected": expected.isoformat()}


def _salary_boundaries(db: Database, current: Period) -> list[tuple[date, Optional[int]]]:
    """(start day, nominal pay day) of the salary periods up to the current one, oldest first.

    The booking days of the current salary, and before its first booking those of every contract that was the
    salary before (a job change; ended contracts included)."""
    salary = salary_contract(db)
    if salary is None:
        return [(current.start, None)]
    others = db.all(
        f"""SELECT id, due_day FROM contracts WHERE direction='in' AND {recurring.EFFECTIVE_SALARY_SQL}
            AND user_state<>'ignored' AND interval='monthly' AND id<>? AND {recurring.SHOWN_CONTRACT_SQL}
            ORDER BY last_date DESC, id""", (salary["id"],))
    days: list[tuple[date, Optional[int]]] = []
    edge: Optional[date] = None
    for contract in [salary, *others]:
        rows = db.all("SELECT DISTINCT booking_date FROM transactions WHERE contract_id=? AND amount_cents>0 "
                      "AND status='booked' AND excluded=0 ORDER BY booking_date", (contract["id"],))
        found = [to_date(r["booking_date"]) for r in rows]
        found = [day for day in found if edge is None or day < edge]
        days.extend((day, contract["due_day"]) for day in found)
        if found:
            edge = found[0] if edge is None else min(edge, found[0])
    bounds: list[tuple[date, Optional[int]]] = []
    for day, due in sorted(days):
        if (current.start - day).days < MIN_SALARY_GAP_DAYS:
            continue  # the current period's own salary, or one too close before it
        if bounds and (day - bounds[-1][0]).days < MIN_SALARY_GAP_DAYS:
            continue
        bounds.append((day, due))
    bounds.append((current.start, None))
    return bounds


def _distinct_labels(periods: list[Period]) -> list[Period]:
    """Every period, newest first, gets a label month before the one after it (consecutive labels differ)."""
    out = periods[:1]
    for period in periods[1:]:
        newer = out[-1].label_month
        if period.label_month >= newer:
            earlier = add_months(date(int(newer[:4]), int(newer[5:7]), 1), -1).strftime("%Y-%m")
            period = replace(period, month=earlier)
        out.append(period)
    return out


def period_list(db: Database, today: date, back: Optional[int] = None) -> list[Period]:
    """The current period and up to `back` periods before it (None: back to the first booking); index i is offset -i.

    Salary mode: the boundaries are the booking days of the salary, so period k is [d_k, d_(k+1) - 1 day]; before
    the first salary the periods are calendar months, back to the first booking. Calendar and Stichtag mode shift
    by whole months, at least 36 of them. Only dates are computed here (cheap for any length).
    """
    current = current_period(db, today)
    periods = [current]
    first = analysis_first_booking(db)

    def full() -> bool:
        return back is not None and len(periods) > back

    if current.mode == "salary":
        bounds = _salary_boundaries(db, current)
        for index in range(len(bounds) - 1, 0, -1):
            if full():
                return _distinct_labels(periods)
            start, due = bounds[index - 1]
            periods.append(Period(start, bounds[index][0] - timedelta(days=1), "salary", label_for(start, due)))
        end = bounds[0][0] - timedelta(days=1)
        if first is not None and first <= end and not full():
            start = end.replace(day=1)
            if start.strftime("%Y-%m") >= periods[-1].label_month:
                start = add_months(start, -1)  # a few days before the first salary join the month before
            periods.append(Period(start, end, "calendar", start.strftime("%Y-%m")))
            while start > first and not full():
                end = start - timedelta(days=1)
                start = end.replace(day=1)
                periods.append(Period(start, end, "calendar"))
        return _distinct_labels(periods)
    count = MAX_PERIODS_BACK
    if first is not None and first < current.start:
        count = max(count, (current.start.year - first.year) * 12 + current.start.month - first.month + 1)
    if back is not None:
        count = min(count, back)
    for offset in range(1, count + 1):
        start = add_months(current.start, -offset)
        periods.append(Period(start, add_months(current.start, -offset + 1) - timedelta(days=1), current.mode))
    return periods


def period_at(db: Database, offset: int, today: date) -> Optional[Period]:
    """offset 0 is current_period(), -1 the period before, and so on. None beyond the history."""
    if offset > 0:
        return None
    periods = period_list(db, today, -offset)
    return periods[-offset] if len(periods) > -offset else None


def period_for_month(db: Database, month: str, today: date) -> Optional[tuple[int, Period]]:
    """(offset, period) of the period whose label month is `month` (YYYY-MM), searching the whole history."""
    for index, period in enumerate(period_list(db, today)):
        if period.label_month == month:
            return -index, period
    return None


def periods_before(db: Database, period: Period, count: int, today: date) -> list[Period]:
    """Up to `count` periods before `period`, newest first (for rollover budgets and "üblich")."""
    periods = period_list(db, today)
    for index, candidate in enumerate(periods):
        if candidate.start == period.start:
            return periods[index + 1:index + 1 + count]
    # A period from somewhere else (should not happen): fall back to whole months.
    return [Period(add_months(period.start, -k), add_months(period.start, -k + 1) - timedelta(days=1), period.mode)
            for k in range(1, count + 1)]


def comparable_periods(db: Database, periods: list[Period], index: int, count: int = 6) -> list[Period]:
    """„Üblich“: up to `count` periods before periods[index] that lie completely inside the imported history. In
    salary mode only Gehaltsmonate: the calendar stub before the first salary booking is never compared (ST-09)."""
    first = analysis_first_booking(db)
    if first is None:
        return []
    salary_mode = bool(periods) and periods[0].mode == "salary"
    return [p for p in periods[index + 1:index + 1 + count] if p.start >= first and (not salary_mode or p.mode == "salary")]


def first_offset(db: Database, today: date, periods: Optional[list[Period]] = None) -> int:
    """The oldest offset whose period has bookings (0 when there are none)."""
    first = analysis_first_booking(db)
    periods = periods or period_list(db, today)
    if first is None:
        return 0
    oldest = 0
    for index, period in enumerate(periods):
        if period.end < first:
            break
        oldest = -index
    return oldest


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
        group = categories.group(contract["category_id"])
        for day in recurring.occurrences(contract, start, end, today):
            events.append(
                {
                    "date": day.isoformat(),
                    "amount": contract["amount_cents"],
                    "name": contract["name"],
                    "contract_id": contract["id"],
                    "category_id": contract["category_id"],
                    "category": categories.name(contract["category_id"]),
                    "group_key": group["key"] if group else "ohne",
                    "icon": group["icon"] if group else "dots",
                    "is_salary": bool(contract["is_salary"]),
                    "variable": bool(contract["variable"]),
                    "overdue": contract["status"] == "overdue" or to_date(contract["next_date"]) <= today,
                }
            )
    events.sort(key=lambda e: (e["date"], e["amount"]))
    return events


def _contract_identities(db: Database) -> dict[int, dict]:
    """Per contract: merchant key, mandates of its bookings and the grace window of its rhythm (event matching)."""
    out: dict[int, dict] = {}
    for row in db.all("SELECT id, merchant_key, interval, user_interval FROM contracts"):
        interval = recurring.BY_KEY.get(row["user_interval"] or row["interval"] or "")  # the owner's rhythm (SW-04)
        out[row["id"]] = {"merchant_key": row["merchant_key"], "mandates": set(),
                          "grace": recurring.grace_days(interval) if interval else 5.0}
    for row in db.all("SELECT DISTINCT contract_id, creditor_id, mandate_ref FROM transactions "
                      "WHERE contract_id IS NOT NULL AND mandate_ref IS NOT NULL AND mandate_ref<>''"):
        if row["contract_id"] in out:
            out[row["contract_id"]]["mandates"].add(recurring._mandate_identity(row))
    return out


def _drop_matched_events(db: Database, events: list[dict], period: Period, today: date, liquid_ids: list[int]) -> list[dict]:
    """Expected contract bookings that are already there: a pending (vorgemerkt) booking of an everyday account in
    the period, or a booked one without a contract, of the same contract (merchant or mandate), within ±20 % of
    the amount and inside the contract's grace window. Each such booking stands for one expected booking, which
    then is not counted a second time (in `fixed_out`, `upcoming` and the curve)."""
    if not liquid_ids or not events:
        return events
    marks = ",".join("?" * len(liquid_ids))
    candidates = db.all(
        f"""SELECT id, booking_date, amount_cents, merchant_key, creditor_id, mandate_ref FROM transactions
            WHERE excluded=0 AND is_transfer=0 AND account_id IN ({marks}) AND booking_date BETWEEN ? AND ?
              AND (status IN ('pending', 'reserved') OR (status='booked' AND contract_id IS NULL AND booking_date<=?))
            ORDER BY booking_date, id""",
        (*liquid_ids, period.start.isoformat(), period.end.isoformat(), today.isoformat()))
    if not candidates:
        return events
    identities = _contract_identities(db)
    dropped: set[int] = set()
    for tx in candidates:
        mandate = recurring._mandate_identity(tx)
        day = to_date(tx["booking_date"])
        best, best_gap = None, None
        for index, event in enumerate(events):
            if index in dropped or (event["amount"] < 0) != (tx["amount_cents"] < 0):
                continue
            identity = identities.get(event["contract_id"])
            if identity is None:
                continue
            same = (mandate is not None and mandate in identity["mandates"]) or (
                bool(tx["merchant_key"]) and tx["merchant_key"] == identity["merchant_key"])
            if not same or abs(abs(tx["amount_cents"]) - abs(event["amount"])) > abs(event["amount"]) * EVENT_MATCH_SHARE:
                continue
            gap = abs((to_date(event["date"]) - day).days)
            if gap > identity["grace"] + (1 if event["overdue"] else 0):
                continue
            if best_gap is None or gap < best_gap:
                best, best_gap = index, gap
        if best is not None:
            dropped.add(best)
    return [event for index, event in enumerate(events) if index not in dropped]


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
    # Rücklage für Jahresverträge (ST-05): what should be put aside now, so the reserve builds up until a payment is
    # due; subtracted from „Noch frei“ when the owner switched it on.
    reserves = recurring.reserve(db)
    reserve_monthly = reserves["monthly"]
    reserve_held = reserve_held_now(reserves["items"], period)
    reserve_on = db.get_setting("reserve_in_free", False) is True
    reserve = reserve_held if reserve_on else 0

    events = expected_events(db, today, today + timedelta(days=horizon_days), today)
    events = _drop_matched_events(db, events, period, today, liquid_ids)
    late = salary_late(db, today)
    if period.mode == "salary" and period.salary_date:
        # A late salary arrives at the end of the stretched period (the period's `salary_date`), never inside it.
        salary = salary_contract(db)
        for event in events:
            if salary and event["contract_id"] == salary["id"] and event["date"] <= period.end.isoformat():
                event["date"] = period.salary_date.isoformat()
        events.sort(key=lambda e: (e["date"], e["amount"]))
    in_period = [e for e in events if e["date"] <= period.end.isoformat()]
    fixed_out = -sum(e["amount"] for e in in_period if e["amount"] < 0)
    income_in = sum(e["amount"] for e in in_period if e["amount"] > 0)
    free = start_balance + income_in - fixed_out - buffer - reserve

    days_left = (period.end - today).days + 1
    spending = daily_spending(db, today)
    pace = spending["pace"]

    # What was spent outside contracts since the period began (shown next to the allowance).
    classifier = Classifier(db)
    spent_variable = 0
    for tx in load_transactions(db, period.start, today):
        account = classifier.accounts.get(tx["account_id"])
        if account and account["include_liquid"] and not tx["contract_id"] and classifier.kind(tx) == "expense":
            spent_variable -= tx["amount_cents"]

    # Day-by-day projection: usual spending every day, contract bookings on their dates.
    by_day: dict[str, int] = {}
    day_events: dict[str, list[dict]] = {}
    for event in events:
        by_day[event["date"]] = by_day.get(event["date"], 0) + event["amount"]
        day_events.setdefault(event["date"], []).append({"name": event["name"], "amount": event["amount"],
                                                         "is_salary": event["is_salary"]})
    curve = [{"date": today.isoformat(), "balance": start_balance}]
    running = start_balance
    runway_date = None
    lowest = (start_balance, today)
    period_lowest = (start_balance, today)
    for offset in range(1, horizon_days + 1):
        day = today + timedelta(days=offset)
        running += by_day.get(day.isoformat(), 0) - pace
        if offset <= 120:
            point = {"date": day.isoformat(), "balance": running}
            if day.isoformat() in day_events:
                point["events"] = day_events[day.isoformat()]
            curve.append(point)
        if running < lowest[0]:
            lowest = (running, day)
        if day <= period.end and running < period_lowest[0]:
            period_lowest = (running, day)
        if runway_date is None and running < 0:
            runway_date = day

    # The usual flexible spending until the period ends; what is left then is `free - usual_rest` (the Puffer and
    # the Rücklage stay subtracted, like in `free`, so the status always agrees with the hero).
    usual_rest = pace * max(0, days_left - 1)
    projected_end = free - usual_rest
    if projected_end < 0:
        status = "short"
    elif projected_end < max(pace * 7, 5000) or free < 0 or late:
        status = "tight"
    else:
        status = "ok"

    # „Auf Dauer“ (ST-01): the monthly sums of `GET /api/contracts` (every contract counted with its rhythm) minus the
    # usual flexible spending of an average month.
    totals = recurring.monthly_totals(db)
    monthly_net = int(totals["monthly_in"] - totals["monthly_out"] - totals["monthly_savings"] - pace * 30.44)

    upcoming = [e for e in events if e["date"] <= (today + timedelta(days=30)).isoformat()]
    return {
        "today": today.isoformat(),
        "period": {
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "mode": period.mode,
            "label": period.label,
            "label_month": period.label_month,
            "salary_date": period.salary_date.isoformat() if period.salary_date else None,
            "days_total": period.days_total,
            "days_left": days_left,
            "days_elapsed": period.days_elapsed(today),
        },
        "balance": balance,
        "pending": pending,
        "buffer": buffer,
        "reserve": reserve,
        "reserve_held": reserve_held,
        "reserve_monthly": reserve_monthly,
        "reserve_in_free": reserve_on,
        "fixed_out": fixed_out,
        "income_in": income_in,
        "free": free,
        "per_day": int(free / days_left) if days_left > 0 else free,
        "pace": pace,
        # One-off big purchases left out of the pace (the „Größere Ausgabe“ rule, ST-10).
        "pace_excluded": {"amount": spending["excluded_amount"], "count": spending["excluded_count"]},
        "spent_variable": spent_variable,
        "usual_rest": usual_rest,
        "projected_end": projected_end,
        "shortfall": -projected_end if projected_end < 0 else 0,
        "status": status,
        "salary_late": late,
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
        "accounts": [{"id": a["id"], "name": account_label(a["name"]), "balance": a["balance_cents"]} for a in accounts],
    }


def reserve_held_now(items: list[dict], period: Period) -> int:
    """ST-05: per contract of the Rücklage (amount A, `next_date` d, yearly cost Y): n = the number of whole periods
    from the period end until d (the smallest k ≥ 0 with add_months(period.end, k) ≥ d); nothing is held when n is 0
    (the payment falls into this period and is in `fixed_out`), else max(0, A − n · Y/12). So the reserve grows by
    about a twelfth of the yearly cost per period until the payment is due, and is 0 right after it."""
    held = 0.0
    for item in items:
        try:
            due = to_date(str(item["next_date"]))
        except (TypeError, ValueError):
            continue
        n = 0
        while add_months(period.end, n) < due and n < 600:
            n += 1
        if n:
            held += max(0.0, item["amount"] - n * item["yearly"] / 12)
    return int(round(held))


EMERGENCY_PERIODS = 6  # the window of „üblich“ (budgets.SUGGESTION_PERIODS, reports.HISTORY_PERIODS)


def emergency_fund(db: Database, today: Optional[date] = None) -> dict:
    """How many months the money on everyday and savings accounts covers the usual spending (api-contract §3.10).

    `monthly_expenses` is the average Ausgaben of the last up to 6 complete periods inside the imported history (the
    window and filters of „üblich“, ST-13); `months` is never negative (QA-08: 0 when the accounts are in the minus)."""
    from .analysis import summarize

    today = today or date.today()
    reserves = db.scalar(
        "SELECT COALESCE(SUM(balance_cents), 0) FROM accounts WHERE hidden=0 AND type IN ('giro', 'cash', 'savings', 'credit')"
    )
    target = int(db.get_setting("emergency_months", 3))
    classifier = Classifier(db)
    summaries = [summarize(db, p.start, p.end, classifier)
                 for p in comparable_periods(db, period_list(db, today, EMERGENCY_PERIODS), 0, EMERGENCY_PERIODS)]
    spent = [s["expenses"] for s in summaries if s["income"] or s["expenses"]]
    if not spent:
        return {"reserves": reserves, "monthly_expenses": 0, "months": None, "target_months": target, "basis_months": 0}
    monthly = int(round(sum(spent) / len(spent)))
    if monthly <= 0:
        months = None
    elif reserves <= 0:
        months = 0.0
    else:
        months = round(reserves / monthly, 1) or 0.0
    return {
        "reserves": reserves,
        "monthly_expenses": monthly,
        "months": months,
        "target_months": target,
        "basis_months": len(spent),
    }


__all__ = ["Period", "current_period", "period_list", "period_at", "period_for_month", "periods_before", "first_offset",
           "comparable_periods", "reserve_held_now",
           "salary_contract", "salary_late", "label_for", "build_forecast", "expected_events", "emergency_fund", "days_in_month"]
