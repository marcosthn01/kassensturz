"""Reports per period ("Gehaltsmonat"): Ausgaben, Verlauf, Kategorie and Rückblick.

Every report here uses the periods of `engine.forecast` (design-spec §7.2), so the Übersicht,
Ausgaben, Budgets and Rückblick never show two different figures for "this month".

"Üblich" (typical) is the average of up to six previous periods that lie completely inside the
imported history. For a past period whole periods are compared.

For the running period the flexible part (bookings without a contract) is compared "bis zum gleichen
Tag": each earlier period is cut to the number of days that have passed so far. Contract bookings
(rent, insurance, subscriptions) are not: rent on day 5 this time and on day 6 last time would turn
an ordinary month into "11-mal so viel wie üblich". They count as usual up to the whole-period
average of the earlier periods (`typical_fixed`), so only fixed costs above a whole usual period
make the running period "mehr als üblich":

    typical = typical_variable (same day count) + min(fixed so far, typical_fixed (whole periods))
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from ..db import Database
from . import recurring
from .analysis import Classifier, first_booking, load_transactions, merge_parts, summarize
from .budgets import budget_status
from .forecast import Period, comparable_periods, first_offset, period_for_month, period_list, salary_contract
from .text import month_short_de, to_date

HISTORY_PERIODS = 6


def _end_for(period: Period, today: date, cut_days: Optional[int] = None) -> date:
    end = min(period.end, today) if period.running(today) else period.end
    if cut_days:
        end = min(end, period.start + timedelta(days=cut_days - 1))
    return end


def _summary(db: Database, period: Period, today: date, classifier: Classifier, account_ids: Optional[list[int]],
             cut_days: Optional[int] = None) -> dict:
    return summarize(db, period.start, _end_for(period, today, cut_days), classifier, account_ids)


def _history(db: Database, periods: list[Period], index: int) -> list[Period]:
    """Up to six periods before periods[index] that lie completely inside the imported history; in salary mode never
    the calendar stub before the first salary (ST-09, forecast.comparable_periods)."""
    return comparable_periods(db, periods, index, HISTORY_PERIODS)


def _avg(values: list[int]) -> Optional[int]:
    return int(round(sum(values) / len(values))) if values else None


def _fair_typical(typical_variable: Optional[int], typical_fixed: Optional[int], fixed_now: int) -> Optional[int]:
    """„Üblich bis heute“ of the running period: the flexible part to the same day, plus the fixed costs so far
    as long as they stay within a whole usual period (module docstring)."""
    if typical_variable is None or typical_fixed is None:
        return None
    return typical_variable + min(fixed_now, typical_fixed)


def _group_part(summary: dict, key: str, field: str = "total") -> int:
    return next((g[field] for g in summary["groups"] if g["key"] == key), 0)


def _index_of(periods: list[Period], period: Period) -> int:
    for index, candidate in enumerate(periods):
        if candidate.start == period.start:
            return index
    raise ValueError("Kein Zeitraum mit Daten.")


def _top_merchants(classifier: Classifier, txs: list[dict], limit: Optional[int]) -> list[dict]:
    """The merchants with the most spending in these bookings: {name, key, total, count, group_key, icon}, highest
    total first (then by name). Only spending counts (no transfers, no savings; refunds lower it); a split booking
    counts by its parts and once in `count`. Without `limit` every merchant whose total is above 0."""
    cats = classifier.categories
    merchants: dict[str, dict] = {}
    for tx in txs:
        if classifier.kind(tx) != "expense" or cats.key(tx["category_id"]) == "abhebung":
            continue  # cash from a machine is no merchant (FR4-08)
        name = tx["merchant"] or "Unbekannt"
        key = tx["merchant_key"] or name
        entry = merchants.setdefault(key, {"name": name, "key": tx["merchant_key"], "total": 0, "count": 0,
                                           "groups": defaultdict(int), "ids": set()})
        entry["total"] -= tx["amount_cents"]
        if tx["id"] not in entry["ids"]:
            entry["count"] += 1
            entry["ids"].add(tx["id"])
        group = cats.group(tx["category_id"])
        entry["groups"][group["key"] if group else "ohne"] -= tx["amount_cents"]
    ranked = sorted(merchants.values(), key=lambda m: (-m["total"], m["name"].casefold()))
    ranked = ranked[:limit] if limit is not None else [m for m in ranked if m["total"] > 0]
    out = []
    for entry in ranked:
        group_key = max(entry["groups"].items(), key=lambda kv: kv[1])[0] if entry["groups"] else "ohne"
        group = cats.by_key.get(group_key)
        out.append({"name": entry["name"], "key": entry["key"], "total": entry["total"], "count": entry["count"],
                    "group_key": group_key, "icon": group["icon"] if group else "dots"})
    return out


def merchant_ranking(db: Database, period: Period, account_ids: Optional[list[int]], today: date) -> dict:
    """GET /api/analysis/merchants (api-contract §3.5): every merchant with spending in the period's counted days,
    with the period report's selection and exclusions."""
    classifier = Classifier(db)
    end = _end_for(period, today)
    items = _top_merchants(classifier, load_transactions(db, period.start, end, account_ids), None)
    return {"period": period.as_dict(today), "total": sum(i["total"] for i in items), "items": items}


