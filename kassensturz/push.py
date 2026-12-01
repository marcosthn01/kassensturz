"""Push notifications to the phone (Web Push with VAPID keys made on first use).

New hints from the feed (salary arrived, it gets tight, price increase …) are pushed once, and on
Fridays a short weekend note goes out. Works in Chrome, Firefox, Edge and, on the iPhone, for
Kassensturz added to the home screen and opened over https (Tailscale).

The server sends kinds, not texts (security-model §3.11): a payload is `{"kind", "url"}` and,
only when the owner switched amounts on and the device is confirmed, `amount_cents`. The service
worker shows its own fixed text for each kind; no title, body or other free text ever leaves the
server, so nobody holding an old key can put his own words on the lock screen.

Which kinds are pushed is the owner's choice per kind (`push_types`, design-spec §7.5); the
security warnings (`SECURITY_KINDS`) are always pushed.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from . import net
from .db import Database, utcnow
from .engine.insights import INSIGHT_KINDS, SECURITY_KINDS, insight_kind, insight_url

log = logging.getLogger("kassensturz.push")
MAX_PER_RUN = 3

# Kinds the owner can switch on and off (Einstellungen › Mitteilungen): the insight kinds plus the
# Friday note. Off by default: "Größere Ausgabe", "Neuer Vertrag" and "Nicht abgebucht".
SWITCHABLE_KINDS = INSIGHT_KINDS + ("weekend",)
DEFAULT_ON = {kind: kind not in ("unusual", "contract_new", "overdue") for kind in SWITCHABLE_KINDS}
# Kinds sent by Kassensturz itself, outside the feed; never switchable.
SYSTEM_KINDS = ("test", "failed_logins", "security_check", "new_push_device", "start_failure")
# Every kind a payload may carry. The service worker maps each to its own fixed text.
ALL_KINDS = SWITCHABLE_KINDS + SECURITY_KINDS + SYSTEM_KINDS + ("insight",)
URL = re.compile(r"^/#/[A-Za-z0-9/_?=&.%-]*$")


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


def push_types(db: Database) -> dict:
    """The owner's switches merged over the defaults: {kind: bool} for every switchable kind."""
    stored = db.get_setting("push_types", {}) or {}
    stored = stored if isinstance(stored, dict) else {}
    return {kind: stored[kind] if isinstance(stored.get(kind), bool) else DEFAULT_ON[kind] for kind in SWITCHABLE_KINDS}


def validate_push_types(value: Any) -> dict:
    """A PATCH of `push_types`: a dict {kind: bool}; unknown kinds and non-bool values are refused."""
    if not isinstance(value, dict):
        raise ValueError("Mitteilungen: ungültige Auswahl.")
    for kind, on in value.items():
        if kind not in SWITCHABLE_KINDS:
            raise ValueError("Mitteilungen: unbekannte Art.")
        if not isinstance(on, bool):
            raise ValueError("Mitteilungen: jede Art ist entweder an oder aus.")
    return dict(value)


def wanted(db: Database, kind: str, severity: str = "") -> bool:
    """Whether a Hinweis of this kind goes to the phone."""
    if kind in SECURITY_KINDS:
        return True
    if kind == "budget" and severity != "warn":
        return False  # only "überschritten" is pushed, not "wird knapp"
    return push_types(db).get(kind, False)


def safe_url(url: Any) -> str:
    """Only a route of this app (`/#/…`); anything else becomes the Übersicht."""
    return url if isinstance(url, str) and URL.fullmatch(url) and ".." not in url else "/#/start"


def subscriptions(db: Database) -> list[dict]:
    return db.get_setting("push_subscriptions", []) or []


def subscribe(db: Database, subscription: dict, label: str = "") -> int:
    endpoint = str(subscription.get("endpoint") or "")
    if not net.push_endpoint_allowed(endpoint) or not isinstance(subscription.get("keys"), dict):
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


def payload(db: Database, kind: str, url: str, amount_cents: Optional[int], item: dict) -> str:
    """The only thing a push carries: a kind, an app route and, if allowed, an amount."""
    data: dict[str, Any] = {"kind": kind if kind in ALL_KINDS else "insight", "url": safe_url(url)}
    amounts_on = db.get_setting("push_details", False) is True and item.get("confirmed") is True
    if amounts_on and isinstance(amount_cents, int) and not isinstance(amount_cents, bool):
        data["amount_cents"] = amount_cents
    return json.dumps(data, separators=(",", ":"))


def send(db: Database, kind: str, url: str = "/#/start", amount_cents: Optional[int] = None) -> int:
    """Send one notification of `kind` to every subscribed device. Returns how many accepted it."""
    items = subscriptions(db)
    if not items or not available():
        return 0
    from pywebpush import WebPushException, webpush

    contact = os.environ.get("KASSENSTURZ_PUSH_CONTACT", "mailto:kassensturz@users.noreply.github.com")
    private = keys(db)["private"]
    delivered, keep = 0, []
    for item in items:
        endpoint = str((item.get("subscription") or {}).get("endpoint") or "")
        if not net.push_endpoint_allowed(endpoint):
            continue  # an old subscription outside the allowlist is dropped
        try:
            webpush(item["subscription"], data=payload(db, kind, url, amount_cents, item), vapid_private_key=private,
                    vapid_claims={"sub": contact}, ttl=12 * 3600, timeout=15, requests_session=net.session())
            delivered += 1
            keep.append(item)
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                continue  # the device unsubscribed
            log.warning("Push fehlgeschlagen (Status %s)", status)
            keep.append(item)
        except Exception as exc:  # network trouble: try again next time
            log.warning("Push fehlgeschlagen: %s", type(exc).__name__)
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
            if row["created_at"] < recent or sent >= MAX_PER_RUN:
                continue
            kind = insight_kind(row)
            if not wanted(db, kind, row["severity"]):
                continue
            if pushed.get(row["key"], "") >= week_ago:
                continue
            try:
                data = json.loads(row["data"] or "{}")
            except ValueError:
                data = {}
            amount = data.get("amount_cents") if isinstance(data, dict) else None
            if send(db, kind, "/" + insight_url(row), amount if isinstance(amount, int) else None):
                sent += 1
                pushed[row["key"]] = now.isoformat()
        db.set_setting("pushed_keys", pushed)
    db.executemany("UPDATE insights SET notified=1 WHERE id=?", [(row["id"],) for row in pending])
    return sent


def weekend_note(db: Database, now: Optional[datetime] = None) -> bool:
    """On Friday from 9 o'clock: the weekend note (once per week), when the owner wants it."""
    now = now or datetime.now()
    if now.weekday() != 4 or now.hour < 9 or not subscriptions(db):
        return False
    week = now.strftime("%G-%V")
    if db.get_setting("weekend_note_sent") == week:
        return False
    db.set_setting("weekend_note_sent", week)
    if not push_types(db)["weekend"]:
        return False
    if not db.scalar("SELECT 1 FROM accounts WHERE include_liquid=1 AND hidden=0 AND balance_cents IS NOT NULL"):
        return False
    from .engine.forecast import build_forecast

    forecast = build_forecast(db, date.today(), horizon_days=60)
    return send(db, "weekend", "/#/start", forecast["free"]) > 0
