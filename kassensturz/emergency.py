"""Notfall-Sperre and „überall abmelden" (security-model §3.18).

``lock_everything`` runs from any signed-in device (``POST /api/emergency``, no step-up) and from the
Terminal (``kassensturz notfall``). Each step runs on its own and reports its own result:

1. ``bank``: ``DELETE /sessions/{id}`` at Enable Banking for every connection; wipe its session id and
   accounts. Needs the vault key: with a locked vault the result is ``not_revoked`` (unless no
   connection holds a consent, then ``no_session``). ``none`` when there is no bank connection.
2. ``sessions`` and ``push``: every session and every push device.
3. ``wallet``: the Apple-Pay link ends (its hash is deleted; the owner makes a new one when he needs it).
4. ``vault`` and ``keychain``: the key is dropped from memory and the keychain item deleted.
5. ``remote_lock``: ``settings.remote_lock = {since, by}``. Every request then gets 423, except
   ``/api/emergency/bank``.
6. The event is stored (``settings.emergency`` and a short ``emergency_log``) for the Sicherheit page
   and ``kassensturz check``.

The lock (steps 2 and 5) takes effect first, so nobody keeps reading while the bank call runs; step 1
then uses the key taken before, in this thread only.

``finish_bank`` ends the consents that step 1 could not (``POST /api/emergency/bank`` with the password,
the only data endpoint answered during the lock, or ``kassensturz notfall``). ``lift`` is
``kassensturz entsperren``: Terminal only, with the password; it rotates the vault key.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from .connectors.enablebanking import EBError
from .db import Database
from .net import NetError
from .security import AuthError, Security, VaultLocked

log = logging.getLogger("kassensturz.emergency")

STATE = "emergency"
LOG = "emergency_log"
LOG_KEEP = 10

BANK_TEXTS = {
    "revoked": "Die Bankfreigabe ist beendet.",
    "no_session": "Es bestand keine Bankfreigabe.",
    "none": "Es gibt keine Bankverbindung.",
    "not_revoked": ("Die Bankfreigabe konnte nicht beendet werden. Gib dein Passwort ein, dann beendet Kassensturz sie, "
                    "oder lösch die Application im Control Panel von Enable Banking."),
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


WALLET_REVOKED = "wallet_link_revoked_at"


def end_wallet_link(db: Database) -> bool:
    """The Apple-Pay link stops working (OWN-02): its hash is deleted — no new hidden link is made, so a fresh install
    and a revoked link both have none (`GET /api/wallet` → `has_link: false`). When a link existed, the moment is kept
    in `wallet_link_revoked_at` (UTC). Returns whether a link existed. Joins an outer transaction."""
    with db.transaction():
        existed = bool(db.scalar("SELECT 1 FROM settings WHERE key IN ('wallet_token_hash', 'wallet_token') LIMIT 1"))
        db.execute("DELETE FROM settings WHERE key IN ('wallet_token', 'wallet_token_hash')")
        if existed:
            db.set_setting(WALLET_REVOKED, _now())
    return existed


def rotate_wallet_token(db: Database) -> None:
    """The Apple-Pay link stops working (Notfall-Sperre, „Überall abmelden“): see `end_wallet_link`."""
    end_wallet_link(db)


def logout_everywhere(db: Database, security: Security, *, rotate_wallet: bool = True) -> dict:
    """Steps 2 and 3: every session and push device; the Apple-Pay link if asked (default)."""
    security.end_all_sessions()
    if rotate_wallet:
        rotate_wallet_token(db)
    return {"sessions": "ended", "push": "removed", "wallet": "rotated" if rotate_wallet else "kept"}


def _bank_connections(db: Database) -> list[dict]:
    if "vault_blob" not in db.columns("connections"):
        return []
    return db.all("SELECT id, status, consent_until, vault_blob FROM connections WHERE type='enablebanking' ORDER BY id")


def _revoke(db: Database, sync: Any, connection_ids: Optional[list] = None) -> tuple[str, list]:
    """End the consent of every (or the given) connection: (overall result, ids not revoked)."""
    rows = [r for r in _bank_connections(db) if connection_ids is None or r["id"] in connection_ids]
    if not rows:
        return ("none" if connection_ids is None else "no_session"), []
    results, pending = [], []
    for row in rows:
        try:
            result = sync.revoke(row["id"])
        except VaultLocked:
            # Without the key Kassensturz cannot ask the bank; a connection without consent has nothing to end.
            result = "no_session" if row["consent_until"] is None and row["status"] in ("new", "needs_login") else "not_revoked"
        except ValueError:
            result = "no_session"  # the connection is gone: nothing left to end
        except (EBError, NetError):
            result = "not_revoked"
        except Exception:  # noqa: BLE001 - one connection must not stop the others
            log.exception("Bankfreigabe %s nicht beendet", row["id"])
            result = "not_revoked"
        results.append(result)
        if result == "not_revoked":
            pending.append(row["id"])
    if pending:
        return "not_revoked", pending
    return ("revoked" if "revoked" in results else "no_session"), []


def lock_everything(db: Database, security: Security, sync: Any, *, by: str) -> dict:
    """The Notfall-Sperre. Returns ``{steps: {...}, bank_pending: [...], since, by}``; never raises."""
    by = by if by in ("app", "terminal") else "app"
    since = _now()
    steps: dict[str, str] = {}
    key = security.current_key()  # taken before the lock drops it; used for step 1 in this thread only

    # 5 first: from now on every request gets 423 and the key is out of reach for everybody else.
    try:
        db.set_setting("remote_lock", {"since": since, "by": by})
        steps["remote_lock"] = "set"
    except Exception:  # noqa: BLE001
        log.exception("Notfall-Sperre: Sperre nicht gesetzt")
        steps["remote_lock"] = "failed"
    # 2
    try:
        logout_everywhere(db, security, rotate_wallet=False)
        steps["sessions"], steps["push"] = "ended", "removed"
    except Exception:  # noqa: BLE001
        log.exception("Notfall-Sperre: Abmelden fehlgeschlagen")
        steps["sessions"], steps["push"] = "failed", "failed"
    # 1
    pending: list = []
    try:
        if key is not None:
            with security.temporary_key(key):
                steps["bank"], pending = _revoke(db, sync)
        else:
            steps["bank"], pending = _revoke(db, sync)
    except Exception:  # noqa: BLE001
        log.exception("Notfall-Sperre: Bankfreigabe")
        steps["bank"] = "not_revoked"
        pending = [r["id"] for r in _bank_connections(db)]
    # 3
    try:
        rotate_wallet_token(db)
        steps["wallet"] = "rotated"
    except Exception:  # noqa: BLE001
        log.exception("Notfall-Sperre: Apple-Pay-Link")
        steps["wallet"] = "failed"
    # 4
    security.lock()
    key = None
    steps["vault"] = "locked"
    steps["keychain"] = security.forget_keychain()
    # 6
    record = {"since": since, "by": by, "steps": steps, "bank_pending": pending, "bank_finished_at": None}
    try:
        db.set_setting(STATE, record)
        history = db.get_setting(LOG, []) or []
        history = (history if isinstance(history, list) else [])[-(LOG_KEEP - 1):]
        db.set_setting(LOG, history + [{"at": since, "by": by, "steps": dict(steps)}])
    except Exception:  # noqa: BLE001
        log.exception("Notfall-Sperre: Protokoll nicht gespeichert")
    log.warning("Notfall-Sperre ausgelöst (%s): %s", by, ", ".join(f"{k}={v}" for k, v in sorted(steps.items())))
    return record


def state(db: Database) -> Optional[dict]:
    value = db.get_setting(STATE)
    return value if isinstance(value, dict) else None


def bank_pending(db: Database) -> list:
    record = state(db)
    if not record or not isinstance(db.get_setting("remote_lock"), dict):
        return []
    return [i for i in record.get("bank_pending") or [] if isinstance(i, int)]


def finish_bank(db: Database, security: Security, sync: Any, password: str, client: str) -> str:
    """Step 1 after the fact, with the password: unwrap the key, end the consents, forget the key again.

    Returns revoked / no_session / not_revoked. Raises AuthError on a wrong password and ValueError when
    there is nothing to finish."""
    pending = bank_pending(db)
    if not pending:
        raise ValueError("Es gibt keine Bankfreigabe, die noch beendet werden muss.")
    security.verify_password(password, client)
    key = security.unwrap_vault_key(password)
    with security.temporary_key(key):
        result, still = _revoke(db, sync, pending)
    record = state(db) or {}
    record["bank_pending"] = still
    record.setdefault("steps", {})["bank"] = "not_revoked" if still else result
    if not still:
        record["bank_finished_at"] = _now()
    db.set_setting(STATE, record)
    log.warning("Notfall-Sperre: Bankfreigabe nachträglich %s", "beendet" if not still else "nicht beendet")
    return "not_revoked" if still else result


def lift(db: Database, security: Security, password: str, client: str = "terminal") -> dict:
    """`kassensturz entsperren`: password, new vault key (and keychain item if auto-unlock is on),
    then the lock is gone. Raises AuthError on a wrong password."""
    if not isinstance(db.get_setting("remote_lock"), dict):
        raise ValueError("Kassensturz ist nicht gesperrt.")
    result = security.rotate_vault_key(password, client)
    db.execute("DELETE FROM settings WHERE key='remote_lock'")
    record = state(db) or {}
    record["lifted_at"] = _now()
    db.set_setting(STATE, record)
    log.warning("Notfall-Sperre aufgehoben (Terminal)")
    return result


def summary_lines(record: dict) -> list[str]:
    """German lines for the Terminal."""
    steps = record.get("steps") or {}
    lines = [
        "Bankfreigabe: " + BANK_TEXTS.get(steps.get("bank", ""), "unbekannt"),
        "Anmeldungen: " + ("alle beendet." if steps.get("sessions") == "ended" else "nicht beendet!"),
        "Mitteilungen: " + ("alle Geräte entfernt." if steps.get("push") == "removed" else "nicht entfernt!"),
        "Apple-Pay-Link: " + ("beendet, der alte funktioniert nicht mehr. Einen neuen erstellst du in der App unter Apple Pay."
                              if steps.get("wallet") == "rotated" else "nicht beendet!"),
        "Tresor: gesperrt.",
        "Schlüsselbund: " + {"deleted": "Eintrag gelöscht.", "absent": "kein Eintrag vorhanden.",
                             "unavailable": "auf diesem Computer nicht vorhanden."}.get(steps.get("keychain", ""),
                                                                                       "Eintrag ließ sich nicht löschen!"),
    ]
    return lines


__all__ = ["AuthError", "lock_everything", "finish_bank", "lift", "logout_everywhere", "rotate_wallet_token",
           "bank_pending", "state", "summary_lines", "BANK_TEXTS"]
