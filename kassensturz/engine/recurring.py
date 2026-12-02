"""Find contracts, subscriptions and regular income in the booking history.

Bookings of one merchant are split into chains of similar amounts (a chain follows the latest
amount, so a price increase stays in the same chain). A chain whose gaps match one rhythm
(weekly ... yearly) becomes a contract. Results are merged into the contracts table so that
the user's own settings (ignored, cancelled, renamed, notice period) survive re-detection.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from ..db import Database, utcnow
from .taxonomy import HABIT_CATEGORIES, Categories
from .text import add_months, days_in_month, next_business_day, previous_business_day, to_date


@dataclass(frozen=True)
class Interval:
    key: str
    label: str
    days: float
    tolerance: float
    months: Optional[int]
    per_year: float


INTERVALS = [
    Interval("weekly", "wöchentlich", 7, 2, None, 52.18),
    Interval("biweekly", "alle 2 Wochen", 14, 3, None, 26.09),
    Interval("monthly", "monatlich", 30.44, 6, 1, 12),
    Interval("bimonthly", "alle 2 Monate", 60.88, 9, 2, 6),
    Interval("quarterly", "vierteljährlich", 91.31, 13, 3, 4),
    Interval("fourmonthly", "alle 4 Monate", 121.75, 14, 4, 3),
    Interval("halfyearly", "halbjährlich", 182.62, 21, 6, 2),
    Interval("yearly", "jährlich", 365.25, 28, 12, 1),
]
BY_KEY = {interval.key: interval for interval in INTERVALS}
SKIP_CATEGORIES = {"abhebung", "umbuchung", "kreditkartenabrechnung", "kapitalertrag"}
# Contracts that do not come every month: the "Rücklage für Jahresverträge" saves for them monthly.
RESERVE_INTERVALS = ("bimonthly", "quarterly", "fourmonthly", "halfyearly", "yearly")
# Kündigungsfrist presets (design-spec §7.11): 'monthly', 'term_end' (1 or 3 months before the end of
# the term) and 'custom' (own number of days, optional term end).
NOTICE_KINDS = ("monthly", "term_end", "custom")
TERM_END_NOTICE_DAYS = (30, 90)
MONTHLY_NOTICE_DAYS = 30
MONTHLY_NOTICE_TEXT = "jederzeit, mit 1 Monat Frist"
MAX_NOTICE_DAYS = 730


@dataclass
class Detected:
    direction: str
    merchant_key: str
    name: str
    interval: Interval
    tx_ids: list[int]
    dates: list[date]
    amounts: list[int]
    category_id: Optional[int]
    account_id: int
    has_mandate: bool
    is_salary: bool = False
    price_history: list[dict] = field(default_factory=list)

    @property
    def amount(self) -> int:
        """Per payment: the median of the last three. After a price increase of an outgoing contract (the latest
        `price_history` entry costs more) the newest price counts at once, from the payments since the change,
        so the monthly and yearly sums and the forecast do not lag behind the bank."""
        recent = self.amounts[-3:]
        if self.direction == "out" and self.price_history:
            change = self.price_history[-1]
            try:
                increased = abs(int(change["new"])) > abs(int(change["old"]))
                since = to_date(str(change["date"]))
            except (KeyError, TypeError, ValueError):
                increased = False
            if increased:
                segment = [a for d, a in zip(self.dates, self.amounts) if d >= since]
                if segment:
                    recent = segment[-3:]
        return int(statistics.median(recent))

    @property
    def variable(self) -> bool:
        """The amount changes often (phone bill), as opposed to a single price change."""
        recent = [abs(a) for a in self.amounts[-7:]]
        if len(recent) < 3:
            return False
        changes = sum(1 for a, b in zip(recent, recent[1:]) if abs(b - a) > max(a * 0.01, 5))
        return changes >= max(2, (len(recent) - 1) // 2)


def grace_days(interval: Interval) -> float:
    return max(5.0, interval.days * 0.25)


def month_date(year: int, month: int, due_day: int) -> date:
    """The due day in a month, clamped to the month's length (31 -> 30 in November)."""
    while month > 12:
        year, month = year + 1, month - 12
    while month < 1:
        year, month = year - 1, month + 12
    return date(year, month, max(1, min(due_day, days_in_month(year, month))))