def transfers_in(db: Database, start: date, end: date, account_ids: list[int]) -> int:
    """Money that came into the scoped accounts from the owner's other accounts (api-contract §3.5): incoming
    bookings marked as „Zwischen deinen Konten“ whose other side is outside the scope or unknown. Cents, ≥ 0."""
    scope = set(account_ids)
    total = 0
    for tx in load_transactions(db, start, end, account_ids, parts=False):
        if tx["is_transfer"] and tx["amount_cents"] > 0 and tx["status"] == "booked" \
                and tx["transfer_account_id"] not in scope:
            total += tx["amount_cents"]
    return total


def transfers_out(db: Database, start: date, end: date, account_ids: list[int]) -> int:
    """The mirror of `transfers_in` (ST-04): money that went out of the scoped accounts to the owner's other accounts
    outside the scope (or an unknown own account) — outgoing booked transfers, counted days only. Cents, ≥ 0.
    Scoped Bilanz = income + transfers_in − transfers_out − expenses (api-contract §3.5)."""
    scope = set(account_ids)
    total = 0
    for tx in load_transactions(db, start, end, account_ids, parts=False):
        if tx["is_transfer"] and tx["amount_cents"] < 0 and tx["status"] == "booked" \
                and tx["transfer_account_id"] not in scope:
            total -= tx["amount_cents"]
    return total


def period_report(db: Database, period: Period, account_ids: Optional[list[int]], today: date,
                  periods: Optional[list[Period]] = None) -> dict:
    """Everything `analysis.month_report` returns, for one period, plus the period fields of §7.2."""
    periods = periods or period_list(db, today)
    index = _index_of(periods, period)
    classifier = Classifier(db)
    running = period.running(today)
    elapsed = period.days_elapsed(today)
    summary = _summary(db, period, today, classifier, account_ids)
    history = _history(db, periods, index)
    cut = elapsed if running else None
    cut_summaries = [_summary(db, p, today, classifier, account_ids, cut) for p in history]
    full_summaries = cut_summaries if cut is None else [_summary(db, p, today, classifier, account_ids) for p in history]
    # Periods without any booking in the chosen accounts are no fair comparison.
    pairs = [(c, f) for c, f in zip(cut_summaries, full_summaries) if f["income"] or f["expenses"]]
    cut_summaries = [c for c, _ in pairs]
    full_summaries = [f for _, f in pairs]
    enough = len(pairs) >= 2

    budgets = {}
    if running:
        budgets = {b["category_id"]: b for b in budget_status(db, today, period)}
    # The period right before (whole), as month_report's `previous`; None when it lies outside the history.
    previous = None
    if index + 1 < len(periods) and history and history[0] == periods[index + 1]:
        previous = _summary(db, history[0], today, classifier, account_ids)
    for group in summary["groups"]:
        key = group["key"]
        # Flexible part: to the same day (running) or whole periods (past); fixed part: always whole periods.
        group["typical_variable"] = _avg([_group_part(s, key, "variable") for s in cut_summaries])
        group["typical_fixed"] = _avg([_group_part(s, key, "fixed") for s in full_summaries])
        if running:
            group["typical"] = _fair_typical(group["typical_variable"], group["typical_fixed"], group["fixed"])
        else:
            group["typical"] = _avg([_group_part(s, key) for s in cut_summaries])
        group["average"] = _avg([_group_part(s, key) for s in full_summaries])
        group["previous"] = _group_part(previous, key) if previous else None
        budget = budgets.get(group["id"])
        group["budget"] = ({"available": budget["available"], "spent": budget["spent"], "left": budget["left"],
                            "state": budget["state"]} if budget else None)

    typical_variable = _avg([s["variable"] for s in cut_summaries]) if enough else None
    typical_fixed = _avg([s["fixed"] for s in full_summaries]) if enough else None
    if running:
        typical_spent = _fair_typical(typical_variable, typical_fixed, summary["fixed"])
    else:
        typical_spent = _avg([s["expenses"] for s in cut_summaries]) if enough else None
    end = _end_for(period, today)
    summary.update(period.as_dict(today))
    summary.update({
        "offset": -index,
        "first_offset": first_offset(db, today, periods),
        "end": period.end.isoformat(),
        "counted_until": end.isoformat(),
        "left": summary["income"] - summary["expenses"],
        "typical_spent": typical_spent,
        "typical_fixed": typical_fixed,
        "typical_variable": typical_variable,
        # Running period: the same fair rule as for spending (ST-14) — the income outside contracts to the same day,
        # the contract income (salary) counted as usual up to a whole usual period.
        "typical_income": ((_fair_typical(_avg([s["income_variable"] for s in cut_summaries]),
                                          _avg([s["income_fixed"] for s in full_summaries]), summary["income_fixed"])
                            if running else _avg([s["income"] for s in cut_summaries])) if enough else None),
        "history_periods": len(pairs),
        "merchants": _top_merchants(classifier, load_transactions(db, period.start, end, account_ids), 10),
        # The owner's own money moved into the scoped accounts (e.g. the monthly share into the joint account).
        "transfers_in": transfers_in(db, period.start, end, account_ids) if account_ids else None,
        # … and the owner's money that went from them to his other accounts (ST-04).
        "transfers_out": transfers_out(db, period.start, end, account_ids) if account_ids else None,
        # Compatibility with /api/analysis/month.
        "month": period.label_month,
        "history_months": len(pairs),
        "avg_expenses": _avg([s["expenses"] for s in full_summaries]),
        "avg_income": _avg([s["income"] for s in full_summaries]),
        "previous": ({"income": previous["income"], "expenses": previous["expenses"], "saved": previous["saved"]}
                     if previous else None),
    })
    return summary


