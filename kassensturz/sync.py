"""Connections: run syncs, keep the bank consent, schedule unattended updates.

The only live connection is Enable Banking's read-only consent for DKB (security-model §3.1).
Connections are created only in the Mac's Terminal (`kassensturz bank`); over the network a
connection can be renamed, switched to manual syncing, synced, given a new consent (only in its
renewal window), have its consent ended, or be deleted. No code path here accepts a credential.

Each connection keeps its private key and its consent in one encrypted `vault_blob`
({"secrets": {...}, "state": {...}}); `consent_until` holds the consent's expiry date in plain text.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from .connectors.base import Connector, SyncContext
from .connectors.enablebanking import RENEWAL_DAYS, EBError, EnableBankingConnector, STATE_TOKEN, parse_time, renewal_allowed
from . import push
from .connectors import wallet
from .db import Database, utcnow
from .engine.pipeline import refresh
from .jobs import Cancelled, Job, JobError, JobManager, NeedsUser
from .net import NetError
from .security import Security, VaultLocked

log = logging.getLogger("kassensturz.sync")

# Read-only connectors only. A literal dict, so the update gate can check it without running code.
CONNECTORS: dict[str, type[Connector]] = {"enablebanking": EnableBankingConnector}

MIN_SYNC_HOURS = 6.0  # PSD2 RTS Art. 36(5): at most four unattended accesses per 24 hours
# Bank accesses per connection and 24 hours (security-model §3.4), counted from sync_log: every run that contacted the
# bank. A manual „Aktualisieren“ within 30 minutes of the last successful one does not contact the bank either.
ACCESSES_PER_DAY = 4
RECENT_SYNC_MINUTES = 30
JUST_SYNCED = "Gerade aktualisiert."
DAILY_LIMIT = "Die Bank erlaubt 4 Abrufe am Tag. Der nächste geht ab {time} Uhr."
BANK_TYPES = ("enablebanking",)  # connections whose sync contacts a bank
SYNC_HOURS = (6, 12, 24)  # the rhythms the owner can choose (setting `sync_hours`); null = the connector's own
SYNC_HOURS_TEXT = "Automatisch abrufen: bitte alle 6, 12 oder 24 Stunden."
SYNC_STATE_KEYS = ("history_loaded", "session_invalid")  # the only consent-state keys a sync changes
CONSENT_MAX_DAYS_KEY = "consent_max_days"  # in `connections.config`: the bank's longest consent, in days (not secret)


def sync_hours_value(value: object) -> Optional[int]:
    """6, 12 or 24 (a JSON number with that value), else None. Booleans and texts are not hours."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value in SYNC_HOURS else None


def chosen_sync_hours(db: Database) -> Optional[int]:
    """The owner's rhythm (`sync_hours`); None for the default or a stored value that is not 6, 12 or 24."""
    return sync_hours_value(db.get_setting("sync_hours"))


def auto_sync_on(db: Database) -> bool:
    """The global „Automatisch abrufen“ (setting `auto_sync`, default on). Only an explicit `false` switches it off."""
    return db.get_setting("auto_sync", True) is not False