def roll(day: date, direction: str) -> date:
    """Weekend and holiday bookings: money comes in on the business day before, goes out on the one after."""
    if direction == "in":
        return previous_business_day(day)
    return next_business_day(day)


def nominal_date(actual: date, due_day: int) -> date:
    """The due date an actual booking belongs to (a salary due on the 1st paid on 30 October belongs to 1 November)."""
    candidates = [month_date(actual.year, actual.month + offset, due_day) for offset in (-1, 0, 1)]
    return min(candidates, key=lambda c: abs((c - actual).days))


def next_due(last: date, interval: Interval, due_day: Optional[int] = None, direction: str = "out") -> date:
    """Expected date of the next booking after `last`."""
    if interval.months:
        day = due_day or last.day
        anchor = nominal_date(last, day)
        return roll(month_date(anchor.year, anchor.month + interval.months, day), direction)
    return roll(last + timedelta(days=round(interval.days)), direction)


def status_for(last: date, interval: Interval, today: date) -> str:
    gap = (today - last).days
    if gap <= interval.days + grace_days(interval):
        return "active"
    if gap <= 2 * interval.days + grace_days(interval):
        return "overdue"
    return "ended"


def _chains(txs: list[dict]) -> list[list[dict]]:
    """Split one merchant's bookings into chains of similar amounts."""
    chains: list[list[dict]] = []
    for tx in txs:
        amount = abs(tx["amount_cents"])
        best, best_diff = None, None
        for chain in chains:
            last = abs(chain[-1]["amount_cents"])
            diff = abs(amount - last)
            if diff <= max(0.25 * last, 300) and (best_diff is None or diff < best_diff):
                best, best_diff = chain, diff
        if best is None:
            chains.append([tx])
        else:
            best.append(tx)
    return chains


def _dedupe_same_period(chain: list[dict]) -> list[dict]:
    """Two bookings within 3 days (a correction, a split payment) count as one occurrence."""
    out: list[dict] = []
    for tx in chain:
        if out and (to_date(tx["booking_date"]) - to_date(out[-1]["booking_date"])).days <= 3:
            continue
        out.append(tx)
    return out


def _match_interval(gaps: list[int]) -> Optional[tuple[Interval, float]]:
    if not gaps:
        return None
    middle = statistics.median(gaps)
    for interval in INTERVALS:
        if abs(middle - interval.days) <= interval.tolerance:
            regular = sum(1 for g in gaps if abs(g - interval.days) <= interval.tolerance) / len(gaps)
            return interval, regular
    return None


def _price_history(dates: list[date], amounts: list[int]) -> list[dict]:
    """Lasting amount changes: the new amount repeats, or it is the latest booking."""
    history = []
    stable = amounts[0]
    for index in range(1, len(amounts)):
        current = amounts[index]
        if abs(current - stable) <= max(abs(stable) * 0.01, 5):
            continue
        lasting = index == len(amounts) - 1 or abs(amounts[index + 1] - current) <= max(abs(current) * 0.01, 5)
        if lasting:
            history.append({"date": dates[index].isoformat(), "old": stable, "new": current})
            stable = current
    return history


