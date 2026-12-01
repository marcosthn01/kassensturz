"""Net worth now and over time, split by account type."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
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
    return {
        "total": total,
        "groups": sorted(groups.values(), key=lambda g: list(TYPE_LABELS).index(g["type"]) if g["type"] in TYPE_LABELS else 99),
        "history": history,
        "positions": positions,
        "change_30": _change_since(db, accounts, today - timedelta(days=30)),
        "change_since_start": _change_since(db, accounts, date.fromisoformat(history[0]["date"])) if len(history) > 1 else None,
    }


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
        price = _dec(trade.get("price")) or (amount / 100 / shares)
        if at >= entry["at"]:
            entry["price"], entry["at"] = price, at
        entry["name"] = str(trade.get("name") or entry["name"])[:80]
        latest = max(latest or row["booking_date"], row["booking_date"])
    if not book:
        return {"account_id": None, "positions": 0, "warnings": []}
    depot = ensure_account(db, connection_id=None, external_id=TR_DEPOT_ID, name="Trade Republic Depot",
                           institution="Trade Republic", type="depot")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep, total = [], 0
    with db.transaction():
        for isin, entry in sorted(book.items()):
            qty = entry["qty"].quantize(Decimal("0.000001"))
            if qty < 0:
                warnings.append(f"Für {entry['name']} fehlen ältere Käufe in den importierten Dateien; "
                                "exportiere den Zeitraum ab dem ersten Kauf.")
                continue
            if qty == 0:
                continue
            price = entry["price"] or Decimal(0)
            value = int((qty * price * 100).to_integral_value())
            cost = int(max(entry["cost"], Decimal(0)).to_integral_value())
            keep.append(isin)
            total += value
            db.execute(
                """INSERT INTO positions(account_id, isin, name, quantity, price, value_cents, cost_cents, currency, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, 'EUR', ?)
                   ON CONFLICT(account_id, isin) DO UPDATE SET name=excluded.name, quantity=excluded.quantity,
                     price=excluded.price, value_cents=excluded.value_cents, cost_cents=excluded.cost_cents,
                     updated_at=CASE WHEN positions.quantity=excluded.quantity AND positions.price=excluded.price
                                     AND positions.value_cents=excluded.value_cents THEN positions.updated_at
                                     ELSE excluded.updated_at END""",
                (depot, isin, entry["name"], float(qty), float(price), value, cost, now))
        marks = ",".join("?" for _ in keep) or "''"
        db.execute(f"DELETE FROM positions WHERE account_id=? AND isin NOT IN ({marks})", (depot, *keep))
    set_balance(db, depot, total, latest or date.today().isoformat())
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
