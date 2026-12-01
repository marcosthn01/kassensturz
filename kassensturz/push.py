"""Push notifications to the phone (Web Push with VAPID keys).

New hints from the feed (salary arrived, it gets tight, price increase …) are pushed once, and on
Fridays a short weekend note goes out. Works in Chrome, Firefox, Edge and, on the iPhone, for
Kassensturz added to the home screen and opened over https (Tailscale).

Security model §3.11:

- **Kinds, not texts.** A payload is ``{"kind", "url"}`` and, only when the owner switched amounts on
  (``push_details``, step-up) and this device is confirmed, ``amount_cents``. The service worker shows
  its own fixed text per kind; no title, body or other free text ever leaves the server, so nobody
  holding an old key can put his own words on the lock screen.
- **Endpoint allowlist.** Only ``https://`` endpoints of Apple, Google, Mozilla and Microsoft
  (``net.push_endpoint_allowed``), and every request goes through ``net.session()``.
- **Bound to a session.** Every device stores the id of the session that added it and is removed with
  it (logout, session list, logout everywhere, Notfall-Sperre, the 30-day end). Nothing is sent to a
  device whose session is gone.
- **The VAPID private key lives in the vault** (``settings.vapid.private_blob``, rotated with the vault
  key). Pushes go out only while the vault is unlocked. The public key is stored in clear.
- Changes to the device list are single SQL statements, so a long send can never write back a list
  that a Notfall-Sperre emptied meanwhile.

Which kinds are pushed is the owner's choice per kind (``push_types``, design-spec §7.5); the
security warnings (``SECURITY_KINDS``) are always pushed.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

from . import net
from .db import Database, utcnow
from .engine.insights import INSIGHT_KINDS, SECURITY_KINDS, insight_kind, insight_url
from .security import VaultLocked, live_session_ids

log = logging.getLogger("kassensturz.push")
MAX_PER_RUN = 3
MAX_DEVICES = 10
VAPID = "vapid"
DEVICES = "push_subscriptions"
SECURITY_PAGE = "/#/einstellungen/sicherheit"

# Kinds the owner can switch on and off (Einstellungen › Mitteilungen): the insight kinds plus the
# Friday note. Off by default: "Größere Ausgabe", "Neuer Vertrag" and "Nicht abgebucht".
SWITCHABLE_KINDS = INSIGHT_KINDS + ("weekend",)
DEFAULT_ON = {kind: kind not in ("unusual", "contract_new", "overdue") for kind in SWITCHABLE_KINDS}
# Kinds sent by Kassensturz itself, outside the feed; never switchable.
SYSTEM_KINDS = ("test", "failed_logins", "security_check", "new_push_device", "start_failure")
# Every kind a payload may carry. The service worker maps each to its own fixed text.
ALL_KINDS = SWITCHABLE_KINDS + SECURITY_KINDS + SYSTEM_KINDS + ("insight",)
URL = re.compile(r"^/#/[A-Za-z0-9/_?=&.%-]*$")
B64URL = re.compile(r"[A-Za-z0-9_-]{1,200}={0,2}")
DEVICE_ID = re.compile(r"[0-9a-f]{12}")
INVALID = "Ungültiges Push-Abo."


def available() -> bool:
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


# -- VAPID keys -------------------------------------------------------------------------------------


def public_key(db: Database) -> Optional[str]:
    """The application server key the browser subscribes with, or None before the first unlock."""
    stored = db.get_setting(VAPID)
    if isinstance(stored, dict) and isinstance(stored.get("public"), str) and isinstance(stored.get("private_blob"), str):
        return stored["public"]
    return None


def _new_pair() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    raw_private = private.private_numbers().private_value.to_bytes(32, "big")
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(raw_private), _b64url(public)


def _decrypt_private(stored: Any, vault: Any) -> Optional[str]:
    if not isinstance(stored, dict) or not isinstance(stored.get("private_blob"), str):
        return None
    try:
        value = vault.decrypt(stored["private_blob"].encode("ascii"))
    except (VaultLocked, UnicodeEncodeError):
        return None
    return value if isinstance(value, str) else None


def ensure_keys(db: Database, vault: Any) -> Optional[str]:
    """Create the key pair once, its private half only inside the vault; move an old plaintext key
    (from before the vault held it) into the vault. Needs the unlocked vault. Returns the public key."""
    if vault is None or not vault.unlocked:
        return public_key(db)
    stored = db.get_setting(VAPID)
    if public_key(db):
        if _decrypt_private(stored, vault):
            return stored["public"]
        if not vault.unlocked:
            return public_key(db)  # locked meanwhile: change nothing
    if isinstance(stored, dict) and isinstance(stored.get("private"), str) and isinstance(stored.get("public"), str):
        private, public = stored["private"], stored["public"]  # old format: plaintext in the database
        renewed = False
    else:
        private, public = _new_pair()
        renewed = stored is not None  # a key this vault cannot open: its devices cannot be reached any more
    try:
        blob = vault.encrypt(private).decode("ascii")
    except VaultLocked:
        return public_key(db)
    with db.transaction():
        if renewed:
            db.set_setting(DEVICES, [])
        db.set_setting(VAPID, {"public": public, "private_blob": blob})
    return public


def keys(db: Database, vault: Any) -> Optional[dict]:
    """{"public", "private"} while the vault is unlocked (creating them on first use), else None."""
    if ensure_keys(db, vault) is None:
        return None
    private = _decrypt_private(db.get_setting(VAPID), vault)
    return {"public": public_key(db), "private": private} if private else None


# -- the owner's switches ---------------------------------------------------------------------------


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


# -- devices ----------------------------------------------------------------------------------------


def subscriptions(db: Database) -> list[dict]:
    items = db.get_setting(DEVICES, []) or []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("subscription"), dict)] if isinstance(items, list) else []


def validate_subscription(subscription: Any) -> dict:
    """A browser PushSubscription: an allowed https endpoint and its two keys. 400 text otherwise."""
    if not isinstance(subscription, dict):
        raise ValueError(INVALID)
    endpoint = subscription.get("endpoint")
    keys_ = subscription.get("keys")
    if not isinstance(endpoint, str) or len(endpoint) > 1024 or not net.push_endpoint_allowed(endpoint):
        raise ValueError(INVALID)
    if not isinstance(keys_, dict) or not all(isinstance(keys_.get(k), str) and B64URL.fullmatch(keys_[k])
                                              for k in ("p256dh", "auth")):
        raise ValueError(INVALID)
    return {"endpoint": endpoint, "keys": {"p256dh": keys_["p256dh"], "auth": keys_["auth"]}}


def subscribe(db: Database, subscription: Any, label: str = "", *, session_id: str) -> dict:
    """Add a device, bound to the session that added it. Returns the stored device."""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError(INVALID)
    clean = validate_subscription(subscription)
    first = not subscriptions(db)
    item = {"id": secrets.token_hex(6), "subscription": clean, "label": " ".join(str(label or "").split())[:60],
            "created": utcnow(), "session": session_id, "confirmed": False}
    with db.transaction():
        _remove_where(db, lambda i: (i.get("subscription") or {}).get("endpoint") == clean["endpoint"])
        db.execute("INSERT INTO settings(key, value) VALUES(?, json_array(json(?))) ON CONFLICT(key) DO UPDATE SET "
                   "value=json_insert(CASE WHEN json_valid(value) AND json_type(value)='array' THEN value ELSE '[]' END, "
                   "'$[#]', json(?))", (DEVICES, json.dumps(item), json.dumps(item)))
        extra = subscriptions(db)[:-MAX_DEVICES]
        if extra:
            drop = {i.get("id") for i in extra}
            _remove_where(db, lambda i: i.get("id") in drop)
    if first:
        # First device: hints that already exist are not pushed after the fact.
        db.execute("UPDATE insights SET notified=1 WHERE notified=0")
    return item


def check(db: Database, endpoint: Any, session_id: Optional[str]) -> bool:
    """Whether this browser's subscription is known and bound to this session (stale cleanup on the phone)."""
    if not isinstance(endpoint, str) or not session_id:
        return False
    return any((i.get("subscription") or {}).get("endpoint") == endpoint and i.get("session") == session_id
               for i in subscriptions(db))