def period_trend(db: Database, today: date, count: int, end_offset: int, account_ids: Optional[list[int]]) -> list[dict]:
    """`count` periods ending at `end_offset`, oldest first. Periods before the first booking are left out."""
    periods = period_list(db, today)
    first = first_booking(db)
    start = -end_offset
    selected = [p for p in periods[start:start + count] if first is not None and p.end >= first]
    classifier = Classifier(db)
    out = []
    for period in reversed(selected):
        summary = _summary(db, period, today, classifier, account_ids)
        scoped = {}
        if account_ids:
            end = _end_for(period, today)
            scoped = {"transfers_in": transfers_in(db, period.start, end, account_ids),
                      "transfers_out": transfers_out(db, period.start, end, account_ids)}
        out.append({
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "label_month": period.label_month,
            "label_short": month_short_de(period.label_month),
            "offset": -periods.index(period),
            "income": summary["income"],
            "expenses": summary["expenses"],
            "saved": summary["saved"],
            "net": summary["net"],
            "left": summary["income"] - summary["expenses"],
            "fixed": summary["fixed"],
            "running": period.running(today),
            **scoped,
        })
    return out


def category_period_report(db: Database, category_id: int, today: date, count: int, offset: int,
                           account_ids: Optional[list[int]]) -> dict:
    """One category (a group or a sub-category) per period, ending with the period at `offset`."""
    classifier = Classifier(db)
    cats = classifier.categories
    category = cats.by_id.get(category_id)
    if category is None:
        raise LookupError("Kategorie nicht gefunden.")
    children = [row for row in cats.rows if row["parent_id"] == category_id]
    ids = {category_id} | {row["id"] for row in children}
    periods = period_list(db, today)
    index = -offset
    if index >= len(periods):
        raise LookupError("Kein Zeitraum mit Daten.")
    selected = periods[index]
    first = first_booking(db)
    window = [p for p in periods[index:index + count] if first is not None and p.end >= first] or [selected]
    history = _history(db, periods, index)
    oldest = min([p.start for p in window + history])
    txs = [tx for tx in load_transactions(db, oldest, _end_for(selected, today), account_ids) if tx["category_id"] in ids]

    def value(tx: dict) -> int:
        kind = classifier.kind(tx)
        if kind == "expense":
            return -tx["amount_cents"]
        if kind == "income":
            return tx["amount_cents"]
        return 0

    def total(period: Period, cut_days: Optional[int] = None, part: Optional[str] = None) -> int:
        """Sum in the period; `part` "fixed" = contract bookings only, "variable" = the others."""
        start, end = period.start.isoformat(), _end_for(period, today, cut_days).isoformat()
        return sum(value(tx) for tx in txs if start <= tx["booking_date"] <= end
                   and (part is None or bool(tx["contract_id"]) == (part == "fixed")))

    series = [{"start": p.start.isoformat(), "end": p.end.isoformat(), "label_month": p.label_month,
               "label_short": month_short_de(p.label_month), "offset": -periods.index(p), "total": total(p),
               "running": p.running(today)} for p in reversed(window)]
    current = total(selected)
    current_fixed = total(selected, part="fixed")
    others = [total(p) for p in window if p is not selected and not p.running(today) and first is not None and p.start >= first]
    running = selected.running(today)
    cut = selected.days_elapsed(today) if running else None
    typical_values = [total(p, cut) for p in history]
    enough = len(typical_values) >= 2
    # The same fair rule as the period report: flexible part to the same day, fixed part by whole periods.
    typical_variable = _avg([total(p, cut, "variable") for p in history]) if enough else None
    typical_fixed = _avg([total(p, None, "fixed") for p in history]) if enough else None
    if running:
        typical = _fair_typical(typical_variable, typical_fixed, current_fixed)
    else:
        typical = _avg(typical_values) if enough else None

    in_selected = [tx for tx in txs if selected.start.isoformat() <= tx["booking_date"] <= _end_for(selected, today).isoformat()]
    subcategories = []
    if children:
        sums: dict[int, int] = defaultdict(int)
        for tx in in_selected:
            sums[tx["category_id"]] += value(tx)
        subcategories = sorted(({"id": cid, "name": cats.name(cid), "total": amount} for cid, amount in sums.items() if amount),
                               key=lambda row: row["total"], reverse=True)
    merchants: dict[str, dict] = {}
    for tx in in_selected:
        name = tx["merchant"] or "Unbekannt"
        entry = merchants.setdefault(tx["merchant_key"] or name, {"name": name, "key": tx["merchant_key"], "total": 0,
                                                                   "count": 0, "ids": set()})
        entry["total"] += value(tx)
        if tx["id"] not in entry["ids"]:  # a split booking counts once, with its parts in this category
            entry["count"] += 1
            entry["ids"].add(tx["id"])
    for entry in merchants.values():
        entry.pop("ids")
    # A split booking once, its whole amount in `amount_cents`, its part in this category in `part_amount_cents`.
    bookings = sorted(merge_parts(in_selected), key=lambda tx: (tx["booking_date"], tx["id"]), reverse=True)[:5]
    budget = None
    if selected.running(today):
        budget = next((b for b in budget_status(db, today, selected) if b["category_id"] == category_id), None)
    return {
        "category": {key: category[key] for key in ("id", "key", "parent_id", "name", "kind", "icon")},
        "period": selected.as_dict(today),
        "offset": offset,
        "first_offset": first_offset(db, today, periods),
        "series": series,
        "current_total": current,
        "current_fixed": current_fixed,
        "average": _avg(others),
        "typical": typical,
        "typical_fixed": typical_fixed,
        "typical_variable": typical_variable,
        "subcategories": subcategories,
        "merchants": sorted(merchants.values(), key=lambda m: m["total"], reverse=True)[:5],
        "bookings": bookings,
        "budget": budget,
    }


