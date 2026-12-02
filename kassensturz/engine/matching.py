"""Connect Apple Pay events and receipt e-mails to the bank bookings they belong to.

An Apple Pay tap is recorded the moment it happens as a pending booking, so the available
money drops immediately. When the bank delivers the real booking (same amount, a few days
later) the pending one is removed and the event is linked to the bank booking.

A receipt e-mail (order confirmation, invoice, PayPal payment) is linked to the booking with
the same amount close to its date. For PayPal or Klarna bookings, where the bank only says
"PayPal", the shop named in the e-mail becomes the merchant.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Optional

from ..db import Database, utcnow
from .merchants import normalize_merchant
from .text import alnum_key, to_date

PROCESSOR_KEYS = {"paypal", "klarna", "sumup", "zettle", "square", "zahlungsdienst", "unbekannt", "visa", "mastercard"}
PENDING_EXPIRY_DAYS = 14


def wallet_account(db: Database, card: str) -> int:
    """The account an Apple Pay card belongs to: user mapping, then a sensible default."""
    mapping = db.get_setting("wallet_cards", {}) or {}
    account_id = mapping.get(card) or mapping.get(card.strip().lower())
    if account_id and db.scalar("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
        return int(account_id)
    default = db.get_setting("wallet_default_account")
    if default and db.scalar("SELECT 1 FROM accounts WHERE id=?", (default,)):
        return int(default)
    row = db.one(
        "SELECT id FROM accounts WHERE hidden=0 AND type IN ('giro', 'credit') AND demo=0 ORDER BY (type='credit') DESC, sort, id LIMIT 1"
    ) or db.one("SELECT id FROM accounts WHERE hidden=0 AND type IN ('giro', 'credit') ORDER BY sort, id LIMIT 1")
    if row:
        return row["id"]
    from .importer import ensure_account

    return ensure_account(db, connection_id=None, external_id="wallet", name="Apple Pay", institution="Apple Pay", type="giro")


def record_wallet_event(db: Database, *, merchant: str, amount_cents: int, card: str = "", when: Optional[datetime] = None, raw: Optional[dict] = None) -> dict:
    """Store an Apple Pay payment and book it as pending right away."""
    when = when or datetime.now()
    amount = -abs(amount_cents)
    account_id = wallet_account(db, card)
    now = utcnow()
    with db.transaction():
        event_id = db.execute(
            "INSERT INTO wallet_events(ts, merchant, amount_cents, card, raw, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (when.isoformat(timespec="seconds"), merchant, amount, card, json.dumps(raw or {}), now),
        ).lastrowid
        tx_id = db.execute(
            """INSERT INTO transactions(account_id, uid, booking_date, amount_cents, counterparty, purpose, booking_text,
                                        status, source, created_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, 'Apple Pay', 'pending', 'wallet', ?, ?)""",
            (account_id, f"wallet:{event_id}", when.date().isoformat(), amount, merchant, f"Apple Pay {card}".strip(), now, now),
        ).lastrowid
        db.execute("UPDATE wallet_events SET pending_tx_id=? WHERE id=?", (tx_id, event_id))
    from .categorize import normalize_and_categorize

    normalize_and_categorize(db, only_new=True)
    return {"event_id": event_id, "transaction_id": tx_id, "account_id": account_id}


# An event the bank has not delivered within this many days is given up: never looked at again.
GIVE_UP_DAYS = PENDING_EXPIRY_DAYS + 8


def match_wallet(db: Database, today: Optional[date] = None) -> int:
    """Link Apple Pay events to their bank bookings. A booking of the same amount (a day before to 8 days after)
    is the one when it names the shop (the first five letters of its name), or — without a name that matches — when
    it is the only booking of that amount within a day of the payment. Events older than 22 days are given up."""
    today = today or date.today()
    matched = 0
    cutoff = (today - timedelta(days=GIVE_UP_DAYS)).isoformat()
    events = db.all("SELECT * FROM wallet_events WHERE tx_id IS NULL AND ts>=? ORDER BY ts", (cutoff,))
    stale = db.all("SELECT id, pending_tx_id FROM wallet_events WHERE tx_id IS NULL AND pending_tx_id IS NOT NULL AND ts<?",
                   (cutoff,))
    used = {row["tx_id"] for row in db.all("SELECT tx_id FROM wallet_events WHERE tx_id IS NOT NULL")}
    with db.transaction():
        for event in stale:
            # Given up long ago (the server was off when it expired): its pending booking stops counting now.
            db.execute("DELETE FROM transactions WHERE id=? AND source='wallet'", (event["pending_tx_id"],))
            db.execute("UPDATE wallet_events SET pending_tx_id=NULL WHERE id=?", (event["id"],))
        for event in events:
            day = to_date(event["ts"])
            candidates = db.all(
                """SELECT id, booking_date, merchant, merchant_key, counterparty FROM transactions
                   WHERE amount_cents=? AND source<>'wallet' AND booking_date BETWEEN ? AND ?
                   ORDER BY ABS(julianday(booking_date) - julianday(?)), id""",
                (event["amount_cents"], (day - timedelta(days=1)).isoformat(), (day + timedelta(days=8)).isoformat(), day.isoformat()),
            )
            candidates = [c for c in candidates if c["id"] not in used]
            wanted = alnum_key(event["merchant"])[:5]
            named = [c for c in candidates if wanted and (wanted in alnum_key(c["counterparty"]) or wanted in alnum_key(c["merchant"]))]
            near = [c for c in candidates if abs((to_date(c["booking_date"]) - day).days) <= 1]
            choice = named[0] if named else (near[0] if len(near) == 1 else None)
            if choice is not None:
                tx_id = choice["id"]
                used.add(tx_id)
                db.execute("UPDATE wallet_events SET tx_id=? WHERE id=?", (tx_id, event["id"]))
                if event["pending_tx_id"]:
                    db.execute("DELETE FROM transactions WHERE id=? AND source='wallet'", (event["pending_tx_id"],))
                    db.execute("UPDATE wallet_events SET pending_tx_id=NULL WHERE id=?", (event["id"],))
                matched += 1
            elif event["pending_tx_id"] and (today - day).days > PENDING_EXPIRY_DAYS:
                # The bank never delivered it (other card, declined payment): stop counting it.
                db.execute("DELETE FROM transactions WHERE id=? AND source='wallet'", (event["pending_tx_id"],))
                db.execute("UPDATE wallet_events SET pending_tx_id=NULL WHERE id=?", (event["id"],))
    return matched


def _email_score(email: dict, tx: dict) -> float:
    gap = (to_date(tx["booking_date"]) - to_date(email["date"])).days
    score = 1.0 - min(abs(gap), 14) / 20
    if gap < -3:
        score -= 0.4
    sender = alnum_key(f"{email['sender_name']} {email['merchant_hint'] or ''} {email['sender_addr'].split('@')[-1]}")
    merchant = alnum_key(tx["merchant"] or tx["counterparty"])
    if merchant and len(merchant) >= 3 and merchant[:5] in sender:
        score += 0.6
    if (tx["merchant_key"] or "") in PROCESSOR_KEYS:
        score += 0.2
    return score


def match_emails(db: Database, today: Optional[date] = None) -> int:
    today = today or date.today()
    emails = db.all(
        "SELECT * FROM emails WHERE tx_id IS NULL AND kind IN ('receipt', 'invoice', 'paypal') AND date>=?",
        ((today - timedelta(days=180)).isoformat(),),
    )
    linked = {row["tx_id"] for row in db.all("SELECT tx_id FROM emails WHERE tx_id IS NOT NULL")}
    matched = 0
    with db.transaction():
        for email in emails:
            amounts = json.loads(email["amounts"] or "[]")
            if not amounts:
                continue
            day = to_date(email["date"])
            best: Optional[tuple[float, dict]] = None
            for amount in amounts[:3]:
                for tx in db.all(
                    """SELECT id, booking_date, merchant, merchant_key, counterparty, category_src FROM transactions
                       WHERE amount_cents=? AND booking_date BETWEEN ? AND ? AND status<>'pending'""",
                    (-abs(int(amount)), (day - timedelta(days=5)).isoformat(), (day + timedelta(days=21)).isoformat()),
                ):
                    if tx["id"] in linked:
                        continue
                    score = _email_score(email, tx)
                    if best is None or score > best[0]:
                        best = (score, tx)
            if best is None or best[0] < 0.75:
                continue
            tx = best[1]
            linked.add(tx["id"])
            db.execute("UPDATE emails SET tx_id=?, score=? WHERE id=?", (tx["id"], round(best[0], 2), email["id"]))
            if email["merchant_hint"] and (tx["merchant_key"] or "") in PROCESSOR_KEYS and tx["category_src"] not in ("user", "transfer"):
                db.execute(
                    """UPDATE transactions SET merchant_override=?, merchant_key=NULL,
                       category_src=CASE WHEN category_src='auto' THEN NULL ELSE category_src END, updated_at=? WHERE id=?""",
                    # Brand-normalised (the owner's own renames are verbatim, a receipt's hint is not).
                    (normalize_merchant(email["merchant_hint"], "").name, utcnow(), tx["id"]),
                )
            matched += 1
    return matched