def _analyze(chain: list[dict], categories: Categories, today: date) -> Optional[Detected]:
    chain = _dedupe_same_period(chain)
    if len(chain) < 2:
        return None
    dates = [to_date(tx["booking_date"]) for tx in chain]
    amounts = [tx["amount_cents"] for tx in chain]
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    match = _match_interval(gaps)
    if match is None:
        return None
    interval, regular = match
    has_mandate = any(tx["mandate_ref"] or tx["creditor_id"] for tx in chain)
    spread = (max(map(abs, amounts)) - min(map(abs, amounts))) / max(1, statistics.median(map(abs, amounts)))
    category_ids = [tx["category_id"] for tx in chain if tx["category_id"]]
    category_id = statistics.mode(category_ids) if category_ids else None
    category_key = categories.key(category_id)

    if category_key in SKIP_CATEGORIES:
        return None
    if category_key in HABIT_CATEGORIES and not has_mandate:
        return None
    if has_mandate:
        if regular < 0.6:
            return None
    elif interval.days >= 90:
        # Rare rhythms: two bookings are enough when the amount is exactly the same.
        if regular < 0.7 or (len(chain) < 3 and spread > 0.01):
            return None
    elif len(chain) < 3 or regular < 0.7:
        return None
    if interval.days < 28 and spread > 0.3:
        return None
    if (today - dates[-1]).days > max(400, 3 * interval.days):
        return None
    direction = "in" if statistics.median(amounts) > 0 else "out"
    detected = Detected(
        direction=direction,
        merchant_key=chain[-1]["merchant_key"],
        name=chain[-1]["merchant"] or chain[-1]["merchant_key"],
        interval=interval,
        tx_ids=[tx["id"] for tx in chain],
        dates=dates,
        amounts=amounts,
        category_id=category_id,
        account_id=chain[-1]["account_id"],
        has_mandate=has_mandate,
    )
    if not detected.variable:
        detected.price_history = _price_history(dates, amounts)
    return detected


def detect(db: Database, today: Optional[date] = None) -> list[Detected]:
    """Run detection over the whole history (no database writes)."""
    today = today or date.today()
    categories = Categories.load(db)
    rows = db.all(
        """SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.merchant, t.merchant_key, t.category_id,
                  t.creditor_id, t.mandate_ref
           FROM transactions t JOIN accounts a ON a.id = t.account_id
           WHERE t.status='booked' AND t.is_transfer=0 AND t.excluded=0 AND a.hidden=0
             AND t.merchant_key IS NOT NULL AND t.amount_cents<>0
           ORDER BY t.booking_date, t.id"""
    )
    groups: dict[tuple[str, str], list[dict]] = {}
    for tx in rows:
        direction = "in" if tx["amount_cents"] > 0 else "out"
        groups.setdefault((direction, tx["merchant_key"]), []).append(tx)

    # Regular transfers from everyday accounts into savings accounts or depots ("Sparrate").
    sparen_id = categories.id("sparen")
    for tx in db.all(
        """SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.transfer_account_id, t.creditor_id, t.mandate_ref,
                  p.name AS peer_name
           FROM transactions t JOIN accounts a ON a.id = t.account_id JOIN accounts p ON p.id = t.transfer_account_id
           WHERE t.status='booked' AND t.is_transfer=1 AND t.excluded=0 AND a.hidden=0 AND a.include_liquid=1
             AND p.include_liquid=0 AND t.amount_cents<0
           ORDER BY t.booking_date, t.id"""
    ):
        tx.update(merchant=f"Sparen: {tx['peer_name']}", merchant_key=f"sparen{tx['transfer_account_id']}", category_id=sparen_id)
        groups.setdefault(("out", tx["merchant_key"]), []).append(tx)

    found: list[Detected] = []
    for (_direction, _key), txs in groups.items():
        for chain in _chains(txs):
            detected = _analyze(chain, categories, today)
            if detected:
                found.append(detected)

    # Salary: regular income in the salary category, otherwise the largest regular monthly income.
    salary_id = categories.id("gehalt")
    incomes = [d for d in found if d.direction == "in" and d.interval.key in ("monthly", "biweekly", "weekly")]
    salaries = [d for d in incomes if d.category_id == salary_id]
    if not salaries:
        salaries = sorted((d for d in incomes if d.amount >= 50000), key=lambda d: d.amount, reverse=True)[:1]
    for d in salaries:
        d.is_salary = True
    return found


