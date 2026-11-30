"""Connections: create, store credentials encrypted, run syncs, schedule them."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from .connectors.base import Connector, SyncContext
from .connectors.dkb_web import DKBWebConnector
from .connectors.email_imap import IMAPConnector
from .connectors.enablebanking import EnableBankingConnector
from .connectors.fints_dkb import FinTSConnector
from .connectors.traderepublic import TradeRepublicConnector
from . import push
from .connectors import wallet
from .db import Database, utcnow
from .engine.pipeline import refresh
from .jobs import Job, JobManager, NeedsUser
from .security import Security

log = logging.getLogger("kassensturz.sync")


def friendly_error(exc: Exception) -> str:
    """German message for technical failures; the connectors' own messages are German already."""
    import requests

    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, requests.exceptions.SSLError):
        return "Die sichere Verbindung zum Server ist fehlgeschlagen (Zertifikat). " + text[:200]
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout, TimeoutError, OSError)):
        return "Der Server ist gerade nicht erreichbar. Besteht eine Internetverbindung? " + text[:200]
    if isinstance(exc, requests.exceptions.HTTPError):
        status = getattr(exc.response, "status_code", "?")
        if status in (401, 403):
            return f"Die Anmeldung wurde abgelehnt (HTTP {status}). Bitte Zugangsdaten prüfen oder neu anmelden."
        return f"Der Server hat mit einem Fehler geantwortet (HTTP {status})."
    return text

CONNECTORS: dict[str, type[Connector]] = {
    c.type: c for c in (EnableBankingConnector, TradeRepublicConnector, FinTSConnector, DKBWebConnector, IMAPConnector)
}