def consent_max_days(config: dict) -> Optional[int]:
    value = config.get(CONSENT_MAX_DAYS_KEY) if isinstance(config, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3650:
        return None
    return value
HOST = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", re.ASCII)

LOCKED = "Bitte einmal mit deinem Passwort anmelden, damit Kassensturz den Bankzugang entschlüsseln kann."
UNEXPECTED_SYNC = "Der Abruf ist mit einem unerwarteten Fehler abgebrochen. Die Einzelheiten stehen im Protokoll am Mac."


class RenewalNotAllowed(Exception):
    """A new consent is offered only when there is none, or the current one ends within 14 days."""

    def __init__(self) -> None:
        super().__init__(
            f"Die Freigabe ist noch länger als {RENEWAL_DAYS} Tage gültig. Erneuern kannst du sie erst in den "
            f"letzten {RENEWAL_DAYS} Tagen. Eine Aufforderung zu einem anderen Zeitpunkt kommt nicht von Kassensturz."
        )


class CallbackError(Exception):
    """The bank's redirect could not complete a consent. Fixed German texts, chosen by code."""

    MESSAGES = {
        "unknown_state": "Diese Freigabe-Adresse ist ungültig oder wurde schon benutzt. Starte die Freigabe in Kassensturz neu.",
        "expired_state": "Die Freigabe hat zu lange gedauert (mehr als 30 Minuten). Starte sie in Kassensturz neu.",
        "locked": "Kassensturz war zwischendurch gesperrt. Melde dich in der App an und starte die Freigabe neu.",
        "failed": "Das hat nicht geklappt. Starte die Freigabe in Kassensturz neu.",
    }

    def __init__(self, code: str):
        self.code = code if code in self.MESSAGES else "failed"
        super().__init__(self.MESSAGES[self.code])


def friendly_error(exc: BaseException) -> str:
    """The fixed German sentence for a failed sync; never the text of a foreign exception."""
    if isinstance(exc, (EBError, NetError, NeedsUser, JobError, Cancelled)):
        return str(exc)
    if isinstance(exc, VaultLocked):
        return LOCKED
    return UNEXPECTED_SYNC


def eb_redirect_url(db: Database, *, mac_mode: bool, port: int = 8484) -> str:
    """Where the bank sends the owner back after the consent. Not a setting (security-model §3.3)."""
    tailnet = db.get_setting("tailnet") or {}
    host = str(tailnet.get("host") or "").strip().lower().rstrip(".") if isinstance(tailnet, dict) else ""
    if host and HOST.fullmatch(host):
        return f"https://{host}/api/eb/callback"
    if mac_mode:
        raise ValueError("Kassensturz ist noch nicht fertig eingerichtet. Am Mac im Terminal: kassensturz setup")
    return f"http://localhost:{int(port)}/api/eb/callback"


class SyncService:
    mail_receipts = True  # off on a test copy: it never takes real data (security-model §3.20)

    def __init__(self, db: Database, security: Security, jobs: JobManager, data_dir=None,
                 blocked: Optional[Callable[[], Optional[str]]] = None, backup_dir=None, test_instance: bool = False):
        self.db = db
        self.test_instance = test_instance
        self.data_dir = data_dir
        self.backup_dir = backup_dir
        self.security = security
        self.jobs = jobs
        self.blocked = blocked or (lambda: None)
        self._run_lock = threading.Lock()
        self._vault_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- connections -------------------------------------------------------------------------

    def connector_class(self, type_: str) -> type[Connector]:
        if type_ not in CONNECTORS:
            raise ValueError("Diese Verbindung gibt es in Kassensturz nicht mehr.")
        return CONNECTORS[type_]

    def list(self) -> list[dict]:
        """Status of every connection; explicit fields only, no secret and no raw bank data."""
        rows = self.db.all(
            """SELECT id, type, name, config, status, last_sync_at, last_error, auto_sync, created_at, consent_until
               FROM connections WHERE type<>'demo' ORDER BY id"""
        )
        out = []
        now = datetime.now(timezone.utc)
        globally_on = auto_sync_on(self.db)
        chosen = chosen_sync_hours(self.db)
        for row in rows:
            cls = CONNECTORS.get(row["type"])
            try:
                config = json.loads(row["config"] or "{}")
            except ValueError:
                config = {}
            config = config if isinstance(config, dict) else {}
            until = parse_time(row["consent_until"])
            job = self.jobs.running_for(row["id"])
            # The rhythm of unattended fetches: the owner's choice, else the connector's own; none when off for all.
            hours = None
            if globally_on and cls and cls.auto_hours:
                hours = max(MIN_SYNC_HOURS, float(chosen or cls.auto_hours))
            out.append({
                "id": row["id"],
                "type": row["type"],
                "name": row["name"],
                "label": cls.label if cls else row["type"],
                "bank": str(config.get("bank") or "DKB"),
                "status": row["status"],
                "last_sync_at": row["last_sync_at"],
                "last_error": row["last_error"],
                "auto_sync": bool(row["auto_sync"]),
                "created_at": row["created_at"],
                "needs_authorization": bool(cls and cls.needs_authorization),
                "auto_hours": hours,
                "setup_complete": bool(config.get("app_id") and config.get("checked_at")),
                "valid_until": row["consent_until"],
                "consent_max_days": consent_max_days(config),
                "renewal_allowed": until is None or until - now <= timedelta(days=RENEWAL_DAYS),
                "accounts": self.db.all("SELECT id, name, type, balance_cents FROM accounts WHERE connection_id=?", (row["id"],)),
                "job": job.as_dict() if job else None,
            })
        return out

    def update(self, connection_id: int, name: Optional[str] = None, auto_sync: Optional[bool] = None) -> None:
        """Rename or switch automatic syncing. Nothing else can change over the network."""
        self._row(connection_id)
        if name is not None:
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
                raise ValueError("Bitte einen Namen mit höchstens 60 Zeichen angeben.")
            name = name.strip()
        if auto_sync is not None and not isinstance(auto_sync, bool):
            raise ValueError("„Automatisch abrufen“ ist entweder an oder aus.")
        self.db.execute(
            "UPDATE connections SET name=COALESCE(?, name), auto_sync=COALESCE(?, auto_sync) WHERE id=?",
            (name, None if auto_sync is None else int(auto_sync), connection_id),
        )

    def delete(self, connection_id: int, delete_data: bool) -> dict:
        """Remove a connection. Its consent is ended at the bank first when that is possible."""
        row = self._row(connection_id)
        try:
            bank = self.revoke(connection_id)
        except VaultLocked:
            # Without the key Kassensturz cannot tell; a connection that never got a consent has none.
            bank = "no_session" if row["status"] == "new" and not row["consent_until"] else "not_revoked"
        except (EBError, NetError):
            bank = "not_revoked"
        with self.db.transaction():
            if delete_data:
                self.db.execute("DELETE FROM accounts WHERE connection_id=?", (connection_id,))
            else:
                self.db.execute("UPDATE accounts SET connection_id=NULL WHERE connection_id=?", (connection_id,))
            self.db.execute("UPDATE connections SET vault_blob=NULL WHERE id=?", (connection_id,))
            self.db.execute("DELETE FROM sync_log WHERE connection_id=?", (connection_id,))
            self.db.execute("DELETE FROM connections WHERE id=?", (connection_id,))
        try:
            self.db.vacuum()
        except Exception:  # a busy database: the zeroed pages (secure_delete) are enough
            log.warning("VACUUM nach dem Löschen einer Verbindung übersprungen")
        refresh(self.db, full=True)
        return {"bank": bank}

    def _row(self, connection_id: int) -> dict:
        row = self.db.one("SELECT * FROM connections WHERE id=? AND type<>'demo'", (connection_id,))
        if row is None:
            raise ValueError("Verbindung nicht gefunden.")
        return row

    # -- the vault blob ------------------------------------------------------------------------

    def _vault(self, row: dict) -> tuple[dict, dict]:
        data = self.security.decrypt(row["vault_blob"], {}) or {}
        return dict(data.get("secrets") or {}), dict(data.get("state") or {})

    def _save(self, connection_id: int, secrets: dict, state: dict) -> None:
        blob = self.security.encrypt({"secrets": secrets, "state": state})
        consent = state.get("valid_until") if state.get("session_id") and not state.get("session_invalid") else None
        self.db.execute("UPDATE connections SET vault_blob=?, consent_until=? WHERE id=?",
                        (blob, consent if isinstance(consent, str) else None, connection_id))

    def _merge_sync_state(self, connection_id: int, ctx: SyncContext) -> None:
        """Write back what a sync learned, without undoing a consent, revoke or authorization that
        happened while it ran: only its own keys, and only for the session it worked with."""
        with self._vault_lock:
            try:
                row = self._row(connection_id)
            except ValueError:
                return  # deleted meanwhile
            secrets, current = self._vault(row)
            if current.get("session_id") != ctx.state.get("session_id"):
                return
            for key in SYNC_STATE_KEYS:
                if key in ctx.state:
                    current[key] = ctx.state[key]
                else:
                    current.pop(key, None)
            self._save(connection_id, secrets, current)

    def _context(self, connection_id: int, job: Job) -> SyncContext:
        row = self._row(connection_id)
        self.connector_class(row["type"])
        secrets, state = self._vault(row)
        try:
            config = json.loads(row["config"] or "{}")
        except ValueError:
            config = {}
        return SyncContext(db=self.db, connection=row, config=config, secrets=secrets, state=state, job=job)

    def _connector(self, ctx: SyncContext) -> Connector:
        return self.connector_class(ctx.connection["type"])(ctx)

    # -- PSD2 consent ----------------------------------------------------------------------------

    def start_authorization(self, connection_id: int, redirect_url: str) -> str:
        """URL of the bank's consent page. Only when there is no consent or it ends within 14 days."""
        with self._vault_lock:
            ctx = self._context(connection_id, Job("auth", interactive=True))
            if not renewal_allowed(ctx.state):
                raise RenewalNotAllowed()
            url = self._connector(ctx).start_authorization(redirect_url)
            self._save(connection_id, ctx.secrets, ctx.state)
            self._record_consent_max_days(connection_id, ctx.state.get(CONSENT_MAX_DAYS_KEY))
            return url

    def _record_consent_max_days(self, connection_id: int, days: object) -> None:
        """The bank's longest consent (from Enable Banking's bank list) is public information: a plain copy in
        `config`, so the connection list can show it while the vault is locked. Unknown values are not stored."""
        row = self.db.one("SELECT config FROM connections WHERE id=?", (connection_id,))
        if row is None:
            return
        try:
            config = json.loads(row["config"] or "{}")
        except ValueError:
            config = {}
        config = config if isinstance(config, dict) else {}
        value = consent_max_days({CONSENT_MAX_DAYS_KEY: days})
        if value is None:
            config.pop(CONSENT_MAX_DAYS_KEY, None)
        else:
            config[CONSENT_MAX_DAYS_KEY] = value
        self.db.execute("UPDATE connections SET config=? WHERE id=?", (json.dumps(config), connection_id))

    def _find_pending(self, token: str) -> Optional[tuple[int, dict, dict]]:
        for row in self.db.all("SELECT * FROM connections WHERE type='enablebanking' ORDER BY id"):
            try:
                secrets, state = self._vault(row)
            except VaultLocked:
                continue  # a blob this vault key cannot open has no pending authorization of ours
            expected = state.get("auth_state")
            if isinstance(expected, str) and hmac.compare_digest(expected.encode(), token.encode()):
                return row["id"], secrets, state
        return None

    def cancel_authorization(self, token: str) -> None:
        """The bank reported an error: the state is used up all the same."""
        if not isinstance(token, str) or not STATE_TOKEN.fullmatch(token) or not self.security.unlocked:
            return
        with self._vault_lock:
            found = self._find_pending(token)
            if found:
                connection_id, secrets, state = found
                state.pop("auth_state", None)
                state.pop("auth_state_expires", None)
                self._save(connection_id, secrets, state)

    def complete_authorization(self, token: str, code: str) -> dict:
        """Called only by the bank's redirect: a valid, unused, fresh `state` completes the consent."""
        if not isinstance(token, str) or not STATE_TOKEN.fullmatch(token):
            raise CallbackError("unknown_state")
        if not self.security.unlocked:
            raise CallbackError("locked")
        with self._vault_lock:
            found = self._find_pending(token)
            if found is None:
                raise CallbackError("unknown_state")
            connection_id, secrets, state = found
            expires = state.pop("auth_state_expires", 0)
            state.pop("auth_state", None)
            self._save(connection_id, secrets, state)  # single use, whatever happens next
            try:
                fresh = float(expires) > time.time()
            except (TypeError, ValueError):
                fresh = False
            if not fresh:
                raise CallbackError("expired_state")
            ctx = self._context(connection_id, Job("auth", interactive=True))
            result = self._connector(ctx).complete_authorization(code)
            self._save(connection_id, ctx.secrets, ctx.state)
        self.db.execute("UPDATE connections SET status='authorized', last_error=NULL WHERE id=?", (connection_id,))
        result["connection_id"] = connection_id
        return result

    def revoke(self, connection_id: int) -> str:
        """End the consent at Enable Banking ("Freigabe beenden"): 'revoked' or 'no_session'.

        Raises VaultLocked when the key is not available and EBError/NetError when Enable Banking
        could not be reached; nothing is wiped then, so the owner can try again.
        """
        row = self._row(connection_id)
        if row["vault_blob"] is None:
            return "no_session"
        with self._vault_lock:
            ctx = self._context(connection_id, Job("revoke", interactive=True))
            if not ctx.state.get("session_id"):
                result = "no_session"
                for key in ("auth_state", "auth_state_expires", "session_invalid"):
                    ctx.state.pop(key, None)
            else:
                result = self._connector(ctx).revoke()
            self._save(connection_id, ctx.secrets, ctx.state)
        self.db.execute("UPDATE connections SET status='new', last_error=NULL WHERE id=?", (connection_id,))
        return result

    def application_info(self, connection_id: int) -> dict:
        """`GET /application` with this connection's key, for the self-check `eb_app` (security-model §3.4).
        Reads only; raises VaultLocked, EBError or NetError like any other call."""
        row = self._row(connection_id)
        secrets, _state = self._vault(row)
        try:
            config = json.loads(row["config"] or "{}")
        except ValueError:
            config = {}
        from .connectors.enablebanking import EBClient

        info = EBClient(str(config.get("app_id") or ""), str(secrets.get("private_key") or "")).application()
        return info if isinstance(info, dict) else {}

    # -- syncing -----------------------------------------------------------------------------

    def start_sync(self, connection_id: int, interactive: bool = True) -> Job:
        running = self.jobs.running_for(connection_id)
        if running:
            return running
        row = self._row(connection_id)
        return self.jobs.start(f"{row['name']} aktualisieren", lambda job: self._run(connection_id, job),
                               interactive=interactive, connection_id=connection_id)

    # -- the bank's limit: 4 accesses per 24 hours ---------------------------------------------------------------

    def bank_accesses(self, connection_id: int, now: Optional[datetime] = None) -> list[datetime]:
        """Start times of the runs of the last 24 hours that contacted the bank (oldest first)."""
        now = now or datetime.now(timezone.utc)
        since = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = self.db.all("SELECT started_at FROM sync_log WHERE connection_id=? AND started_at>=? "
                           "AND status NOT IN ('skipped') ORDER BY started_at", (connection_id, since))
        return [datetime.fromisoformat(r["started_at"].replace("Z", "+00:00")) for r in rows]

    def _limit_text(self, connection_id: int, now: datetime) -> str:
        accesses = self.bank_accesses(connection_id, now)
        next_at = (accesses[0] if accesses else now) + timedelta(hours=24)
        return DAILY_LIMIT.format(time=next_at.astimezone().strftime("%H:%M"))

    def skip_reason(self, connection_id: int, interactive: bool) -> Optional[str]:
        """Why this run must not contact the bank now (a fixed German sentence), or None."""
        row = self.db.one("SELECT type FROM connections WHERE id=?", (connection_id,))
        if row is None or row["type"] not in BANK_TYPES:
            return None
        now = datetime.now(timezone.utc)
        if interactive:
            last_ok = self.db.scalar("SELECT MAX(finished_at) FROM sync_log WHERE connection_id=? AND status='ok'",
                                     (connection_id,))
            if last_ok and datetime.fromisoformat(last_ok.replace("Z", "+00:00")) > now - timedelta(minutes=RECENT_SYNC_MINUTES):
                return JUST_SYNCED
        if len(self.bank_accesses(connection_id, now)) >= ACCESSES_PER_DAY:
            return self._limit_text(connection_id, now)
        return None

    def _run(self, connection_id: int, job: Job) -> dict:
        reason = self.skip_reason(connection_id, job.interactive)
        if reason:
            # No bank call: the job ends at once and the connection keeps its status.
            now = utcnow()
            self.db.execute("INSERT INTO sync_log(connection_id, started_at, finished_at, status, message) "
                            "VALUES(?, ?, ?, 'skipped', ?)", (connection_id, now, now, reason))
            job.say(reason)
            return {"buchungen_neu": 0, "text": reason}
        started = utcnow()
        log_id = self.db.execute("INSERT INTO sync_log(connection_id, started_at, status) VALUES(?, ?, 'running')", (connection_id, started)).lastrowid
        ctx: Optional[SyncContext] = None
        try:
            with self._run_lock:
                ctx = self._context(connection_id, job)
                stats = self._connector(ctx).sync()
                self._merge_sync_state(connection_id, ctx)
                job.say("Werte aus …")
                stats["auswertung"] = refresh(self.db)
        except NeedsUser as exc:
            if ctx is not None:
                self._merge_sync_state(connection_id, ctx)
            message = str(exc)
            self.db.execute("UPDATE connections SET status='needs_login', last_error=? WHERE id=?", (message, connection_id))
            self.db.execute("UPDATE sync_log SET finished_at=?, status='needs_user', message=? WHERE id=?", (utcnow(), message, log_id))
            raise
        except EBError as exc:
            if exc.code != "rate_limit":
                return self._failed(connection_id, log_id, ctx, exc)
            # The bank's daily limit (HTTP 429): no error, no pause of the automatic fetch, the fixed sentence.
            if ctx is not None:
                self._merge_sync_state(connection_id, ctx)
            message = self._limit_text(connection_id, datetime.now(timezone.utc))
            self.db.execute("UPDATE sync_log SET finished_at=?, status='limited', message=? WHERE id=?",
                            (utcnow(), message, log_id))
            job.say(message)
            return {"buchungen_neu": 0, "text": message}
        except Exception as exc:
            return self._failed(connection_id, log_id, ctx, exc)
        self.db.execute("UPDATE connections SET status='ok', last_error=NULL, last_sync_at=? WHERE id=?", (utcnow(), connection_id))
        self.db.execute("UPDATE sync_log SET finished_at=?, status='ok', stats=? WHERE id=?", (utcnow(), json.dumps(stats, default=str), log_id))
        return stats

    def _failed(self, connection_id: int, log_id: int, ctx: Optional[SyncContext], exc: Exception) -> dict:
        """A failed run: the connection shows the fixed German sentence; the job ends with it."""
        if ctx is not None:
            try:
                self._merge_sync_state(connection_id, ctx)
            except Exception:
                log.exception("Zustand der Verbindung %s nicht gespeichert", connection_id)
        message = friendly_error(exc)
        if message == UNEXPECTED_SYNC:
            log.error("Abruf der Verbindung %s fehlgeschlagen", connection_id, exc_info=(type(exc), exc, exc.__traceback__))
        self.db.execute("UPDATE connections SET status='error', last_error=? WHERE id=?", (message[:500], connection_id))
        self.db.execute("UPDATE sync_log SET finished_at=?, status='error', message=? WHERE id=?", (utcnow(), message[:500], log_id))
        if isinstance(exc, Cancelled):
            raise exc
        raise JobError(message) from exc

    # -- scheduler ---------------------------------------------------------------------------

    def due(self) -> list[int]:
        out = []
        if not auto_sync_on(self.db):
            return out  # „Automatisch abrufen“ is off for every connection
        now = datetime.now(timezone.utc)
        override = chosen_sync_hours(self.db) or 0
        for row in self.db.all("SELECT id, type, status, last_sync_at, auto_sync FROM connections WHERE auto_sync=1"):
            cls = CONNECTORS.get(row["type"])
            if cls is None or cls.auto_hours is None or row["status"] in ("needs_login", "new"):
                continue
            hours = max(MIN_SYNC_HOURS, override or float(cls.auto_hours))
            if row["status"] == "error":
                hours = max(hours, 12)
            last = row["last_sync_at"]
            if not last or datetime.fromisoformat(last.replace("Z", "+00:00")) < now - timedelta(hours=hours):
                if row["type"] in BANK_TYPES and len(self.bank_accesses(row["id"], now)) >= ACCESSES_PER_DAY:
                    continue  # it would be the 5th access in 24 hours
                limited = self.db.scalar("SELECT MAX(finished_at) FROM sync_log WHERE connection_id=? AND status='limited'",
                                         (row["id"],))
                if limited and datetime.fromisoformat(limited.replace("Z", "+00:00")) > now - timedelta(hours=MIN_SYNC_HOURS):
                    continue  # the bank said „limit reached“: the next try in the usual rhythm, not every two minutes
                out.append(row["id"])
        return out

    def daily_demo_reset(self) -> None:
        """Test copy only: once a day the sample household is loaded afresh (security-model §3.20)."""
        if not self.test_instance:
            return
        today = date.today().isoformat()
        try:
            if self.db.get_setting("demo_reset_day") == today:
                return
            from .demo import reset_test_instance

            reset_test_instance(self.db)
            self.db.set_setting("demo_reset_day", today)
        except Exception:
            log.exception("Testversion: Beispieldaten nicht neu geladen")

    def daily_checkpoint(self) -> None:
        """Next to the daily backup: the write-ahead log goes back into the database once a day."""
        today = date.today().isoformat()
        try:
            if self.db.get_setting("last_checkpoint") == today:
                return
            self.db.checkpoint()
            self.db.set_setting("last_checkpoint", today)
        except Exception:
            log.exception("Tägliche Datenbankpflege fehlgeschlagen")

    def daily_backup(self) -> None:
        """The encrypted daily backup (security-model §3.13). It needs no secret and holds none, so it also
        runs in blocked mode, except before the switch to read-only (the old columns are still there)."""
        if self.backup_dir is None:
            return
        try:
            from . import backup

            backup.maybe_daily(self.db, self.backup_dir)
        except Exception:
            log.exception("Tägliche Sicherung fehlgeschlagen")

    def import_mail_receipts(self) -> dict:
        """Receipts the separate Yahoo fetcher left in <data>/mail-spool/ (build-plan §4): import, delete,
        then link them to bookings with the existing matching. Called by `tick`, so never in blocked mode."""
        if self.data_dir is None or not self.mail_receipts:
            return {"imported": 0, "duplicates": 0, "refused": 0}
        try:
            from . import mail_import

            stats = mail_import.import_spool(self.db, self.data_dir)
            if stats["imported"]:
                refresh(self.db)
            return stats
        except Exception:
            log.exception("Belege aus dem Postfach konnten nicht übernommen werden")
            return {"imported": 0, "duplicates": 0, "refused": 0}

    def tick(self) -> None:
        reason = self.blocked()
        if reason:
            if reason != "migration":
                self.daily_backup()
            return  # blocked mode (also the Notfall-Sperre): no sync, no push, nothing else
        self.daily_backup()
        self.daily_checkpoint()
        self.daily_demo_reset()
        try:
            # Ended sessions (30 days) go, with their push devices; after a restart or a key rotation in
            # the Terminal the vault key comes back from the keychain when auto-unlock is on.
            self.security.prune_sessions()
            if self.security.try_auto_unlock():
                push.ensure_keys(self.db, self.security)
        except Exception:
            log.exception("Sitzungen oder Tresor: Prüfung fehlgeschlagen")
        try:
            wallet.import_file(self.db, self.data_dir)
        except Exception:
            log.exception("Apple-Pay-Datei konnte nicht gelesen werden")
        self.import_mail_receipts()
        if self.security.unlocked:
            for connection_id in self.due():
                job = self.start_sync(connection_id, interactive=False)
                while job.finished_at is None and not self._stop.is_set():
                    time.sleep(1)
        today = date.today().isoformat()
        if self.db.get_setting("last_daily_refresh") != today:
            refresh(self.db)
            self.db.set_setting("last_daily_refresh", today)
        try:
            push.notify_insights(self.db, vault=self.security)
            push.weekend_note(self.db, vault=self.security)
        except Exception:
            log.exception("Push-Mitteilung fehlgeschlagen")

    def start_scheduler(self, interval: float = 120) -> None:
        def loop() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("Hintergrund-Aktualisierung fehlgeschlagen")

        self._thread = threading.Thread(target=loop, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
