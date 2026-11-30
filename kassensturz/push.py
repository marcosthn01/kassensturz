"""Push notifications to the phone (Web Push with VAPID keys made on first use).

New hints from the feed (salary arrived, it gets tight, price increase …) are pushed once, and on
Fridays a short weekend note says how much is still free. Works in Chrome, Firefox, Edge and, on
the iPhone, for Kassensturz added to the home screen and opened over https (e.g. Tailscale).
"""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import date, datetime, timedelta
from typing import Optional

from .db import Database, utcnow
from .engine.text import format_date_de, format_eur

log = logging.getLogger("kassensturz.push")
PUSH_SEVERITIES = ("alert", "warn", "good")
MAX_PER_RUN = 3


def available() -> bool:
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def keys(db: Database) -> dict:
    """VAPID key pair of this installation (created once)."""
    stored = db.get_setting("vapid")
    if stored:
        return stored
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    raw_private = private.private_numbers().private_value.to_bytes(32, "big")
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    stored = {"private": _b64url(raw_private), "public": _b64url(public)}
    db.set_setting("vapid", stored)
    return stored


def subscriptions(db: Database) -> list[dict]:
    return db.get_setting("push_subscriptions", []) or []


def subscribe(db: Database, subscription: dict, label: str = "") -> int:
    endpoint = str(subscription.get("endpoint") or "")
    if not endpoint.startswith("https://") or not isinstance(subscription.get("keys"), dict):
        raise ValueError("Ungültiges Push-Abo.")
    items = [s for s in subscriptions(db) if s["subscription"].get("endpoint") != endpoint]
    if not items:
        # First device: hints that already exist are not pushed after the fact.
        db.execute("UPDATE insights SET notified=1 WHERE notified=0")
    items.append({"subscription": {"endpoint": endpoint, "keys": subscription["keys"]}, "label": label[:60], "created": utcnow()})
    db.set_setting("push_subscriptions", items[-10:])
    return len(items)


def unsubscribe(db: Database, endpoint: str) -> None:
    db.set_setting("push_subscriptions", [s for s in subscriptions(db) if s["subscription"].get("endpoint") != endpoint])


def send(db: Database, title: str, body: str, url: str = "/#/start", tag: Optional[str] = None) -> int:
    """Send one notification to every subscribed device. Returns how many accepted it."""
    items = subscriptions(db)
    if not items or not available():
        return 0
    from pywebpush import WebPushException, webpush

    contact = os.environ.get("KASSENSTURZ_PUSH_CONTACT", "mailto:kassensturz@users.noreply.github.com")
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag or title}, ensure_ascii=False)
    private = keys(db)["private"]
    delivered, keep = 0, []
    for item in items:
        try:
            webpush(item["subscription"], data=payload, vapid_private_key=private, vapid_claims={"sub": contact}, ttl=12 * 3600, timeout=15)
            delivered += 1
            keep.append(item)
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                continue  # the device unsubscribed
            log.warning("Push fehlgeschlagen: %s", exc)
            keep.append(item)
        except Exception as exc:  # network trouble: try again next time
            log.warning("Push fehlgeschlagen: %s", exc)
            keep.append(item)
    if len(keep) != len(items):
        db.set_setting("push_subscriptions", keep)
    return delivered


def notify_insights(db: Database) -> int:
    """Push hints that are new since the last run (at most three at once)."""
    pending = db.all(
        "SELECT * FROM insights WHERE notified=0 AND dismissed=0 ORDER BY CASE severity WHEN 'alert' THEN 0 WHEN 'warn' THEN 1 ELSE 2 END, id"
    )
    if not pending:
        return 0
    sent = 0
    if subscriptions(db):
        now = datetime.utcnow()
        recent = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        # A hint that disappears and comes back (a budget hovering around its limit) is pushed once a week at most.
        pushed = {k: v for k, v in (db.get_setting("pushed_keys", {}) or {}).items() if v >= (now - timedelta(days=30)).isoformat()}
        week_ago = (now - timedelta(days=7)).isoformat()
        for row in pending:
            if row["severity"] not in PUSH_SEVERITIES or row["created_at"] < recent or sent >= MAX_PER_RUN:
                continue
            if pushed.get(row["key"], "") >= week_ago:
                continue
            data = json.loads(row["data"] or "{}")
            url = f"/#/vertraege/{data['contract_id']}" if data.get("contract_id") else "/#/start"
            if send(db, row["title"], row["body"], url, tag=row["key"]):
                sent += 1
                pushed[row["key"]] = now.isoformat()
        db.set_setting("pushed_keys", pushed)
    db.executemany("UPDATE insights SET notified=1 WHERE id=?", [(row["id"],) for row in pending])
    return sent


def weekend_note(db: Database, now: Optional[datetime] = None) -> bool:
    """On Friday from 9 o'clock: how much is still free for the weekend (once per week)."""
    now = now or datetime.now()
    if now.weekday() != 4 or now.hour < 9 or not subscriptions(db):
        return False
    week = now.strftime("%G-%V")
    if db.get_setting("weekend_note_sent") == week:
        return False
    db.set_setting("weekend_note_sent", week)
    if not db.scalar("SELECT 1 FROM accounts WHERE include_liquid=1 AND hidden=0 AND balance_cents IS NOT NULL"):
        return False
    from .engine.forecast import build_forecast

    forecast = build_forecast(db, date.today(), horizon_days=60)
    body = (f"Bis {format_date_de(forecast['period']['end'])} sind noch {format_eur(forecast['free'])} frei, "
            f"das sind {format_eur(forecast['per_day'])} pro Tag.")
    if forecast["status"] == "short":
        body += f" Achtung: Es fehlen voraussichtlich {format_eur(forecast['shortfall'])}."
    return send(db, "Fürs Wochenende", body, "/#/start", tag="weekend") > 0
