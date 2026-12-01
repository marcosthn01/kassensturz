"""HTTP API and static web app."""

from __future__ import annotations

import csv
import hmac
import io
import ipaddress
import logging
import os
import shutil
import json
import re
import secrets
import sqlite3
import tempfile
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.background import BackgroundTask
import anyio
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from .. import security_migration
from ..config import WEB_DIR, Config
from ..connectors import wallet
from ..connectors.csv_import import parse_csv
from ..connectors.enablebanking import EBError
from ..db import Database, utcnow
from ..demo import load_demo, remove_demo
from ..engine import analysis, budgets, categorize, recurring, wealth
from ..engine.forecast import build_forecast, current_period, emergency_fund
from ..engine.importer import ensure_account, set_balance, upsert_transactions
from ..engine.insights import list_insights, refresh_insights
from ..engine.pipeline import refresh
from ..engine.taxonomy import Categories, seed_categories
from ..engine.text import format_date_de, normalize_iban, parse_amount, parse_date
from ..jobs import JobManager, NeedsUser
from ..net import NetError
from ..security import AuthError, Security, VaultLocked
from ..sync import CONNECTORS, CallbackError, RenewalNotAllowed, SyncService, eb_redirect_url

log = logging.getLogger("kassensturz.api")

COOKIE = "ks_session"
PUBLIC_PREFIXES = ("/api/auth/", "/api/hooks/", "/api/eb/callback", "/api/health")
HOSTNAME_SUFFIXES = (".local", ".lan", ".home", ".fritz.box", ".ts.net", ".internal", ".home.arpa")
# Request bodies are capped before they are read (security-model §3.16).
MAX_AUTH_BODY = 4096
MAX_JSON_BODY = 256 * 1024
MAX_WALLET_BODY = 20 * 1024
MAX_CSV_BODY = 20 * 1024 * 1024 + 64 * 1024  # the file plus its multipart envelope
# Answered even in blocked mode: the CLI's liveness check and the reason for the phone's screen.
UNBLOCKED_PATHS = ("/api/health", "/api/auth/state")
BLOCKED_TEXTS = {
    "migration": "Kassensturz wird gerade auf die Nur-Lesen-Version umgestellt. Am Mac im Terminal: kassensturz setup",
}
CALLBACK_REFUSED = {
    "access_denied": "Du hast die Freigabe bei der Bank abgelehnt oder abgebrochen. Es wurde nichts verändert.",
}
CALLBACK_REFUSED_DEFAULT = "Die Bank hat die Freigabe nicht erteilt. Es wurde nichts verändert."
REVOKE_LOCKED = ("Zum Beenden der Freigabe braucht Kassensturz dein Passwort. Melde dich an, oder lösch die Application "
                 "im Enable-Banking-Kontrollzentrum.")
REVOKE_FAILED = " Du kannst die Freigabe auch beenden, indem du die Application im Enable-Banking-Kontrollzentrum löschst."
ONLY_NAME_AND_AUTO_SYNC = ("Hier lassen sich nur der Name und „Automatisch abrufen“ ändern. Den Bankzugang richtest du "
                           "am Mac ein: kassensturz bank")


def body_limit(path: str) -> int:
    if path.startswith("/api/auth/"):
        return MAX_AUTH_BODY
    if path.startswith("/api/hooks/"):
        return MAX_WALLET_BODY
    if path == "/api/import/csv":
        return MAX_CSV_BODY
    return MAX_JSON_BODY