def unsubscribe(db: Database, endpoint: Any) -> bool:
    if not isinstance(endpoint, str) or not endpoint:
        return False
    return _remove_where(db, lambda i: (i.get("subscription") or {}).get("endpoint") == endpoint) > 0


def remove_device(db: Database, device_id: Any) -> bool:
    if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id):
        return False
    return _remove_where(db, lambda i: i.get("id") == device_id) > 0


def confirm_device(db: Database, device_id: Any) -> bool:
    """The owner confirmed this device on the Sicherheit page: it may receive amounts."""
    if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id):
        return False
    for index, item in enumerate(subscriptions(db)):
        if item.get("id") == device_id:
            path = f"$[{index}]"
            cursor = db.execute(f"UPDATE settings SET value=json_set(value, '{path}.confirmed', json('true')) "
                                f"WHERE key=? AND json_valid(value) AND json_extract(value, '{path}.id')=?",
                                (DEVICES, device_id))
            return cursor.rowcount > 0
    return False


def prune(db: Database, live_ids: Iterable[str]) -> int:
    """Remove every device whose session has ended."""
    live = set(live_ids)
    return _remove_where(db, lambda i: i.get("session") not in live)


def devices(db: Database, session_id: Optional[str] = None) -> list[dict]:
    """The device list for the Sicherheit page: never the full endpoint (a capability URL), only its host."""
    live = live_session_ids(db)
    out = []
    for item in subscriptions(db):
        if item.get("session") not in live:
            continue
        try:
            host = urlsplit(str(item["subscription"].get("endpoint") or "")).hostname or ""
        except ValueError:
            host = ""
        out.append({"id": item.get("id"), "label": item.get("label") or "", "created": item.get("created"),
                    "host": host, "confirmed": item.get("confirmed") is True,
                    "current": session_id is not None and item.get("session") == session_id})
    return out