def review_report(db: Database, month: str, today: date) -> Optional[dict]:
    """Rückblick for the period whose label month is `month` (YYYY-MM). None when it has no bookings."""
    found = period_for_month(db, month, today)
    if found is None:
        return None
    offset, period = found
    end = _end_for(period, today)
    if not db.scalar("SELECT 1 FROM transactions WHERE excluded=0 AND booking_date BETWEEN ? AND ? LIMIT 1",
                     (period.start.isoformat(), end.isoformat())):
        return None
    periods = period_list(db, today)
    index = -offset
    classifier = Classifier(db)
    summary = _summary(db, period, today, classifier, None)
    cut = period.days_elapsed(today) if period.running(today) else None
    previous = [s for s in (_summary(db, p, today, classifier, None, cut) for p in _history(db, periods, index))
                if s["income"] or s["expenses"]]
    left = summary["income"] - summary["expenses"]

    typical_groups: dict[str, list[int]] = defaultdict(list)
    for s in previous:
        totals = {g["key"]: g["total"] for g in s["groups"]}
        for group in summary["groups"][:3]:
            typical_groups[group["key"]].append(totals.get(group["key"], 0))

    contracts_new, price_increases, income_moved = [], [], []
    # The first imported booking of each account and overall: a contract that runs since before the import is not new.
    first_of = {row["account_id"]: row["first"] for row in db.all(
        "SELECT account_id, MIN(booking_date) AS first FROM transactions WHERE excluded=0 GROUP BY account_id")}
    first_overall = first_booking(db)
    salary = salary_contract(db)
    for row in db.all(f"SELECT * FROM contracts WHERE user_state<>'ignored' AND {recurring.SHOWN_CONTRACT_SQL} ORDER BY id"):
        c = recurring.effective(row)
        interval = recurring.BY_KEY.get(c["interval"])
        if c["first_date"] and period.start.isoformat() <= c["first_date"] <= period.end.isoformat() \
                and _really_new(c, interval, first_of, first_overall):
            contracts_new.append({"id": c["id"], "name": c["name"], "amount": c["amount_cents"], "direction": c["direction"],
                                  "interval": c["interval"], "interval_label": interval.label if interval else c["interval"]})
        if c["direction"] == "in" and c["interval"] == "monthly" and recurring.is_active(c) and not c["is_salary"] \
                and not (salary and salary["id"] == c["id"]):
            moved = _income_moved(db, c, period, end, today)
            if moved:
                income_moved.append(moved)
        if c["direction"] != "out":
            continue
        try:
            history = json.loads(c["price_history"] or "[]")
        except ValueError:
            history = []
        for change in history:
            try:
                old, new, changed = abs(int(change["old"])), abs(int(change["new"])), to_date(str(change["date"]))
            except (KeyError, TypeError, ValueError):
                continue
            if new > old and period.start <= changed <= period.end:
                per_year = (new - old) * (interval.per_year if interval else 12)
                price_increases.append({"id": c["id"], "name": c["name"], "old": old, "new": new, "date": changed.isoformat(),
                                        "per_month_diff": int(round(per_year / 12))})

    budgets = [{"category_id": b["category_id"], "name": b["name"], "group_key": b["group_key"], "icon": b["icon"],
                "available": b["available"], "spent": b["spent"], "left": b["left"], "state": b["state"],
                "nested_in": b["nested_in"]}
               for b in budget_status(db, today, period)]
    return {
        "period": period.as_dict(today),
        "offset": offset,
        "income": summary["income"],
        "expenses": summary["expenses"],
        "saved": summary["saved"],
        "net": summary["net"],
        "left": left,
        "savings_rate": summary["savings_rate"],
        "typical": ({"income": _avg([s["income"] for s in previous]), "expenses": _avg([s["expenses"] for s in previous]),
                     "net": _avg([s["net"] for s in previous]), "left": _avg([s["income"] - s["expenses"] for s in previous]),
                     "periods": len(previous)} if previous else None),
        "net_rank": {"better_than": sum(1 for s in previous if s["income"] - s["expenses"] < left), "of": len(previous)},
        "groups_top": [{"id": g["id"], "key": g["key"], "name": g["name"], "icon": g["icon"], "total": g["total"],
                        "typical": _avg(typical_groups[g["key"]])} for g in summary["groups"][:3]],
        "contracts_new": contracts_new,
        "price_increases": price_increases,
        "budgets": budgets,
        # A regular income that landed in a neighbouring Gehaltsmonat (a note only; the periods stay cash-based, ST-08).
        "income_moved": income_moved,
    }


