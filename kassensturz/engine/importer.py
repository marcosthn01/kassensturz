"""Store transactions coming from any source without creating duplicates.

Every connector hands over plain dicts. Each gets a stable uid: the source's own id when it
has one (Trade Republic), otherwise a hash of date, amount and texts plus a counter for
identical bookings on the same day. A booking that a different source already delivered
(the same purchase from a CSV import and later from FinTS) is recognised and skipped.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import timedelta
from typing import Iterable, Optional

from ..db import Database, utcnow
from .text import alnum_key, normalize_iban, squash, to_date

FIELDS = (
    "booking_date", "value_date", "amount_cents", "currency", "counterparty", "counterparty_iban", "purpose",
    "booking_text", "creditor_id", "mandate_ref", "e2e_ref", "status", "category_hint",
)


def _fingerprint(tx: dict) -> str:
    text = "|".join(
        [
            tx["booking_date"],
            str(tx["amount_cents"]),
            alnum_key(tx.get("counterparty"))[:30],
            alnum_key(tx.get("purpose"))[:60],
        ]
    )
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def _clean(tx: dict) -> dict:
    out = {
        "booking_date": tx["booking_date"][:10],
        "value_date": (tx.get("value_date") or None) and tx["value_date"][:10],
        "amount_cents": int(tx["amount_cents"]),
        "currency": tx.get("currency") or "EUR",
        "counterparty": squash(tx.get("counterparty"))[:200],
        "counterparty_iban": normalize_iban(tx.get("counterparty_iban")) or None,
        "purpose": squash(tx.get("purpose"))[:500],
        "booking_text": squash(tx.get("booking_text"))[:100],
        "creditor_id": (tx.get("creditor_id") or None),
        "mandate_ref": (tx.get("mandate_ref") or None),
        "e2e_ref": (tx.get("e2e_ref") or None) if (tx.get("e2e_ref") or "").upper() != "NOTPROVIDED" else None,
        "status": tx.get("status") or "booked",
        "category_hint": tx.get("category_hint") or None,
    }
    return out


def _looks_like(existing: dict, tx: dict) -> bool:
    """Same booking delivered by another source: names overlap or one side has no name."""
    a, b = alnum_key(existing["counterparty"]), alnum_key(tx["counterparty"])
    if not a or not b:
        return True
    if a[:6] in b or b[:6] in a:
        return True
    pa, pb = alnum_key(existing["purpose"]), alnum_key(tx["purpose"])
    return bool(pa and pb and (pa[:12] in pb or pb[:12] in pa))


def upsert_transactions(
    db: Database,
    account_id: int,
    transactions: Iterable[dict],
    source: str,
    *,
    replace_pending: bool = True,
) -> dict:
    """Insert new transactions of one account. Returns counts of inserted and skipped rows."""
    rows = [dict(tx) for tx in transactions]
    now = utcnow()
    inserted = skipped = 0
    with db.transaction():
        previous_pending: set[str] = set()
        if replace_pending:
            previous_pending = {r["uid"] for r in db.all(
                "SELECT uid FROM transactions WHERE account_id=? AND source=? AND status IN ('pending', 'reserved')",
                (account_id, source))}
            db.execute(
                "DELETE FROM transactions WHERE account_id=? AND source=? AND status IN ('pending', 'reserved')",
                (account_id, source),
            )
        consumed: set[int] = set()
        seen: Counter[str] = Counter()
        for raw in sorted(rows, key=lambda r: (r["booking_date"], r["amount_cents"])):
            tx = _clean(raw)
            if raw.get("uid"):
                uid = f"{source}:{raw['uid']}"
            else:
                base = _fingerprint(tx)
                seen[base] += 1
                uid = f"{source}:{base}:{seen[base]}"
            if db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND uid=?", (account_id, uid)):
                skipped += 1
                continue
            day = to_date(tx["booking_date"])
            candidates = db.all(
                """SELECT id, counterparty, purpose FROM transactions
                   WHERE account_id=? AND amount_cents=? AND source<>? AND status='booked'
                     AND booking_date BETWEEN ? AND ?""",
                (
                    account_id,
                    tx["amount_cents"],
                    source,
                    (day - timedelta(days=2)).isoformat(),
                    (day + timedelta(days=2)).isoformat(),
                ),
            )
            twin = next((c for c in candidates if c["id"] not in consumed and _looks_like(c, tx)), None) if tx["status"] == "booked" else None
            if twin is not None:
                # Delivered before by another source (CSV import, then FinTS): keep the first, each one only once.
                consumed.add(twin["id"])
                skipped += 1
                continue
            db.execute(
                f"""INSERT INTO transactions(account_id, uid, {", ".join(FIELDS)}, source, raw, created_at, updated_at)
                    VALUES(?, ?, {", ".join("?" for _ in FIELDS)}, ?, ?, ?, ?)""",
                (account_id, uid, *(tx[f] for f in FIELDS), source, json.dumps(raw.get("raw")) if raw.get("raw") else None, now, now),
            )
            if uid in previous_pending:
                skipped += 1  # the same pending booking as last time, not new
            else:
                inserted += 1
    return {"inserted": inserted, "skipped": skipped}


def ensure_account(
    db: Database,
    *,
    connection_id: Optional[int],
    external_id: str,
    name: str,
    institution: str,
    type: str,
    iban: Optional[str] = None,
    currency: str = "EUR",
    demo: bool = False,
    shared: bool = False,
    holders: str = "",
) -> int:
    """Find or create the account a connector reports. Never renames what the user renamed.

    A real account is never matched to a sample account and the other way round (api-contract §3.15): a CSV
    export must never land in the sample household, whose removal deletes its accounts."""
    row = db.one(
        "SELECT id FROM accounts WHERE connection_id IS ? AND external_id=? AND demo=?",
        (connection_id, external_id, 1 if demo else 0),
    )
    if row:
        if iban:
            db.execute("UPDATE accounts SET iban=COALESCE(iban, ?) WHERE id=?", (normalize_iban(iban), row["id"]))
        if shared:
            db.execute("UPDATE accounts SET shared=1, holders=CASE WHEN holders='' THEN ? ELSE holders END WHERE id=?", (holders, row["id"]))
        return row["id"]
    liquid = 1 if type in ("giro", "credit", "cash") else 0
    sort = (db.scalar("SELECT MAX(sort) FROM accounts") or 0) + 1
    return db.execute(
        """INSERT INTO accounts(connection_id, external_id, name, institution, type, iban, currency,
                                include_liquid, include_networth, shared, holders, demo, sort, created_at)
           VALUES(?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
        (connection_id, external_id, name, institution, type, normalize_iban(iban) or None, currency, liquid,
         1 if shared else 0, holders, 1 if demo else 0, sort, utcnow()),
    ).lastrowid


def set_balance(db: Database, account_id: int, balance_cents: int, on_date: str) -> None:
    with db.transaction():
        db.execute(
            "UPDATE accounts SET balance_cents=?, balance_date=? WHERE id=?", (balance_cents, on_date, account_id)
        )
        db.execute(
            """INSERT INTO balance_snapshots(account_id, date, balance_cents) VALUES(?, ?, ?)
               ON CONFLICT(account_id, date) DO UPDATE SET balance_cents=excluded.balance_cents""",
            (account_id, on_date, balance_cents),
        )