def _remove_where(db: Database, predicate) -> int:
    """Remove matching devices with one statement per id, so nothing else in the list is touched."""
    doomed = [i.get("id") for i in subscriptions(db) if predicate(i)]
    raw = db.get_setting(DEVICES, [])
    if isinstance(raw, list) and any(not isinstance(i, dict) or not isinstance(i.get("id"), str) for i in raw):
        # Entries of an older version (no id): rebuild the list once without them and without the matches.
        keep = [i for i in raw if isinstance(i, dict) and isinstance(i.get("id"), str) and not predicate(i)
                and isinstance(i.get("subscription"), dict)]
        db.set_setting(DEVICES, keep)
        return len(raw) - len(keep)
    removed = 0
    for device_id in doomed:
        cursor = db.execute(
            "UPDATE settings SET value=(SELECT json_group_array(json(j.value)) FROM json_each(settings.value) AS j "
            "WHERE json_extract(j.value, '$.id') IS NOT ?) WHERE key=? AND json_valid(value)",
            (device_id, DEVICES))
        removed += cursor.rowcount > 0
    return removed


# -- sending ----------------------------------------------------------------------------------------


def payload(db: Database, kind: str, url: str, amount_cents: Optional[int], item: dict) -> str:
    """The only thing a push carries: a kind, an app route and, if allowed, an amount."""
    data: dict[str, Any] = {"kind": kind if kind in ALL_KINDS else "insight", "url": safe_url(url)}
    amounts_on = db.get_setting("push_details", False) is True and item.get("confirmed") is True
    if amounts_on and isinstance(amount_cents, int) and not isinstance(amount_cents, bool):
        data["amount_cents"] = amount_cents
    return json.dumps(data, separators=(",", ":"))


def can_send(db: Database, vault: Any) -> bool:
    return available() and vault is not None and vault.unlocked and _decrypt_private(db.get_setting(VAPID), vault) is not None


def send(db: Database, kind: str, url: str = "/#/start", amount_cents: Optional[int] = None, *, vault: Any = None,
         exclude: Iterable[str] = ()) -> int:
    """Send one notification of `kind` to every device of a live session. Returns how many accepted it.

    Nothing goes out without the unlocked vault (the VAPID private key lives there)."""
    items = subscriptions(db)
    if not items or not available():
        return 0
    private = _decrypt_private(db.get_setting(VAPID), vault) if vault is not None and vault.unlocked else None
    if private is None:
        log.info("Mitteilung nicht gesendet: der Tresor ist gesperrt")
        return 0
    from pywebpush import WebPushException, webpush

    contact = os.environ.get("KASSENSTURZ_PUSH_CONTACT", "mailto:kassensturz@users.noreply.github.com")
    live = live_session_ids(db)
    skip = set(exclude)
    delivered, gone = 0, []
    for item in items:
        if item.get("id") in skip:
            continue
        endpoint = str((item.get("subscription") or {}).get("endpoint") or "")
        if item.get("session") not in live or not net.push_endpoint_allowed(endpoint):
            gone.append(item.get("id"))  # session ended, or outside the allowlist: removed, never sent to
            continue
        try:
            webpush(item["subscription"], data=payload(db, kind, url, amount_cents, item), vapid_private_key=private,
                    vapid_claims={"sub": contact}, ttl=12 * 3600, timeout=15, requests_session=net.session())
            delivered += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                gone.append(item.get("id"))  # the device unsubscribed
                continue
            log.warning("Push fehlgeschlagen (Status %s)", status)
        except Exception as exc:  # network trouble: try again next time
            log.warning("Push fehlgeschlagen: %s", type(exc).__name__)
    if gone:
        doomed = set(gone)
        _remove_where(db, lambda i: i.get("id") in doomed)
    return delivered


def notify_insights(db: Database, *, vault: Any = None) -> int:
    """Push hints that are new since the last run (at most three at once)."""
    pending = db.all(
        "SELECT * FROM insights WHERE notified=0 AND dismissed=0 ORDER BY CASE severity WHEN 'alert' THEN 0 WHEN 'warn' THEN 1 ELSE 2 END, id"
    )
    if not pending:
        return 0
    sent = 0
    if subscriptions(db):
        if not can_send(db, vault):
            return 0  # vault locked: they go out once it is open again (if still recent)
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
            if send(db, kind, "/" + insight_url(row), amount if isinstance(amount, int) else None, vault=vault):
                sent += 1
                pushed[row["key"]] = now.isoformat()
        db.set_setting("pushed_keys", pushed)
    db.executemany("UPDATE insights SET notified=1 WHERE id=?", [(row["id"],) for row in pending])
    return sent


def weekend_note(db: Database, now: Optional[datetime] = None, *, vault: Any = None) -> bool:
    """On Friday from 9 o'clock: the weekend note (once per week), when the owner wants it."""
    now = now or datetime.now()
    if now.weekday() != 4 or now.hour < 9 or not subscriptions(db):
        return False
    if not can_send(db, vault):
        return False  # tried again at the next tick, once the vault is open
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
    return send(db, "weekend", "/#/start", forecast["free"], vault=vault) > 0