class BodyLimit:
    """Refuses a request body over its cap before the app reads it (Content-Length first, then the stream)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = body_limit(scope.get("path", ""))
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = -1
                if declared < 0 or declared > limit:
                    await self._refuse(scope, receive, send)
                    return
        chunks, total = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            total += len(body)
            if total > limit:
                await self._refuse(scope, receive, send)
                return
            chunks.append(body)
            if not message.get("more_body", False):
                break
        data, replayed = b"".join(chunks), False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": data, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(scope, receive, send):
        await JSONResponse({"detail": "Die Anfrage ist zu groß."}, status_code=413)(scope, receive, send)


class WebFiles(StaticFiles):
    """The web app's files. Unknown /api/ paths get a JSON 404 instead of a static-file answer."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").startswith("/api/"):
            await JSONResponse({"detail": "Nicht gefunden."}, status_code=404)(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def host_allowed(host_header: str, extra: set[str]) -> bool:
    """Only answer requests addressed to this computer (protects against DNS rebinding)."""
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    if not host or host in ("localhost", "testserver") or host in extra:
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_loopback or address.is_private or address in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return host.endswith(HOSTNAME_SUFFIXES) or "." not in host


def safe_cell(value: Any) -> str:
    """CSV cell that Excel will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


class AppState:
    def __init__(self, config: Config, db: Database):
        self.config = config
        self.db = db
        self.mac_mode = getattr(config, "mode", None) == "mac"
        self.migrated = False
        # No key file (security-model §3.10): `.vaultkey` is never read or written; the migration deletes it.
        self.security = Security(db)
        self.jobs = JobManager()
        self.sync = SyncService(db, self.security, self.jobs, config.data_dir, blocked=self.blocked_reason)

    def blocked_reason(self) -> Optional[str]:
        """Why the server serves no data right now, or None. (Blocked mode, security-model §4.7.)"""
        if not self.migrated:
            if security_migration.pending(self.db, mac_mode=self.mac_mode):
                return "migration"
            self.migrated = True  # the switch cannot be undone while the server runs
        return None


def create_app(config: Config, *, db: Optional[Database] = None, scheduler: bool = True) -> FastAPI:
    database = db or Database(config.db_path)
    seed_categories(database)
    state = AppState(config, database)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if scheduler:
            state.sync.start_scheduler()
        yield
        state.sync.stop()

    app = FastAPI(title="Kassensturz", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ks = state

    @app.exception_handler(ValueError)
    async def value_error(_request: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(VaultLocked)
    async def vault_locked(_request: Request, exc: VaultLocked):
        return JSONResponse({"detail": str(exc), "locked": True}, status_code=423)

    @app.exception_handler(AuthError)
    async def auth_error(_request: Request, exc: AuthError):
        return JSONResponse({"detail": str(exc)}, status_code=401)

    @app.exception_handler(NetError)
    async def net_error(_request: Request, exc: NetError):
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(RenewalNotAllowed)
    async def renewal_not_allowed(_request: Request, exc: RenewalNotAllowed):
        return JSONResponse({"detail": str(exc), "renewal_allowed": False}, status_code=409)

    @app.exception_handler(NeedsUser)
    async def needs_user(_request: Request, exc: NeedsUser):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    # Added before the guard, so it runs inside it: the guard's checks and headers come first.
    app.add_middleware(BodyLimit)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if not host_allowed(request.headers.get("host", ""), allowed_hosts):
            return JSONResponse({"detail": "Unbekannte Adresse."}, status_code=400)
        if path.startswith("/api/"):
            # Every changing request needs the custom header, which other websites cannot send.
            if request.method not in ("GET", "HEAD") and not path.startswith("/api/hooks/") and request.headers.get("x-kassensturz") != "1":
                return JSONResponse({"detail": "Ungültige Anfrage."}, status_code=403)
            if path not in UNBLOCKED_PATHS:
                reason = state.blocked_reason()
                if reason:
                    return JSONResponse({"blocked": reason, "detail": BLOCKED_TEXTS.get(reason, "")}, status_code=503,
                                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
            if not path.startswith(PUBLIC_PREFIXES) and not state.security.check_session(request.cookies.get(COOKIE)):
                return JSONResponse({"detail": "Bitte anmelden.", "login": True}, status_code=401)
        response = await call_next(request)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    db = database
    allowed_hosts = {h.strip().lower() for h in os.environ.get("KASSENSTURZ_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # set by Render for the service's own address
        allowed_hosts.add(os.environ["RENDER_EXTERNAL_HOSTNAME"].strip().lower())
    if config.host not in ("0.0.0.0", "127.0.0.1", "::"):
        allowed_hosts.add(config.host.lower())

    def body_of(data: Any) -> dict:
        return data if isinstance(data, dict) else {}

    async def json_object(request: Request) -> dict:
        """The request's JSON object; anything else is a 400 with a fixed text."""
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            raise HTTPException(400, "Ungültige Daten.") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "Ungültige Daten.")
        return data

    def client_of(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    async def small_json(request: Request) -> dict:
        if "application/json" not in request.headers.get("content-type", ""):
            raise HTTPException(415, "Bitte als JSON senden.")
        raw_body = await request.body()
        if len(raw_body) > MAX_AUTH_BODY:
            raise HTTPException(413, "Zu groß.")
        try:
            return body_of(json.loads(raw_body or b"{}"))
        except ValueError:
            raise HTTPException(400, "Ungültige Daten.") from None

    # Password checks run one after another (128 MB each); waiting requests queue here, not in worker threads.
    hash_limiter = anyio.CapacityLimiter(1)

    async def hashing(fn, *args):
        if hash_limiter.statistics().tasks_waiting >= 8:
            raise HTTPException(429, "Gerade kommen sehr viele Anmeldeversuche an. Bitte versuche es gleich noch einmal.")
        return await anyio.to_thread.run_sync(lambda: fn(*args), limiter=hash_limiter)

    def is_https(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"

    def set_cookie(response: Response, token: str, request: Request) -> None:
        response.set_cookie(COOKIE, token, max_age=90 * 24 * 3600, httponly=True, samesite="lax",
                            secure=is_https(request), path="/")

    # -- auth --------------------------------------------------------------------------------

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/auth/state")
    def auth_state(request: Request):
        blocked = state.blocked_reason()
        return {
            "setup": state.security.is_set_up(),
            "logged_in": False if blocked else state.security.check_session(request.cookies.get(COOKIE)),
            "unlocked": state.security.unlocked,
            "blocked": blocked,
            "test_instance": state.config.test_instance,
        }

    @app.post("/api/auth/setup")
    async def auth_setup(request: Request, response: Response):
        data = await small_json(request)
        token = await hashing(state.security.set_up, str(data.get("password") or ""))
        set_cookie(response, token, request)
        return {"ok": True}

    @app.post("/api/auth/login")
    async def auth_login(request: Request, response: Response):
        data = await small_json(request)
        token = await hashing(state.security.login, str(data.get("password") or ""), client_of(request))
        set_cookie(response, token, request)
        return {"ok": True}

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response):
        state.security.logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/password")
    async def change_password(request: Request):
        data = await small_json(request)
        await hashing(state.security.change_password, str(data.get("old") or ""), str(data.get("new") or ""),
                                client_of(request), request.cookies.get(COOKIE))
        return {"ok": True}

    @app.post("/api/logout-everywhere")
    def logout_everywhere(response: Response):
        state.security.logout_everywhere()
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    # -- helpers -----------------------------------------------------------------------------

    def account_ids(raw: Optional[str]) -> Optional[list[int]]:
        if not raw:
            return None
        if raw == "shared":
            ids = [r["id"] for r in db.all("SELECT id FROM accounts WHERE shared=1 AND hidden=0")]
        elif raw == "private":
            ids = [r["id"] for r in db.all("SELECT id FROM accounts WHERE shared=0 AND hidden=0")]
        else:
            ids = [int(x) for x in raw.split(",") if x.strip().isdigit()]
        return ids or [-1]

    def accounts_payload() -> list[dict]:
        rows = db.all(
            """SELECT a.*, c.type AS connection_type, c.name AS connection_name, c.status AS connection_status
               FROM accounts a LEFT JOIN connections c ON c.id = a.connection_id ORDER BY a.sort, a.id"""
        )
        pending = {r["account_id"]: r["total"] for r in db.all(
            "SELECT account_id, SUM(amount_cents) AS total FROM transactions WHERE status='pending' GROUP BY account_id")}
        for row in rows:
            row["pending"] = pending.get(row["id"], 0)
            row["manual"] = row["connection_id"] is None
        return rows

    def category_info(cats: Categories, category_id: Optional[int]) -> dict:
        row = cats.by_id.get(category_id) if category_id else None
        group = cats.group(category_id)
        return {
            "category_id": category_id,
            "category": row["name"] if row else "Ohne Kategorie",
            "category_kind": row["kind"] if row else "expense",
            "group_key": group["key"] if group else "ohne",
            "group": group["name"] if group else "",
            "icon": group["icon"] if group else "dots",
        }

    # -- overview ----------------------------------------------------------------------------

    @app.get("/api/overview")
    def overview():
        today = date.today()
        has_data = bool(db.scalar("SELECT 1 FROM accounts LIMIT 1"))
        forecast = build_forecast(db, today) if has_data else None
        period = current_period(db, today)
        summary = analysis.summarize(db, period.start, min(today, period.end)) if has_data else None
        attention = [c for c in state.sync.list() if c["status"] in ("needs_login", "error")]
        return {
            "today": today.isoformat(),
            "has_data": has_data,
            "demo": bool(db.scalar("SELECT 1 FROM accounts WHERE demo=1 LIMIT 1")),
            "test_instance": state.config.test_instance,
            "forecast": forecast,
            "summary": summary,
            "accounts": accounts_payload(),
            "insights": list_insights(db, 8),
            "budgets": budgets.budget_status(db, today, period) if has_data else [],
            "emergency": emergency_fund(db, today) if has_data else None,
            "attention": [{"id": c["id"], "name": c["name"], "status": c["status"], "error": c["last_error"]} for c in attention],
            "unlocked": state.security.unlocked,
            "jobs": [j.as_dict() for j in state.jobs.active()],
        }

    # -- accounts ----------------------------------------------------------------------------

    @app.get("/api/accounts")
    def list_accounts():
        return accounts_payload()

    @app.post("/api/accounts")
    async def create_account(request: Request):
        data = body_of(await request.json())
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Bitte einen Namen angeben.")
        account_id = ensure_account(db, connection_id=None, external_id=f"manual:{secrets.token_hex(4)}", name=name,
                                    institution=str(data.get("institution") or "Manuell"), type=str(data.get("type") or "cash"),
                                    iban=data.get("iban"), shared=bool(data.get("shared")), holders=str(data.get("holders") or ""))
        if data.get("shared"):
            db.execute("UPDATE accounts SET shared=1, holders=? WHERE id=?", (str(data.get("holders") or ""), account_id))
        balance = parse_amount(str(data.get("balance"))) if data.get("balance") not in (None, "") else None
        set_balance(db, account_id, balance or 0, date.today().isoformat())
        return {"id": account_id}

    @app.patch("/api/accounts/{account_id}")
    async def update_account(account_id: int, request: Request):
        data = body_of(await request.json())
        allowed = {"name": str, "type": str, "include_liquid": int, "include_networth": int, "hidden": int, "shared": int, "holders": str, "sort": int}
        sets, values = [], []
        for key, cast in allowed.items():
            if key in data:
                sets.append(f"{key}=?")
                values.append(cast(data[key]))
        if sets:
            db.execute(f"UPDATE accounts SET {', '.join(sets)} WHERE id=?", (*values, account_id))
        if "balance" in data:
            account = db.one("SELECT connection_id FROM accounts WHERE id=?", (account_id,))
            if account and account["connection_id"] is None:
                set_balance(db, account_id, parse_amount(str(data["balance"])) or 0, date.today().isoformat())
        refresh(db, full=True)
        return {"ok": True}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int):
        db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        refresh(db, full=True)
        return {"ok": True}

    # -- transactions ------------------------------------------------------------------------

    @app.get("/api/transactions")
    def list_transactions(q: str = "", account: str = "", category: Optional[int] = None, start: str = "", end: str = "",
                          kind: str = "", contract: Optional[int] = None, merchant: str = "", limit: int = 100, offset: int = 0):
        cats = Categories.load(db)
        where, params = ["1=1"], []
        ids = account_ids(account)
        if ids:
            where.append(f"t.account_id IN ({','.join('?' * len(ids))})")
            params.extend(ids)
        if category:
            subtree = [category] + [r["id"] for r in cats.rows if r["parent_id"] == category]
            where.append(f"t.category_id IN ({','.join('?' * len(subtree))})")
            params.extend(subtree)
        if start:
            where.append("t.booking_date>=?")
            params.append(start)
        if end:
            where.append("t.booking_date<=?")
            params.append(end)
        if contract:
            where.append("t.contract_id=?")
            params.append(contract)
        if merchant:
            where.append("t.merchant_key=?")
            params.append(merchant)
        if kind == "income":
            where.append("t.amount_cents>0 AND t.is_transfer=0")
        elif kind == "expense":
            where.append("t.amount_cents<0 AND t.is_transfer=0")
        elif kind == "transfer":
            where.append("t.is_transfer=1")
        elif kind == "pending":
            where.append("t.status<>'booked'")
        elif kind == "excluded":
            where.append("t.excluded=1")
        elif kind == "uncategorized":
            fallback = [cats.id("sonstige_ausgaben"), cats.id("sonstige_einnahmen")]
            where.append("(t.category_id IS NULL OR t.category_id IN (?, ?))")
            params.extend(fallback)
        if q.strip():
            term = q.strip()
            amount = parse_amount(term) if re.fullmatch(r"[-+]?\d+([.,]\d{1,2})?\s*€?", term) else None
            if amount is not None:
                where.append("ABS(t.amount_cents)=?")
                params.append(abs(amount))
            else:
                like = f"%{term}%"
                where.append("(t.merchant LIKE ? OR t.counterparty LIKE ? OR t.purpose LIKE ? OR t.note LIKE ? OR t.tags LIKE ?)")
                params.extend([like] * 5)
        sql_where = " AND ".join(where)
        total = db.one(f"SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN t.excluded=0 AND t.is_transfer=0 THEN t.amount_cents END), 0) AS s FROM transactions t WHERE {sql_where}", params)
        rows = db.all(
            f"""SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.currency, t.counterparty, t.purpose, t.merchant,
                       t.merchant_key, t.category_id, t.category_src, t.is_transfer, t.excluded, t.status, t.note, t.tags,
                       t.contract_id, t.source, a.name AS account_name, a.shared AS account_shared,
                       (SELECT COUNT(*) FROM emails e WHERE e.tx_id=t.id) AS emails
                FROM transactions t JOIN accounts a ON a.id=t.account_id
                WHERE {sql_where} ORDER BY t.booking_date DESC, t.id DESC LIMIT ? OFFSET ?""",
            (*params, max(1, min(limit, 500)), max(0, offset)),
        )
        for row in rows:
            row.update(category_info(cats, row["category_id"]))
        return {"items": rows, "total": total["n"], "sum": total["s"]}

    @app.get("/api/transactions/{tx_id}")
    def get_transaction(tx_id: int):
        cats = Categories.load(db)
        tx = db.one("SELECT t.*, a.name AS account_name, a.shared AS account_shared FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        tx.pop("raw", None)
        tx.update(category_info(cats, tx["category_id"]))
        tx["emails"] = db.all("SELECT id, date, sender_name, sender_addr, subject, snippet, amounts, kind FROM emails WHERE tx_id=?", (tx_id,))
        tx["wallet"] = db.one("SELECT ts, merchant, card FROM wallet_events WHERE tx_id=? OR pending_tx_id=?", (tx_id, tx_id))
        tx["contract"] = db.one("SELECT id, name, user_name, interval FROM contracts WHERE id=?", (tx["contract_id"],)) if tx["contract_id"] else None
        tx["peer"] = db.one("SELECT t.id, a.name AS account_name FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=?", (tx["transfer_peer_id"],)) if tx["transfer_peer_id"] else None
        tx["similar"] = db.all(
            "SELECT id, booking_date, amount_cents FROM transactions WHERE merchant_key=? AND id<>? ORDER BY booking_date DESC LIMIT 8",
            (tx["merchant_key"], tx_id),
        ) if tx["merchant_key"] else []
        tx["similar_count"] = db.scalar("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND id<>?", (tx["merchant_key"], tx_id)) if tx["merchant_key"] else 0
        return tx

    @app.patch("/api/transactions/{tx_id}")
    async def update_transaction(tx_id: int, request: Request):
        data = body_of(await request.json())
        tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        changed_others = 0
        now = utcnow()
        if "note" in data or "tags" in data or "excluded" in data:
            db.execute(
                "UPDATE transactions SET note=?, tags=?, excluded=?, updated_at=? WHERE id=?",
                (str(data.get("note", tx["note"]))[:500], str(data.get("tags", tx["tags"]))[:200],
                 int(bool(data.get("excluded", tx["excluded"]))), now, tx_id),
            )
        if "merchant" in data:
            db.execute("UPDATE transactions SET merchant_override=?, merchant_key=NULL, updated_at=? WHERE id=?",
                       ((str(data["merchant"]).strip() or None), now, tx_id))
        if "transfer" in data:
            cats = Categories.load(db)
            if data["transfer"]:
                db.execute("UPDATE transactions SET is_transfer=1, category_id=?, category_src='user', updated_at=? WHERE id=?",
                           (cats.id("umbuchung"), now, tx_id))
            else:
                db.execute("UPDATE transactions SET is_transfer=0, transfer_peer_id=NULL, transfer_account_id=NULL, category_src=NULL, merchant_key=NULL, updated_at=? WHERE id=?",
                           (now, tx_id))
        if data.get("category_id"):
            category_id = int(data["category_id"])
            if category_id not in Categories.load(db).by_id:
                raise ValueError("Unbekannte Kategorie.")
            db.execute("UPDATE transactions SET category_id=?, category_src='user', updated_at=? WHERE id=?", (category_id, now, tx_id))
            if data.get("learn"):
                tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
                changed_others = categorize.learn_from_correction(db, tx, category_id)
        refresh(db)
        return {"ok": True, "changed_others": changed_others}

    @app.post("/api/transactions")
    async def create_transaction(request: Request):
        data = body_of(await request.json())
        account_id = int(data.get("account_id") or 0)
        if not db.scalar("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
            raise ValueError("Bitte ein Konto wählen.")
        cents = parse_amount(str(data.get("amount") or ""))
        day = parse_date(str(data.get("date") or date.today().isoformat()))
        if not cents or not day:
            raise ValueError("Bitte Betrag und Datum angeben.")
        if data.get("direction", "out") == "out":
            cents = -abs(cents)
        tx = {"uid": secrets.token_hex(8), "booking_date": day, "amount_cents": cents,
              "counterparty": str(data.get("counterparty") or ""), "purpose": str(data.get("purpose") or "")}
        upsert_transactions(db, account_id, [tx], "manual", replace_pending=False)
        new_id = db.scalar("SELECT id FROM transactions WHERE account_id=? AND uid=?", (account_id, f"manual:{tx['uid']}"))
        if data.get("category_id"):
            db.execute("UPDATE transactions SET category_id=?, category_src='user' WHERE id=?", (int(data["category_id"]), new_id))
        account = db.one("SELECT connection_id, balance_cents FROM accounts WHERE id=?", (account_id,))
        if account and account["connection_id"] is None:
            set_balance(db, account_id, (account["balance_cents"] or 0) + cents, date.today().isoformat())
        refresh(db)
        return {"id": new_id}

    @app.delete("/api/transactions/{tx_id}")
    def delete_transaction(tx_id: int):
        tx = db.one("SELECT t.*, a.connection_id FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        if tx["source"] not in ("manual", "wallet", "csv"):
            raise ValueError("Bankbuchungen lassen sich nicht löschen, nur aus der Auswertung ausschließen.")
        db.execute("DELETE FROM transactions WHERE id=?", (tx_id,))
        db.execute("UPDATE wallet_events SET pending_tx_id=NULL WHERE pending_tx_id=?", (tx_id,))
        if tx["source"] == "manual" and tx["connection_id"] is None:
            balance = db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (tx["account_id"],)) or 0
            set_balance(db, tx["account_id"], balance - tx["amount_cents"], date.today().isoformat())
        refresh(db)
        return {"ok": True}

    # -- analysis ----------------------------------------------------------------------------

    @app.get("/api/analysis/month")
    def analysis_month(month: str = "", accounts: str = ""):
        month = month or date.today().strftime("%Y-%m")
        report = analysis.month_report(db, month, account_ids(accounts))
        first = analysis.first_booking(db)
        report["first_month"] = first.strftime("%Y-%m") if first else month
        return report

    @app.get("/api/analysis/trend")
    def analysis_trend(months: int = 12, accounts: str = "", end: str = ""):
        return analysis.trend(db, end or date.today().strftime("%Y-%m"), max(1, min(months, 36)), account_ids(accounts))

    @app.get("/api/analysis/category/{category_id}")
    def analysis_category(category_id: int, months: int = 12, accounts: str = "", end: str = ""):
        report = analysis.category_report(db, category_id, end or date.today().strftime("%Y-%m"), max(1, min(months, 36)), account_ids(accounts))
        cats = Categories.load(db)
        for row in report["bookings"]:
            row.update(category_info(cats, row["category_id"]))
        return report

    # -- contracts ---------------------------------------------------------------------------

    def contract_payload(row: dict, cats: Categories, accounts: dict) -> dict:
        c = recurring.effective(row)
        interval = recurring.BY_KEY.get(c["interval"])
        c.update(category_info(cats, c["category_id"]))
        c["interval_label"] = interval.label if interval else c["interval"]
        c["yearly"] = recurring.yearly_cost(c)
        c["monthly"] = recurring.monthly_cost(c)
        c["price_history"] = json.loads(c["price_history"] or "[]")
        account = accounts.get(c["account_id"])
        c["account_name"] = account["name"] if account else None
        c["account_shared"] = bool(account and account["shared"])
        return c

    @app.get("/api/contracts")
    def list_contracts():
        cats = Categories.load(db)
        accounts = {a["id"]: a for a in db.all("SELECT id, name, shared FROM accounts")}
        items = [contract_payload(r, cats, accounts) for r in db.all("SELECT * FROM contracts ORDER BY direction, ABS(amount_cents) DESC")]
        active = [c for c in items if c["user_state"] not in ("ignored", "cancelled") and c["status"] != "ended"]
        return {
            "items": items,
            # Savings plans and standing transfers to savings are not costs: they are listed separately.
            "monthly_out": sum(c["monthly"] for c in active if c["direction"] == "out" and c["category_kind"] != "neutral"),
            "yearly_out": sum(c["yearly"] for c in active if c["direction"] == "out" and c["category_kind"] != "neutral"),
            "monthly_savings": sum(c["monthly"] for c in active if c["direction"] == "out" and c["category_kind"] == "neutral"),
            "monthly_in": sum(c["monthly"] for c in active if c["direction"] == "in"),
            "subscriptions_yearly": sum(c["yearly"] for c in active if c["direction"] == "out" and c["group_key"] == "freizeit"),
        }

    @app.get("/api/contracts/{contract_id}")
    def get_contract(contract_id: int):
        row = db.one("SELECT * FROM contracts WHERE id=?", (contract_id,))
        if row is None:
            raise HTTPException(404, "Vertrag nicht gefunden.")
        cats = Categories.load(db)
        accounts = {a["id"]: a for a in db.all("SELECT id, name, shared FROM accounts")}
        c = contract_payload(row, cats, accounts)
        c["bookings"] = db.all("SELECT id, booking_date, amount_cents, purpose FROM transactions WHERE contract_id=? ORDER BY booking_date DESC", (contract_id,))
        c["upcoming"] = [d.isoformat() for d in recurring.occurrences(row, date.today(), date.today() + timedelta(days=370), date.today())][:6]
        return c

    @app.patch("/api/contracts/{contract_id}")
    async def update_contract(contract_id: int, request: Request):
        data = body_of(await request.json())
        fields = {"user_state": str, "user_name": str, "user_category_id": int, "cancel_notice_days": int, "term_end": str, "note": str}
        sets, values = [], []
        for key, cast in fields.items():
            if key in data:
                value = data[key]
                sets.append(f"{key}=?")
                if value in (None, ""):
                    # Text columns that must not be NULL keep an empty string; the others become NULL.
                    values.append("" if key in ("user_state", "note") else None)
                else:
                    values.append(cast(value))
        if "user_state" in data and data["user_state"] not in ("", "confirmed", "ignored", "cancelled"):
            raise ValueError("Unbekannter Status.")
        if sets:
            db.execute(f"UPDATE contracts SET {', '.join(sets)}, updated_at=? WHERE id=?", (*values, utcnow(), contract_id))
        refresh_insights(db)
        return {"ok": True}

    @app.post("/api/contracts")
    async def create_contract(request: Request):
        data = body_of(await request.json())
        cents = parse_amount(str(data.get("amount") or ""))
        interval = str(data.get("interval") or "monthly")
        next_date = parse_date(str(data.get("next_date") or ""))
        if not cents or interval not in recurring.BY_KEY or not next_date or not str(data.get("name") or "").strip():
            raise ValueError("Bitte Name, Betrag, Rhythmus und nächstes Datum angeben.")
        direction = "in" if data.get("direction") == "in" else "out"
        amount = abs(cents) if direction == "in" else -abs(cents)
        now = utcnow()
        new_id = db.execute(
            """INSERT INTO contracts(key, name, direction, interval, amount_cents, next_date, last_date, status, category_id,
                                     account_id, manual, occurrences, created_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, NULL, 'active', ?, ?, 1, 0, ?, ?)""",
            (f"manual:{secrets.token_hex(6)}", str(data["name"]).strip(), direction, interval, amount, next_date,
             data.get("category_id") or None, data.get("account_id") or None, now, now),
        ).lastrowid
        return {"id": new_id}

    @app.delete("/api/contracts/{contract_id}")
    def delete_contract(contract_id: int):
        db.execute("DELETE FROM contracts WHERE id=? AND manual=1", (contract_id,))
        return {"ok": True}

    @app.get("/api/contracts/{contract_id}/letter")
    def cancellation_letter(contract_id: int):
        row = db.one("SELECT * FROM contracts WHERE id=?", (contract_id,))
        if row is None:
            raise HTTPException(404, "Vertrag nicht gefunden.")
        c = recurring.effective(row)
        last = db.one("SELECT purpose, counterparty, mandate_ref, creditor_id FROM transactions WHERE contract_id=? ORDER BY booking_date DESC LIMIT 1", (contract_id,)) or {}
        number = None
        match = re.search(r"(?i)(kunden-?nr\.?|kundennummer|vertrags?-?nr\.?|vertragsnummer|vertrag|police|mitglieds-?nr\.?|mitgliedschaft|beitragsnr\.?|vers\.-?nr\.?|usc)\s*[:.]?\s*([A-Z0-9][A-Z0-9\-/]{3,})", last.get("purpose") or "")
        if match:
            number = match.group(2)
        owner = db.get_setting("owner_name", "") or "[Dein Name]"
        until = f" zum {format_date_de(c['term_end'])}" if c.get("term_end") else " zum nächstmöglichen Zeitpunkt"
        lines = [
            owner, "[Straße Hausnummer]", "[PLZ Ort]", "",
            last.get("counterparty") or c["name"], "[Anschrift des Anbieters]", "", f"{date.today().day}.{date.today().month}.{date.today().year}", "",
            f"Kündigung {c['name']}" + (f", Kunden-/Vertragsnummer {number}" if number else ""), "",
            "Sehr geehrte Damen und Herren,", "",
            f"hiermit kündige ich meinen Vertrag fristgerecht{until}.",
            "Bitte bestätigen Sie mir die Kündigung und das Vertragsende schriftlich.",
        ]
        if last.get("mandate_ref"):
            lines.append(f"Das SEPA-Lastschriftmandat (Mandatsreferenz {last['mandate_ref']}) widerrufe ich zum Vertragsende.")
        lines += ["Einer Nutzung meiner Daten für Werbung oder Rückgewinnung widerspreche ich.", "", "Mit freundlichen Grüßen", "", owner]
        return {"subject": f"Kündigung {c['name']}" + (f" ({number})" if number else ""), "text": "\n".join(lines)}

    # -- budgets -----------------------------------------------------------------------------

    @app.get("/api/budgets")
    def list_budgets():
        today = date.today()
        period = current_period(db, today)
        return {
            "period": {"start": period.start.isoformat(), "end": period.end.isoformat(), "mode": period.mode},
            "items": budgets.budget_status(db, today, period),
            "suggestions": budgets.suggestions(db, today),
        }

    @app.put("/api/budgets/{category_id}")
    async def put_budget(category_id: int, request: Request):
        data = body_of(await request.json())
        cents = parse_amount(str(data.get("amount") or ""))
        if not cents or cents <= 0:
            raise ValueError("Bitte einen Betrag angeben.")
        db.execute(
            """INSERT INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, ?, ?, ?)
               ON CONFLICT(category_id) DO UPDATE SET amount_cents=excluded.amount_cents, rollover=excluded.rollover""",
            (category_id, abs(cents), int(bool(data.get("rollover"))), current_period(db, date.today()).start.isoformat()),
        )
        refresh_insights(db)
        return {"ok": True}

    @app.delete("/api/budgets/{category_id}")
    def delete_budget(category_id: int):
        db.execute("DELETE FROM budgets WHERE category_id=?", (category_id,))
        refresh_insights(db)
        return {"ok": True}

    # -- wealth, insights, categories, rules -------------------------------------------------

    @app.get("/api/wealth")
    def get_wealth():
        result = wealth.networth(db)
        result["emergency"] = emergency_fund(db)
        return result

    @app.get("/api/insights")
    def get_insights():
        return list_insights(db, 100)

    @app.post("/api/insights/{insight_id}/dismiss")
    def dismiss_insight(insight_id: int):
        db.execute("UPDATE insights SET dismissed=1 WHERE id=?", (insight_id,))
        return {"ok": True}

    @app.get("/api/categories")
    def get_categories():
        rows = Categories.load(db).rows
        groups = [dict(r, children=[]) for r in rows if r["parent_id"] is None]
        by_id = {g["id"]: g for g in groups}
        for row in rows:
            if row["parent_id"] in by_id:
                by_id[row["parent_id"]]["children"].append(row)
        return groups

    @app.post("/api/categories")
    async def create_category(request: Request):
        data = body_of(await request.json())
        parent = db.one("SELECT * FROM categories WHERE id=? AND parent_id IS NULL", (int(data.get("parent_id") or 0),))
        name = str(data.get("name") or "").strip()
        if parent is None or not name:
            raise ValueError("Bitte Hauptkategorie und Namen angeben.")
        new_id = db.execute(
            "INSERT INTO categories(key, parent_id, name, kind, icon, sort, builtin) VALUES(?, ?, ?, ?, ?, ?, 0)",
            (f"custom_{secrets.token_hex(4)}", parent["id"], name[:40], parent["kind"], parent["icon"], parent["sort"] + 90),
        ).lastrowid
        return {"id": new_id}

    @app.patch("/api/categories/{category_id}")
    async def rename_category(category_id: int, request: Request):
        data = body_of(await request.json())
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Bitte einen Namen angeben.")
        db.execute("UPDATE categories SET name=? WHERE id=?", (name[:40], category_id))
        return {"ok": True}

    @app.delete("/api/categories/{category_id}")
    def delete_category(category_id: int):
        row = db.one("SELECT * FROM categories WHERE id=?", (category_id,))
        if row is None or row["builtin"]:
            raise ValueError("Eingebaute Kategorien lassen sich nicht löschen.")
        with db.transaction():
            db.execute("UPDATE transactions SET category_id=NULL, category_src=NULL, merchant_key=NULL WHERE category_id=?", (category_id,))
            db.execute("DELETE FROM categories WHERE id=?", (category_id,))
        refresh(db)
        return {"ok": True}

    @app.get("/api/rules")
    def get_rules():
        cats = Categories.load(db)
        rows = db.all("SELECT * FROM rules ORDER BY id DESC")
        for row in rows:
            row["category"] = cats.name(row["category_id"])
            row["merchant"] = db.scalar("SELECT merchant FROM transactions WHERE merchant_key=? LIMIT 1", (row["pattern"],)) if row["field"] == "merchant" else None
        return rows

    @app.post("/api/rules")
    async def create_rule(request: Request):
        data = body_of(await request.json())
        pattern = str(data.get("pattern") or "").strip()
        category_id = int(data.get("category_id") or 0)
        if not pattern or category_id not in Categories.load(db).by_id:
            raise ValueError("Bitte Suchtext und Kategorie angeben.")
        db.execute(
            "INSERT OR REPLACE INTO rules(field, op, pattern, category_id, amount_sign, source, created_at) VALUES('text', 'contains', ?, ?, ?, 'user', ?)",
            (pattern, category_id, int(data.get("amount_sign") or 0), utcnow()),
        )
        refresh(db, full=True)
        return {"ok": True}

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: int):
        db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        refresh(db, full=True)
        return {"ok": True}

    # -- connections and jobs ----------------------------------------------------------------

    @app.get("/api/connectors")
    def get_connectors():
        # Connections are created only in the Mac's Terminal (`kassensturz bank`); no form, no secret field.
        items = [{**cls.describe(), "setup": "terminal", "setup_command": "kassensturz bank"} for cls in CONNECTORS.values()]
        if state.config.test_instance:
            off = "In der Testversion im Internet aus. Verbinde deine Konten in Kassensturz auf deinem Mac."
            return [{**item, "available": off} for item in items]
        return items

    @app.get("/api/connections")
    def get_connections():
        return state.sync.list()

    def refuse_on_test_instance() -> None:
        if state.config.test_instance:
            raise HTTPException(403, "In der Testversion im Internet ist der Bankzugang aus Sicherheitsgründen aus. "
                                     "Deine echten Konten verbindest du in Kassensturz auf deinem Mac.")

    @app.patch("/api/connections/{connection_id}")
    async def update_connection(connection_id: int, request: Request):
        # Only the name and automatic syncing; a credential is never accepted over the network.
        data = await json_object(request)
        if set(data) - {"name", "auto_sync"}:
            raise HTTPException(400, ONLY_NAME_AND_AUTO_SYNC)
        state.sync.update(connection_id, data.get("name"), data.get("auto_sync"))
        return {"ok": True}

    @app.delete("/api/connections/{connection_id}")
    def delete_connection(connection_id: int, delete_data: bool = False):
        result = state.sync.delete(connection_id, delete_data)
        return {"ok": True, "bank": result["bank"]}

    @app.post("/api/connections/{connection_id}/revoke")
    def revoke_connection(connection_id: int):
        """„Freigabe beenden“: ends the consent at Enable Banking. No step-up: it only protects."""
        try:
            return {"result": state.sync.revoke(connection_id)}
        except VaultLocked:
            return JSONResponse({"result": "not_revoked", "detail": REVOKE_LOCKED}, status_code=423)
        except (EBError, NetError) as exc:
            return JSONResponse({"result": "not_revoked", "detail": str(exc) + REVOKE_FAILED}, status_code=502)

    @app.post("/api/connections/{connection_id}/sync")
    def sync_connection(connection_id: int):
        if not state.security.unlocked:
            raise VaultLocked("Bitte einmal mit deinem Passwort anmelden, damit Kassensturz die Zugangsdaten entschlüsseln kann.")
        return state.sync.start_sync(connection_id).as_dict()

    @app.post("/api/sync-all")
    def sync_all():
        if not state.security.unlocked:
            raise VaultLocked("Bitte einmal mit deinem Passwort anmelden.")
        jobs = [state.sync.start_sync(r["id"]).as_dict() for r in db.all("SELECT id FROM connections WHERE type<>'demo' ORDER BY id")]
        return {"jobs": jobs}

    @app.post("/api/connections/{connection_id}/authorize")
    def authorize_connection(connection_id: int):
        """Start the consent at the bank. 409 unless there is none or it ends within 14 days."""
        refuse_on_test_instance()
        redirect = eb_redirect_url(db, mac_mode=state.mac_mode, port=state.config.port)
        return {"url": state.sync.start_authorization(connection_id, redirect)}

    @app.get("/api/eb/callback")
    def eb_callback(request: Request):
        # Only this redirect, with a valid, unused and fresh `state`, completes a consent.
        # Every text on the page is fixed; the bank's own words are never shown.
        params = request.query_params
        token, code, error = params.get("state", ""), params.get("code", ""), params.get("error", "")
        if error:
            state.sync.cancel_authorization(token)
            return HTMLResponse(_page("Freigabe abgebrochen", _esc(CALLBACK_REFUSED.get(error, CALLBACK_REFUSED_DEFAULT))),
                                status_code=400)
        if not code or not token:
            return HTMLResponse(_page("Freigabe abgebrochen", _esc("Es kam keine Freigabe von der Bank zurück. Starte sie in "
                                                                    "Kassensturz neu.")), status_code=400)
        try:
            result = state.sync.complete_authorization(token, code)
        except (CallbackError, EBError, NetError, NeedsUser) as exc:
            return HTMLResponse(_page("Das hat nicht geklappt", _esc(str(exc))), status_code=400)
        except VaultLocked:
            return HTMLResponse(_page("Das hat nicht geklappt", _esc(str(CallbackError("locked")))), status_code=400)
        except Exception:
            log.exception("Freigabe konnte nicht abgeschlossen werden")
            return HTMLResponse(_page("Das hat nicht geklappt", _esc(str(CallbackError("failed")))), status_code=400)
        try:
            state.sync.start_sync(result["connection_id"], interactive=False)
        except Exception:
            log.exception("Abruf nach der Freigabe nicht gestartet")
        return HTMLResponse(_page("Freigabe erteilt", f"{int(result['accounts'])} Konto/Konten verbunden. Die Umsätze werden "
                                  "jetzt geladen. Du kannst dieses Fenster schließen.<br><br>"
                                  "<a href='/#/konten/verbindungen'>Zurück zu Kassensturz</a>"))

    @app.get("/api/jobs")
    def list_jobs():
        return [j.as_dict() for j in state.jobs.active()]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Vorgang nicht gefunden.")
        return job.as_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = state.jobs.get(job_id)
        if job:
            job.cancel()
        return {"ok": True}

    # -- import and export -------------------------------------------------------------------

    @app.post("/api/import/csv")
    async def import_csv(file: UploadFile = File(...), account_id: Optional[int] = Form(None)):
        data = await file.read()
        if len(data) > 20 * 1024 * 1024:
            raise ValueError("Die Datei ist zu groß.")
        parsed = parse_csv(data, file.filename or "")
        if not parsed.transactions:
            raise ValueError(" ".join(parsed.warnings) or "Keine Buchungen gefunden.")
        if account_id:
            if not db.scalar("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
                raise ValueError("Konto nicht gefunden.")
        else:
            row = None
            if parsed.iban:
                row = db.one("SELECT id FROM accounts WHERE iban=?", (normalize_iban(parsed.iban),))
            if row is None and parsed.card:
                row = db.one("SELECT id FROM accounts WHERE external_id=? OR name LIKE ?", (f"csv:{parsed.card}", f"%{parsed.card[-4:]}%"))
            if row is None and parsed.format == "traderepublic":
                row = db.one("SELECT id FROM accounts WHERE institution='Trade Republic' AND type='giro' LIMIT 1")
            if row is None:
                name = parsed.name or parsed.label
                if parsed.iban and parsed.iban[-4:] not in name:
                    name = f"{name} ··{parsed.iban[-4:]}"
                elif parsed.card and parsed.card[-4:].isdigit() and parsed.card[-4:] not in name:
                    name = f"{name} ··{parsed.card[-4:]}"
                institution = "DKB" if parsed.format.startswith("dkb") else ("Trade Republic" if parsed.format == "traderepublic" else "Import")
                if institution == "DKB" and not name.lower().startswith("dkb"):
                    name = f"DKB {name}"
                account_id = ensure_account(db, connection_id=None, external_id=f"csv:{parsed.iban or parsed.card or name}", name=name,
                                            institution=institution, type=parsed.account_type, iban=parsed.iban)
            else:
                account_id = row["id"]
        result = upsert_transactions(db, account_id, parsed.transactions, "csv")
        account = db.one("SELECT balance_date FROM accounts WHERE id=?", (account_id,))
        if parsed.balance_cents is not None and (not account["balance_date"] or (parsed.balance_date or "") >= account["balance_date"]):
            set_balance(db, account_id, parsed.balance_cents, parsed.balance_date or date.today().isoformat())
        elif account["balance_date"] is None:
            set_balance(db, account_id, sum(t["amount_cents"] for t in parsed.transactions if t.get("status", "booked") == "booked"), date.today().isoformat())
        stats = refresh(db)
        return {"format": parsed.label, "account_id": account_id, **result, "warnings": parsed.warnings,
                "contracts": stats["contracts"]["contracts"]}

    @app.get("/api/export/transactions.csv")
    def export_csv():
        cats = Categories.load(db)
        rows = db.all(
            """SELECT t.*, a.name AS account_name FROM transactions t JOIN accounts a ON a.id=t.account_id
               ORDER BY t.booking_date, t.id"""
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(["Datum", "Konto", "Händler", "Gegenpartei", "Verwendungszweck", "Hauptkategorie", "Kategorie", "Betrag",
                         "Status", "Umbuchung", "Ausgeschlossen", "Vertrag", "Notiz", "Tags"])
        contracts = {c["id"]: c["user_name"] or c["name"] for c in db.all("SELECT id, name, user_name FROM contracts")}
        for r in rows:
            group = cats.group(r["category_id"])
            writer.writerow([format_date_de(r["booking_date"]), safe_cell(r["account_name"]), safe_cell(r["merchant"]),
                             safe_cell(r["counterparty"]), safe_cell(r["purpose"]), group["name"] if group else "",
                             safe_cell(cats.name(r["category_id"])), f"{r['amount_cents'] / 100:.2f}".replace(".", ","),
                             "gebucht" if r["status"] == "booked" else "vorgemerkt",
                             "ja" if r["is_transfer"] else "", "ja" if r["excluded"] else "",
                             safe_cell(contracts.get(r["contract_id"], "")), safe_cell(r["note"]), safe_cell(r["tags"])])
        data = ("﻿" + buffer.getvalue()).encode("utf-8")
        return Response(data, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="kassensturz-{date.today().isoformat()}.csv"'})

    @app.get("/api/export/backup")
    def export_backup():
        target = Path(tempfile.mkdtemp()) / f"kassensturz-backup-{date.today().isoformat()}.sqlite"
        destination = sqlite3.connect(target)
        db.conn().backup(destination)
        destination.close()
        return FileResponse(target, filename=target.name, media_type="application/octet-stream",
                            background=BackgroundTask(shutil.rmtree, target.parent, ignore_errors=True))

    # -- settings ----------------------------------------------------------------------------

    SETTINGS = {"period_mode": "salary", "buffer_cents": 0, "owner_name": "", "partner_name": "", "emergency_months": 3,
                "sync_hours": None}

    @app.get("/api/settings")
    def get_settings():
        values = {key: db.get_setting(key, default) for key, default in SETTINGS.items()}
        values["auto_unlock"] = state.security.auto_unlock
        values["wallet_file"] = db.get_setting("wallet_file") or str(wallet.default_icloud_path())
        values["data_dir"] = str(state.config.data_dir)
        return values

    @app.patch("/api/settings")
    async def patch_settings(request: Request):
        data = body_of(await request.json())
        for key in SETTINGS:
            if key in data:
                value = data[key]
                if key == "period_mode" and not (value in ("salary", "calendar") or re.fullmatch(r"day:\d{1,2}", str(value))):
                    raise ValueError("Unbekannter Zeitraum.")
                if key in ("buffer_cents", "emergency_months"):
                    value = int(value or 0)
                if key == "sync_hours":
                    value = float(value) if value not in (None, "") else None
                db.set_setting(key, value)
        if "wallet_file" in data:
            value = str(data["wallet_file"] or "").strip()
            db.set_setting("wallet_file", str(wallet.check_wallet_path(value, state.config.data_dir)) if value else None)
        if "auto_unlock" in data:
            if data["auto_unlock"]:
                # Storing the key on disk is a security decision: confirm it with the password.
                await hashing(state.security.verify_password, str(data.get("password") or ""), client_of(request))
            state.security.set_auto_unlock(bool(data["auto_unlock"]))
        if any(k in data for k in ("owner_name", "partner_name")):
            refresh(db, full=True)
        else:
            refresh_insights(db)
        return {"ok": True}

    # -- push notifications ------------------------------------------------------------------

    @app.get("/api/push")
    def push_state():
        from .. import push

        return {"available": push.available(), "public_key": push.keys(db)["public"] if push.available() else None,
                "devices": [{"label": s.get("label", ""), "created": s.get("created"), "endpoint": s["subscription"]["endpoint"]}
                            for s in push.subscriptions(db)]}

    @app.post("/api/push/subscribe")
    async def push_subscribe(request: Request):
        from .. import push

        data = body_of(await request.json())
        return {"devices": push.subscribe(db, body_of(data.get("subscription")), str(data.get("label") or ""))}

    @app.post("/api/push/unsubscribe")
    async def push_unsubscribe(request: Request):
        from .. import push

        push.unsubscribe(db, str(body_of(await request.json()).get("endpoint") or ""))
        return {"ok": True}

    @app.post("/api/push/test")
    def push_test():
        from .. import push

        sent = push.send(db, "Kassensturz", "So sehen Mitteilungen aus. Du bekommst sie bei wichtigen Hinweisen.", "/#/start", tag="test")
        if not sent:
            raise ValueError("Die Mitteilung kam nicht an. Ist das Gerät noch angemeldet?")
        return {"sent": sent}

    # -- Apple Pay ---------------------------------------------------------------------------

    def wallet_token() -> str:
        token = db.get_setting("wallet_token")
        if not token:
            token = secrets.token_urlsafe(24)
            db.set_setting("wallet_token", token)
        return token

    @app.get("/api/wallet")
    def get_wallet():
        events = db.all("SELECT id, ts, merchant, amount_cents, card, tx_id, pending_tx_id FROM wallet_events ORDER BY ts DESC LIMIT 30")
        cards = sorted({e["card"] for e in db.all("SELECT DISTINCT card FROM wallet_events WHERE card<>''")})
        return {
            "path": f"/api/hooks/wallet/{wallet_token()}",
            "cards": cards,
            "mapping": db.get_setting("wallet_cards", {}) or {},
            "default_account": db.get_setting("wallet_default_account"),
            "events": events,
            "file": db.get_setting("wallet_file") or str(wallet.default_icloud_path()),
        }

    @app.post("/api/wallet/token")
    def new_wallet_token():
        db.set_setting("wallet_token", secrets.token_urlsafe(24))
        return {"path": f"/api/hooks/wallet/{wallet_token()}"}

    @app.patch("/api/wallet")
    async def patch_wallet(request: Request):
        data = body_of(await request.json())
        if "mapping" in data:
            db.set_setting("wallet_cards", {str(k): int(v) for k, v in body_of(data["mapping"]).items() if v})
        if "default_account" in data:
            db.set_setting("wallet_default_account", int(data["default_account"]) if data["default_account"] else None)
        if "file" in data:
            value = str(data["file"] or "").strip()
            db.set_setting("wallet_file", str(wallet.check_wallet_path(value, state.config.data_dir)) if value else None)
        return {"ok": True}

    @app.post("/api/hooks/wallet/{token}")
    async def wallet_hook(token: str, request: Request):
        expected = db.get_setting("wallet_token") or ""
        if not expected or not hmac.compare_digest(token, expected):
            return JSONResponse({"detail": "Unbekannter Link."}, status_code=404)
        raw = await request.body()
        if len(raw) > 20000:
            return JSONResponse({"detail": "Zu groß."}, status_code=413)
        result = wallet.ingest(db, raw)
        if result is None:
            return JSONResponse({"detail": "Kein Betrag erkannt."}, status_code=422)
        refresh_insights(db)
        return {"ok": True, "transaction_id": result["transaction_id"]}

    # -- demo and maintenance ----------------------------------------------------------------

    @app.post("/api/demo/load")
    def demo_load():
        if db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1"):
            raise ValueError("Beispieldaten gibt es nur, solange keine echten Konten verbunden sind.")
        return load_demo(db)

    @app.post("/api/demo/remove")
    def demo_remove():
        remove_demo(db)
        return {"ok": True}

    @app.post("/api/refresh")
    def refresh_all():
        return refresh(db, full=True)

    # -- static web app ----------------------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(WEB_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    app.mount("/", WebFiles(directory=WEB_DIR), name="web")
    return app


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)} · Kassensturz</title><style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1.25rem;
line-height:1.5;color:#1d2522;background:#f6f4ef}}h1{{font-size:1.4rem}}a{{color:#0d6b57}}@media(prefers-color-scheme:dark){{body{{background:#121614;color:#e8ece9}}a{{color:#5fd3b5}}}}</style>
</head><body><h1>{_esc(title)}</h1><p>{body}</p></body></html>"""