def _typical_day(dates: list[date]) -> int:
    """Nominal day of month, robust against payments that move across the month end."""
    recent = dates[-3:]
    plain = [d.day for d in recent]
    # Late-month days as offsets from the next month's start: 30 Oct -> -1, 1 Nov -> 1.
    shifted = [d.day - days_in_month(d.year, d.month) if d.day >= 25 else d.day for d in recent]
    spread_shifted, spread_plain = max(shifted) - min(shifted), max(plain) - min(plain)
    if spread_shifted < spread_plain or (min(plain) >= 28 and spread_shifted <= spread_plain):
        middle = int(statistics.median(shifted))
        return middle if middle >= 1 else 31 + middle
    return int(statistics.median(plain))


MANUAL_TOLERANCE = 0.2  # „Als Vertrag markieren“: later bookings within ±20 % of the contract amount belong to it


def _manual_merchant_contracts(db: Database) -> list[dict]:
    return db.all("SELECT * FROM contracts WHERE manual=1 AND merchant_key IS NOT NULL AND merchant_key<>'' "
                  "AND user_state<>'ignored' ORDER BY id")


def link_manual_contracts(db: Database, today: date) -> int:
    """Contracts the owner made from a booking („Als Vertrag markieren“, api-contract §3.7) collect the later
    bookings of the same account with the same merchant whose amount lies within ±20 % of the contract amount,
    and then carry dates, payments and a price history like a detected contract. Returns the links made."""
    linked = 0
    for c in _manual_merchant_contracts(db):
        interval = BY_KEY.get(c["interval"])
        base = abs(c["amount_cents"])
        where, params = "merchant_key=? AND status='booked' AND is_transfer=0 AND excluded=0", [c["merchant_key"]]
        if c["account_id"]:
            where += " AND account_id=?"
            params.append(c["account_id"])
        rows = db.all(f"SELECT id, booking_date, amount_cents, contract_id FROM transactions WHERE {where} "
                      "ORDER BY booking_date, id", params)
        for tx in rows:
            same_way = (tx["amount_cents"] > 0) == (c["direction"] == "in")
            if tx["contract_id"] is None and same_way and abs(abs(tx["amount_cents"]) - base) <= base * MANUAL_TOLERANCE:
                db.execute("UPDATE transactions SET contract_id=? WHERE id=?", (c["id"], tx["id"]))
                linked += 1
        own = db.all("SELECT booking_date, amount_cents FROM transactions WHERE contract_id=? ORDER BY booking_date, id",
                     (c["id"],))
        if not own or interval is None:
            continue
        dates = [to_date(r["booking_date"]) for r in own]
        amounts = [r["amount_cents"] for r in own]
        history = _price_history(dates, amounts) if len(amounts) >= 2 else []
        recent = sorted(amounts[-3:], key=abs)
        due_day = c["due_day"] if interval.months else None
        db.execute(
            """UPDATE contracts SET first_date=?, last_date=?, occurrences=?, amount_cents=?, price_history=?, next_date=?,
                                    status=? WHERE id=?""",
            (dates[0].isoformat(), dates[-1].isoformat(), len(dates), recent[len(recent) // 2], json.dumps(history),
             next_due(dates[-1], interval, due_day, c["direction"]).isoformat(), status_for(dates[-1], interval, today),
             c["id"]))
    return linked


def detect_contracts(db: Database, today: Optional[date] = None) -> dict:
    """Detect and merge into the contracts table, link bookings. Returns counts."""
    today = today or date.today()
    # A merchant the owner marked as a contract himself is his: detection does not make a second one of it.
    owned = {(c["direction"], c["merchant_key"]) for c in _manual_merchant_contracts(db)}
    detected = [d for d in detect(db, today) if (d.direction, d.merchant_key) not in owned]
    existing = db.all("SELECT * FROM contracts WHERE manual=0")
    by_identity: dict[tuple[str, str, str], list[dict]] = {}
    for row in existing:
        by_identity.setdefault((row["direction"], row["merchant_key"] or "", row["interval"]), []).append(row)

    now = utcnow()
    seen_ids: set[int] = set()
    new_count = 0
    links: list[tuple[int, int]] = []
    categories = Categories.load(db)
    with db.transaction():
        for d in detected:
            candidates = [c for c in by_identity.get((d.direction, d.merchant_key, d.interval.key), []) if c["id"] not in seen_ids]
            match = min(candidates, key=lambda c: abs(abs(c["amount_cents"]) - abs(d.amount)), default=None)
            typical = _typical_day(d.dates) if d.interval.months else None
            values = {
                "name": d.name,
                "merchant_key": d.merchant_key,
                "category_id": d.category_id,
                "account_id": d.account_id,
                "direction": d.direction,
                "interval": d.interval.key,
                "amount_cents": d.amount,
                "variable": int(d.variable),
                "first_date": d.dates[0].isoformat(),
                "last_date": d.dates[-1].isoformat(),
                "next_date": next_due(d.dates[-1], d.interval, typical, d.direction).isoformat(),
                "due_day": typical,
                "occurrences": len(d.dates),
                "status": status_for(d.dates[-1], d.interval, today),
                "is_salary": int(d.is_salary),
                "price_history": json.dumps(d.price_history),
                "updated_at": now,
            }
            if match:
                contract_id = match["id"]
                assignments = ", ".join(f"{key}=?" for key in values)
                db.execute(f"UPDATE contracts SET {assignments} WHERE id=?", (*values.values(), contract_id))
            else:
                key = f"{d.direction}:{d.merchant_key}:{d.interval.key}:{d.dates[0].isoformat()}:{abs(d.amount)}"
                if d.direction == "out" and categories.key(d.category_id) == "abos":
                    # Streaming and other subscriptions can almost always be cancelled monthly.
                    values["notice_kind"] = "monthly"
                    values["cancel_notice_days"] = MONTHLY_NOTICE_DAYS
                columns = ", ".join(values)
                contract_id = db.execute(
                    f"INSERT INTO contracts(key, {columns}, created_at) VALUES(?, {', '.join('?' for _ in values)}, ?)",
                    (key, *values.values(), now),
                ).lastrowid
                new_count += 1
            seen_ids.add(contract_id)
            if not (match and match["user_state"] == "ignored"):
                # Bookings of an ignored contract count as ordinary spending again.
                links.extend((contract_id, tx_id) for tx_id in d.tx_ids)

        for row in existing:
            if row["id"] in seen_ids:
                continue
            if row["user_state"]:
                db.execute("UPDATE contracts SET status='ended', updated_at=? WHERE id=?", (now, row["id"]))
            else:
                db.execute("DELETE FROM contracts WHERE id=?", (row["id"],))

        db.execute(
            "UPDATE transactions SET contract_id=NULL WHERE contract_id IS NOT NULL AND contract_id NOT IN (SELECT id FROM contracts WHERE manual=1)"
        )
        db.executemany("UPDATE transactions SET contract_id=? WHERE id=?", links)
        link_manual_contracts(db, today)
        roll_manual_contracts(db, today)
    return {"contracts": len(detected), "new": new_count}


def yearly_cost(contract: dict) -> int:
    interval = BY_KEY.get(contract["interval"])
    return int(round(abs(contract["amount_cents"]) * (interval.per_year if interval else 12)))


def monthly_cost(contract: dict) -> int:
    return int(round(yearly_cost(contract) / 12))


def effective(contract: dict) -> dict:
    """Contract values with the user's overrides applied.

    `is_salary` is the owner's answer to "Ist das dein Gehalt?" when there is one (`user_salary`),
    else what the detection found. Every salary question in the engine uses this value.
    """
    out = dict(contract)
    if contract.get("user_name"):
        out["name"] = contract["user_name"]
    if contract.get("user_category_id"):
        out["category_id"] = contract["user_category_id"]
    if contract.get("user_salary") is not None:
        out["is_salary"] = int(bool(contract["user_salary"]))
    out["is_salary"] = int(bool(out.get("is_salary")))
    return out


# SQL for the same rule, for queries that pick the salary contract directly.
EFFECTIVE_SALARY_SQL = "COALESCE(user_salary, is_salary)=1"


def notice(contract: dict, today: date) -> dict:
    """The Kündigungsfrist of a contract: preset, the last day to cancel and the effective term end.

    With a term end, the term rolls forward in 12-month steps while it lies in the past, and once
    more when the last day to cancel has passed (the contract then usually renews for 12 months).
    'monthly' has no deadline, only the sentence "jederzeit, mit 1 Monat Frist".
    """
    kind = contract.get("notice_kind")
    days = contract.get("cancel_notice_days")
    term_end = contract.get("term_end")
    cancelled = contract.get("user_state") == "cancelled"
    out = {"notice_kind": kind, "cancel_by": None, "cancel_text": None, "effective_term_end": None}
    if kind == "monthly":
        out["cancel_text"] = MONTHLY_NOTICE_TEXT
        return out
    if not term_end or (days is None and not cancelled):
        return out
    try:
        end = to_date(str(term_end))
        notice_days = int(days) if days is not None else 0
    except (TypeError, ValueError):
        return out
    # A running contract renews: the next term end whose deadline has not passed. A cancelled one does not: it
    # ends at the first term end its cancellation was in time for (`cancelled_at`; unknown for contracts marked
    # before that date was kept: then today), and that end stays, also once it has passed.
    reference = today
    if cancelled and contract.get("cancelled_at"):
        try:
            reference = to_date(str(contract["cancelled_at"])[:10])
        except (TypeError, ValueError):
            reference = today
    for _ in range(200):
        if end - timedelta(days=notice_days) >= reference:
            break
        end = add_months(end, 12)
    out["effective_term_end"] = end.isoformat()
    out["cancel_by"] = (end - timedelta(days=notice_days)).isoformat() if days is not None else None
    return out


def end_of_contract(contract: dict, today: date) -> tuple[bool, Optional[date]]:
    """(cancelled, last day). A contract marked as cancelled runs until its effective term end and has no
    further payments without one; any other contract has no end here (it renews)."""
    if contract.get("user_state") != "cancelled":
        return False, None
    end = notice(contract, today)["effective_term_end"]
    return True, to_date(end) if end else None


def _scheduled(first: date, anchor: date, interval: Interval, due_day: int, direction: str, step: int) -> date:
    if step == 0:
        return first
    if interval.months:
        # Step from the nominal due date, then shift for weekends, so no month is skipped.
        return roll(month_date(anchor.year, anchor.month + interval.months * step, due_day), direction)
    return roll(first + timedelta(days=round(interval.days * step)), direction)


def next_on_or_after(contract: dict, today: date) -> Optional[str]:
    """The contract's next date in its rhythm that is not in the past (today counts), starting from `next_date`.
    For contracts added by hand: without bookings nothing moves their date forward otherwise."""
    interval = BY_KEY.get(contract.get("interval") or "")
    if interval is None or not contract.get("next_date"):
        return contract.get("next_date")
    try:
        first = to_date(str(contract["next_date"]))
    except (TypeError, ValueError):
        return contract.get("next_date")
    if first >= today:
        return first.isoformat()
    direction = contract.get("direction") or "out"
    due_day = contract.get("due_day") or first.day
    anchor = nominal_date(first, due_day) if interval.months else first
    for step in range(1, 5000):
        scheduled = _scheduled(first, anchor, interval, due_day, direction, step)
        if scheduled >= today:
            return scheduled.isoformat()
    return first.isoformat()


def roll_manual_contracts(db: Database, today: date) -> int:
    """Contracts added by hand that have no bookings keep the date the owner entered. Once it has passed, the
    next date in their rhythm becomes `next_date` (instead of „Erwartet am …“ forever). Returns how many moved."""
    moved = 0
    for row in db.all("""SELECT * FROM contracts c WHERE manual=1 AND next_date IS NOT NULL AND next_date<?
                         AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.contract_id=c.id)""", (today.isoformat(),)):
        new = next_on_or_after(row, today)
        if new and new != row["next_date"]:
            db.execute("UPDATE contracts SET next_date=? WHERE id=?", (new, row["id"]))
            moved += 1
    return moved


def price_increase(contract: dict, today: date) -> Optional[dict]:
    """The latest price change of an outgoing contract, when it was an increase within 365 days."""
    if contract.get("direction") != "out":
        return None
    try:
        history = json.loads(contract.get("price_history") or "[]")
    except ValueError:
        return None
    if not history or not isinstance(history[-1], dict):
        return None
    change = history[-1]
    try:
        old, new, changed = abs(int(change["old"])), abs(int(change["new"])), to_date(str(change["date"]))
    except (KeyError, TypeError, ValueError):
        return None
    if new <= old or (today - changed).days > 365 or changed > today:
        return None
    interval = BY_KEY.get(contract.get("interval") or "")
    per_year = int(round((new - old) * (interval.per_year if interval else 12)))
    return {"old": old, "new": new, "date": changed.isoformat(), "diff": new - old,
            "per_month": int(round(per_year / 12)), "per_year": per_year}


def is_active(contract: dict) -> bool:
    return contract.get("user_state") not in ("ignored", "cancelled") and contract.get("status") != "ended"


def reserve(db: Database, categories: Optional[Categories] = None) -> dict:
    """Rücklage für Jahresverträge: what to put aside each month for contracts that are not monthly.

    Active outgoing contracts (not ignored, cancelled or ended), not savings (category kind
    'neutral'), with a rhythm of two months or more. `monthly_share = round(yearly / 12)`.
    """
    categories = categories or Categories.load(db)
    items = []
    for row in db.all("SELECT * FROM contracts WHERE direction='out' ORDER BY next_date, id"):
        c = effective(row)
        if not is_active(c) or c["interval"] not in RESERVE_INTERVALS or categories.kind(c["category_id"]) == "neutral":
            continue
        yearly = yearly_cost(c)
        group = categories.group(c["category_id"])
        items.append({
            "id": c["id"],
            "name": c["name"],
            "interval": c["interval"],
            "interval_label": BY_KEY[c["interval"]].label,
            "amount": abs(int(c["amount_cents"])),
            "yearly": yearly,
            "monthly_share": int(round(yearly / 12)),
            "next_date": c["next_date"],
            "category_id": c["category_id"],
            "group_key": group["key"] if group else "ohne",
            "icon": group["icon"] if group else "dots",
        })
    return {"monthly": sum(i["monthly_share"] for i in items), "items": items}


def occurrences(contract: dict, start: date, end: date, today: date) -> list[date]:
    """Expected booking dates of a contract in [start, end] (for the forecast)."""
    if contract["user_state"] == "ignored" or contract["status"] == "ended":
        return []
    interval = BY_KEY.get(contract["interval"])
    if interval is None or not contract.get("next_date"):
        return []
    # A cancelled contract: nothing after its effective term end, nothing at all without one or once it has passed.
    cancelled, term_end = end_of_contract(contract, today)
    if cancelled and (term_end is None or term_end < today):
        return []
    first = to_date(contract["next_date"])
    direction = contract.get("direction") or "out"
    due_day = contract.get("due_day") or first.day
    anchor = nominal_date(first, due_day) if interval.months else first
    out: list[date] = []
    overdue_counted = False
    step = 0
    while step < 600:
        scheduled = _scheduled(first, anchor, interval, due_day, direction, step)
        step += 1
        if scheduled > end:
            break
        if term_end and scheduled > term_end:
            break
        effective_day = scheduled
        if scheduled <= today:
            # Overdue: it will most likely arrive in the next days. Count a missed booking once.
            if overdue_counted:
                continue
            overdue_counted = True
            effective_day = today + timedelta(days=1)
        if start <= effective_day <= end:
            out.append(effective_day)
    return out