class SyncService:
    def __init__(self, db: Database, security: Security, jobs: JobManager, data_dir=None):
        self.db = db
        self.data_dir = data_dir
        self.security = security
        self.jobs = jobs
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- connections -------------------------------------------------------------------------

    def connector_class(self, type_: str) -> type[Connector]:
        if type_ not in CONNECTORS:
            raise ValueError(f"Unbekannte Verbindung: {type_}")
        return CONNECTORS[type_]

    def list(self) -> list[dict]:
        rows = self.db.all("SELECT id, type, name, config, status, last_sync_at, last_error, auto_sync, created_at FROM connections WHERE type<>'demo' ORDER BY id")
        out = []
        for row in rows:
            row["config"] = json.loads(row["config"] or "{}")
            cls = CONNECTORS.get(row["type"])
            row["label"] = cls.label if cls else row["type"]
            row["needs_authorization"] = bool(cls and cls.needs_authorization)
            row["auto_hours"] = cls.auto_hours if cls else None
            row["accounts"] = self.db.all("SELECT id, name, type, balance_cents FROM accounts WHERE connection_id=?", (row["id"],))
            job = self.jobs.running_for(row["id"])
            row["job"] = job.as_dict() if job else None
            if self.security.unlocked and row["type"] == "enablebanking":
                state = self._state(row["id"])
                row["valid_until"] = state.get("valid_until")
            out.append(row)
        return out

    def _split(self, cls: type[Connector], values: dict) -> tuple[dict, dict]:
        config, secrets = {}, {}
        for f in cls.fields:
            if f.name not in values:
                continue
            value = values[f.name]
            if isinstance(value, str):
                value = value.strip() if f.type != "textarea" else value
            (secrets if f.secret else config)[f.name] = value
        return config, secrets

    def create(self, type_: str, name: str, values: dict) -> int:
        cls = self.connector_class(type_)
        config, secrets = self._split(cls, values)
        for f in cls.fields:
            if f.required and not (config.get(f.name) if not f.secret else secrets.get(f.name)) and f.default is None:
                raise ValueError(f"Bitte „{f.label}“ ausfüllen.")
            if f.default is not None and not f.secret and not config.get(f.name):
                config[f.name] = f.default
        cls.validate(config)
        return self.db.execute(
            "INSERT INTO connections(type, name, config, secrets, state, status, created_at) VALUES(?, ?, ?, ?, ?, 'new', ?)",
            (type_, name or cls.label, json.dumps(config), self.security.encrypt(secrets), self.security.encrypt({}), utcnow()),
        ).lastrowid

    def update(self, connection_id: int, name: Optional[str], values: dict, auto_sync: Optional[bool] = None) -> None:
        row = self._row(connection_id)
        cls = self.connector_class(row["type"])
        config = json.loads(row["config"] or "{}")
        secrets = self.security.decrypt(row["secrets"], {})
        new_config, new_secrets = self._split(cls, values)
        retargeted = [f for f in cls.secret_bound_fields if f in new_config and new_config[f] != config.get(f)]
        if retargeted and not any(new_secrets.values()):
            # Otherwise a changed server or user would receive the stored password.
            raise ValueError("Wenn du Server, Anbieter, Benutzer oder Nummer änderst, gib bitte auch Passwort bzw. PIN neu ein.")
        config.update(new_config)
        cls.validate(config)
        if retargeted:
            secrets = {}
        secrets.update({k: v for k, v in new_secrets.items() if v})  # empty secret field = keep the old one
        settings_changed = bool(new_config) or any(new_secrets.values())
        self.db.execute(
            """UPDATE connections SET name=COALESCE(?, name), config=?, secrets=?, auto_sync=COALESCE(?, auto_sync),
               status=CASE WHEN ? AND status IN ('error', 'needs_login') THEN 'new' ELSE status END WHERE id=?""",
            (name, json.dumps(config), self.security.encrypt(secrets), None if auto_sync is None else int(auto_sync),
             int(settings_changed), connection_id),
        )

    def delete(self, connection_id: int, delete_data: bool) -> None:
        with self.db.transaction():
            if delete_data:
                self.db.execute("DELETE FROM accounts WHERE connection_id=?", (connection_id,))
            else:
                self.db.execute("UPDATE accounts SET connection_id=NULL WHERE connection_id=?", (connection_id,))
            self.db.execute("DELETE FROM connections WHERE id=?", (connection_id,))
        refresh(self.db, full=True)

    def _row(self, connection_id: int) -> dict:
        row = self.db.one("SELECT * FROM connections WHERE id=?", (connection_id,))
        if row is None:
            raise ValueError("Verbindung nicht gefunden.")
        return row

    def _state(self, connection_id: int) -> dict:
        return self.security.decrypt(self._row(connection_id)["state"], {}) or {}

    def _context(self, connection_id: int, job: Job) -> SyncContext:
        row = self._row(connection_id)
        return SyncContext(
            db=self.db, connection=row, config=json.loads(row["config"] or "{}"),
            secrets=self.security.decrypt(row["secrets"], {}) or {}, state=self.security.decrypt(row["state"], {}) or {}, job=job,
        )

    def _save_state(self, connection_id: int, state: dict) -> None:
        self.db.execute("UPDATE connections SET state=? WHERE id=?", (self.security.encrypt(state), connection_id))

    # -- PSD2 authorisation ------------------------------------------------------------------

    def start_authorization(self, connection_id: int) -> str:
        ctx = self._context(connection_id, Job("auth", interactive=True))
        connector = self.connector_class(ctx.connection["type"])(ctx)
        try:
            url = connector.start_authorization()
        except (ValueError, NeedsUser):
            raise
        except Exception as exc:
            raise ValueError(friendly_error(exc)) from exc
        self._save_state(connection_id, ctx.state)
        return url

    def complete_authorization(self, code_or_url: str, connection_id: Optional[int] = None, state_token: Optional[str] = None) -> dict:
        if connection_id is None:
            for row in self.db.all("SELECT id FROM connections WHERE type='enablebanking'"):
                if self._state(row["id"]).get("auth_state") == state_token:
                    connection_id = row["id"]
                    break
        if connection_id is None:
            raise ValueError("Zu dieser Freigabe gibt es keine offene Verbindung.")
        ctx = self._context(connection_id, Job("auth", interactive=True))
        connector = self.connector_class(ctx.connection["type"])(ctx)
        try:
            result = connector.complete_authorization(code_or_url)
        except (ValueError, NeedsUser):
            raise
        except Exception as exc:
            raise ValueError(friendly_error(exc)) from exc
        self._save_state(connection_id, ctx.state)
        self.db.execute("UPDATE connections SET status='authorized', last_error=NULL WHERE id=?", (connection_id,))
        result["connection_id"] = connection_id
        return result

    # -- syncing -----------------------------------------------------------------------------

    def start_sync(self, connection_id: int, interactive: bool = True) -> Job:
        running = self.jobs.running_for(connection_id)
        if running:
            return running
        row = self._row(connection_id)
        return self.jobs.start(f"{row['name']} aktualisieren", lambda job: self._run(connection_id, job),
                               interactive=interactive, connection_id=connection_id)

    def _run(self, connection_id: int, job: Job) -> dict:
        started = utcnow()
        log_id = self.db.execute("INSERT INTO sync_log(connection_id, started_at, status) VALUES(?, ?, 'running')", (connection_id, started)).lastrowid
        ctx = self._context(connection_id, job)
        connector = self.connector_class(ctx.connection["type"])(ctx)
        try:
            with self._run_lock:
                stats = connector.sync()
                self._save_state(connection_id, ctx.state)
                job.say("Werte aus …")
                stats["auswertung"] = refresh(self.db)
        except NeedsUser as exc:
            self._save_state(connection_id, ctx.state)
            self.db.execute("UPDATE connections SET status='needs_login', last_error=? WHERE id=?", (str(exc), connection_id))
            self.db.execute("UPDATE sync_log SET finished_at=?, status='needs_user', message=? WHERE id=?", (utcnow(), str(exc), log_id))
            raise
        except Exception as exc:
            self._save_state(connection_id, ctx.state)
            message = friendly_error(exc)
            self.db.execute("UPDATE connections SET status='error', last_error=? WHERE id=?", (message[:500], connection_id))
            self.db.execute("UPDATE sync_log SET finished_at=?, status='error', message=? WHERE id=?", (utcnow(), str(exc)[:500], log_id))
            if message != str(exc):
                raise RuntimeError(message) from exc
            raise
        self.db.execute("UPDATE connections SET status='ok', last_error=NULL, last_sync_at=? WHERE id=?", (utcnow(), connection_id))
        self.db.execute("UPDATE sync_log SET finished_at=?, status='ok', stats=? WHERE id=?", (utcnow(), json.dumps(stats, default=str), log_id))
        return stats

    # -- scheduler ---------------------------------------------------------------------------

    def due(self) -> list[int]:
        out = []
        now = datetime.now(timezone.utc)
        hours_override = self.db.get_setting("sync_hours")
        for row in self.db.all("SELECT id, type, status, last_sync_at, auto_sync FROM connections WHERE auto_sync=1"):
            cls = CONNECTORS.get(row["type"])
            if cls is None or cls.auto_hours is None or row["status"] in ("needs_login", "new"):
                continue
            hours = float(hours_override or cls.auto_hours)
            if row["status"] == "error":
                hours = max(hours, 12)
            last = row["last_sync_at"]
            if not last or datetime.fromisoformat(last.replace("Z", "+00:00")) < now - timedelta(hours=hours):
                out.append(row["id"])
        return out

    def tick(self) -> None:
        try:
            wallet.import_file(self.db, self.data_dir)
        except Exception:
            log.exception("Apple-Pay-Datei konnte nicht gelesen werden")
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
            push.notify_insights(self.db)
            push.weekend_note(self.db)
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