def _really_new(contract: dict, interval, first_of: dict, first_overall: Optional[date]) -> bool:
    """ST-20: a detected contract is new only when its first booking lies at least one rhythm (≥ 28 days) after the
    first imported booking of its account; a contract added by hand only after the first booking overall."""
    first = to_date(contract["first_date"])
    if contract.get("manual"):
        return first_overall is not None and first > first_overall
    since = first_of.get(contract["account_id"])
    if since is None:
        return False
    gap = max(28, int(round(interval.days))) if interval else 28
    return (first - to_date(since)).days >= gap


def _income_moved(db: Database, contract: dict, period: Period, end: date, today: date) -> Optional[dict]:
    """ST-08: a monthly income other than the salary with no booking or several in the period ({contract_id, name,
    count, dates}); None when it came exactly once. In the running period only several count (it may still come)."""
    dates = [row["booking_date"] for row in db.all(
        "SELECT booking_date FROM transactions WHERE contract_id=? AND status='booked' AND excluded=0 "
        "AND booking_date BETWEEN ? AND ? ORDER BY booking_date, id", (contract["id"], period.start.isoformat(), end.isoformat()))]
    if len(dates) == 1 or (not dates and period.running(today)):
        return None
    if not dates and (not contract.get("first_date") or contract["first_date"] > period.end.isoformat()
                      or (contract.get("last_date") or "") < period.start.isoformat()):
        return None  # before the income began or after it stopped: nothing moved
    return {"contract_id": contract["id"], "name": contract["name"], "count": len(dates), "dates": dates}


__all__ = ["period_report", "period_trend", "category_period_report", "review_report"]
