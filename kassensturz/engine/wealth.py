"""Net worth now and over time, split by account type."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from ..db import Database
from .text import account_label, add_months, month_bounds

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


def balance_history(db: Database, account: dict, today: date, days: int) -> list[dict]:
    """One account's balance at the end of each day from `today − days` to today, oldest first (SW-06): the rule of
    `_balance_at` (today's balance minus the booked bookings after each day; vorgemerkte ignored), in one query. Days
    before the account's first booking are left out; an account without a balance has no points. Depots without
    bookings use their snapshots."""
    if account["balance_cents"] is None:
        return []
    start = today - timedelta(days=days)
    has_bookings = db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND status='booked' LIMIT 1", (account["id"],))
    points: list[dict] = []
    if has_bookings and account["type"] != "depot":
        first = db.scalar("SELECT MIN(booking_date) FROM transactions WHERE account_id=?", (account["id"],))
        sums = {row["booking_date"]: row["total"] for row in db.all(
            "SELECT booking_date, SUM(amount_cents) AS total FROM transactions WHERE account_id=? AND status='booked' "
            "AND booking_date>? GROUP BY booking_date", (account["id"], start.isoformat()))}
        running = account["balance_cents"] - sum(total for day, total in sums.items() if day > today.isoformat())
        day = today
        while day >= start:
            if first and day.isoformat() < first:
                break
            points.append({"date": day.isoformat(), "balance": running})
            running -= sums.get(day.isoformat(), 0)
            day -= timedelta(days=1)
        return list(reversed(points))
    snapshots = db.all("SELECT date, balance_cents FROM balance_snapshots WHERE account_id=? AND date<=? ORDER BY date",
                       (account["id"], today.isoformat()))
    index, value = 0, None
    day = start
    while day <= today:
        while index < len(snapshots) and snapshots[index]["date"] <= day.isoformat():
            value = snapshots[index]["balance_cents"]
            index += 1
        if value is not None:
            points.append({"date": day.isoformat(), "balance": value})
        day += timedelta(days=1)
    return points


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

    # On the same day of month as today (api-contract §3.10): point k is today minus (months − 1 − k) months, clamped
    # to that month's length, and the last point is today. So history[-1] − history[-2] is the change „seit {date}“
    # and the chart never falls while the hero says ↑ (a month end right after payday would).
    history = []
    for index in range(months):
        point_day = same_day_months_back(today, months - 1 - index)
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
    for position in positions:
        position["account_name"] = account_label(position["account_name"])
    return {
        "total": total,
        "groups": sorted(groups.values(), key=lambda g: list(TYPE_LABELS).index(g["type"]) if g["type"] in TYPE_LABELS else 99),
        "history": history,
        "positions": positions,
        "change_30": _change_since(db, accounts, today - timedelta(days=30)),
        "change_since_start": _change_since(db, accounts, date.fromisoformat(history[0]["date"])) if len(history) > 1 else None,
    }


def price_time(value: str, fallback: Optional[str]) -> str:
    """The time of a trade from the export as an ISO timestamp in UTC ('2026-05-01T10:00:00Z'), or only its date
    ('2026-05-01') when the export has no time."""
    text = str(value or "").strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        moment = None
    if moment is not None and len(text) > 10:
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    day = text[:10]
    try:
        return date.fromisoformat(day).isoformat()
    except ValueError:
        return (fallback or date.today().isoformat())[:10]


def same_day_months_back(today: date, months: int) -> date:
    """The same day of month `months` months before `today`, clamped to that month's length (31 Mar → 28/29 Feb)."""
    first = add_months(today.replace(day=1), -months)
    last = month_bounds(first.strftime("%Y-%m"))[1]
    return min(first.replace(day=min(today.day, last.day)), today)


TR_DEPOT_ID = "csv:traderepublic-depot"
ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def _dec(text: object) -> Optional[Decimal]:
    try:
        value = Decimal(str(text))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() and value >= 0 else None


def tr_holdings(db: Database, cash_account_id: int) -> dict:
    """Holdings of the Trade Republic depot from the imported trade history (security-model §3.1:
    TR only through its CSV export). Every trade is a cash booking of the TR account whose ``raw`` keeps
    ISIN, shares, price and side; duplicates never reach the database (the transaction id is the uid), so
    importing the same export again changes nothing.

    Quantity: buys minus sells. Cost: average cost (a sale lowers it in proportion). Value: quantity times
    the last price in the export (or, without one, the last trade's amount per share).
    Returns ``{account_id, positions, warnings}``; ``account_id`` is None when there is no trade."""
    from .importer import ensure_account, set_balance

    rows = db.all(
        """SELECT id, booking_date, amount_cents, raw FROM transactions
           WHERE account_id=? AND raw IS NOT NULL AND raw LIKE '%"tr"%' ORDER BY booking_date, id""",
        (cash_account_id,))
    book: dict[str, dict] = {}
    warnings: list[str] = []
    latest = None
    for row in rows:
        try:
            trade = json.loads(row["raw"]).get("tr")
        except (ValueError, AttributeError):
            continue
        if not isinstance(trade, dict) or not ISIN.fullmatch(str(trade.get("isin") or "")):
            continue
        shares = _dec(trade.get("shares"))
        if not shares:
            continue
        side = trade.get("side")
        entry = book.setdefault(trade["isin"], {"name": str(trade.get("name") or trade["isin"])[:80], "qty": Decimal(0),
                                                "cost": Decimal(0), "price": None, "at": ""})
        amount = Decimal(abs(int(row["amount_cents"])))
        if side == "buy":
            entry["qty"] += shares
            entry["cost"] += amount
        elif side == "sell":
            if entry["qty"] > 0:
                entry["cost"] -= entry["cost"] * min(shares, entry["qty"]) / entry["qty"]
            entry["qty"] -= shares
        else:
            continue
        at = str(trade.get("at") or row["booking_date"])
        gross = _dec(abs(int(trade["gross"]))) if isinstance(trade.get("gross"), int) else None
        price = _dec(trade.get("price")) or ((gross or amount) / 100 / shares)
        if at >= entry["at"]:
            entry["price"], entry["at"] = price, at
        entry["name"] = str(trade.get("name") or entry["name"])[:80]
        latest = max(latest or row["booking_date"], row["booking_date"])
    if not book:
        return {"account_id": None, "positions": 0, "warnings": []}
    depot = ensure_account(db, connection_id=None, external_id=TR_DEPOT_ID, name="Trade Republic Depot",
                           institution="Trade Republic", type="depot")
    keep, total, missing, priced = [], 0, 0, []
    with db.transaction():
        for isin, entry in sorted(book.items()):
            qty = entry["qty"].quantize(Decimal("0.000001"))
            if qty < 0:
                missing += 1  # a sale without its purchase in the files: no name in the sentence (§3.23)
                continue
            if qty == 0:
                continue
            price = entry["price"] or Decimal(0)
            value = int((qty * price * 100).to_integral_value())
            cost = int(max(entry["cost"], Decimal(0)).to_integral_value())
            keep.append(isin)
            total += value
            # `updated_at` is the Stand des Kurses (api-contract §3.10): when the price used was paid, never the
            # import time — an export's prices are its last trade prices, not today's.
            db.execute(
                """INSERT INTO positions(account_id, isin, name, quantity, price, value_cents, cost_cents, currency, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, 'EUR', ?)
                   ON CONFLICT(account_id, isin) DO UPDATE SET name=excluded.name, quantity=excluded.quantity,
                     price=excluded.price, value_cents=excluded.value_cents, cost_cents=excluded.cost_cents,
                     updated_at=excluded.updated_at""",
                (depot, isin, entry["name"], float(qty), float(price), value, cost, price_time(entry["at"], latest)))
            priced.append(price_time(entry["at"], latest)[:10])
        marks = ",".join("?" for _ in keep) or "''"
        db.execute(f"DELETE FROM positions WHERE account_id=? AND isin NOT IN ({marks})", (depot, *keep))
    if missing:
        warnings.append(("Für 1 Wertpapier fehlen" if missing == 1 else f"Für {missing} Wertpapiere fehlen")
                        + " ältere Käufe in den importierten Dateien; exportiere den Zeitraum ab dem ersten Kauf.")
    # The depot's „Stand“ is the day of the prices it is valued with, not the newest trade (a rejected one included).
    set_balance(db, depot, total, max(priced) if priced else (latest or date.today().isoformat()))
    return {"account_id": depot, "positions": len(keep), "warnings": warnings}


def _change_since(db: Database, accounts: list[dict], day: date) -> Optional[int]:
    """Change from `day` until today over the accounts whose balance was known then.

    An account added later (a cash box created today with 80 €) is not a gain.
    """
    then = {a["id"]: _balance_at(db, a, day) for a in accounts}
    known = [a for a in accounts if then[a["id"]] is not None]
    if not known:
        return None
    return sum((a["balance_cents"] or 0) - then[a["id"]] for a in known)
