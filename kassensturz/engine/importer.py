"""Store transactions coming from any source without creating duplicates.

Every connector hands over plain dicts. Each gets a stable uid: the source's own id when it
has one (Trade Republic), otherwise a hash of date, amount and texts plus a counter for
identical bookings on the same day. A booking that a different source already delivered
(the same purchase from a CSV import and later from FinTS) is recognised and skipped.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import timedelta
from typing import Iterable, Optional

from ..db import Database, utcnow
from .text import account_label, alnum_key, normalize_iban, squash, strip_bidi, to_date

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


# C0 and C1 control characters (and DEL), except tab and newline: never stored (a hostile export can carry them).
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _text(value: object) -> str:
    """Bank text as stored: no control characters and no direction marks (security-model §3.23, QA-11)."""
    return strip_bidi(_CONTROL.sub(" ", str(value))) if value is not None else ""


def _clean(tx: dict) -> dict:
    out = {
        "booking_date": tx["booking_date"][:10],
        "value_date": (tx.get("value_date") or None) and tx["value_date"][:10],
        "amount_cents": int(tx["amount_cents"]),
        "currency": _text(tx.get("currency") or "EUR")[:3] or "EUR",
        "counterparty": squash(_text(tx.get("counterparty")))[:200],
        "counterparty_iban": normalize_iban(tx.get("counterparty_iban")) or None,
        "purpose": squash(_text(tx.get("purpose")))[:500],
        "booking_text": squash(_text(tx.get("booking_text")))[:100],
        "creditor_id": squash(_text(tx.get("creditor_id")))[:64] or None,
        "mandate_ref": squash(_text(tx.get("mandate_ref")))[:64] or None,
        "e2e_ref": (squash(_text(tx.get("e2e_ref")))[:64] or None) if (tx.get("e2e_ref") or "").upper() != "NOTPROVIDED" else None,
        "status": tx.get("status") or "booked",
        "category_hint": squash(_text(tx.get("category_hint")))[:60] or None,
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


PENDING = ("pending", "reserved")
# A pending booking and its booked twin: the same amount within ±5 days (the bank books a card payment days later).
BOOKED_TWIN_DAYS = 5
# A pending booking delivered again (its text or date may have changed a little): ±3 days.
PENDING_TWIN_DAYS = 3
# What the bank delivers; everything else on a booking is the owner's (note, tags, category …).
BANK_FIELDS = tuple(f for f in FIELDS if f != "category_hint")


def _near(a: str, b: str, days: int) -> bool:
    return abs((to_date(a) - to_date(b)).days) <= days


def _carry_over(db: Database, pending: dict, booked_id: int, now: str) -> None:
    """The owner's work on a pending booking moves to its booked twin before the pending one goes: the category he
    chose, note, Stichwörter, „nicht mitzählen“, a transfer he marked, his merchant name, the split and every link
    to the pending booking (receipts, Apple-Pay events)."""
    sets: dict[str, object] = {}
    if pending["category_src"] == "user":
        sets.update(category_id=pending["category_id"], category_src="user")
        if pending["is_transfer"]:
            sets["is_transfer"] = 1
    if pending["note"]:
        sets["note"] = pending["note"]
    if pending["tags"]:
        sets["tags"] = pending["tags"]
    if pending["excluded"]:
        sets["excluded"] = 1
    if pending["merchant_override"]:
        sets.update(merchant_override=pending["merchant_override"], merchant_key=None)
    if sets:
        sets["updated_at"] = now
        db.execute(f"UPDATE transactions SET {', '.join(f'{key}=?' for key in sets)} WHERE id=?", (*sets.values(), booked_id))
    if db.scalar("SELECT 1 FROM splits WHERE tx_id=? LIMIT 1", (pending["id"],)) and \
            db.scalar("SELECT amount_cents FROM transactions WHERE id=?", (booked_id,)) == pending["amount_cents"]:
        db.execute("DELETE FROM splits WHERE tx_id=?", (booked_id,))
        db.execute("UPDATE splits SET tx_id=? WHERE tx_id=?", (booked_id, pending["id"]))
    db.execute("UPDATE emails SET tx_id=? WHERE tx_id=?", (booked_id, pending["id"]))
    db.execute("UPDATE wallet_events SET tx_id=? WHERE tx_id=?", (booked_id, pending["id"]))
    db.execute("UPDATE wallet_events SET pending_tx_id=NULL, tx_id=COALESCE(tx_id, ?) WHERE pending_tx_id=?",
               (booked_id, pending["id"]))
    db.execute("UPDATE transactions SET transfer_peer_id=NULL WHERE transfer_peer_id=?", (pending["id"],))
    db.execute("DELETE FROM transactions WHERE id=?", (pending["id"],))


def upsert_transactions(
    db: Database,
    account_id: int,
    transactions: Iterable[dict],
    source: str,
    *,
    replace_pending: bool = True,
) -> dict:
    """Insert new transactions of one account. Returns counts of inserted and skipped rows.

    Pending (vorgemerkt) bookings are reconciled, never deleted and inserted again, so the owner's edits survive:
    with `replace_pending` the delivery is the source's whole pending set. A delivered pending booking that is
    already stored (same uid, else same amount within ±3 days and a similar text) keeps its row and id and only
    gets the bank's fields; a stored one that is no longer delivered goes. A booked booking that arrives for a
    stored pending one (same amount within ±5 days, similar text) takes over the owner's fields and links first.
    A file older than the newest stored booking of the account (an export from before) changes no pending
    booking, and a pending booking whose booked twin is stored is never inserted."""
    rows = [dict(tx) for tx in transactions]
    now = utcnow()
    inserted = skipped = 0
    with db.transaction():
        stored_pending = db.all(
            "SELECT * FROM transactions WHERE account_id=? AND source=? AND status IN ('pending', 'reserved') ORDER BY id",
            (account_id, source))
        newest_booked = db.scalar("SELECT MAX(booking_date) FROM transactions WHERE account_id=? AND source=? "
                                  "AND status='booked'", (account_id, source))
        newest_delivered = max((str(r.get("booking_date") or "")[:10] for r in rows), default="")
        # An older export imported after a newer one: its pending bookings are long booked or gone.
        stale = bool(rows and newest_booked and newest_delivered < newest_booked)
        consumed: set[int] = set()
        seen: Counter[str] = Counter()
        prepared = []
        for raw in sorted(rows, key=lambda r: (r["booking_date"], r["amount_cents"])):
            tx = _clean(raw)
            if raw.get("uid"):
                uid = f"{source}:{raw['uid']}"
            else:
                base = _fingerprint(tx)
                seen[base] += 1
                uid = f"{source}:{base}:{seen[base]}"
            prepared.append((raw, tx, uid))

        def insert(raw: dict, tx: dict, uid: str) -> int:
            return db.execute(
                f"""INSERT INTO transactions(account_id, uid, {", ".join(FIELDS)}, source, raw, created_at, updated_at)
                    VALUES(?, ?, {", ".join("?" for _ in FIELDS)}, ?, ?, ?, ?)""",
                (account_id, uid, *(tx[f] for f in FIELDS), source, json.dumps(raw.get("raw")) if raw.get("raw") else None,
                 now, now),
            ).lastrowid

        # 1. Booked bookings.
        for raw, tx, uid in prepared:
            if tx["status"] in PENDING:
                continue
            if db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND uid=?", (account_id, uid)):
                skipped += 1
                continue
            day = to_date(tx["booking_date"])
            candidates = db.all(
                """SELECT id, counterparty, purpose FROM transactions
                   WHERE account_id=? AND amount_cents=? AND source<>? AND status='booked'
                     AND booking_date BETWEEN ? AND ?""",
                (account_id, tx["amount_cents"], source, (day - timedelta(days=2)).isoformat(),
                 (day + timedelta(days=2)).isoformat()),
            )
            twin = next((c for c in candidates if c["id"] not in consumed and _looks_like(c, tx)), None)
            if twin is not None:
                # Delivered before by another source (CSV import, then FinTS): keep the first, each one only once.
                consumed.add(twin["id"])
                skipped += 1
                continue
            new_id = insert(raw, tx, uid)
            inserted += 1
            pending = next((p for p in stored_pending if p["amount_cents"] == tx["amount_cents"]
                            and _near(p["booking_date"], tx["booking_date"], BOOKED_TWIN_DAYS) and _looks_like(p, tx)), None)
            if pending is not None:
                stored_pending.remove(pending)
                _carry_over(db, pending, new_id, now)

        # 2. Pending bookings.
        delivered = [(raw, tx, uid) for raw, tx, uid in prepared if tx["status"] in PENDING]
        if stale:
            skipped += len(delivered)
            return {"inserted": inserted, "skipped": skipped}
        matched: set[int] = set()
        for raw, tx, uid in delivered:
            same = next((p for p in stored_pending if p["id"] not in matched and p["uid"] == uid), None) or next(
                (p for p in stored_pending if p["id"] not in matched and p["amount_cents"] == tx["amount_cents"]
                 and _near(p["booking_date"], tx["booking_date"], PENDING_TWIN_DAYS) and _looks_like(p, tx)), None)
            if same is not None:
                matched.add(same["id"])
                changed = {f: tx[f] for f in BANK_FIELDS if same[f] != tx[f]}
                if same["uid"] != uid and not db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND uid=?",
                                                        (account_id, uid)):
                    changed["uid"] = uid
                if changed:
                    changed["updated_at"] = now
                    db.execute(f"UPDATE transactions SET {', '.join(f'{key}=?' for key in changed)} WHERE id=?",
                               (*changed.values(), same["id"]))
                skipped += 1  # the same pending booking as last time, not new
                continue
            if db.scalar("SELECT 1 FROM transactions WHERE account_id=? AND uid=?", (account_id, uid)):
                skipped += 1
                continue
            day = to_date(tx["booking_date"])
            booked = db.all(
                """SELECT id, counterparty, purpose FROM transactions WHERE account_id=? AND amount_cents=? AND status='booked'
                   AND booking_date BETWEEN ? AND ?""",
                (account_id, tx["amount_cents"], (day - timedelta(days=BOOKED_TWIN_DAYS)).isoformat(),
                 (day + timedelta(days=BOOKED_TWIN_DAYS)).isoformat()))
            if any(_looks_like(b, tx) for b in booked):
                skipped += 1  # already booked: the pending copy would count the payment twice
                continue
            insert(raw, tx, uid)
            inserted += 1
        if replace_pending:
            for pending in stored_pending:
                if pending["id"] in matched:
                    continue
                # Gone from the bank's pending list: booked by now (take the owner's work along) or dropped.
                day = to_date(pending["booking_date"])
                booked = db.all(
                    """SELECT id, counterparty, purpose FROM transactions WHERE account_id=? AND source=? AND amount_cents=?
                       AND status='booked' AND booking_date BETWEEN ? AND ? ORDER BY id DESC""",
                    (account_id, source, pending["amount_cents"], (day - timedelta(days=BOOKED_TWIN_DAYS)).isoformat(),
                     (day + timedelta(days=BOOKED_TWIN_DAYS)).isoformat()))
                twin = next((b for b in booked if _looks_like(b, pending)), None)
                if twin is not None:
                    _carry_over(db, pending, twin["id"], now)
                else:
                    db.execute("DELETE FROM transactions WHERE id=?", (pending["id"],))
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
    export must never land in the sample household, whose removal deletes its accounts. The name goes through
    `account_label` (no full IBAN, at most 60 characters). On the Mac (`db.no_sample_data`), the first real
    account removes sample data an older version left behind, in the same transaction (api-contract §3.13)."""
    name = account_label(name) or "Konto"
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
    with db.transaction():
        if not demo and getattr(db, "no_sample_data", False) and db.scalar("SELECT 1 FROM accounts WHERE demo=1 LIMIT 1"):
            from ..demo import remove_demo_rows

            remove_demo_rows(db)
        sort = (db.scalar("SELECT MAX(sort) FROM accounts") or 0) + 1
        return db.execute(
            """INSERT INTO accounts(connection_id, external_id, name, institution, type, iban, currency,
                                    include_liquid, include_networth, shared, holders, demo, sort, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
            (connection_id, external_id, name, strip_bidi(institution or ""), type, normalize_iban(iban) or None,
             currency, liquid, 1 if shared else 0, holders, 1 if demo else 0, sort, utcnow()),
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
