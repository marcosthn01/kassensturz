"""HTTP API and static web app."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import os
import json
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from functools import partial
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.datastructures import MutableHeaders
import anyio
try:
    import python_multipart as multipart
    from python_multipart.multipart import parse_options_header
except ModuleNotFoundError:  # python-multipart before 0.0.13
    import multipart  # type: ignore[no-redef]
    from multipart.multipart import parse_options_header  # type: ignore[no-redef]

from .. import __version__ as PROGRAM_VERSION
from .static import WebBundle, WebFiles
from .. import backup as backup_module
from .. import emergency, push, security_migration, selfcheck, tailnet
from .. import keychain as keychain_module
from ..config import WEB_DIR, Config
from ..engine.wealth import tr_holdings
from ..netgate import NetGate
from ..connectors import enablebanking as eb
from ..connectors import wallet
from ..connectors.banks import bank_list
from ..connectors.csv_import import parse_csv_parts
from ..connectors.enablebanking import EBError
from ..db import Database, split_tags, utcnow
from ..demo import load_demo, remove_demo
from ..engine import analysis, budgets, categorize, goals, recurring, reports, wealth
from ..engine.forecast import (build_forecast, current_period, emergency_fund, first_offset, period_at, period_for_month,
                               period_list)
from ..engine.importer import ensure_account, set_balance, upsert_transactions
from ..engine.merchants import normalize_merchant, payment_processor
from ..engine.insights import (SECURITY_KINDS, count_insights, list_insights, mail_contract, public_insight,
                               refresh_insights, sender_domain)
from ..engine.pipeline import refresh
from ..engine.taxonomy import Categories, seed_categories
from ..engine.text import (MONTHS_SHORT_DE, account_label, add_months, alnum_key, fold, format_date_de, format_eur,
                           format_moment_de, mask_iban, mask_ibans_in_text, normalize_iban, parse_amount, parse_date,
                           search_amount, search_fold, subject_text)
from ..jobs import Job, JobManager, NeedsUser
from ..net import EB_UNREACHABLE, NetError
from ..security import (DEMO_PASSWORD, SESSION_MAX, STEP_UP_SECONDS, AuthError, PasswordPolicyError, Security,
                        SessionInfo, VaultLocked, device_label, idle_seconds, test_instance_password)
from ..sync import (CONNECTORS, LOCKED, SYNC_HOURS_TEXT, CallbackError, RenewalNotAllowed, SyncService, eb_redirect_url,
                    sync_hours_value)

log = logging.getLogger("kassensturz.api")

COOKIE = "ks_session"  # dev mode and the test instance
COOKIE_MAC = "__Host-ks_session"  # mac mode (security-model §3.7): Secure, HttpOnly, Path=/, no Domain
MAC_SAMESITE = "strict"  # "lax" if V6 shows that Strict breaks the home-screen web app
CLEAR_SITE_DATA = '"cache", "storage"'
ACTIVITY_HEADER = "x-kassensturz-activity"
# No session needed (the endpoint decides itself where it needs one: unlock, confirm).
PUBLIC_PREFIXES = ("/api/auth/", "/api/hooks/", "/api/eb/callback", "/api/health", "/api/emergency/bank")
# Never count as activity, even with the header: polling and status (security-model §3.7).
PASSIVE_PREFIXES = ("/api/jobs", "/api/auth/state", "/api/health")
# Answered for an idle-locked session: protective actions only.
LOCKED_ALLOWED = ("/api/emergency", "/api/logout-everywhere")
LOCKED_TEXT = "Kassensturz ist gesperrt. Bitte gib dein Passwort ein."
LOGIN_TEXT = "Bitte anmelden."
STEP_UP_TEXT = "Bitte bestätige das mit deinem Passwort."
SETUP_IN_TERMINAL = "Das Passwort legst du am Mac fest: Terminal → kassensturz setup"
PASSWORD_IN_TERMINAL = "Am Mac ändern: Terminal → kassensturz passwort"
TEST_INSTANCE_PASSWORD = "Die Testversion hat ein festes Passwort; es steht auf der Anmeldeseite."
AUTO_UNLOCK_IN_TERMINAL = "„Automatisch entsperren“ stellst du am Mac um: Terminal → kassensturz auto-entsperren an oder aus"
VAULT_LOCKED_PUSH = ("Mitteilungen gehen nur, solange der Tresor entsperrt ist. Melde dich einmal mit deinem Passwort an.")
SESSION_ID = re.compile(r"[0-9a-f]{16}")
HOST_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", re.ASCII)
# On every response, static files, sw.js and error pages included (security-model §3.8).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'self'")
SECURITY_HEADERS = (
    ("Content-Security-Policy", CSP),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=(), hid=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)
HSTS = "max-age=31536000"  # only over https; no includeSubDomains, no preload
HOSTNAME_SUFFIXES = (".local", ".lan", ".home", ".fritz.box", ".ts.net", ".internal", ".home.arpa")
# Request bodies are capped before they are read (security-model §3.16).
MAX_AUTH_BODY = 4096
MAX_JSON_BODY = 256 * 1024
MAX_WALLET_BODY = 20 * 1024
MAX_CSV_BODY = 20 * 1024 * 1024 + 64 * 1024  # the file plus its multipart envelope
MAX_CSV_ROWS = 50_000
MAX_CSV_FILE = 20 * 1024 * 1024
CSV_TOO_MANY_ROWS = "Die Datei hat mehr als 50.000 Buchungen. Exportiere einen kürzeren Zeitraum."
# The import form has `file` and `account_id`; a few more parts are ignored, many are refused.
MAX_IMPORT_PARTS = 8
MAX_IMPORT_FIELD = 64
TR_TARGET_REFUSED = ("Diese Datei ist ein Trade-Republic-Export. Wähl „Automatisch erkennen“ oder dein "
                     "Trade-Republic-Konto.")
FINANZGURU_MANY_ACCOUNTS = ("Diese Finanzguru-Datei enthält mehrere Konten. Wähl „Automatisch erkennen“, dann landet jede "
                            "Buchung in ihrem Konto.")
FINANZGURU_SAME_ACCOUNT = ("Zwei Konten in dieser Datei lassen sich nicht auseinanderhalten. Exportiere sie in Finanzguru "
                           "einzeln und importiere sie nacheinander.")
FINANZGURU_MAX_ACCOUNTS = 20
FINANZGURU_TOO_MANY = ("Diese Datei enthält mehr als 20 Konten. Exportiere in Finanzguru nur deine eigenen Konten.")
# A file that names its own IBAN never goes into another account (SEC4-02); {masked} is „DE…1234“, never the full IBAN.
OTHER_ACCOUNT_REFUSED = ("Diese Datei gehört zu einem anderen Konto ({masked}). Wähl „Automatisch erkennen“ oder das "
                         "passende Konto.")
TR_WHOLE_PERIOD = ("Exportiere den ganzen Zeitraum: Diese Datei reicht nicht bis zur ältesten Buchung zurück, der Kontostand "
                   "wird aus allen Buchungen berechnet.")
# Answered even in blocked mode: the CLI's liveness check and the reason for the phone's screen.
UNBLOCKED_PATHS = ("/api/health", "/api/auth/state")
BLOCKED_TEXTS = {
    "migration": "Kassensturz wird gerade auf die Nur-Lesen-Version umgestellt. Am Mac im Terminal: kassensturz setup",
    "remote_lock": ("Die Notfall-Sperre ist aktiv: Kassensturz zeigt keine Daten. Aufheben geht nur am Mac im Terminal: "
                    "kassensturz entsperren"),
    "password_change": ("Dein Kassensturz-Passwort ist zu schwach. Ändere es am Mac im Terminal: kassensturz passwort"),
}
# What still answers in each blocked mode (besides UNBLOCKED_PATHS). Prefixes.
BLOCKED_ALLOWED = {
    "remote_lock": ("/api/emergency/bank",),
    "password_change": ("/api/auth/", "/api/emergency", "/api/logout-everywhere"),
}
CALLBACK_REFUSED = {
    "access_denied": "Du hast die Freigabe bei der Bank abgelehnt oder abgebrochen. Es wurde nichts verändert.",
}
CALLBACK_REFUSED_DEFAULT = "Die Bank hat die Freigabe nicht erteilt. Es wurde nichts verändert."
CALLBACK_BACK_TO_APP = "Wechsle zurück zur Kassensturz-App auf deinem Home-Bildschirm – dort geht es von selbst weiter."
REVOKE_LOCKED = ("Zum Beenden der Freigabe braucht Kassensturz dein Passwort. Melde dich an, oder lösch die Application "
                 "im Control Panel von Enable Banking.")
REVOKE_FAILED = " Du kannst die Freigabe auch beenden, indem du die Application im Control Panel von Enable Banking löschst."
ONLY_NAME_AND_AUTO_SYNC = ("Hier lassen sich nur der Name und „Automatisch abrufen“ ändern. Den Bankzugang richtest du "
                           "am Mac ein.")
NO_PERIOD = "Kein Zeitraum mit Daten."
# POST /api/import/csv with an `account_id` of the sample household (api-contract §3.15).
DEMO_ACCOUNT_REFUSED = ("Beispielkonten nehmen keine echten Umsätze auf. Wähl „Automatisch erkennen“ oder ein "
                        "eigenes Konto.")
DEMO_NOT_ON_MAC = "Auf deinem Mac gibt es keine Beispieldaten. Sie zeigt dir die Testversion."
LEARN_UNDO_GONE = "Rückgängig geht nicht mehr."
LEARN_UNDO_KEEP = 20  # „Für alle N“ can be taken back: the last 20 learnings …
LEARN_UNDO_SECONDS = 15 * 60  # … for 15 minutes (in memory only; a restart forgets them)


class LearnUndo:
    """The undo records of „Für alle N“ (SW-09, api-contract §3.4): opaque random ids, the last 20, 15 minutes."""

    def __init__(self, keep: int = LEARN_UNDO_KEEP, seconds: float = LEARN_UNDO_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self.keep, self.seconds, self.clock = keep, seconds, clock
        self.items: dict[str, tuple[float, dict]] = {}
        self.lock = threading.Lock()

    def remember(self, record: dict) -> str:
        undo_id = secrets.token_urlsafe(16)
        with self.lock:
            self.items[undo_id] = (self.clock(), record)
            while len(self.items) > self.keep:
                self.items.pop(next(iter(self.items)))
        return undo_id

    def take(self, undo_id: str) -> Optional[dict]:
        """The record, once; None when unknown, used or older than 15 minutes."""
        with self.lock:
            found = self.items.pop(undo_id, None)
        if found is None or self.clock() - found[0] > self.seconds:
            return None
        return found[1]
# The public test copy is shared by many visitors (security-model §3.20, api-contract §3.1).
TEST_EMERGENCY_OFF = ("In der Testversion ausgeschaltet. In deinem Kassensturz am Mac beendet die Notfall-Sperre sofort "
                      "alle Anmeldungen.")
TEST_LOGOUT_EVERYWHERE_OFF = "In der Testversion ausgeschaltet. In deinem Kassensturz am Mac meldet das alle Geräte ab."
MONTH =re.compile(r"\d{4}-(0[1-9]|1[0-2])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}")
ACCOUNT_TYPES = ("giro", "credit", "cash", "savings", "depot", "other")
ACCOUNT_PATCH_KEYS = {"name", "type", "include_liquid", "include_networth", "hidden", "shared", "holders", "sort",
                      "low_balance_cents", "balance"}
TX_PATCH_KEYS = {"note", "tags", "excluded", "merchant", "transfer", "category_id", "learn"}
CONTRACT_PATCH_KEYS = {"user_state", "user_name", "user_category_id", "note", "notice_kind", "cancel_notice_days", "term_end",
                       "provider_email", "provider_address", "is_salary", "user_interval", "user_amount_cents"}
CONTRACT_AMOUNT_MAX = 1_000_000 * 100  # „Betrag korrigieren“: up to 1 Mio € per payment (SW-04)
MAX_CENTS = 100_000_000_00
SAVER_ALLOWANCES = (100000, 200000)  # Sparer-Pauschbetrag in cents: single, joint assessment
RECEIPT_SUBJECT_LIMIT = 120  # a linked receipt's subject: one labelled line of third-party text
NOTE_LIMIT = 500  # the owner's note on a booking
# GET /api/security/status `devices_note` (the pinned devices are changed only in the Mac's Terminal).
DEVICES_ONLY_ON_MAC = "Freigegebene Geräte gibt es nur in der Installation auf deinem Mac."
# One calm sentence, never a command: the „Am Mac einstellen“ sheet shows the command in its own block.
DEVICES_NOT_SET_UP = "Noch keine Geräte zugelassen."
DEVICES_NONE = "Kein Gerät zugelassen."
MAILTO_MAX_BODY = 1800
# „Buchung aufteilen“ (api-contract §3.4).
SPLIT_MIN, SPLIT_MAX = 2, 10
SPLIT_HAS_CATEGORIES = ("Diese Buchung ist aufgeteilt. Ändere die Kategorien unter „Aufteilen“ oder heb die Aufteilung "
                        "auf.")
# Free-text fields of a booking: every IBAN inside is masked before it leaves the server (security-model §3.23).
TEXT_FIELDS = ("counterparty", "merchant", "note")
PRICE_SENTENCE = ("Wegen der Preiserhöhung mache ich von meinem Sonderkündigungsrecht Gebrauch und kündige zum "
                  "frühestmöglichen Zeitpunkt, spätestens zum Inkrafttreten der neuen Preise.")

# What a failed job means for the owner (`job.error_kind`). The job's `error` is always one of these fixed
# sentences (or another fixed one), so the kind is looked up by the exact text, never parsed from it.
# `credentials`: Enable Banking refused or lacks the application's key or id (HTTP 401/403 outside a
# session); the fix is on the Mac (`kassensturz bank`), never a form in the app.
ERROR_KINDS: dict[str, str] = {}
for _code, _kind in (("missing_credentials", "credentials"), ("bad_app_id", "credentials"), ("bad_key", "credentials"),
                     ("unauthorized", "credentials"), ("bank_error", "bank_down"), ("unavailable", "bank_down"),
                     ("rate_limit", "rate_limit"), ("not_found", "consent")):
    ERROR_KINDS[eb.MESSAGES[_code]] = _kind
for _text in (eb.SESSION_GONE, eb.NO_CONSENT, eb.CONSENT_EXPIRED):
    ERROR_KINDS[_text] = "consent"
for _net_kind in ("network", "timeout", "tls"):
    ERROR_KINDS[NetError.MESSAGES[_net_kind]] = "network"
ERROR_KINDS[EB_UNREACHABLE] = "network"
ERROR_KINDS[LOCKED] = "locked"

# Explicit fields of every serializer (security-model §3.23): nothing goes out by `SELECT *`.
ACCOUNT_FIELDS = ("id", "name", "institution", "type", "currency", "balance_cents", "balance_date", "include_liquid",
                  "include_networth", "hidden", "shared", "holders", "demo", "sort", "connection_id", "low_balance_cents",
                  "created_at")
TX_LIST_FIELDS = ("id", "account_id", "booking_date", "amount_cents", "currency", "counterparty", "merchant", "merchant_key",
                  "category_id", "category_src", "is_transfer", "excluded", "status", "note", "tags", "contract_id", "source")
CONTRACT_FIELDS = ("id", "name", "merchant_key", "category_id", "account_id", "direction", "interval", "amount_cents",
                   "variable", "first_date", "last_date", "next_date", "due_day", "occurrences", "status", "is_salary",
                   "user_salary", "user_state", "user_name", "user_category_id", "cancel_notice_days", "term_end",
                   "notice_kind", "provider_email", "provider_address", "note", "manual", "cancelled_at", "created_at",
                   "updated_at", "user_interval", "user_amount_cents", "interval_auto", "amount_auto")


def error_kind(job: Job) -> Optional[str]:
    if job.status == "cancelled":
        return "cancelled"
    if job.status not in ("error", "needs_user"):
        return None
    return ERROR_KINDS.get(job.error or "", "unknown")


def job_payload(job: Job) -> dict:
    out = job.as_dict()
    out["error_kind"] = error_kind(job)
    out["attempts_left"] = None  # no read-only connector reports login attempts
    return out


def mailto_link(to: str, subject: str, body: str) -> str:
    """RFC 6068: UTF-8 percent-encoding, line breaks as %0D%0A."""
    crlf = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return f"mailto:{quote(to, safe='@')}?subject={quote(subject, safe='')}&body={quote(crlf, safe='')}"


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label}: bitte an oder aus.")
    return value


def _id(value: Any, message: str) -> int:
    """An id from a request body: an int (or digits as text). Anything else is a 400 with `message`."""
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isdigit():
        raise ValueError(message)
    number = int(str(value).strip())
    if not 0 < number < 2**62:
        raise ValueError(message)
    return number


def _optional_id(value: Any, message: str) -> Optional[int]:
    return None if value in (None, "", 0) else _id(value, message)


def _cents_or_none(value: Any, label: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_CENTS:
        raise ValueError(f"{label}: bitte einen Betrag in Cent (0 oder mehr) angeben.")
    return value


def body_limit(path: str) -> int:
    if path.startswith(("/api/auth/", "/api/emergency")):
        return MAX_AUTH_BODY  # bodies that carry a password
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


class SecurityHeaders:
    """Outermost layer: the security headers on every response, including static files, `sw.js`, the
    EB callback page and the error answers of every other layer (security-model §3.8)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        forwarded = dict(scope.get("headers") or []).get(b"x-forwarded-proto", b"")
        https = scope.get("scheme") == "https" or forwarded.strip().lower() == b"https"

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS:
                    headers[name] = value
                if https:
                    headers["Strict-Transport-Security"] = HSTS
                if path.startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
                elif "cache-control" not in headers:
                    headers["Cache-Control"] = "no-cache"  # static files: always revalidate (ETag)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class StepUpRequired(Exception):
    """A sensitive action without a password confirmation in the last 120 seconds."""


async def run_blocking(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Database, CSV and pipeline work of an `async` handler runs in a worker thread, so the event loop keeps
    answering other requests (a parallel GET /api/auth/state stays fast during an import)."""
    return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))


def read_import_form(body: bytes, content_type: str) -> tuple[bytes, Optional[int]]:
    """`file` and the optional `account_id` of the import form (api-contract §3.15) from the raw multipart body.

    Runs in the worker thread together with the import. Anything malformed (no multipart body, no `file` part with a
    file name, an `account_id` that is not a whole number, too many parts) answers 400 „Ungültige Anfrage.", as the
    form validation did before."""
    kind, params = parse_options_header(content_type or "")
    boundary = params.get(b"boundary")
    if kind != b"multipart/form-data" or not boundary:
        raise RequestValidationError([])
    parts: list[dict] = []
    header = [b"", b""]

    def part_begin() -> None:
        if len(parts) >= MAX_IMPORT_PARTS:
            raise RequestValidationError([])
        parts.append({"headers": {}, "data": bytearray()})

    def header_end() -> None:
        parts[-1]["headers"][header[0].strip().lower()] = header[1]
        header[0] = header[1] = b""

    def header_field(data: bytes, start: int, end: int) -> None:
        header[0] += data[start:end]

    def header_value(data: bytes, start: int, end: int) -> None:
        header[1] += data[start:end]

    def part_data(data: bytes, start: int, end: int) -> None:
        parts[-1]["data"] += memoryview(data)[start:end]

    callbacks = {"on_part_begin": part_begin, "on_part_data": part_data, "on_header_field": header_field,
                 "on_header_value": header_value, "on_header_end": header_end}
    try:
        parser = multipart.MultipartParser(boundary, callbacks)
        parser.write(body)
        parser.finalize()
    except ValueError:  # python-multipart's parse errors (English texts) never reach the owner
        raise RequestValidationError([]) from None
    data: Optional[bytes] = None
    account_text = ""
    for part in parts:
        _, options = parse_options_header(part["headers"].get(b"content-disposition", b""))
        name = options.get(b"name")
        if name == b"file" and b"filename" in options:
            data = bytes(part["data"])
        elif name == b"account_id" and b"filename" not in options:
            account_text = part["data"].decode("utf-8", "replace").strip()
    if data is None or len(account_text) > MAX_IMPORT_FIELD or (account_text and not re.fullmatch(r"[+-]?\d+", account_text)):
        raise RequestValidationError([])
    return data, int(account_text) if account_text else None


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


WALLET_RATE = 60  # Apple Pay hook calls per hour (security-model §3.15)
WALLET_LINK_ONCE = ("Den Link zeigt Kassensturz nur einmal, direkt nach „Link erneuern“. Kopiere ihn jetzt in den "
                    "Kurzbefehl; ein alter Link funktioniert nicht mehr.")


def wallet_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_wallet_token(db: Database) -> None:
    """Only a hash of the Apple Pay link is stored (security-model §3.15). An older version kept the
    token itself: it is hashed once and the plain value deleted, so the existing Shortcut keeps working."""
    token = db.get_setting("wallet_token")
    if token is None:
        return
    with db.transaction():
        if isinstance(token, str) and token and not db.get_setting("wallet_token_hash"):
            db.set_setting("wallet_token_hash", wallet_token_hash(token))
        db.execute("DELETE FROM settings WHERE key='wallet_token'")


def home_relative(path: Any) -> str:
    """A folder as the owner reads it, without the macOS user name (security-model §3.23)."""
    text = str(path)
    home = str(Path.home())
    if text == home or text.startswith(home + os.sep):
        return "~" + text[len(home):]
    return Path(text).name or text


class AppState:
    def __init__(self, config: Config, db: Database, checks: Any = None):
        self.config = config
        self.db = db
        self.mac_mode = getattr(config, "mode", None) == "mac"
        self.migrated = False
        # No key file (security-model §3.10): `.vaultkey` is never read or written; the migration deletes it.
        # The login keychain only in mac mode; elsewhere the vault key lives in memory only.
        self.keychain = keychain_module.default(config)
        self.security = Security(db, keychain=self.keychain)
        self.security.on_failed_logins = self._alert_failed_logins
        self.jobs = JobManager()
        self.sync = SyncService(db, self.security, self.jobs, config.data_dir, blocked=self.blocked_reason,
                                backup_dir=config.backups, test_instance=bool(config.test_instance))
        self.sync.mail_receipts = getattr(config, "mode", None) != "test-instance"
        # Self-check (security-model §4.7): in mac mode its failures put the server into blocked mode.
        self.checks = checks if checks is not None else selfcheck.SelfCheckService(
            config, db, security=self.security, sync=self.sync, keychain=self.keychain, push_send=self._push_security)
        hash_wallet_token(db)
        if config.test_instance and not self.mac_mode and not self.security.is_set_up():
            # A test copy never waits for "whoever comes first" (build-plan §1.4, security-model §3.20).
            password, demo = test_instance_password()
            self.security.set_password(password, policy=False, demo=demo)

    def blocked_reason(self) -> Optional[str]:
        """Why the server serves no data right now, or None. (Blocked mode, security-model §4.7.)"""
        if not self.migrated:
            if security_migration.pending(self.db, mac_mode=self.mac_mode):
                return "migration"
            self.migrated = True  # the switch cannot be undone while the server runs
        if self.security.remote_lock() is not None:
            return "remote_lock"
        if self.mac_mode:
            # A failed or unverifiable check of the Mac (FileVault, sandbox, serve, devices, …), or a serve
            # check older than 2 minutes (`serve_unverified`).
            reason = self.checks.blocked()
            if reason:
                return reason
            if self.security.password_change_needed():
                return "password_change"
        return None

    def blocked_text(self, reason: str) -> str:
        return BLOCKED_TEXTS.get(reason) or self.checks.explain(reason)

    def _push_security(self, kind: str) -> int:
        return push.send(self.db, kind, push.SECURITY_PAGE, vault=self.security)

    def _alert_failed_logins(self) -> None:
        """Many failed logins: a content-free push to the owner's devices, in the background."""
        threading.Thread(target=push.send, args=(self.db, "failed_logins", push.SECURITY_PAGE),
                         kwargs={"vault": self.security}, name="push-failed-logins", daemon=True).start()


def create_app(config: Config, *, db: Optional[Database] = None, scheduler: bool = True, checks: Any = None) -> FastAPI:
    """The app. ``checks`` replaces the self-check service (tests only); in mac mode the network gate
    (kassensturz/netgate.py) always runs first."""
    database = db or Database(config.db_path)
    seed_categories(database)
    state = AppState(config, database, checks)
    # On the Mac sample data never sits next to real accounts (api-contract §3.13): the first real account removes it.
    database.no_sample_data = state.mac_mode
    learn_undo = LearnUndo()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if state.mac_mode and state.security.try_auto_unlock(force=True):
            after_unlock()  # after a restart: the key from the login keychain, if auto-unlock is on
        if scheduler:
            state.checks.start()
            state.sync.start_scheduler()
        yield
        state.sync.stop()
        state.checks.stop()

    app = FastAPI(title="Kassensturz", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ks = state
    app.state.learn_undo = learn_undo
    # The security headers wrap the whole stack, so even a 500 from Starlette's error layer carries them.
    # In mac mode the network gate sits right inside them, before anything else reads the request.
    build_stack = app.build_middleware_stack
    if state.mac_mode:
        bind_path = tailnet.socket_bind_path(config.socket_file) if config.transport == "socket" else None
        app.build_middleware_stack = lambda: SecurityHeaders(NetGate(
            build_stack(), pins=lambda: tailnet.load_pins(database), transport=config.transport, socket_path=bind_path))
    else:
        app.build_middleware_stack = lambda: SecurityHeaders(build_stack())

    @app.exception_handler(ValueError)
    async def value_error(_request: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(OverflowError)
    async def overflow_error(_request: Request, _exc: OverflowError):
        # An id beyond SQLite's integers (≥ 2^63) cannot exist.
        return JSONResponse({"detail": "Nicht gefunden."}, status_code=404)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError):
        # A malformed query or form field (e.g. ?offset=abc): a fixed German text, never FastAPI's English list.
        return JSONResponse({"detail": "Ungültige Anfrage."}, status_code=400)

    @app.exception_handler(VaultLocked)
    async def vault_locked(_request: Request, exc: VaultLocked):
        return JSONResponse({"detail": str(exc), "locked": True}, status_code=423)

    @app.exception_handler(AuthError)
    async def auth_error(_request: Request, exc: AuthError):
        return JSONResponse({"detail": str(exc)}, status_code=401)

    @app.exception_handler(PasswordPolicyError)
    async def password_policy(_request: Request, exc: PasswordPolicyError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(StepUpRequired)
    async def step_up_required(_request: Request, _exc: StepUpRequired):
        return JSONResponse({"detail": STEP_UP_TEXT, "step_up": True}, status_code=403)

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception):
        # Details only in the (redacted) log, never in the answer.
        log.error("Unerwarteter Fehler bei einer Anfrage", exc_info=(type(exc), exc, exc.__traceback__))
        return JSONResponse({"detail": "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac."}, status_code=500)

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
        if not path.startswith("/api/"):
            return await call_next(request)
        # Every changing request needs the custom header (other websites cannot send it) and, when the
        # browser names one, our own origin (security-model §3.7).
        if request.method not in ("GET", "HEAD") and not path.startswith("/api/hooks/"):
            if request.headers.get("x-kassensturz") != "1" or not origin_ok(request):
                return JSONResponse({"detail": "Ungültige Anfrage."}, status_code=403)
        if path not in UNBLOCKED_PATHS:
            reason = state.blocked_reason()
            if reason and not path.startswith(BLOCKED_ALLOWED.get(reason, ())):
                return JSONResponse({"blocked": reason, "detail": state.blocked_text(reason)},
                                    status_code=423 if reason == "remote_lock" else 503)
        if not path.startswith(PUBLIC_PREFIXES):
            info = session_of(request)
            if info is None:
                return JSONResponse({"detail": LOGIN_TEXT, "login": True}, status_code=401)
            if info.locked and not path.startswith(LOCKED_ALLOWED):
                return JSONResponse({"detail": LOCKED_TEXT, "locked": True}, status_code=401)
            # Only a request the owner started moves the idle timer; polling never does.
            if request.headers.get(ACTIVITY_HEADER) == "1" and not path.startswith(PASSIVE_PREFIXES):
                state.security.touch(info)
        return await call_next(request)

    db = database
    allowed_hosts = {h.strip().lower() for h in os.environ.get("KASSENSTURZ_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # set by Render for the service's own address
        allowed_hosts.add(os.environ["RENDER_EXTERNAL_HOSTNAME"].strip().lower())
    if config.host not in ("0.0.0.0", "127.0.0.1", "::"):
        allowed_hosts.add(config.host.lower())

    def body_of(data: Any) -> dict:
        return data if isinstance(data, dict) else {}

    heavy_limiters: dict[int, anyio.CapacityLimiter] = {}

    async def heavy(fn: Callable[..., Any], *args: Any) -> Any:
        """The expensive reports (Ausgaben, Kategorie, Budgets, Rückblick) one after the other in one worker thread:
        the Ausgaben page's parallel requests then do not fight over the interpreter, and other requests stay quick."""
        loop = id(asyncio.get_running_loop())
        limiter = heavy_limiters.get(loop)
        if limiter is None:
            if len(heavy_limiters) > 8:
                heavy_limiters.clear()
            limiter = heavy_limiters[loop] = anyio.CapacityLimiter(1)
        return await anyio.to_thread.run_sync(partial(fn, *args), limiter=limiter)

    async def json_object(request: Request) -> dict:
        """The request's JSON object; anything else is a 400 with a fixed text."""
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            raise HTTPException(400, "Ungültige Daten.") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "Ungültige Daten.")
        return data

    def pinned_device(request: Request) -> Optional[dict]:
        """In mac mode: the pinned tailnet device of this request (X-Forwarded-For holds exactly one
        address and it belongs to a pinned device), else None. The network gate (B4) enforces it."""
        if not state.mac_mode:
            return None
        forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(forwarded) != 1:
            return None
        try:
            address = ipaddress.ip_address(forwarded[0])
        except ValueError:
            return None
        tailnet = db.get_setting("tailnet") or {}
        for device in (tailnet.get("devices") or []) if isinstance(tailnet, dict) else []:
            if not isinstance(device, dict) or not isinstance(device.get("stable_id"), str):
                continue
            for ip in device.get("ips") or []:
                try:
                    if ipaddress.ip_address(str(ip)) == address:
                        return device
                except ValueError:
                    continue
        return None

    def client_of(request: Request) -> str:
        """The throttle key: the pinned device (not rotatable), else the connecting address. A test copy behind its
        hosting service's proxy: the rightmost X-Forwarded-For entry that is not a proxy of its own (Render appends
        the real client on the right; the entries on the left are whatever the visitor sent)."""
        device = pinned_device(request)
        if device is not None:
            return "device:" + device["stable_id"]
        if state.config.test_instance:
            forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
            for entry in reversed(forwarded):
                if not trusted_proxy(entry):
                    return "xff:" + entry[:64]
        return request.client.host if request.client else "unknown"

    def trusted_proxy(entry: str) -> bool:
        """An address of the hosting service's own proxies (a private network, or KASSENSTURZ_TRUSTED_PROXIES)."""
        try:
            address = ipaddress.ip_address(entry.strip("[]"))
        except ValueError:
            return False
        if address.is_private or address.is_loopback:
            return True
        for item in str(state.config.trusted_proxies or "").split(","):
            item = item.strip()
            if item and item != "*":
                try:
                    if address in ipaddress.ip_network(item, strict=False):
                        return True
                except ValueError:
                    continue
        return False

    def device_name(request: Request) -> Optional[str]:
        device = pinned_device(request)
        return str(device.get("name") or "")[:60] or None if device else None

    def pinned_host() -> Optional[str]:
        tailnet = db.get_setting("tailnet") or {}
        host = str(tailnet.get("host") or "").strip().lower().rstrip(".") if isinstance(tailnet, dict) else ""
        return host if host and HOST_NAME.fullmatch(host) else None

    def _origin(text: str) -> str:
        text = text.strip().lower().rstrip("/")
        for scheme, port in (("https://", ":443"), ("http://", ":80")):
            if text.startswith(scheme) and text.endswith(port):
                text = text[: -len(port)]
        return text

    def origin_ok(request: Request) -> bool:
        """No Origin header (older clients) is fine; a present one must be exactly ours."""
        origin = request.headers.get("origin")
        if origin is None:
            return True
        if state.mac_mode:
            host = pinned_host()
            return host is not None and _origin(origin) == f"https://{host}"
        scheme = "https" if is_https(request) else request.url.scheme
        return _origin(origin) == _origin(f"{scheme}://{request.headers.get('host', '')}")

    def cookie_name() -> str:
        return COOKIE_MAC if state.mac_mode else COOKIE

    _no_session = object()

    def session_of(request: Request) -> Optional[SessionInfo]:
        """The request's session (cached for the request), with its idle-lock state."""
        cached = getattr(request.state, "ks_session", _no_session)
        if cached is not _no_session:
            return cached
        info = state.security.session(request.cookies.get(cookie_name()))
        request.state.ks_session = info
        return info

    def require_step_up(request: Request) -> SessionInfo:
        """403 {step_up: true} unless the password was confirmed in the last 120 seconds."""
        info = session_of(request)
        if info is None or not state.security.step_up_ok(info):
            raise StepUpRequired()
        return info

    def after_unlock() -> None:
        """The vault is open: make sure the push key exists (created only inside the vault)."""
        try:
            push.ensure_keys(db, state.security)
        except Exception:  # noqa: BLE001 - pushes are optional
            log.exception("Schlüssel für Mitteilungen nicht angelegt")

    def password_field(data: dict) -> str:
        value = data.get("password")
        return value if isinstance(value, str) else ""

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

    async def hashing(fn, *args, **kwargs):
        if hash_limiter.statistics().tasks_waiting >= 8:
            raise HTTPException(429, "Gerade kommen sehr viele Anmeldeversuche an. Bitte versuche es gleich noch einmal.")
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs), limiter=hash_limiter)

    def is_https(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"

    def set_cookie(response: Response, token: str, request: Request) -> None:
        if state.mac_mode:
            # __Host- prefix: Secure, Path=/, no Domain; the browser refuses it otherwise.
            response.set_cookie(COOKIE_MAC, token, max_age=SESSION_MAX, httponly=True, secure=True,
                                samesite=MAC_SAMESITE, path="/")
        else:
            response.set_cookie(COOKIE, token, max_age=SESSION_MAX, httponly=True, samesite="lax",
                                secure=is_https(request), path="/")

    def clear_cookie(response: Response) -> None:
        if state.mac_mode:
            response.delete_cookie(COOKIE_MAC, path="/", secure=True, httponly=True, samesite=MAC_SAMESITE)
        else:
            response.delete_cookie(COOKIE, path="/")

    def wiped(body: dict, status_code: int = 200) -> JSONResponse:
        """Answer that ends the session on this device: cookie gone, caches and storage wiped (§3.12)."""
        response = JSONResponse(body, status_code=status_code, headers={"Clear-Site-Data": CLEAR_SITE_DATA})
        clear_cookie(response)
        return response

    # -- auth --------------------------------------------------------------------------------

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/auth/state")
    def auth_state(request: Request):
        blocked = state.blocked_reason()
        info = None if blocked else session_of(request)
        demo = state.config.test_instance and not state.mac_mode and state.security.is_demo_password()
        return {
            "setup": state.security.is_set_up(),
            "logged_in": info is not None,
            "locked": bool(info is not None and info.locked),
            "blocked": blocked,
            "test_instance": state.config.test_instance,
            "demo_password": DEMO_PASSWORD if demo else None,
        }

    @app.post("/api/auth/setup")
    async def auth_setup(request: Request, response: Response):
        # The password is set only in the Terminal (security-model §3.6); a test copy has a fixed one.
        if state.mac_mode:
            raise HTTPException(403, SETUP_IN_TERMINAL)
        if state.config.test_instance:
            raise HTTPException(403, TEST_INSTANCE_PASSWORD)
        data = await small_json(request)
        token = await hashing(state.security.set_up, password_field(data),
                              label=device_label(request.headers.get("user-agent")), device=device_name(request))
        set_cookie(response, token, request)
        after_unlock()
        return {"ok": True}

    @app.post("/api/auth/login")
    async def auth_login(request: Request, response: Response):
        data = await small_json(request)
        previous = request.cookies.get(cookie_name())
        token = await hashing(state.security.login, password_field(data), client_of(request),
                              label=device_label(request.headers.get("user-agent")), device=device_name(request))
        if previous and previous != token:
            state.security.end_session(previous)  # the browser's old session must not linger for 30 days
        set_cookie(response, token, request)
        after_unlock()
        return {"ok": True}

    @app.post("/api/auth/unlock")
    async def auth_unlock(request: Request):
        """Idle lock → the password again. Also counts as step-up."""
        info = session_of(request)
        if info is None:
            return JSONResponse({"detail": LOGIN_TEXT, "login": True}, status_code=401)
        data = await small_json(request)
        await hashing(state.security.unlock, password_field(data), client_of(request))
        state.security.mark_auth(info)
        after_unlock()
        return {"ok": True}

    @app.post("/api/auth/confirm")
    async def auth_confirm(request: Request):
        """Step-up: the password confirms a sensitive action for the next 120 seconds."""
        info = session_of(request)
        if info is None:
            return JSONResponse({"detail": LOGIN_TEXT, "login": True}, status_code=401)
        if info.locked:
            return JSONResponse({"detail": LOCKED_TEXT, "locked": True}, status_code=401)
        data = await small_json(request)
        await hashing(state.security.unlock, password_field(data), client_of(request))
        state.security.mark_auth(info)
        after_unlock()
        return {"ok": True, "valid_seconds": STEP_UP_SECONDS}

    @app.post("/api/auth/lock")
    def auth_lock(request: Request):
        """Lock this browser's own session at once (the client's idle wipe, api-contract §1.5). Protective: no
        step-up, no body, idempotent. Only the password opens it again; other sessions are not touched."""
        info = session_of(request)
        if info is not None:
            state.security.lock_session(info)
        return {"ok": True}

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        state.security.end_session(request.cookies.get(cookie_name()))
        return wiped({"ok": True})

    @app.post("/api/logout-everywhere")
    async def logout_everywhere(request: Request):
        if state.config.test_instance:
            # The public test copy is shared by many visitors: one must never log out all the others.
            raise HTTPException(403, TEST_LOGOUT_EVERYWHERE_OFF)
        data = await json_object(request)
        rotate = data.get("rotate_wallet", True)
        if not isinstance(rotate, bool) or set(data) - {"rotate_wallet"}:
            raise HTTPException(400, "Ungültige Daten.")
        result = emergency.logout_everywhere(db, state.security, rotate_wallet=rotate)
        return wiped({"ok": True, "wallet": result["wallet"]})

    @app.post("/api/password")
    def change_password():
        # Changing the password over the network is gone (security-model §3.6, §3.7).
        raise HTTPException(403, PASSWORD_IN_TERMINAL)

    # -- sessions and Notfall-Sperre --------------------------------------------------------

    @app.get("/api/sessions")
    def list_sessions(request: Request):
        current = session_of(request)
        items = state.security.list_sessions(current)
        if state.config.test_instance:
            # The test copy: a visitor sees only his own session, never another visitor's (api-contract §3.1).
            return [item for item in items if item.get("current")]
        return items

    @app.delete("/api/sessions/{session_id}")
    def end_session(session_id: str, request: Request):
        """„Abmelden" in the session list. No step-up: it only protects."""
        if not SESSION_ID.fullmatch(session_id):
            raise HTTPException(404, "Sitzung nicht gefunden.")
        current = session_of(request)
        if state.config.test_instance and (current is None or current.id != session_id):
            raise HTTPException(404, "Sitzung nicht gefunden.")  # never another visitor's session
        if not state.security.end_session_id(session_id):
            raise HTTPException(404, "Sitzung nicht gefunden.")
        if current is not None and current.id == session_id:
            return wiped({"ok": True, "current": True})
        return {"ok": True, "current": False}

    @app.get("/api/emergency")
    def emergency_status():
        """The last Notfall-Sperre for the Sicherheit page (after `kassensturz entsperren`), or null."""
        record = emergency.state(db)
        if record is None:
            return {"last": None, "history": []}
        history = db.get_setting(emergency.LOG, []) or []
        return {"last": {"since": record.get("since"), "by": record.get("by"), "steps": record.get("steps") or {},
                         "bank_pending": bool(record.get("bank_pending")),
                         "bank_finished_at": record.get("bank_finished_at"), "lifted_at": record.get("lifted_at")},
                "history": [{"at": h.get("at"), "by": h.get("by")} for h in history if isinstance(h, dict)][-10:]}

    @app.post("/api/emergency")
    def emergency_lock():
        """Notfall-Sperre (no step-up). Every step reports its own result. Not on the public test copy: one visitor
        would lock out every other, and a Render copy cannot run `kassensturz entsperren`."""
        if state.config.test_instance:
            raise HTTPException(403, TEST_EMERGENCY_OFF)
        record = emergency.lock_everything(db, state.security, state.sync, by="app")
        return wiped({"steps": record["steps"], "bank_pending": bool(record["bank_pending"]), "since": record["since"],
                      "detail": BLOCKED_TEXTS["remote_lock"]})

    @app.post("/api/emergency/bank")
    async def emergency_bank(request: Request):
        """While the Notfall-Sperre holds and step 1 failed: the password ends the bank consent.
        The only data endpoint answered during the lock; it creates no session."""
        if state.config.test_instance:
            raise HTTPException(403, TEST_EMERGENCY_OFF)
        if not emergency.bank_pending(db):
            return JSONResponse({"detail": "Es gibt keine Bankfreigabe, die noch beendet werden muss.", "bank": None},
                                status_code=409)
        data = await small_json(request)
        result = await hashing(emergency.finish_bank, db, state.security, state.sync, password_field(data),
                               client_of(request))
        if result == "not_revoked":
            return JSONResponse({"bank": result, "detail": emergency.BANK_TEXTS["not_revoked"]}, status_code=502)
        return {"bank": result, "detail": emergency.BANK_TEXTS.get(result, "")}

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

    def global_low_balance() -> Optional[int]:
        value = db.get_setting("low_balance_cents")
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

    def account_payload(row: dict, pending: int = 0, low_balance_default: Optional[int] = None) -> dict:
        """One account with explicit fields; the IBAN only masked (security-model §3.23)."""
        out = {key: row.get(key) for key in ACCOUNT_FIELDS}
        for key in ("include_liquid", "include_networth", "hidden", "shared", "demo"):
            out[key] = int(bool(out[key]))
        # A name never carries a full IBAN (older imports named accounts after their file), at most 60 characters,
        # cut at a word boundary (RT3-01: one helper for every reader, a second line of defence after the writers).
        out["name"] = account_label(out.get("name"))
        # Kontowecker in effect: the account's own threshold, else the global one; None = off.
        own = out["low_balance_cents"]
        effective = own if own is not None else low_balance_default
        watched = bool(out["include_liquid"]) and not out["hidden"] and out["type"] in ("giro", "cash")
        out["low_balance_effective"] = effective if watched and effective else None
        out["iban"] = mask_iban(row.get("iban"))
        out["connection_type"] = row.get("connection_type")
        out["connection_name"] = row.get("connection_name")
        out["connection_status"] = row.get("connection_status")
        out["connection_last_sync_at"] = row.get("connection_last_sync_at")
        out["pending"] = pending
        out["manual"] = row.get("connection_id") is None
        return out

    def accounts_payload(where: str = "", params: tuple = ()) -> list[dict]:
        rows = db.all(
            f"""SELECT a.*, c.type AS connection_type, c.name AS connection_name, c.status AS connection_status,
                       c.last_sync_at AS connection_last_sync_at
                FROM accounts a LEFT JOIN connections c ON c.id = a.connection_id {where} ORDER BY a.sort, a.id""", params
        )
        pending = {r["account_id"]: r["total"] for r in db.all(
            "SELECT account_id, SUM(amount_cents) AS total FROM transactions WHERE status='pending' GROUP BY account_id")}
        default = global_low_balance()
        return [account_payload(row, pending.get(row["id"], 0) or 0, default) for row in rows]

    def cash_book_scope(cats: Categories) -> Optional[dict]:
        """SW-02 (api-contract §2.7): what decides whether the owner's cash book took over a withdrawal — the cash
        account per demo flag, every account and the category „Bargeldabhebung“; None when nothing can be taken over."""
        withdrawal = cats.by_key.get("abhebung")
        if withdrawal is None:
            return None
        accounts = {a["id"]: a for a in db.all("SELECT * FROM accounts")}
        cash = analysis.cash_accounts(accounts)
        return {"withdrawal": withdrawal["id"], "cash": cash, "accounts": accounts} if cash else None

    def cash_book_sql(scope: Optional[dict]) -> tuple[str, list]:
        """The same rule as SQL over a booking `t` (analysis.cash_book_for): a withdrawal (money out, no transfer) on
        another account of the same demo flag, booked on or after the cash account's first day. "0" without one."""
        if scope is None:
            return "0", []
        parts, params = [], []
        for flag, book in scope["cash"].items():
            parts.append("(t.is_transfer=0 AND t.category_id=? AND t.amount_cents<0 AND t.account_id<>? "
                         "AND t.booking_date>=? AND t.account_id IN (SELECT id FROM accounts WHERE demo=?))")
            params += [scope["withdrawal"], book["id"], str(book["created_at"] or "")[:10], flag]
        return "(" + " OR ".join(parts) + ")", params

    def cash_book_of(row: dict, scope: Optional[dict]) -> Optional[dict]:
        """The cash account that took over this booking (SW-02), or None."""
        if scope is None or row.get("is_transfer") or row.get("category_id") != scope["withdrawal"]:
            return None
        return analysis.cash_book_for(scope["cash"], scope["accounts"], row)

    def tx_payload(row: dict, cats: Categories, accounts: Optional[dict] = None, cash: Optional[dict] = None) -> dict:
        """A booking in a list. The purpose text is third-party text: it is `sender_text` ("Text des Absenders").
        Every IBAN inside a free text is masked (security-model §3.23): an IBAN never leaves the server in full.
        `cash` is the cash_book_scope() of the request (SW-02)."""
        out = {key: row.get(key) for key in TX_LIST_FIELDS}
        for key in TEXT_FIELDS:
            if isinstance(out.get(key), str):
                out[key] = mask_ibans_in_text(out[key])
        out["sender_text"] = mask_ibans_in_text(row.get("purpose") or "")
        out["tag_list"] = split_tags(row.get("tags"))
        # „Aufgeteilt“ (api-contract §2.4): the booking counts by its parts; `part_amount_cents` only in a list about
        # one category (its part there).
        out["split"] = bool(row.get("is_split", row.get("split")))
        out["part_amount_cents"] = row.get("part_amount_cents")
        if "account_name" in row:
            out["account_name"] = account_label(row["account_name"]) if row["account_name"] is not None else None
            out["account_shared"] = int(bool(row.get("account_shared")))
        elif accounts is not None:
            account = accounts.get(row.get("account_id")) or {}
            out["account_name"] = account_label(account["name"]) if account.get("name") is not None else None
            out["account_shared"] = int(bool(account.get("shared")))
        # „Zwischen deinen Konten“: the other account (SW-12), its name masked like every account name; null when the
        # booking is no transfer or the other side is unknown.
        peer_id = row.get("transfer_account_id") if row.get("is_transfer") else None
        if "transfer_account_name" in row:
            peer_name = row["transfer_account_name"]
        else:
            peer_name = ((accounts or {}).get(peer_id) or {}).get("name") if peer_id else None
        out["transfer_account_id"] = peer_id if peer_id and peer_name is not None else None
        out["transfer_account_name"] = account_label(peer_name) if out["transfer_account_id"] else None
        # A withdrawal the cash book took over counts like „Zwischen deinen Konten“: into the cash account (SW-02).
        book = cash_book_of(row, cash)
        out["cash_book"] = book is not None
        if book is not None:
            out["transfer_account_id"] = book["id"]
            out["transfer_account_name"] = account_label(book["name"])
        out["emails"] = int(row.get("emails") or 0)
        out.update(category_info(cats, row.get("category_id")))
        return out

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

    def status_kind(item: dict, now: datetime) -> str:
        """One word for the connection's state: running, setup, auth_needed, error, new or ok."""
        if item.get("job") and item["job"].get("finished_at") is None:
            return "running"
        if item["type"] == "enablebanking" and not item.get("setup_complete"):
            return "setup"
        if item["status"] == "needs_login":
            return "auth_needed"
        if item.get("needs_authorization"):
            until = eb.parse_time(item.get("valid_until"))
            if until is None or until <= now:
                return "auth_needed"
        if item["status"] == "error":
            return "error"
        if not item.get("last_sync_at"):
            return "new"
        return "ok"

    STATUS_TEXTS = {
        "setup": "Einmal am Mac einrichten.",
        "auth_needed": "Lesezugriff bei der Bank erlauben.",
        "error": "Der letzte Abruf ist fehlgeschlagen.",
    }

    def connection_list() -> list[dict]:
        """GET /api/connections: B1's status list plus `status_kind`, `error_text` and account flags."""
        now = datetime.now(timezone.utc)
        items = state.sync.list()
        flags = {a["id"]: a for a in db.all(
            "SELECT id, shared, holders, include_liquid, include_networth, hidden FROM accounts WHERE connection_id IS NOT NULL")}
        for item in items:
            if item.get("job"):
                job = state.jobs.get(item["job"]["id"])
                if job is not None:
                    item["job"] = job_payload(job)
            item["status_kind"] = status_kind(item, now)
            item["error_text"] = item.get("last_error") or STATUS_TEXTS.get(item["status_kind"])
            for account in item["accounts"]:
                extra = flags.get(account["id"]) or {}
                account["shared"] = int(bool(extra.get("shared")))
                account["holders"] = extra.get("holders") or ""
                account["include_liquid"] = int(bool(extra.get("include_liquid")))
                account["include_networth"] = int(bool(extra.get("include_networth")))
                account["hidden"] = int(bool(extra.get("hidden")))
        return items

    # -- overview ----------------------------------------------------------------------------

    UPCOMING_FIELDS = ("date", "name", "amount", "contract_id", "category_id", "category", "group_key", "icon", "is_salary")
    UPCOMING_CAP = 5
    HINTS_CAP = 2
    BUDGETS_AT_RISK_CAP = 2
    SEVERITY_RANK = {"alert": 0, "warn": 1, "good": 2, "info": 3}

    def top_hints() -> list[dict]:
        """The ≤ 2 most important Hinweise: security warnings first, then by severity, newest first within each."""
        items = list_insights(db, 100)  # newest first
        items.sort(key=lambda i: (i["kind"] not in SECURITY_KINDS, SEVERITY_RANK.get(i["severity"], 4)))
        return items[:HINTS_CAP]

    @app.get("/api/overview")
    def overview():
        """Übersicht in one call. The caps of design-spec §1.2 are enforced here, not in the page."""
        today = date.today()
        has_data = bool(db.scalar("SELECT 1 FROM accounts LIMIT 1"))
        forecast = build_forecast(db, today) if has_data else None
        period = current_period(db, today)
        summary = analysis.summarize(db, period.start, min(today, period.end)) if has_data else None
        connections = connection_list()
        attention = [c for c in connections if c["status_kind"] in ("auth_needed", "error", "setup")]

        week_end = (today + timedelta(days=6)).isoformat()
        week = [e for e in (forecast or {}).get("upcoming", []) if today.isoformat() <= e["date"] <= week_end]
        budget_items = budgets.budget_status(db, today, period) if has_data else []
        at_risk = sorted((b for b in budget_items if b["state"] in ("over", "warn")),
                         key=lambda b: (0 if b["state"] == "over" else 1, -b["ratio"]))

        liquid = accounts_payload("WHERE a.include_liquid=1 AND a.hidden=0")
        salary = None
        for row in db.all(f"""SELECT * FROM contracts WHERE {recurring.EFFECTIVE_SALARY_SQL} AND direction='in'
                              AND user_state<>'ignored' AND status<>'ended' AND {recurring.SHOWN_CONTRACT_SQL}
                              ORDER BY amount_cents DESC, id LIMIT 1"""):
            c = recurring.effective(row)
            day = c["due_day"] or (to_day(c["next_date"]) if c["next_date"] else None)
            salary = {"contract_id": c["id"], "name": c["name"], "amount": c["amount_cents"], "day": day}
        return {
            "today": today.isoformat(),
            "has_data": has_data,
            "demo": bool(db.scalar("SELECT 1 FROM accounts WHERE demo=1 LIMIT 1")),
            "test_instance": state.config.test_instance,
            "forecast": forecast,
            "summary": summary,
            "accounts": accounts_payload(),
            "insights": list_insights(db, 8),
            "budgets": budget_items,
            "emergency": emergency_fund(db, today) if has_data else None,
            "attention": [{"id": c["id"], "name": c["name"], "bank": c["bank"], "status": c["status"],
                           "status_kind": c["status_kind"], "error": c["error_text"], "last_sync_at": c["last_sync_at"]}
                          for c in attention],
            "unlocked": state.security.unlocked,
            "jobs": [job_payload(j) for j in state.jobs.active()],
            "upcoming_week": [{key: e[key] for key in UPCOMING_FIELDS} for e in week[:UPCOMING_CAP]],
            "upcoming_week_count": len(week),
            "upcoming_week_sum": sum(e["amount"] for e in week),
            "hints": top_hints(),
            "hints_count": count_insights(db),
            "budgets_at_risk": at_risk[:BUDGETS_AT_RISK_CAP],
            "budgets_count": len(budget_items),
            "budgets_ok_count": sum(1 for b in budget_items if b["state"] == "ok"),
            "budgets_left": budgets.budget_total(budget_items)["left"],
            "liquid": {"total": sum(a["balance_cents"] or 0 for a in liquid),
                       "accounts": [{"id": a["id"], "name": a["name"], "type": a["type"], "balance": a["balance_cents"],
                                     "shared": a["shared"], "connection_status": a["connection_status"],
                                     "connection_last_sync_at": a["connection_last_sync_at"]} for a in liquid]},
            "goal_top": goals.top_goal(db, today),
            "setup": {
                "has_real_account": bool(db.scalar("SELECT 1 FROM accounts WHERE demo=0 AND hidden=0 LIMIT 1")),
                "salary_confirmed": db.get_setting("salary_confirmed", False) is True,
                "salary_candidate": salary,
                "dismissed": db.get_setting("setup_dismissed", False) is True,
            },
            # Real connections only (demo data has none in this list).
            "last_sync_at": max((c["last_sync_at"] for c in connections if c["last_sync_at"]), default=None),
            "connections_count": len(connections),
            # Red self-check results (security-model §4.7): open migration to-dos, an unfinished Notfall-Sperre.
            "security": {"red": [{key: c.get(key) for key in ("id", "title", "detail", "fix", "command")}
                                 for c in state.checks.red()]},
        }

    # -- accounts ----------------------------------------------------------------------------

    @app.get("/api/accounts")
    def list_accounts():
        return accounts_payload()

    @app.post("/api/accounts")
    async def create_account(request: Request):
        data = await json_object(request)
        return await run_blocking(create_account_work, request, data)

    def create_account_work(request: Request, data: dict):
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Bitte einen Namen angeben.")
        if len(name) > 60:
            raise ValueError("Der Name darf höchstens 60 Zeichen lang sein.")
        kind = str(data.get("type") or "cash")
        if kind not in ACCOUNT_TYPES:
            raise ValueError("Unbekannte Kontoart.")
        if data.get("iban") is not None and not isinstance(data["iban"], str):
            raise ValueError("Bitte die IBAN als Text angeben.")
        if state.config.test_instance and str(data.get("iban") or "").strip():
            raise HTTPException(403, "In der Testversion lassen sich keine Konten mit IBAN anlegen. Nie echte Daten eingeben.")
        balance = None
        if data.get("balance") not in (None, ""):
            balance = parse_amount(data["balance"]) if isinstance(data["balance"], (str, int, float)) else None
            if balance is None or abs(balance) > MAX_CENTS:
                raise ValueError("Bitte den Kontostand als Betrag angeben, z. B. 250,00.")
        # No placeholder institution: an account made by hand has none unless the owner names one.
        institution = " ".join(data["institution"].split())[:60] if isinstance(data.get("institution"), str) else ""
        account_id = ensure_account(db, connection_id=None, external_id=f"manual:{secrets.token_hex(4)}", name=name,
                                    institution=institution, type=kind,
                                    iban=data.get("iban"), shared=bool(data.get("shared")), holders=str(data.get("holders") or ""))
        if data.get("shared"):
            db.execute("UPDATE accounts SET shared=1, holders=? WHERE id=?", (str(data.get("holders") or ""), account_id))
        set_balance(db, account_id, balance or 0, date.today().isoformat())
        return {"id": account_id}

    @app.patch("/api/accounts/{account_id}")
    async def update_account(account_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(update_account_work, account_id, request, data)

    def update_account_work(account_id: int, request: Request, data: dict):
        account = db.one("SELECT connection_id FROM accounts WHERE id=?", (account_id,))
        if account is None:
            raise HTTPException(404, "Konto nicht gefunden.")
        if set(data) - ACCOUNT_PATCH_KEYS:
            raise ValueError("Dieses Feld lässt sich hier nicht ändern.")
        sets: dict[str, Any] = {}
        if "name" in data:
            name = " ".join(data["name"].split()) if isinstance(data["name"], str) else ""
            if not 0 < len(name) <= 60:
                raise ValueError("Bitte einen Namen mit höchstens 60 Zeichen angeben.")
            sets["name"] = account_label(name)  # never a full IBAN, no direction marks (RT3-01)
        if "type" in data:
            if data["type"] not in ACCOUNT_TYPES:
                raise ValueError("Unbekannte Kontoart.")
            sets["type"] = data["type"]
        for key in ("include_liquid", "include_networth", "hidden", "shared"):
            if key in data:
                # true/false, or 1/0 as older pages send it.
                if data[key] not in (True, False, 0, 1) or isinstance(data[key], float):
                    raise ValueError("Bitte an oder aus.")
                sets[key] = int(bool(data[key]))
        if "holders" in data:
            holders = " ".join(data["holders"].split()) if isinstance(data["holders"], str) else None
            if holders is None or len(holders) > 120:
                raise ValueError("Bitte die Kontoinhaber mit höchstens 120 Zeichen angeben.")
            sets["holders"] = holders
        if "sort" in data:
            if isinstance(data["sort"], bool) or not isinstance(data["sort"], int) or not 0 <= data["sort"] <= 1_000_000:
                raise ValueError("Ungültige Reihenfolge.")
            sets["sort"] = data["sort"]
        if "low_balance_cents" in data:
            # Kontowecker for this account: null = the global setting, 0 = off.
            sets["low_balance_cents"] = _cents_or_none(data["low_balance_cents"], "Kontowecker")
        balance = None
        if "balance" in data:
            if account["connection_id"] is not None:
                raise ValueError("Den Kontostand eines verbundenen Kontos liefert die Bank.")
            balance = parse_amount(data["balance"]) if isinstance(data["balance"], (str, int, float)) and \
                not isinstance(data["balance"], bool) else None
            if balance is None or abs(balance) > MAX_CENTS:
                raise ValueError("Bitte den Kontostand als Betrag angeben, z. B. 250,00.")
        if sets:
            db.execute(f"UPDATE accounts SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), account_id))
        if balance is not None:
            set_balance(db, account_id, balance, date.today().isoformat())
        if set(data) <= {"low_balance_cents"}:
            refresh_insights(db)
        else:
            refresh(db, full=True)
        return {"ok": True}

    @app.get("/api/accounts/{account_id}/history")
    def account_history(account_id: int, days: int = 90):
        """The balance line of one account (SW-06, api-contract §3.3): one point per day, the last one today."""
        account = db.one("SELECT * FROM accounts WHERE id=? AND hidden=0", (account_id,))
        if account is None:
            raise HTTPException(404, "Konto nicht gefunden.")
        return {"points": wealth.balance_history(db, account, date.today(), max(30, min(days, 365)))}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int, request: Request):
        if db.scalar("SELECT 1 FROM transactions WHERE account_id=? LIMIT 1", (account_id,)):
            require_step_up(request)  # deletes all its bookings at once (security-model §3.7)
        db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        refresh(db, full=True)
        return {"ok": True}

    # -- transactions ------------------------------------------------------------------------

    @app.get("/api/transactions")
    def list_transactions(q: str = "", account: str = "", category: Optional[int] = None, start: str = "", end: str = "",
                          kind: str = "", contract: Optional[int] = None, merchant: str = "", tag: str = "",
                          limit: int = 100, offset: int = 0):
        cats = Categories.load(db)
        cash = cash_book_scope(cats)
        cash_sql, cash_params = cash_book_sql(cash)
        where, params = ["1=1"], []
        ids = account_ids(account)
        if ids:
            where.append(f"t.account_id IN ({','.join('?' * len(ids))})")
            params.extend(ids)
        part_select, part_params = "NULL", []
        if category:
            subtree = [category] + [r["id"] for r in cats.rows if r["parent_id"] == category]
            marks = ",".join("?" * len(subtree))
            # A split booking belongs to the categories of its parts, not to its former one (api-contract §3.4).
            where.append(f"((NOT EXISTS (SELECT 1 FROM splits s WHERE s.tx_id=t.id) AND t.category_id IN ({marks})) "
                         f"OR EXISTS (SELECT 1 FROM splits s WHERE s.tx_id=t.id AND s.category_id IN ({marks})))")
            params.extend(subtree + subtree)
            part_select = f"(SELECT SUM(s.amount_cents) FROM splits s WHERE s.tx_id=t.id AND s.category_id IN ({marks}))"
            part_params = list(subtree)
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
        if tag.strip():
            # Stichwort: exact, case-insensitive match against one comma-separated element.
            where.append("ks_has_tag(t.tags, ?)=1")
            params.append(tag.strip()[:100])
        if kind in ("income", "expense", "transfer"):
            # The rule of the reports (ST-15, engine.analysis.Classifier): by category kind, not by sign.
            clause, extra = kind_filter(kind, cats, cash_sql, cash_params)
            where.append(clause)
            params.extend(extra)
        elif kind == "pending":
            where.append("t.status<>'booked'")
        elif kind == "excluded":
            where.append("t.excluded=1")
        elif kind == "uncategorized":
            fallback = [cats.id("sonstige_ausgaben"), cats.id("sonstige_einnahmen")]
            where.append("(t.category_id IS NULL OR t.category_id IN (?, ?))")
            params.extend(fallback)
        if q.strip():
            term = q.strip()[:100]
            found = search_amount(term)
            text, text_params = search_text(term, cats)
            if found is not None and not found[1]:
                where.append("ABS(t.amount_cents)=?")
                params.append(abs(found[0]))
            elif found is not None:
                # A whole number: the amount, or the text (the last four digits of an IBAN: „2051“ finds „DE…2051“).
                where.append(f"(ABS(t.amount_cents)=? OR {text})")
                params.append(abs(found[0]))
                params.extend(text_params)
            else:
                where.append(f"({text})")
                params.extend(text_params)
        sql_where = " AND ".join(where)
        # `sum` leaves out excluded bookings, transfers and withdrawals the cash book took over (SW-02).
        total = db.one(f"SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN t.excluded=0 AND t.is_transfer=0 AND NOT {cash_sql} "
                       f"THEN COALESCE({part_select}, t.amount_cents) END), 0) AS s FROM transactions t WHERE {sql_where}",
                       (*cash_params, *part_params, *params))
        rows = db.all(
            f"""SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.currency, t.counterparty, t.purpose, t.merchant,
                       t.merchant_key, t.category_id, t.category_src, t.is_transfer, t.excluded, t.status, t.note, t.tags,
                       t.contract_id, t.source, a.name AS account_name, a.shared AS account_shared,
                       t.transfer_account_id, p.name AS transfer_account_name,
                       (SELECT COUNT(*) FROM emails e WHERE e.tx_id=t.id) AS emails,
                       EXISTS(SELECT 1 FROM splits s WHERE s.tx_id=t.id) AS is_split,
                       {part_select} AS part_amount_cents
                FROM transactions t JOIN accounts a ON a.id=t.account_id LEFT JOIN accounts p ON p.id=t.transfer_account_id
                WHERE {sql_where} ORDER BY t.booking_date DESC, t.id DESC LIMIT ? OFFSET ?""",
            (*part_params, *params, max(1, min(limit, 500)), max(0, offset)),
        )
        return {"items": [tx_payload(row, cats, cash=cash) for row in rows], "total": total["n"], "sum": total["s"]}

    def kind_filter(kind: str, cats: Categories, cash_sql: str = "0", cash_params: Optional[list] = None
                    ) -> tuple[str, list]:
        """GET /api/transactions?kind= by the reports' rule (ST-15): expense = not a transfer and a category of kind
        expense (refunds there included, a Kreditkartenabrechnung too, a withdrawal into the cash book not, SW-02);
        income = not a transfer and kind income; transfer = a transfer, kind neutral or a withdrawal the cash book took
        over (`cash_sql`, from cash_book_sql). Hidden accounts count nowhere."""
        card = cats.by_key.get("kreditkartenabrechnung")
        card_id = card["id"] if card else -1
        ids = {k: [r["id"] for r in cats.rows if r["kind"] == k] for k in ("expense", "income", "neutral")}
        if kind == "transfer":
            neutral = [i for i in ids["neutral"] if i != card_id] or [-1]
            return (f"(t.is_transfer=1 OR t.category_id IN ({','.join('?' * len(neutral))}) OR {cash_sql})",
                    [*neutral, *(cash_params or [])])
        visible = "t.account_id IN (SELECT id FROM accounts WHERE hidden=0)"
        if kind == "income":
            income = ids["income"] or [-1]
            return f"(t.is_transfer=0 AND {visible} AND t.category_id IN ({','.join('?' * len(income))}))", income
        expense = ids["expense"] + [card_id]
        clause = (f"(t.is_transfer=0 AND {visible} AND (t.category_id IS NULL OR t.category_id NOT IN "
                  f"(SELECT id FROM categories) OR t.category_id IN ({','.join('?' * len(expense))})))")
        # Withdrawals the cash book took over are no spending (SW-02).
        return f"({clause} AND NOT {cash_sql})", [*expense, *(cash_params or [])]

    def search_text(term: str, cats: Categories) -> tuple[str, list]:
        """The text part of the search (SW-07): merchant, counterparty, purpose, note and Stichwörter, and the booking's
        category or main category by name. Case, umlauts and accents do not count („MÜNCHEN“ = „muenchen“). Only the
        texts as every answer shows them: IBANs masked (security-model §3.23), so the search can never reveal a digit
        the app hides. % and _ are searched literally."""
        folded = search_fold(term)
        like = "%" + folded.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        parts = []
        for column in ("merchant", "counterparty", "purpose", "note", "tags"):
            # (An IBAN has two digits after its country code: texts without two digits in a row need no masking; an
            # ASCII text needs no folding, LIKE ignores its letter case.)
            masked = f"(CASE WHEN t.{column} GLOB '*[0-9][0-9]*' THEN ks_mask_ibans(t.{column}) ELSE t.{column} END)"
            parts.append(f"(CASE WHEN t.{column} GLOB '*[^ -~]*' THEN ks_fold({masked}) ELSE {masked} END) "
                         "LIKE ? ESCAPE '\\'")
        params: list = [like] * len(parts)
        matched = [row["id"] for row in cats.rows if folded and (
            folded in fold(row["name"]) or (row["parent_id"] and folded in fold(cats.name(row["parent_id"]))))]
        if matched:
            parts.append(f"t.category_id IN ({','.join('?' * len(matched))})")
            params.extend(matched)
        return " OR ".join(parts), params

    @app.get("/api/transactions/{tx_id}")
    def get_transaction(tx_id: int):
        cats = Categories.load(db)
        row = db.one("SELECT t.*, a.name AS account_name, a.shared AS account_shared, p.name AS transfer_account_name "
                     "FROM transactions t JOIN accounts a ON a.id=t.account_id LEFT JOIN accounts p ON p.id=t.transfer_account_id "
                     "WHERE t.id=?", (tx_id,))
        if row is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        tx = tx_payload(row, cats, cash=cash_book_scope(cats))
        tx.update({
            "value_date": row["value_date"],
            "counterparty_iban": mask_iban(row["counterparty_iban"]),
            "booking_text": row["booking_text"],
            "creditor_id": row["creditor_id"],
            "mandate_ref": row["mandate_ref"],
            "merchant_override": mask_ibans_in_text(row["merchant_override"]) if row["merchant_override"] else None,
            "transfer_peer_id": row["transfer_peer_id"],
        })
        if not tx["cash_book"]:  # a cash-book withdrawal keeps the cash account from tx_payload (SW-02)
            tx["transfer_account_id"] = row["transfer_account_id"]
            if not row["is_transfer"] or row["transfer_account_name"] is None:
                tx["transfer_account_name"] = None
        tx["splits"] = split_payload(tx_id, cats)
        tx["split"] = bool(tx["splits"])
        tx["part_amount_cents"] = None
        tx["can_split"] = can_split(row)
        tx["emails"] = []
        # Linked receipts (security-model §3.23, data minimisation): only the sender's domain (never the address,
        # whose local part can hold a customer number or a name, and not the free display name), and the subject
        # only as clearly labelled third-party text: one line, at most 120 characters, no invisible or
        # direction-changing characters. The page shows it under „Betreff (Text des Absenders)“.
        for email in db.all("SELECT id, date, sender_addr, subject, amounts, kind FROM emails WHERE tx_id=? ORDER BY date, id",
                            (tx_id,)):
            try:
                amounts = json.loads(email["amounts"] or "[]")
            except ValueError:
                amounts = []
            tx["emails"].append({
                "id": email["id"],
                "date": email["date"],
                "sender_domain": sender_domain(email["sender_addr"]),
                "subject_text": subject_text(mask_ibans_in_text(email["subject"]), RECEIPT_SUBJECT_LIMIT),
                "amounts": [a for a in amounts if isinstance(a, int) and not isinstance(a, bool)][:6] if isinstance(amounts, list) else [],
                "kind": email["kind"],
            })
        tx["wallet"] = db.one("SELECT ts, merchant, card FROM wallet_events WHERE tx_id=? OR pending_tx_id=?", (tx_id, tx_id))
        if tx["wallet"]:
            tx["wallet"]["merchant"] = mask_ibans_in_text(tx["wallet"]["merchant"])
        tx["contract"] = db.one("SELECT id, name, user_name, interval FROM contracts WHERE id=?", (tx["contract_id"],)) if tx["contract_id"] else None
        tx["peer"] = db.one("SELECT t.id, a.name AS account_name FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=?", (tx["transfer_peer_id"],)) if tx["transfer_peer_id"] else None
        if tx["peer"]:
            tx["peer"]["account_name"] = account_label(tx["peer"]["account_name"])
        tx["similar"] = db.all(
            "SELECT id, booking_date, amount_cents FROM transactions WHERE merchant_key=? AND id<>? ORDER BY booking_date DESC LIMIT 8",
            (tx["merchant_key"], tx_id),
        ) if tx["merchant_key"] else []
        tx["similar_count"] = db.scalar("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND id<>?", (tx["merchant_key"], tx_id)) if tx["merchant_key"] else 0
        return tx

    @app.patch("/api/transactions/{tx_id}")
    async def update_transaction(tx_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(update_transaction_work, tx_id, request, data)

    def update_transaction_work(tx_id: int, request: Request, data: dict):
        tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        if set(data) - TX_PATCH_KEYS:
            raise ValueError("Dieses Feld lässt sich hier nicht ändern.")
        for key in ("excluded", "transfer", "learn"):
            if key in data and not isinstance(data[key], bool):
                raise ValueError("Bitte an oder aus.")
        for key in ("note", "merchant"):
            if key in data and not isinstance(data[key], str):
                raise ValueError("Bitte einen Text angeben.")
        if "tags" in data and not isinstance(data["tags"], (str, list)):
            raise ValueError("Bitte die Stichwörter als Text angeben.")
        category_id = _optional_id(data.get("category_id"), "Unbekannte Kategorie.")
        if category_id and db.scalar("SELECT 1 FROM splits WHERE tx_id=? LIMIT 1", (tx_id,)):
            raise ValueError(SPLIT_HAS_CATEGORIES)
        changed_others = 0
        undo_id: Optional[str] = None
        now = utcnow()
        if "note" in data or "tags" in data or "excluded" in data:
            tags = tx["tags"]
            if "tags" in data:
                # Stichwörter: a list or a comma-separated text; trimmed, duplicates (any case) once.
                raw = data["tags"] if isinstance(data["tags"], list) else split_tags(str(data["tags"] or ""))
                unique: list[str] = []
                for item in raw:
                    text = " ".join(str(item).replace(",", " ").split())[:40]
                    if text and text.casefold() not in {u.casefold() for u in unique}:
                        unique.append(text)
                tags = ", ".join(unique)
                if len(tags) > 200:
                    raise ValueError("Zu viele Stichwörter.")
            db.execute(
                "UPDATE transactions SET note=?, tags=?, excluded=?, updated_at=? WHERE id=?",
                (str(data.get("note", tx["note"]))[:500], tags, int(data.get("excluded", bool(tx["excluded"]))), now, tx_id),
            )
        if "merchant" in data:
            db.execute("UPDATE transactions SET merchant_override=?, merchant_key=NULL, updated_at=? WHERE id=?",
                       ((" ".join(data["merchant"].split())[:80] or None), now, tx_id))
        if "transfer" in data:
            cats = Categories.load(db)
            if data["transfer"]:
                db.execute("UPDATE transactions SET is_transfer=1, category_id=?, category_src='user', updated_at=? WHERE id=?",
                           (cats.id("umbuchung"), now, tx_id))
                db.execute("DELETE FROM splits WHERE tx_id=?", (tx_id,))  # money between own accounts is never split
            else:
                db.execute("UPDATE transactions SET is_transfer=0, transfer_peer_id=NULL, transfer_account_id=NULL, category_src=NULL, merchant_key=NULL, updated_at=? WHERE id=?",
                           (now, tx_id))
        if category_id:
            if category_id not in Categories.load(db).by_id:
                raise ValueError("Unbekannte Kategorie.")
            db.execute("UPDATE transactions SET category_id=?, category_src='user', updated_at=? WHERE id=?", (category_id, now, tx_id))
            if data.get("learn"):
                tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
                learned = categorize.learn_with_undo(db, tx, category_id)
                changed_others = learned["changed"]
                if learned["rule_id"] is not None:
                    undo_id = learn_undo.remember(learned)
        if set(data) - {"note", "tags"}:
            refresh(db)  # a note or Stichwörter change no evaluation: nothing downstream reads them
        return {"ok": True, "changed_others": changed_others, "undo_id": undo_id}

    @app.post("/api/transactions/learn-undo")
    async def undo_learning(request: Request):
        data = await json_object(request)
        return await run_blocking(undo_learning_work, data)

    def undo_learning_work(data: dict):
        """„Rückgängig“ after „Für alle N“ (SW-09, api-contract §3.4)."""
        undo_id = data.get("undo_id")
        record = learn_undo.take(undo_id) if isinstance(undo_id, str) and len(undo_id) <= 64 else None
        if record is None:
            raise HTTPException(404, LEARN_UNDO_GONE)
        restored = categorize.undo_learning(db, record)
        refresh(db)
        return {"restored": restored}

    @app.post("/api/transactions")
    async def create_transaction(request: Request):
        data = await json_object(request)
        return await run_blocking(create_transaction_work, request, data)

    def create_transaction_work(request: Request, data: dict):
        account_id = _id(data.get("account_id"), "Bitte ein Konto wählen.")
        if not db.scalar("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
            raise ValueError("Bitte ein Konto wählen.")
        category_id = _optional_id(data.get("category_id"), "Unbekannte Kategorie.")
        if category_id and category_id not in Categories.load(db).by_id:
            raise ValueError("Unbekannte Kategorie.")
        cents = parse_amount(str(data.get("amount") or ""))
        day = parse_date(str(data.get("date") or date.today().isoformat()))
        if not cents or not day or abs(cents) > MAX_CENTS:
            raise ValueError("Bitte Betrag und Datum angeben.")
        first, last = manual_date_range(date.today())
        if not first.isoformat() <= day <= last.isoformat():
            # Only a sensible date (QA-14): the same range as the date input's min/max (api-contract §3.4).
            raise ValueError(f"Bitte ein Datum zwischen {german_day(first)} und {german_day(last)} wählen.")
        cash = analysis.cash_accounts({a["id"]: a for a in db.all("SELECT * FROM accounts")})
        book = next((b for b in cash.values() if b["id"] == account_id), None)
        created = str(book["created_at"] or "")[:10] if book else ""
        if created and day < created:
            # Before its first day a withdrawal is still a Bargeld expense: the purchase would count twice (RN4-03).
            raise ValueError(cash_before_first_day(created))
        note = data.get("note")
        if note is None:
            note = ""
        if not isinstance(note, str):
            raise ValueError("Bitte einen Text angeben.")
        if len(note) > NOTE_LIMIT:
            raise ValueError(f"Die Notiz darf höchstens {NOTE_LIMIT} Zeichen lang sein.")
        if data.get("direction", "out") == "out":
            cents = -abs(cents)
        tx = {"uid": secrets.token_hex(8), "booking_date": day, "amount_cents": cents,
              "counterparty": str(data.get("counterparty") or ""), "purpose": str(data.get("purpose") or "")}
        upsert_transactions(db, account_id, [tx], "manual", replace_pending=False)
        new_id = db.scalar("SELECT id FROM transactions WHERE account_id=? AND uid=?", (account_id, f"manual:{tx['uid']}"))
        if category_id:
            db.execute("UPDATE transactions SET category_id=?, category_src='user' WHERE id=?", (category_id, new_id))
        if note:
            db.execute("UPDATE transactions SET note=? WHERE id=?", (note, new_id))
        account = db.one("SELECT connection_id, balance_cents FROM accounts WHERE id=?", (account_id,))
        if account and account["connection_id"] is None:
            set_balance(db, account_id, (account["balance_cents"] or 0) + cents, date.today().isoformat())
        refresh(db)
        return {"id": new_id}

    def manual_date_range(today: date) -> tuple[date, date]:
        """QA-14: 1 Jan ten years back up to today + 1 year (29 Feb → 28 Feb)."""
        return date(today.year - 10, 1, 1), add_months(today, 12)

    def german_day(day: date) -> str:
        return f"{day.day}. {MONTHS_SHORT_DE[day.month - 1]} {day.year}"

    def cash_before_first_day(created: str) -> str:
        """RN4-03: why a cash purchase dated before the cash account's first day (`created`, YYYY-MM-DD) is refused —
        by `POST /api/transactions` and by the CSV import into the cash account."""
        return (f"Dein Bargeld-Konto gibt es erst seit dem {german_day(date.fromisoformat(created))}. "
                "Was du davor bar bezahlt hast, zählt schon über die Abhebung.")

    @app.delete("/api/transactions/{tx_id}")
    def delete_transaction(tx_id: int):
        tx = db.one("SELECT t.*, a.connection_id FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE t.id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        if tx["source"] not in ("manual", "wallet", "csv", "finanzguru"):
            raise ValueError("Bankbuchungen lassen sich nicht löschen, nur aus der Auswertung ausschließen.")
        db.execute("DELETE FROM transactions WHERE id=?", (tx_id,))
        db.execute("UPDATE wallet_events SET pending_tx_id=NULL WHERE pending_tx_id=?", (tx_id,))
        if tx["source"] == "manual" and tx["connection_id"] is None:
            balance = db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (tx["account_id"],)) or 0
            set_balance(db, tx["account_id"], balance - tx["amount_cents"], date.today().isoformat())
        refresh(db)
        return {"ok": True}

    # -- „Buchung aufteilen“ (api-contract §3.4) ------------------------------------------------
    # Only Kassensturz's own evaluation changes; nothing ever goes to the bank.

    def split_payload(tx_id: int, cats: Categories) -> list[dict]:
        rows = db.all("SELECT id, category_id, amount_cents FROM splits WHERE tx_id=? ORDER BY sort, id", (tx_id,))
        return [{"id": r["id"], **category_info(cats, r["category_id"]), "amount_cents": r["amount_cents"]} for r in rows]

    def can_split(tx: dict) -> bool:
        return not tx["is_transfer"] and tx["status"] == "booked" and tx["amount_cents"] != 0

    @app.put("/api/transactions/{tx_id}/split")
    async def split_transaction(tx_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(split_transaction_work, tx_id, request, data)

    def split_transaction_work(tx_id: int, request: Request, data: dict):
        tx = db.one("SELECT id, amount_cents, is_transfer, status FROM transactions WHERE id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        if set(data) - {"parts"}:
            raise ValueError("Dieses Feld lässt sich hier nicht ändern.")
        if tx["is_transfer"]:
            raise ValueError("Eine Buchung zwischen deinen Konten lässt sich nicht aufteilen.")
        if tx["status"] != "booked":
            raise ValueError("Vorgemerkte Buchungen lassen sich erst aufteilen, wenn sie gebucht sind.")
        if tx["amount_cents"] == 0:
            raise ValueError("Diese Buchung hat keinen Betrag.")
        parts = data.get("parts")
        if not isinstance(parts, list) or not SPLIT_MIN <= len(parts) <= SPLIT_MAX:
            raise ValueError(f"Bitte {SPLIT_MIN} bis {SPLIT_MAX} Teile angeben.")
        cats = Categories.load(db)
        clean: list[tuple[int, int]] = []
        for part in parts:
            if not isinstance(part, dict) or set(part) - {"category_id", "amount_cents"}:
                raise ValueError("Ungültige Daten.")
            category_id, amount = part.get("category_id"), part.get("amount_cents")
            if isinstance(category_id, bool) or not isinstance(category_id, int) or category_id not in cats.by_id:
                raise ValueError("Unbekannte Kategorie.")
            if isinstance(amount, bool) or not isinstance(amount, int) or amount == 0 or abs(amount) > MAX_CENTS:
                raise ValueError("Bitte für jeden Teil einen Betrag angeben.")
            if (amount > 0) != (tx["amount_cents"] > 0):
                raise ValueError("Alle Teile brauchen dasselbe Vorzeichen wie die Buchung.")
            clean.append((category_id, amount))
        total = sum(amount for _c, amount in clean)
        if total != tx["amount_cents"]:
            raise ValueError(f"Die Teile ergeben zusammen {format_eur(total)}, die Buchung hat "
                             f"{format_eur(tx['amount_cents'])}.")
        now = utcnow()
        with db.transaction():
            db.execute("DELETE FROM splits WHERE tx_id=?", (tx_id,))
            for index, (category_id, amount) in enumerate(clean):
                db.execute("INSERT INTO splits(tx_id, category_id, amount_cents, sort, created_at) VALUES(?, ?, ?, ?, ?)",
                           (tx_id, category_id, amount, index, now))
            db.execute("UPDATE transactions SET updated_at=? WHERE id=?", (now, tx_id))
        refresh_insights(db)
        return {"ok": True, "splits": split_payload(tx_id, cats)}

    @app.delete("/api/transactions/{tx_id}/split")
    def unsplit_transaction(tx_id: int):
        if not db.scalar("SELECT 1 FROM transactions WHERE id=?", (tx_id,)):
            raise HTTPException(404, "Buchung nicht gefunden.")
        if db.execute("DELETE FROM splits WHERE tx_id=?", (tx_id,)).rowcount:
            refresh_insights(db)
        return {"ok": True}

    # -- analysis ----------------------------------------------------------------------------

    @app.get("/api/analysis/month")
    def analysis_month(month: str = "", accounts: str = ""):
        if month and not MONTH.fullmatch(month):
            raise HTTPException(400, "Bitte den Monat als JJJJ-MM angeben.")
        month = month or date.today().strftime("%Y-%m")
        report = analysis.month_report(db, month, account_ids(accounts))
        first = analysis.first_booking(db)
        report["first_month"] = first.strftime("%Y-%m") if first else month
        return report

    def selected_period(offset: int, month: str, today: date):
        """(offset, period, periods) for ?offset= or ?month= (month wins). 404 when there is no such period."""
        periods = period_list(db, today)
        if month:
            if not MONTH.fullmatch(month):
                raise HTTPException(400, "Bitte den Monat als JJJJ-MM angeben.")
            found = period_for_month(db, month, today)
            if found is None:
                raise HTTPException(404, NO_PERIOD)
            offset = found[0]
        if offset > 0 or -offset >= len(periods) or (offset < 0 and offset < first_offset(db, today, periods)):
            raise HTTPException(404, NO_PERIOD)
        return offset, periods[-offset], periods

    @app.get("/api/analysis/period")
    async def analysis_period(offset: int = 0, month: str = "", accounts: str = ""):
        return await heavy(analysis_period_work, offset, month, accounts)

    def analysis_period_work(offset: int = 0, month: str = "", accounts: str = ""):
        today = date.today()
        _offset, period, periods = selected_period(offset, month, today)
        return reports.period_report(db, period, account_ids(accounts), today, periods)

    @app.get("/api/analysis/merchants")
    def analysis_merchants(offset: int = 0, month: str = "", accounts: str = ""):
        """„Alle Händler“: the full merchant ranking of one period (api-contract §3.5)."""
        today = date.today()
        resolved, period, _periods = selected_period(offset, month, today)
        return {"offset": resolved, **reports.merchant_ranking(db, period, account_ids(accounts), today)}

    @app.get("/api/analysis/trend")
    async def analysis_trend(months: int = 12, accounts: str = "", end: str = "", by: str = "", end_offset: int = 0):
        return await heavy(analysis_trend_work, months, accounts, end, by, end_offset)

    def analysis_trend_work(months: int = 12, accounts: str = "", end: str = "", by: str = "", end_offset: int = 0):
        if by == "period":
            if end_offset > 0:
                raise HTTPException(404, NO_PERIOD)
            return reports.period_trend(db, date.today(), max(1, min(months, 36)), max(-36, end_offset), account_ids(accounts))
        if by not in ("", "month"):
            raise HTTPException(400, "Unbekannte Einteilung.")
        if end and not MONTH.fullmatch(end):
            raise HTTPException(400, "Bitte den Monat als JJJJ-MM angeben.")
        return analysis.trend(db, end or date.today().strftime("%Y-%m"), max(1, min(months, 36)), account_ids(accounts))

    @app.get("/api/analysis/category/{category_id}")
    async def analysis_category(category_id: int, months: int = 12, accounts: str = "", end: str = "", by: str = "",
                          offset: int = 0):
        return await heavy(analysis_category_work, category_id, months, accounts, end, by, offset)

    def analysis_category_work(category_id: int, months: int = 12, accounts: str = "", end: str = "", by: str = "",
                          offset: int = 0):
        cats = Categories.load(db)
        if category_id not in cats.by_id:
            raise HTTPException(404, "Kategorie nicht gefunden.")
        names = {a["id"]: a for a in db.all("SELECT id, name, shared FROM accounts")}
        cash = cash_book_scope(cats)
        if by == "period":
            if offset > 0 or offset < -36:
                raise HTTPException(404, NO_PERIOD)
            try:
                report = reports.category_period_report(db, category_id, date.today(), max(1, min(months, 36)), offset,
                                                        account_ids(accounts))
            except LookupError:
                raise HTTPException(404, NO_PERIOD) from None
            report["bookings"] = [tx_payload(row, cats, names, cash) for row in report["bookings"]]
            return report
        if by not in ("", "month"):
            raise HTTPException(400, "Unbekannte Einteilung.")
        if end and not MONTH.fullmatch(end):
            raise HTTPException(400, "Bitte den Monat als JJJJ-MM angeben.")
        report = analysis.category_report(db, category_id, end or date.today().strftime("%Y-%m"), max(1, min(months, 36)), account_ids(accounts))
        report["bookings"] = [tx_payload(row, cats, names, cash) for row in report["bookings"]]
        return report

    @app.get("/api/review")
    async def review(month: str = ""):
        return await heavy(review_work, month)

    def review_work(month: str = ""):
        if not MONTH.fullmatch(month or ""):
            raise HTTPException(400, "Bitte den Monat als JJJJ-MM angeben.")
        result = reports.review_report(db, month, date.today())
        if result is None:
            raise HTTPException(404, "Für diesen Monat gibt es noch keine Daten.")
        return result

    # -- contracts ---------------------------------------------------------------------------

    PRICE_NOTICE_DAYS = 60

    def price_notices(today: date) -> dict[int, dict]:
        """contract id → the latest price change announced by e-mail in the last 60 days (api-contract §2.9): the
        same sender match as the Hinweis „Preisänderung angekündigt“. Only the sender's domain and the subject as
        third-party text, never the address."""
        mails = db.all("SELECT id, date, sender_name, sender_addr, subject, merchant_hint FROM emails "
                       "WHERE kind='price_change' AND date>=? ORDER BY date DESC, id DESC",
                       ((today - timedelta(days=PRICE_NOTICE_DAYS)).isoformat(),))
        if not mails:
            return {}
        contracts = [recurring.effective(c) for c in db.all(
            f"SELECT * FROM contracts WHERE user_state<>'ignored' AND {recurring.SHOWN_CONTRACT_SQL}")]
        found: dict[int, dict] = {}
        for mail in mails:
            contract = mail_contract(mail, contracts)
            if contract is not None and contract["id"] not in found:
                found[contract["id"]] = {"date": mail["date"], "sender_domain": sender_domain(mail["sender_addr"]),
                                         "subject_text": subject_text(mask_ibans_in_text(mail["subject"]),
                                                                      RECEIPT_SUBJECT_LIMIT)}
        return found

    def contract_payload(row: dict, cats: Categories, accounts: dict, today: Optional[date] = None,
                         notices: Optional[dict] = None) -> dict:
        today = today or date.today()
        effective = recurring.effective(row)
        c = {key: effective.get(key) for key in CONTRACT_FIELDS}
        interval = recurring.BY_KEY.get(c["interval"])
        c.update(category_info(cats, c["category_id"]))
        c["interval_label"] = interval.label if interval else c["interval"]
        c["yearly"] = recurring.yearly_cost(c)
        c["monthly"] = recurring.monthly_cost(c)
        try:
            c["price_history"] = json.loads(effective.get("price_history") or "[]")
        except ValueError:
            c["price_history"] = []
        c["price_increase"] = recurring.price_increase(effective, today)
        notice = recurring.notice(effective, today)
        c.update(notice_kind=notice["notice_kind"], cancel_by=notice["cancel_by"], cancel_text=notice["cancel_text"],
                 effective_term_end=notice["effective_term_end"])
        c["is_salary"] = bool(c["is_salary"])
        c["reserve"] = c["interval"] in recurring.RESERVE_INTERVALS and recurring.is_active(c) and c["direction"] == "out"
        account = accounts.get(c["account_id"])
        c["account_name"] = account_label(account["name"]) if account else None
        c["account_shared"] = bool(account and account["shared"])
        c["price_notice"] = (notices if notices is not None else price_notices(today)).get(c["id"])
        return c

    @app.get("/api/contracts")
    def list_contracts():
        cats = Categories.load(db)
        accounts = {a["id"]: a for a in db.all("SELECT id, name, shared FROM accounts")}
        notices = price_notices(date.today())
        # The detected contracts of a hidden account are kept, but listed again only once it is shown (§2.9).
        items = [contract_payload(r, cats, accounts, notices=notices) for r in db.all(
            f"SELECT * FROM contracts WHERE {recurring.SHOWN_CONTRACT_SQL} ORDER BY direction, ABS(amount_cents) DESC")]
        return {
            "items": items,
            "reserve": recurring.reserve(db, cats),
            # One engine helper for these sums and „Auf Dauer“ (ST-01). Savings plans and standing transfers to savings
            # are not costs: they are listed separately.
            **recurring.monthly_totals(db, cats),
        }

    @app.get("/api/contracts/{contract_id}")
    def get_contract(contract_id: int):
        row = db.one("SELECT * FROM contracts WHERE id=?", (contract_id,))
        if row is None:
            raise HTTPException(404, "Vertrag nicht gefunden.")
        cats = Categories.load(db)
        accounts = {a["id"]: a for a in db.all("SELECT id, name, shared FROM accounts")}
        c = contract_payload(row, cats, accounts)
        c["bookings"] = [{"id": b["id"], "booking_date": b["booking_date"], "amount_cents": b["amount_cents"],
                          "sender_text": mask_ibans_in_text(b["purpose"] or "")}
                         for b in db.all("SELECT id, booking_date, amount_cents, purpose FROM transactions WHERE contract_id=? "
                                         "ORDER BY booking_date DESC", (contract_id,))]
        c["upcoming"] = [d.isoformat() for d in recurring.occurrences(recurring.effective(row), date.today(),
                                                                       date.today() + timedelta(days=370), date.today())][:6]
        return c

    def notice_days(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isdigit():
            raise ValueError("Bitte die Kündigungsfrist in Tagen angeben.")
        days = int(str(value).strip())
        if not 1 <= days <= recurring.MAX_NOTICE_DAYS:
            raise ValueError("Die Kündigungsfrist muss zwischen 1 und 730 Tagen liegen.")
        return days

    def term_end_date(value: Any, required: bool) -> Optional[str]:
        if value in (None, ""):
            if required:
                raise ValueError("Bitte angeben, bis wann der Vertrag läuft.")
            return None
        day = parse_date(value) if isinstance(value, str) else None
        if day is None:
            raise ValueError("Bitte ein gültiges Datum für die Laufzeit angeben.")
        return day

    @app.patch("/api/contracts/{contract_id}")
    async def update_contract(contract_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(update_contract_work, contract_id, request, data)

    def update_contract_work(contract_id: int, request: Request, data: dict):
        row = db.one("SELECT * FROM contracts WHERE id=?", (contract_id,))
        if row is None:
            raise HTTPException(404, "Vertrag nicht gefunden.")
        if set(data) - CONTRACT_PATCH_KEYS:
            raise ValueError("Dieses Feld lässt sich hier nicht ändern.")
        sets: dict[str, Any] = {}
        if "user_state" in data:
            if data["user_state"] not in (None, "", "confirmed", "ignored", "cancelled"):
                raise ValueError("Unbekannter Status.")
            sets["user_state"] = data["user_state"] or ""
            # The day of the cancellation decides which term end it was in time for (§3.8); kept while it stays.
            if sets["user_state"] == "cancelled":
                if row["user_state"] != "cancelled" or not row.get("cancelled_at"):
                    sets["cancelled_at"] = date.today().isoformat()
            else:
                sets["cancelled_at"] = None
        if "user_name" in data:
            name = " ".join(str(data["user_name"] or "").split())
            if len(name) > 80:
                raise ValueError("Der Name darf höchstens 80 Zeichen lang sein.")
            sets["user_name"] = name or None
        if "user_category_id" in data:
            value = data["user_category_id"]
            if value in (None, ""):
                sets["user_category_id"] = None
            elif isinstance(value, bool) or not str(value).isdigit() or int(value) not in Categories.load(db).by_id:
                raise ValueError("Unbekannte Kategorie.")
            else:
                sets["user_category_id"] = int(value)
        if "note" in data:
            sets["note"] = str(data["note"] or "")[:500]
        # Kündigungsfrist: a preset (design-spec §7.11), or the two raw values as before.
        if "notice_kind" in data:
            kind = data["notice_kind"]
            if kind in (None, ""):
                sets.update(notice_kind=None, cancel_notice_days=None, term_end=None)
            elif kind == "monthly":
                sets.update(notice_kind="monthly", cancel_notice_days=recurring.MONTHLY_NOTICE_DAYS, term_end=None)
            elif kind == "term_end":
                days = notice_days(data.get("cancel_notice_days"))
                if days not in recurring.TERM_END_NOTICE_DAYS:
                    raise ValueError("Zum Laufzeitende gibt es 1 Monat (30 Tage) oder 3 Monate (90 Tage) Frist.")
                sets.update(notice_kind="term_end", cancel_notice_days=days, term_end=term_end_date(data.get("term_end"), True))
            elif kind == "min_term":
                # Mindestlaufzeit: 1 month before its end, afterwards monthly (§3.8).
                sets.update(notice_kind="min_term", cancel_notice_days=recurring.MONTHLY_NOTICE_DAYS,
                            term_end=term_end_date(data.get("term_end"), True))
            elif kind == "custom":
                sets.update(notice_kind="custom", cancel_notice_days=notice_days(data.get("cancel_notice_days")),
                            term_end=term_end_date(data.get("term_end"), False))
            else:
                raise ValueError("Unbekannte Kündigungsfrist.")
        else:
            if "cancel_notice_days" in data:
                sets["cancel_notice_days"] = None if data["cancel_notice_days"] in (None, "") else notice_days(data["cancel_notice_days"])
            if "term_end" in data:
                sets["term_end"] = term_end_date(data["term_end"], False)
        # Anbieter-E-Mail and -Adresse, for the cancellation letter.
        if "provider_email" in data:
            email = str(data["provider_email"] or "").strip()
            if email and (len(email) > 254 or not EMAIL.fullmatch(email)):
                raise ValueError("Bitte eine gültige E-Mail-Adresse angeben.")
            sets["provider_email"] = email or None
        if "provider_address" in data:
            address = "\n".join(" ".join(line.split()) for line in str(data["provider_address"] or "").strip().splitlines())
            if len(address) > 300:
                raise ValueError("Die Adresse darf höchstens 300 Zeichen lang sein.")
            sets["provider_address"] = address.strip() or None
        # „Rhythmus/Betrag korrigieren“ (SW-04): the owner's values win over the detected ones; null resets.
        if "user_interval" in data:
            value = data["user_interval"]
            if value in (None, ""):
                sets["user_interval"] = None
            elif not isinstance(value, str) or value not in recurring.BY_KEY:
                raise ValueError("Unbekannter Rhythmus.")
            else:
                sets["user_interval"] = value
        if "user_amount_cents" in data:
            value = data["user_amount_cents"]
            if value is None:
                sets["user_amount_cents"] = None
            elif isinstance(value, bool) or not isinstance(value, int) or not 0 < abs(value) <= CONTRACT_AMOUNT_MAX:
                raise ValueError("Bitte einen Betrag zwischen 0,01 € und 1.000.000 € angeben.")
            else:
                sets["user_amount_cents"] = abs(value) if row["direction"] == "in" else -abs(value)
        salary = None
        if "is_salary" in data:
            salary = _bool(data["is_salary"], "Gehalt")
            if salary and row["direction"] != "in":
                raise ValueError("Nur eine Einnahme kann dein Gehalt sein.")
        with db.transaction():
            if sets:
                db.execute(f"UPDATE contracts SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE id=?",
                           (*sets.values(), utcnow(), contract_id))
            if salary is True:
                # "Ja, das ist mein Gehalt": this one sets the Gehaltsmonat, no other detected salary does.
                db.execute(f"UPDATE contracts SET user_salary=0 WHERE id<>? AND direction='in' AND {recurring.EFFECTIVE_SALARY_SQL}",
                           (contract_id,))
                db.execute("UPDATE contracts SET user_salary=1 WHERE id=?", (contract_id,))
                db.set_setting("salary_confirmed", True)
                db.set_setting("salary_contract_id", contract_id)
                db.set_setting("period_mode", "salary")
            elif salary is False:
                db.execute("UPDATE contracts SET user_salary=0 WHERE id=?", (contract_id,))
                if db.get_setting("salary_contract_id") == contract_id:
                    db.set_setting("salary_confirmed", False)
                    db.execute("DELETE FROM settings WHERE key='salary_contract_id'")
        if {"user_interval", "user_amount_cents"} & set(data):
            refresh(db)  # the status of a corrected rhythm, the forecast and the Hinweise follow at once
        else:
            refresh_insights(db)
        return {"ok": True}

    def contract_from_booking(data: dict) -> dict:
        """„Als Vertrag markieren“ (api-contract §3.7): a contract made from one booking. Copies name, amount, direction,
        account, category and merchant key; the booking (and, from the next refresh on, the later ones of the same
        merchant and account within ±20 %) belongs to it."""
        if set(data) - {"from_transaction", "interval", "name", "next_date", "direction"}:
            raise ValueError("Dieses Feld lässt sich hier nicht ändern.")
        tx_id = data.get("from_transaction")
        if isinstance(tx_id, bool) or not isinstance(tx_id, int):
            raise HTTPException(404, "Buchung nicht gefunden.")
        tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
        if tx is None:
            raise HTTPException(404, "Buchung nicht gefunden.")
        if tx["is_transfer"]:
            raise ValueError("Eine Buchung zwischen deinen Konten ist kein Vertrag.")
        if tx["excluded"]:
            raise ValueError("Diese Buchung ist nicht mitgezählt. Zähl sie erst wieder mit.")
        if not tx["amount_cents"]:
            raise ValueError("Diese Buchung hat keinen Betrag.")
        interval = data.get("interval") or "monthly"
        if interval not in recurring.BY_KEY:
            raise ValueError("Unbekannter Rhythmus.")
        name = " ".join(data["name"].split()) if isinstance(data.get("name"), str) else ""
        name = name or mask_ibans_in_text(tx["merchant"] or "") or mask_ibans_in_text(tx["counterparty"] or "")[:80] \
            or "Vertrag"
        if len(name) > 80:
            raise ValueError("Der Name darf höchstens 80 Zeichen lang sein.")
        direction = "in" if tx["amount_cents"] > 0 else "out"
        wanted = data.get("direction")
        if wanted not in (None, "in", "out") or (wanted is not None and wanted != direction):
            raise ValueError("Die Richtung passt nicht zu dieser Buchung.")
        if direction == "in" and wanted != "in":
            # An income becomes a contract only when the page says so (salary and other regular income).
            raise ValueError("Diese Buchung ist eine Einnahme. Bitte „Einnahme“ wählen.")
        booked = date.fromisoformat(tx["booking_date"])
        due_day = booked.day if recurring.BY_KEY[interval].months else None
        if data.get("next_date") not in (None, ""):
            next_date = parse_date(str(data["next_date"]))
            if not next_date:
                raise ValueError("Bitte ein gültiges nächstes Datum angeben.")
        else:
            next_date = recurring.next_due(booked, recurring.BY_KEY[interval], due_day, direction).isoformat()
        next_date = recurring.next_on_or_after({"interval": interval, "next_date": next_date, "direction": direction,
                                                "due_day": due_day}, date.today()) or next_date
        now = utcnow()
        with db.transaction():
            new_id = db.execute(
                """INSERT INTO contracts(key, name, merchant_key, direction, interval, amount_cents, next_date, first_date,
                                         last_date, status, category_id, account_id, manual, occurrences, due_day,
                                         created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 1, 1, ?, ?, ?)""",
                (f"manual:{secrets.token_hex(6)}", name, tx["merchant_key"], direction, interval, tx["amount_cents"],
                 next_date, tx["booking_date"], tx["booking_date"], tx["category_id"], tx["account_id"], due_day, now, now),
            ).lastrowid
            db.execute("UPDATE transactions SET contract_id=?, updated_at=? WHERE id=?", (new_id, now, tx_id))
        refresh(db)  # links the later bookings of this merchant and fills dates and price history
        return {"id": new_id}

    @app.post("/api/contracts")
    async def create_contract(request: Request):
        data = await json_object(request)
        return await run_blocking(create_contract_work, request, data)

    def create_contract_work(request: Request, data: dict):
        if "from_transaction" in data:
            return contract_from_booking(data)
        cents = parse_amount(str(data.get("amount") or ""))
        interval = str(data.get("interval") or "monthly")
        next_date = parse_date(str(data.get("next_date") or ""))
        name = " ".join(data["name"].split()) if isinstance(data.get("name"), str) else ""
        if not cents or interval not in recurring.BY_KEY or not next_date or not name:
            raise ValueError("Bitte Name, Betrag, Rhythmus und nächstes Datum angeben.")
        if len(name) > 80:
            raise ValueError("Der Name darf höchstens 80 Zeichen lang sein.")
        if abs(cents) > MAX_CENTS:
            raise ValueError("Der Betrag ist nicht möglich.")
        if data.get("direction", "out") not in ("in", "out"):
            raise ValueError("Bitte Ausgabe oder Einnahme wählen.")
        category_id = _optional_id(data.get("category_id"), "Unbekannte Kategorie.")
        if category_id and category_id not in Categories.load(db).by_id:
            raise ValueError("Unbekannte Kategorie.")
        account_id = _optional_id(data.get("account_id"), "Konto nicht gefunden.")
        if account_id and not db.scalar("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
            raise ValueError("Konto nicht gefunden.")
        direction = data.get("direction", "out")
        amount = abs(cents) if direction == "in" else -abs(cents)
        # The day of month as entered stays the due day (a weekend shift never moves later dates), and a date that
        # has passed already becomes the next one in the rhythm (a contract by hand has no bookings).
        due_day = int(next_date[8:10]) if recurring.BY_KEY[interval].months else None
        next_date = recurring.next_on_or_after({"interval": interval, "next_date": next_date, "direction": direction,
                                                "due_day": due_day}, date.today()) or next_date
        now = utcnow()
        new_id = db.execute(
            """INSERT INTO contracts(key, name, direction, interval, amount_cents, next_date, last_date, status, category_id,
                                     account_id, manual, occurrences, due_day, created_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, NULL, 'active', ?, ?, 1, 0, ?, ?, ?)""",
            (f"manual:{secrets.token_hex(6)}", name, direction, interval, amount, next_date, category_id, account_id,
             due_day, now, now),
        ).lastrowid
        return {"id": new_id}

    @app.delete("/api/contracts/{contract_id}")
    def delete_contract(contract_id: int):
        with db.transaction():
            if db.execute("DELETE FROM contracts WHERE id=? AND manual=1", (contract_id,)).rowcount:
                db.execute("UPDATE transactions SET contract_id=NULL WHERE contract_id=?", (contract_id,))
        return {"ok": True}

    @app.get("/api/contracts/{contract_id}/letter")
    def cancellation_letter(contract_id: int, reason: str = ""):
        if reason not in ("", "price"):
            raise HTTPException(400, "Unbekannter Kündigungsgrund.")
        row = db.one("SELECT * FROM contracts WHERE id=?", (contract_id,))
        if row is None:
            raise HTTPException(404, "Vertrag nicht gefunden.")
        c = recurring.effective(row)
        notice = recurring.notice(c, date.today())
        last = db.one("SELECT purpose, counterparty, mandate_ref, creditor_id FROM transactions WHERE contract_id=? ORDER BY booking_date DESC LIMIT 1", (contract_id,)) or {}
        number = None
        match = re.search(r"(?i)(kunden-?nr\.?|kundennummer|vertrags?-?nr\.?|vertragsnummer|vertrag|police|mitglieds-?nr\.?|mitgliedschaft|beitragsnr\.?|vers\.-?nr\.?|usc)\s*[:.]?\s*([A-Z0-9][A-Z0-9\-/]{3,})", last.get("purpose") or "")
        if match:
            number = match.group(2)
        owner = db.get_setting("owner_name", "") or "[Dein Name]"
        term_end = notice["effective_term_end"] or c.get("term_end")
        until = f" zum {format_date_de(term_end)}" if term_end else " zum nächstmöglichen Zeitpunkt"
        # No owner address is stored (security-model §3.21): the owner fills in his own lines.
        provider_lines = (c.get("provider_address") or "").splitlines() or ["[Anschrift des Anbieters]"]
        # Paid through PayPal, Klarna & Co.: the letter goes to the provider itself, never to the payment service, and
        # it does not revoke the payment service's mandate (that would stop every other payment through it).
        merchant = normalize_merchant(last.get("counterparty") or "", last.get("purpose") or "")
        via = merchant.via or payment_processor(last.get("counterparty") or "")
        recipient = (c.get("user_name") or c["name"]) if via else (last.get("counterparty") or c["name"])
        # The owner often starts the address with the company's name: then that name is not written twice (SW-03), and
        # an address whose first line names a company (a legal form) never gets the bank's creditor name on top.
        saved = bool(c.get("provider_address"))
        recipient_lines = [] if _same_line(provider_lines[0], recipient) or (saved and _legal_form(provider_lines[0])) \
            else [recipient]
        if reason == "price":
            body = ["hiermit kündige ich meinen Vertrag.", PRICE_SENTENCE]
        else:
            body = [f"hiermit kündige ich meinen Vertrag fristgerecht{until}."]
        lines = [
            owner, "[Straße Hausnummer]", "[PLZ Ort]", "",
            *recipient_lines, *provider_lines, "", f"{date.today().day}.{date.today().month}.{date.today().year}", "",
            f"Kündigung {c['name']}" + (f", Kunden-/Vertragsnummer {number}" if number else ""), "",
            "Sehr geehrte Damen und Herren,", "",
            *body,
            "Bitte bestätigen Sie mir die Kündigung und das Vertragsende schriftlich.",
        ]
        if last.get("mandate_ref") and not via:
            lines.append(f"Das SEPA-Lastschriftmandat (Mandatsreferenz {last['mandate_ref']}) widerrufe ich zum Vertragsende.")
        lines += ["Einer Nutzung meiner Daten für Werbung oder Rückgewinnung widerspreche ich.", "", "Mit freundlichen Grüßen", "", owner]
        subject = f"Kündigung {c['name']}" + (f" ({number})" if number else "")
        text = "\n".join(lines)
        to = c.get("provider_email") or None
        return {"subject": subject, "text": text, "to": to, "reason": reason or None,
                "mailto": mailto_link(to, subject, text) if to and len(text) <= MAILTO_MAX_BODY else None}

    # -- budgets -----------------------------------------------------------------------------

    @app.get("/api/budgets")
    async def list_budgets(offset: int = 0):
        return await heavy(list_budgets_work, offset)

    def list_budgets_work(offset: int = 0):
        today = date.today()
        period = period_at(db, offset, today)
        if period is None:
            raise HTTPException(404, NO_PERIOD)
        # budget_status clamps the days left itself (min(today, period.end)); a past period has none.
        items = budgets.budget_status(db, today, period)
        return {
            "period": period.as_dict(today),
            "offset": offset,
            "items": items,
            # Every booking once: a sub-category budget inside a main-category budget is not added again.
            "total": budgets.budget_total(items),
            "suggestions": budgets.suggestions(db, today),
        }

    @app.put("/api/budgets/{category_id}")
    async def put_budget(category_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(put_budget_work, category_id, request, data)

    def put_budget_work(category_id: int, request: Request, data: dict):
        cents = data["amount_cents"] if isinstance(data.get("amount_cents"), int) and not isinstance(data.get("amount_cents"), bool) \
            else parse_amount(str(data.get("amount") or ""))
        if not cents or cents <= 0 or cents > MAX_CENTS:
            raise ValueError("Bitte einen Betrag angeben.")
        if category_id not in Categories.load(db).by_id:
            raise HTTPException(404, "Kategorie nicht gefunden.")
        # A changed amount applies from the current period on; earlier periods keep theirs (§2.8).
        budgets.set_budget(db, category_id, abs(cents), bool(data.get("rollover")), date.today())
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
        today = date.today()
        result = wealth.networth(db, today)
        visible = {a["id"]: a for a in accounts_payload("WHERE a.hidden=0")}
        for group in result["groups"]:
            group["accounts"] = [visible[a["id"]] for a in group["accounts"] if a["id"] in visible]
        result["positions"] = [{key: p[key] for key in ("id", "account_id", "account_name", "isin", "name", "quantity", "price",
                                                         "value_cents", "cost_cents", "currency", "updated_at")}
                               for p in result["positions"]]
        result["emergency"] = emergency_fund(db, today)
        # Kapitalerträge vs. Sparer-Pauschbetrag (design-spec §7.14).
        # Booked bookings of the year in „Kapitalerträge“ and its sub-categories, split parts counted as parts (a split
        # booking counts only its Kapitalertrag part). Realised gains from sales are not included (not reliably
        # computable from the exports).
        cats = Categories.load(db)
        root = cats.id("kapitalertrag")
        capital = {root} | {row["id"] for row in cats.rows if row["parent_id"] == root}
        hidden = {row["id"] for row in db.all("SELECT id FROM accounts WHERE hidden=1")}
        result["capital_income_ytd"] = sum(
            tx["amount_cents"] for tx in analysis.load_transactions(db, date(today.year, 1, 1), today, parts=True)
            if tx["status"] == "booked" and tx["category_id"] in capital and not tx["is_transfer"]
            and tx["account_id"] not in hidden)
        result["capital_income_year"] = today.year
        result["saver_allowance"] = setting("saver_allowance_cents")
        return result

    @app.get("/api/insights")
    def get_insights():
        return list_insights(db, 100)

    @app.post("/api/insights/{insight_id}/dismiss")
    def dismiss_insight(insight_id: int):
        if db.execute("UPDATE insights SET dismissed=1 WHERE id=?", (insight_id,)).rowcount == 0:
            raise HTTPException(404, "Hinweis nicht gefunden.")
        return {"ok": True}

    @app.post("/api/insights/{insight_id}/restore")
    def restore_insight(insight_id: int):
        """„Rückgängig“ after dismissing: the Hinweis comes back (it is not pushed again)."""
        if db.execute("UPDATE insights SET dismissed=0 WHERE id=?", (insight_id,)).rowcount == 0:
            raise HTTPException(404, "Hinweis nicht gefunden.")
        row = db.one("SELECT * FROM insights WHERE id=?", (insight_id,))
        return public_insight(row)

    # -- Sparziele, Stichwörter, banks, onboarding ------------------------------------------

    @app.get("/api/goals")
    def get_goals(archived: str = "0"):
        if archived not in ("0", "1", "all"):
            raise HTTPException(400, "Ungültiger Filter.")
        return goals.list_goals(db, date.today(), None if archived == "all" else archived == "1")

    @app.get("/api/goals/{goal_id}")
    def get_goal(goal_id: int):
        goal = goals.get_goal(db, goal_id, date.today())
        if goal is None:
            raise HTTPException(404, "Sparziel nicht gefunden.")
        return goal

    @app.post("/api/goals")
    async def create_goal(request: Request):
        data = await json_object(request)
        return await run_blocking(create_goal_work, request, data)

    def create_goal_work(request: Request, data: dict):
        goal_id = goals.create_goal(db, data, date.today())
        refresh_insights(db)
        return goals.get_goal(db, goal_id, date.today())

    @app.patch("/api/goals/{goal_id}")
    async def update_goal(goal_id: int, request: Request):
        data = await json_object(request)
        return await run_blocking(update_goal_work, goal_id, request, data)

    def update_goal_work(goal_id: int, request: Request, data: dict):
        try:
            goals.update_goal(db, goal_id, data, date.today())
        except LookupError:
            raise HTTPException(404, "Sparziel nicht gefunden.") from None
        refresh_insights(db)
        return goals.get_goal(db, goal_id, date.today())

    @app.delete("/api/goals/{goal_id}")
    def delete_goal(goal_id: int):
        if not goals.delete_goal(db, goal_id):
            raise HTTPException(404, "Sparziel nicht gefunden.")
        db.execute("DELETE FROM insights WHERE key LIKE ?", (f"goal:{goal_id}:%",))
        return {"ok": True}

    @app.get("/api/tags")
    def get_tags():
        """Stichwörter as collections: [{tag, count, sum}], most used first."""
        found: dict[str, dict] = {}
        for row in db.all("SELECT tags, amount_cents, excluded, is_transfer FROM transactions WHERE tags<>''"):
            for tag in split_tags(row["tags"]):
                entry = found.setdefault(tag.casefold(), {"spellings": {}, "count": 0, "sum": 0})
                entry["spellings"][tag] = entry["spellings"].get(tag, 0) + 1
                entry["count"] += 1
                if not row["excluded"] and not row["is_transfer"]:
                    entry["sum"] += row["amount_cents"]
        items = [{"tag": max(e["spellings"].items(), key=lambda kv: (kv[1], kv[0]))[0], "count": e["count"], "sum": e["sum"]}
                 for e in found.values()]
        return sorted(items, key=lambda i: (-i["count"], i["tag"].casefold()))

    @app.get("/api/banks")
    def get_banks(q: str = ""):
        return bank_list(q[:60], test_instance=state.config.test_instance, connections=state.sync.list())

    @app.get("/api/onboarding")
    def onboarding():
        """First-run state (design-spec §7.16). Not part of /api/auth/state, which security-model §3.6 keeps minimal."""
        return {
            "intro_seen": setting("intro_seen"),
            "setup_dismissed": setting("setup_dismissed"),
            "salary_confirmed": setting("salary_confirmed"),
            "demo": bool(db.scalar("SELECT 1 FROM accounts WHERE demo=1 LIMIT 1")),
            "has_data": bool(db.scalar("SELECT 1 FROM accounts LIMIT 1")),
            "test_instance": state.config.test_instance,
            # „Beispieldaten ansehen“ only outside the Mac installation (api-contract §3.13).
            "demo_allowed": not state.mac_mode,
            # The Mac's date: the phone's own clock may differ (date inputs, „heute“).
            "today": date.today().isoformat(),
        }

    CATEGORY_FIELDS = ("id", "key", "parent_id", "name", "kind", "icon", "color", "sort", "builtin")
    RULE_FIELDS = ("id", "field", "op", "pattern", "category_id", "amount_sign", "source", "created_at")

    @app.get("/api/categories")
    def get_categories():
        rows = [{key: r.get(key) for key in CATEGORY_FIELDS} for r in Categories.load(db).rows]
        groups = [dict(r, children=[]) for r in rows if r["parent_id"] is None]
        by_id = {g["id"]: g for g in groups}
        for row in rows:
            if row["parent_id"] in by_id:
                by_id[row["parent_id"]]["children"].append(row)
        return groups

    @app.post("/api/categories")
    async def create_category(request: Request):
        data = await json_object(request)
        return await run_blocking(create_category_work, request, data)

    def create_category_work(request: Request, data: dict):
        parent = db.one("SELECT * FROM categories WHERE id=? AND parent_id IS NULL",
                        (_optional_id(data.get("parent_id"), "Bitte Hauptkategorie und Namen angeben.") or 0,))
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
        data = await json_object(request)
        return await run_blocking(rename_category_work, category_id, request, data)

    def rename_category_work(category_id: int, request: Request, data: dict):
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
        rows = db.all(f"SELECT {', '.join(RULE_FIELDS)} FROM rules ORDER BY id DESC")
        for row in rows:
            row["category"] = cats.name(row["category_id"])
            row["merchant"] = db.scalar("SELECT merchant FROM transactions WHERE merchant_key=? LIMIT 1", (row["pattern"],)) if row["field"] == "merchant" else None
            # IBANs leave the server only masked (security-model §3.23): an IBAN rule, or one typed into a text rule.
            if row["field"] == "iban":
                row["pattern"] = mask_iban(row["pattern"]) or ""
            else:
                row["pattern"] = mask_ibans_in_text(row["pattern"])
        return rows

    @app.post("/api/rules")
    async def create_rule(request: Request):
        data = await json_object(request)
        return await run_blocking(create_rule_work, request, data)

    def create_rule_work(request: Request, data: dict):
        pattern = str(data.get("pattern") or "").strip()
        category_id = _optional_id(data.get("category_id"), "Bitte Suchtext und Kategorie angeben.") or 0
        amount_sign = data.get("amount_sign") or 0
        if amount_sign not in (-1, 0, 1) or isinstance(amount_sign, bool):
            raise ValueError("Ungültiges Vorzeichen.")
        if not pattern or category_id not in Categories.load(db).by_id:
            raise ValueError("Bitte Suchtext und Kategorie angeben.")
        db.execute(
            "INSERT OR REPLACE INTO rules(field, op, pattern, category_id, amount_sign, source, created_at) VALUES('text', 'contains', ?, ?, ?, 'user', ?)",
            (pattern[:100], category_id, amount_sign, utcnow()),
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
        return connection_list()

    def refuse_on_test_instance() -> None:
        if state.config.test_instance:
            raise HTTPException(403, "In der Testversion im Internet ist der Bankzugang aus Sicherheitsgründen aus. "
                                     "Deine echten Konten verbindest du in Kassensturz auf deinem Mac.")

    @app.patch("/api/connections/{connection_id}")
    async def update_connection(connection_id: int, request: Request):
        # Only the name and automatic syncing; a credential is never accepted over the network.
        data = await json_object(request)
        return await run_blocking(update_connection_work, connection_id, request, data)

    def update_connection_work(connection_id: int, request: Request, data: dict):
        if set(data) - {"name", "auto_sync"}:
            raise HTTPException(400, ONLY_NAME_AND_AUTO_SYNC)
        if "name" in data:
            require_step_up(request)
        state.sync.update(connection_id, data.get("name"), data.get("auto_sync"))
        return {"ok": True}

    @app.delete("/api/connections/{connection_id}")
    def delete_connection(connection_id: int, request: Request, delete_data: bool = False):
        require_step_up(request)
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
        return job_payload(state.sync.start_sync(connection_id))

    @app.post("/api/sync-all")
    def sync_all():
        if not state.security.unlocked:
            raise VaultLocked("Bitte einmal mit deinem Passwort anmelden.")
        jobs = [job_payload(state.sync.start_sync(r["id"])) for r in db.all("SELECT id FROM connections WHERE type<>'demo' ORDER BY id")]
        return {"jobs": jobs}

    @app.post("/api/connections/{connection_id}/authorize")
    def authorize_connection(connection_id: int, request: Request):
        """Start the consent at the bank. 409 unless there is none or it ends within 14 days."""
        refuse_on_test_instance()
        require_step_up(request)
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
        # No link back (OWN-10): it would open Safari, not the Home-Screen app, which carries on by itself.
        count = int(result["accounts"])
        return HTMLResponse(_page(f"Fertig: {count} {'Konto' if count == 1 else 'Konten'} verbunden.",
                                  _esc(CALLBACK_BACK_TO_APP), success=True))

    @app.get("/api/jobs")
    def list_jobs():
        return [job_payload(j) for j in state.jobs.active()]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Vorgang nicht gefunden.")
        return job_payload(job)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = state.jobs.get(job_id)
        if job:
            job.cancel()
        return {"ok": True}

    # -- import and export -------------------------------------------------------------------

    @app.post("/api/import/csv")
    async def import_csv(request: Request):
        if state.config.test_instance:
            # Real bank data never lands in a public test copy by mistake (security-model §3.20).
            raise HTTPException(403, "In der Testversion lassen sich keine Kontoauszüge einlesen. Deine echten Umsätze "
                                     "liest Kassensturz auf deinem Mac ein.")
        # The raw body (BodyLimit capped it); the form is parsed in the worker with the file, so the event loop never
        # parses an upload and keeps answering other requests.
        body = await request.body()
        return await run_blocking(import_csv_upload, body, request.headers.get("content-type", ""))

    def import_csv_upload(body: bytes, content_type: str) -> dict:
        data, account_id = read_import_form(body, content_type)
        if len(data) > MAX_CSV_FILE:
            raise ValueError("Die Datei ist zu groß.")
        return import_csv_file(data, account_id)

    def import_csv_file(data: bytes, account_id: Optional[int]) -> dict:
        """One export into its account(s) (api-contract §3.15). A Finanzguru export holds several accounts: each part
        goes into its own one. Everything that would refuse the file is checked before anything is stored."""
        parts = parse_csv_parts(data)
        rows = sum(len(part.transactions) for part in parts)
        if rows > MAX_CSV_ROWS:
            raise ValueError(CSV_TOO_MANY_ROWS)
        if not rows:
            raise ValueError(" ".join(w for part in parts for w in part.warnings) or "Keine Buchungen gefunden.")
        first = parts[0]
        if first.format == "finanzguru" and len([p for p in parts if p.transactions]) > FINANZGURU_MAX_ACCOUNTS:
            raise ValueError(FINANZGURU_TOO_MANY)  # SEC4-04: no file creates an unlimited number of accounts
        if account_id:
            target = db.one("SELECT demo, institution, type, connection_id, external_id, iban FROM accounts WHERE id=?",
                            (account_id,))
            if target is None:
                raise ValueError("Konto nicht gefunden.")
            if target["demo"]:
                # Removing the sample data deletes its accounts: real bookings never go there (api-contract §3.15).
                raise ValueError(DEMO_ACCOUNT_REFUSED)
            if first.format == "finanzguru" and len(parts) > 1:
                raise ValueError(FINANZGURU_MANY_ACCOUNTS)
            if first.format == "traderepublic" and not tr_cash_account(target):
                # Its balance is the sum of the whole export: it would overwrite another account's balance (RT3-02).
                raise ValueError(TR_TARGET_REFUSED)
            check_own_iban(parts, account_id, target["iban"])
            check_own_card(parts, target)
            check_cash_book(parts, account_id)
            destinations = [(part, account_id, None) for part in parts if part.transactions]
        else:
            destinations = check_distinct_targets(parts)
        with db.transaction():
            # All or nothing (SEC4-03): a failing part takes back every account and booking of the file. Each part goes
            # exactly where the check above resolved it: the import never resolves again (SEC4-01).
            results = [import_part(part, known, external) for part, known, external in destinations]
        stats = refresh(db)
        warnings: list[str] = []
        for part in parts:
            for warning in part.warnings:
                if warning not in warnings:
                    warnings.append(warning)
        for result in results:
            for warning in result["warnings"]:
                if warning not in warnings:
                    warnings.append(warning)
        names = {row["id"]: row["name"] for row in db.all(
            f"SELECT id, name FROM accounts WHERE id IN ({','.join('?' * len(results))})", [r["id"] for r in results])}
        main = results[0]
        return {"format": first.label, "account_id": main["id"], "created": main["created"],
                "inserted": sum(r["inserted"] for r in results), "skipped": sum(r["skipped"] for r in results),
                "warnings": [mask_ibans_in_text(w) for w in warnings],
                "contracts": stats["contracts"]["contracts"],
                "depot_account_id": next((r["depot"] for r in results if r["depot"]), None),
                "accounts": [{"id": r["id"], "name": account_label(names.get(r["id"])), "created": r["created"],
                              "inserted": r["inserted"], "skipped": r["skipped"]} for r in results]}

    def check_own_iban(parts: list, account_id: int, target_iban: Optional[str]) -> None:
        """SEC4-02: a file that names its own IBAN goes only into the account with that IBAN, or into one without IBAN
        when no other real account has it. Raises before anything is stored."""
        chosen = normalize_iban(target_iban) if target_iban else ""
        others = None
        for part in parts:
            own = normalize_iban(part.iban) if part.iban else ""
            if not own:
                continue
            if chosen:
                refused = chosen != own
            else:
                if others is None:
                    others = {normalize_iban(row["iban"]) for row in db.all(
                        "SELECT iban FROM accounts WHERE demo=0 AND id<>? AND iban IS NOT NULL AND iban<>''", (account_id,))}
                refused = own in others
            if refused:
                raise ValueError(OTHER_ACCOUNT_REFUSED.format(masked=mask_iban(own)))

    def check_own_card(parts: list, target: dict) -> None:
        """SEC4-02: a credit-card file goes only into a credit account, and never into the card account an import made
        for another card (csv:card:NNNN / csv:kreditkarte:NNNN). Raises before anything is stored."""
        match = re.fullmatch(r"csv:(?:card|kreditkarte):(\d{4})", str(target["external_id"] or ""))
        for part in parts:
            if not part.transactions or part.account_type != "credit":
                continue
            if target["type"] != "credit" or (match and part.card_last4 and match.group(1) != part.card_last4):
                masked = f"··{part.card_last4}" if part.card_last4 else "Kreditkarte"
                raise ValueError(OTHER_ACCOUNT_REFUSED.format(masked=masked))

    def check_cash_book(parts: list, account_id: int) -> None:
        """RN4-03 for the import: the owner's cash book takes no bank export (a file naming an IBAN or a card number)
        and no booking from before its first day. Raises before anything is stored."""
        book = analysis.cash_accounts({a["id"]: a for a in db.all("SELECT * FROM accounts")}).get(0)
        if book is None or book["id"] != account_id:
            return
        for part in parts:
            if part.iban:
                raise ValueError(OTHER_ACCOUNT_REFUSED.format(masked=mask_iban(part.iban)))
            if part.card_last4:
                raise ValueError(OTHER_ACCOUNT_REFUSED.format(masked=f"··{part.card_last4}"))
        created = str(book["created_at"] or "")[:10]
        if created and any(str(t["booking_date"]) < created for part in parts for t in part.transactions):
            raise ValueError(cash_before_first_day(created))

    def check_distinct_targets(parts: list) -> list:
        """SEC4-01: every part of a file lands in its own account; two parts that would share one (the same existing
        account or the same new key) refuse the file before anything is stored. Returns each part's destination as
        (part, existing account id or None, external_id of the account to find or make or None): the import uses
        exactly these, so an account an earlier part creates can never take a later part."""
        seen: set[tuple[str, object]] = set()
        out: list = []
        for part in parts:
            if not part.transactions:
                continue
            existing = csv_target_account(part)
            key: tuple[str, object] = ("id", existing)
            external = None
            if existing is None:
                external = csv_new_external(part)
                # ensure_account would find an earlier import's account by that key.
                existing = db.scalar("SELECT id FROM accounts WHERE connection_id IS NULL AND external_id=? AND demo=0",
                                     (external,))
                key = ("id", existing) if existing is not None else ("new", external)
            if key in seen:
                raise ValueError(FINANZGURU_SAME_ACCOUNT)
            seen.add(key)
            out.append((part, existing, external))
        return out

    def tr_cash_account(account: dict) -> bool:
        """The Trade Republic cash account a TR export may go into: made by an import, institution Trade Republic."""
        return (account["institution"] == "Trade Republic" and account["type"] == "giro"
                and account["connection_id"] is None and str(account["external_id"] or "").startswith("csv:"))

    def import_part(parsed, account_id: Optional[int], external: Optional[str] = None) -> dict:
        """The bookings of one account of an export, into the destination resolved before the import: `account_id`,
        or with `external` the account with that key (made now when `account_id` is None). Returns {id, created,
        inserted, skipped, warnings, depot}."""
        created = False
        if external is not None:
            # The automatic recognition only ever picks a real account, never one of the sample household.
            created = account_id is None
            account_id = csv_new_account(parsed, external)
        if account_id is None:
            raise ValueError("Konto nicht gefunden.")
        source = "finanzguru" if parsed.format == "finanzguru" else "csv"
        before_oldest = db.scalar("SELECT MIN(booking_date) FROM transactions WHERE account_id=? AND status='booked'",
                                  (account_id,))
        result = upsert_transactions(db, account_id, parsed.transactions, source)
        if parsed.shared:
            db.execute("UPDATE accounts SET shared=1 WHERE id=?", (account_id,))
        account = db.one("SELECT balance_date, connection_id FROM accounts WHERE id=?", (account_id,))
        warnings: list[str] = []
        depot = None
        if parsed.format == "traderepublic":
            # The export is the whole history: the cash balance is the sum of every booked cash booking, dated by the
            # newest one. An export that does not reach back to the oldest booking makes that sum too small.
            total, newest, oldest = db.one(
                "SELECT COALESCE(SUM(amount_cents), 0) AS total, MAX(booking_date) AS newest, MIN(booking_date) AS oldest "
                "FROM transactions WHERE account_id=? AND status='booked'", (account_id,)).values()
            file_oldest = min((t["booking_date"] for t in parsed.transactions), default=None)
            if newest and account["connection_id"] is None:
                if int(total) >= 0:
                    set_balance(db, account_id, int(total), newest)
                else:
                    # Trade Republic cash is never negative: the export is incomplete. The old balance stays (RT3-02).
                    warnings.append(TR_WHOLE_PERIOD)
            if before_oldest and file_oldest and file_oldest > before_oldest and TR_WHOLE_PERIOD not in warnings:
                warnings.append(TR_WHOLE_PERIOD)
            # Depot holdings from the whole imported trade history of this account (security-model §3.1).
            holdings = tr_holdings(db, account_id)
            depot = holdings["account_id"]
            warnings += holdings["warnings"]
        elif parsed.balance_cents is not None and parsed.balance_date and account["connection_id"] is None \
                and (not account["balance_date"] or parsed.balance_date >= account["balance_date"]):
            # Only a balance the file really holds, dated by the file (never today); a newer stored one stays.
            set_balance(db, account_id, parsed.balance_cents, parsed.balance_date)
        return {"id": account_id, "created": created, **result, "warnings": warnings, "depot": depot}

    def csv_target_account(parsed) -> Optional[int]:
        """The real account an export belongs to: by its own IBAN; a credit card by type and the card's last four
        digits; Trade Republic as its one account; a file without IBAN by the account remembered for its bank."""
        row = None
        if parsed.iban:
            row = db.one("SELECT id FROM accounts WHERE iban=? AND demo=0 ORDER BY id LIMIT 1", (normalize_iban(parsed.iban),))
        if row is None and parsed.account_type == "credit" and parsed.card_last4:
            # The card's own key first; another import key with the same last four digits only of a card account
            # without IBAN (a card with an IBAN is found by its IBAN, never by its digits: SEC4-01).
            key = f"csv:card:{parsed.card_last4}"
            row = db.one("""SELECT id FROM accounts WHERE type='credit' AND demo=0 AND connection_id IS NULL
                            AND (external_id=? OR (external_id LIKE 'csv:%' AND substr(external_id, -4)=?
                                                   AND (iban IS NULL OR iban='')))
                            ORDER BY external_id=? DESC, id LIMIT 1""",
                         (key, parsed.card_last4, key))
        if row is None and parsed.format == "finanzguru" and not parsed.iban and parsed.account_type != "credit":
            # A Finanzguru account without IBAN: the account an earlier Finanzguru import made for that name …
            row = db.one("SELECT id FROM accounts WHERE connection_id IS NULL AND external_id=? AND demo=0",
                         (f"csv:finanzguru:{alnum_key(parsed.name or '')[:40]}",))
            if row is None and parsed.ref_last4:
                # … or a Girokonto/Tagesgeld an import before round 4 keyed by the reference's last four digits
                # (V4-back-01): found again, never a second account. A card under that key is never taken.
                row = db.one("""SELECT id FROM accounts WHERE connection_id IS NULL AND demo=0 AND type<>'credit'
                                AND external_id=?""", (f"csv:card:{parsed.ref_last4}",))
            return row["id"] if row else None
        if row is None and parsed.format == "traderepublic":
            row = db.one("SELECT id FROM accounts WHERE institution='Trade Republic' AND type='giro' AND demo=0 ORDER BY id LIMIT 1")
        if row is None and not parsed.iban and parsed.account_type != "credit" and parsed.format != "traderepublic":
            row = db.one("SELECT id FROM accounts WHERE connection_id IS NULL AND external_id=? AND demo=0",
                         (f"csv:bank:{parsed.bank or 'unbekannt'}",))
        return row["id"] if row else None

    def card_external(last4: str) -> str:
        """The key of a new card account: csv:card:{last4}, or csv:kreditkarte:{last4} when an import before round 4
        gave that key to a Girokonto/Tagesgeld without IBAN (V4-back-01) — the card's bookings never go there.
        csv_target_account finds csv:kreditkarte:{last4} again by its last four digits."""
        key = f"csv:card:{last4}"
        kind = db.scalar("SELECT type FROM accounts WHERE connection_id IS NULL AND external_id=? AND demo=0", (key,))
        return f"csv:kreditkarte:{last4}" if kind is not None and kind != "credit" else key

    def csv_new_external(parsed) -> str:
        """The `external_id` of the account `csv_new_account` makes for an export."""
        if parsed.format == "finanzguru" and parsed.name:
            if parsed.iban:
                return f"csv:{normalize_iban(parsed.iban)}"
            if parsed.card_last4:  # only a credit card (SEC4-01)
                return card_external(parsed.card_last4)
            return f"csv:finanzguru:{alnum_key(parsed.name)[:40]}"
        if parsed.format == "traderepublic":
            return "csv:Trade Republic Konto"
        if parsed.account_type == "credit":
            return card_external(parsed.card_last4) if parsed.card_last4 else "csv:card"
        if parsed.iban:
            return f"csv:{normalize_iban(parsed.iban)}"
        return f"csv:bank:{parsed.bank or 'unbekannt'}"

    def csv_new_account(parsed, external: Optional[str] = None) -> int:
        """A new account for an export (or the one with the key `external` resolved before the import). Its name never
        comes from the file name and never holds an IBAN."""
        bank = parsed.bank or ""
        if parsed.format == "finanzguru" and parsed.name:
            # Finanzguru names each account („ING Extra-Konto“); an IBAN in that name is masked (account_label).
            name = parsed.name
        elif parsed.format == "traderepublic":
            name = "Trade Republic Konto"
        elif parsed.account_type == "credit":
            last4 = parsed.card_last4 or ""
            name = f"{bank} Kreditkarte ··{last4}".strip() if last4 else f"{bank} Kreditkarte".strip()
        elif parsed.iban:
            name = f"{bank} Konto ··{parsed.iban[-4:]}" if bank else f"Importiertes Konto ··{parsed.iban[-4:]}"
            if parsed.account_type == "savings":
                name = name.replace("Konto", "Tagesgeld", 1)
        else:
            name = f"{bank} Konto" if bank else "Importiertes Konto"
        name = account_label(name)
        return ensure_account(db, connection_id=None, external_id=external or csv_new_external(parsed), name=name,
                              institution=bank or "Import", type=parsed.account_type, iban=parsed.iban,
                              shared=parsed.shared)

    # No export over the network (security-model §3.13): the CSV export is `kassensturz export` in the
    # Terminal, backups are written encrypted on the Mac. The app shows only their status.

    @app.get("/api/backup/status")
    def backup_status():
        """„Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte: 1. Dez., 3:02 Uhr.“ No file names, no paths,
        no command inside a text: the command to copy is `command` / `export_command` (api-contract §3.15)."""
        info = backup_module.status(db, state.config.backups)
        last = info["last_at"]
        command = None
        if state.config.test_instance:
            text = selfcheck.BACKUPS_ONLY_ON_MAC
        elif not info["set_up"]:
            text = "Die verschlüsselten Sicherungen sind noch nicht eingerichtet. Richte sie einmal am Mac ein."
            command = selfcheck.BACKUP_COMMAND
        elif last:
            moment = datetime.fromisoformat(last.replace("Z", "+00:00"))
            text = f"Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte: {format_moment_de(moment)}."
        else:
            text = "Sicherungen legt der Mac jeden Tag verschlüsselt an. Es gibt noch keine."
        return {"set_up": info["set_up"], "last_at": last, "count": info["count"],
                "old_password_count": len(info["old_key_files"]), "text": text, "command": command,
                "export_text": "Eine Tabelle aller Umsätze erstellst du am Mac.", "export_command": "kassensturz export"}

    @app.get("/api/mail/status")
    def mail_status():
        """Belege aus dem Yahoo-Postfach (build-plan §4): status only. The app has no form for it; the app
        password is entered only in the Mac's Terminal (`kassensturz yahoo einrichten`) and never reaches
        this server. No address beyond a masked one, no mail text."""
        from .. import mail_import

        info = mail_import.status(state.config.data_dir, mac=state.mac_mode, db=db)
        return {key: info[key] for key in ("available", "configured", "address", "state", "last_run", "count",
                                           "imported", "error", "stale", "text", "command")}

    @app.get("/api/security/status")
    def security_status():
        """Einstellungen › Sicherheit: the self-check (security-model §4.7), in table order."""
        checks = state.checks.snapshot()
        devices, note = pinned_devices()
        return {"mode": state.config.mode, "checks": checks,
                "red": sum(1 for c in checks if c["effect"] == "red" and c["status"] == "fail"),
                "warnings": sum(1 for c in checks if c["status"] in ("warn", "unknown")),
                "devices": devices, "devices_note": note}

    def pinned_devices() -> tuple[list[dict], Optional[str]]:
        """The devices that may open Kassensturz (security-model §3.5), read-only: they change only in the Mac's
        Terminal (`kassensturz geraete`). `last_seen`: the last use of Kassensturz from that device in a session
        that still exists, else null. Outside the Mac installation: none, with the reason."""
        if not state.mac_mode:
            return [], DEVICES_ONLY_ON_MAC
        pins = tailnet.load_pins(db)
        if pins is None:
            return [], DEVICES_NOT_SET_UP
        raw = db.get_setting(tailnet.SETTING) or {}
        extra = {item.get("stable_id"): item for item in raw.get("devices") or [] if isinstance(item, dict)}
        seen: dict[str, str] = {}
        for session in state.security.list_sessions():
            name, used = session.get("device"), session.get("last_used")
            if isinstance(name, str) and isinstance(used, str) and used > seen.get(name, ""):
                seen[name] = used
        out = []
        for device in pins.devices:
            os_name = extra.get(device.stable_id, {}).get("os")
            out.append({"name": device.name or device.stable_id,
                        "os": " ".join(os_name.split())[:40] if isinstance(os_name, str) else "",
                        "this_mac": pins.self_stable_id is not None and device.stable_id == pins.self_stable_id,
                        "last_seen": seen.get(device.name) if device.name else None})
        return out, (None if out else DEVICES_NONE)

    # -- settings ----------------------------------------------------------------------------

    # Owner settings with their defaults (design-spec §7.1). There is no `owner_address` (security-model §3.21).
    SETTINGS = {"period_mode": "salary", "buffer_cents": 0, "owner_name": "", "partner_name": "", "emergency_months": 3,
                "sync_hours": None, "auto_sync": True, "reserve_in_free": False, "low_balance_cents": None, "push_types": {},
                "saver_allowance_cents": 100000, "intro_seen": False, "setup_dismissed": False, "salary_confirmed": False,
                "push_details": False, "idle_lock_minutes": 5}

    def setting(key: str) -> Any:
        """A setting as the API reports it: the stored value when it is valid, else the default."""
        default = SETTINGS[key]
        if key == "push_types":
            return push.push_types(db)
        value = db.get_setting(key, default)
        try:
            return validate_setting(key, value)
        except (ValueError, TypeError):
            return default

    def validate_setting(key: str, value: Any) -> Any:
        if key == "period_mode":
            match = re.fullmatch(r"day:(\d{1,2})", value) if isinstance(value, str) else None
            if not (value in ("salary", "calendar") or (match and 1 <= int(match.group(1)) <= 28)):
                raise ValueError("Unbekannter Zeitraum.")
            return value
        if key == "saver_allowance_cents":
            # Sparer-Pauschbetrag: 1.000 € alone, 2.000 € for a joint assessment. Nothing else (a JSON integer).
            if isinstance(value, bool) or not isinstance(value, int) or value not in SAVER_ALLOWANCES:
                raise ValueError("Sparer-Pauschbetrag: bitte 1.000 € oder 2.000 € wählen.")
            return value
        if key == "buffer_cents":
            if value in (None, ""):
                value = 0
            if isinstance(value, bool) or not isinstance(value, (int, float, str)) or not str(value).strip().lstrip("-").isdigit():
                raise ValueError("Bitte einen Betrag in Cent angeben.")
            value = int(str(value).strip())
            if not 0 <= value <= MAX_CENTS:
                raise ValueError("Der Betrag ist nicht möglich.")
            return value
        if key == "emergency_months":
            if isinstance(value, bool) or not str(value or 0).strip().isdigit() or not 0 <= int(str(value or 0)) <= 24:
                raise ValueError("Bitte 0 bis 24 Monate angeben.")
            return int(str(value or 0))
        if key == "sync_hours":
            # PSD2: at most four unattended fetches a day, so every 6, 12 or 24 hours; null = the default (6).
            if value is None:
                return None
            hours = sync_hours_value(value)
            if hours is None:
                raise ValueError(SYNC_HOURS_TEXT)
            return hours
        if key == "auto_sync":
            return _bool(value, "Automatisch abrufen")
        if key in ("owner_name", "partner_name"):
            text = " ".join(str(value or "").split())
            if len(text) > 80:
                raise ValueError("Der Name darf höchstens 80 Zeichen lang sein.")
            return text
        if key in ("reserve_in_free", "intro_seen", "setup_dismissed", "salary_confirmed", "push_details"):
            return _bool(value, "Einstellung")
        if key == "idle_lock_minutes":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 15:
                raise ValueError("Automatisch sperren: bitte 1 bis 15 Minuten.")
            return value
        if key == "low_balance_cents":
            return _cents_or_none(value, "Kontowecker")
        if key == "push_types":
            return push.validate_push_types(value)
        raise ValueError("Unbekannte Einstellung.")

    @app.get("/api/settings")
    def get_settings():
        values = {key: setting(key) for key in SETTINGS}
        # Read-only here: only `kassensturz auto-entsperren` in the Terminal switches it (security-model §3.10).
        auto = keychain_module.status(db, state.keychain)
        values["auto_unlock"] = auto["on"]
        values["auto_unlock_text"] = auto["text"]
        values["auto_unlock_command"] = auto["command"]  # the Terminal command to switch it, or null
        # Without the macOS user name (security-model §3.23); there is no Apple Pay file setting any more (§3.15).
        values["data_dir"] = home_relative(state.config.data_dir)
        values["version"] = PROGRAM_VERSION  # read-only: the program version, for the Einstellungen footer
        return values

    # Keys PATCH /api/settings accepts besides SETTINGS; anything else is refused (fail closed), so
    # e.g. an `owner_address` (security-model §3.21, §3.23) or a file path can never be stored by a client.
    SETTINGS_EXTRA: tuple = ()

    @app.patch("/api/settings")
    async def patch_settings(request: Request):
        data = await json_object(request)
        return await run_blocking(patch_settings_work, request, data)

    def patch_settings_work(request: Request, data: dict):
        if "auto_unlock" in data:
            raise HTTPException(400, AUTO_UNLOCK_IN_TERMINAL)
        unknown = [key for key in data if key not in SETTINGS and key not in SETTINGS_EXTRA]
        if unknown:
            raise HTTPException(400, "Unbekannte Einstellung.")
        changes = {key: validate_setting(key, data[key]) for key in SETTINGS if key in data}
        # Step-up (security-model §3.7, §3.11): amounts on the lock screen, a longer idle lock.
        if changes.get("push_details") is True and setting("push_details") is not True:
            require_step_up(request)
        if "idle_lock_minutes" in changes and changes["idle_lock_minutes"] * 60 > idle_seconds(db):
            require_step_up(request)
        for key, value in changes.items():
            if key == "push_types":
                stored = db.get_setting("push_types", {}) or {}
                value = {**(stored if isinstance(stored, dict) else {}), **value}  # one switch at a time
            db.set_setting(key, value)
        if any(k in data for k in ("owner_name", "partner_name")):
            refresh(db, full=True)
        else:
            refresh_insights(db)
        return {"ok": True}

    # -- push notifications ------------------------------------------------------------------

    @app.get("/api/push")
    def push_state(request: Request):
        # Creates nothing (no state change on GET): the key pair is made when the vault is unlocked.
        info = session_of(request)
        return {"available": push.available(), "public_key": push.public_key(db),
                "amounts": db.get_setting("push_details", False) is True,
                "devices": push.devices(db, info.id if info else None)}

    @app.post("/api/push/subscribe")
    async def push_subscribe(request: Request, background: BackgroundTasks):
        """A new device for Mitteilungen: step-up; bound to this session; the other devices are told."""
        info = require_step_up(request)
        data = await json_object(request)
        if push.ensure_keys(db, state.security) is None:
            raise VaultLocked(VAULT_LOCKED_PUSH)
        label = " ".join(str(data.get("label") or "").split())[:60] or device_label(request.headers.get("user-agent"))
        item = push.subscribe(db, data.get("subscription"), label, session_id=info.id)
        state.security.set_session_push(info, item["id"])
        background.add_task(push.send, db, "new_push_device", push.SECURITY_PAGE, vault=state.security,
                            exclude={item["id"]})
        return {"devices": len(push.devices(db)), "id": item["id"]}

    @app.post("/api/push/check")
    async def push_check(request: Request):
        """Stale-subscription cleanup on every app start (security-model §3.11)."""
        data = await json_object(request)
        info = session_of(request)
        return {"known": push.check(db, data.get("endpoint"), info.id if info else None),
                "public_key": push.public_key(db)}

    @app.post("/api/push/unsubscribe")
    async def push_unsubscribe(request: Request):
        push.unsubscribe(db, (await json_object(request)).get("endpoint"))
        return {"ok": True}

    @app.delete("/api/push/devices/{device_id}")
    def push_remove_device(device_id: str):
        """„Entfernen" on the Sicherheit page. No step-up: it only protects."""
        if not push.remove_device(db, device_id):
            raise HTTPException(404, "Gerät nicht gefunden.")
        return {"ok": True}

    @app.post("/api/push/devices/{device_id}/confirm")
    def push_confirm_device(device_id: str, request: Request):
        """The owner confirms a device: only then may it show amounts (step-up)."""
        require_step_up(request)
        if not push.confirm_device(db, device_id):
            raise HTTPException(404, "Gerät nicht gefunden.")
        return {"ok": True}

    @app.post("/api/push/test")
    def push_test():
        if push.subscriptions(db) and not push.can_send(db, state.security):
            raise VaultLocked(VAULT_LOCKED_PUSH)
        sent = push.send(db, "test", "/#/start", vault=state.security)
        if not sent:
            raise ValueError("Die Mitteilung kam nicht an. Ist das Gerät noch angemeldet?")
        return {"sent": sent}

    # -- Apple Pay ---------------------------------------------------------------------------

    # Apple Pay (security-model §3.15): only the token's hash is stored; the link is shown once.
    wallet_calls: list[float] = []
    wallet_lock = threading.Lock()

    def wallet_rate_ok() -> bool:
        now = time.monotonic()
        with wallet_lock:
            while wallet_calls and now - wallet_calls[0] > 3600:
                wallet_calls.pop(0)
            if len(wallet_calls) >= WALLET_RATE:
                return False
            wallet_calls.append(now)
            return True

    @app.get("/api/wallet")
    def get_wallet():
        """No link here (it exists only as a hash) and no state change."""
        events = db.all("SELECT id, ts, merchant, amount_cents, card, tx_id, pending_tx_id FROM wallet_events ORDER BY ts DESC LIMIT 30")
        cards = sorted({e["card"] for e in db.all("SELECT DISTINCT card FROM wallet_events WHERE card<>''")})
        return {
            "has_link": isinstance(db.get_setting("wallet_token_hash"), str),
            # The link was ended by the Notfall-Sperre or „Überall abmelden“ (OWN-02); null after a new one.
            "revoked_at": revoked if isinstance(revoked := db.get_setting(emergency.WALLET_REVOKED), str) else None,
            "available": not state.config.test_instance,
            "cards": cards,
            "mapping": db.get_setting("wallet_cards", {}) or {},
            "default_account": db.get_setting("wallet_default_account"),
            "events": events,
        }

    @app.post("/api/wallet/token")
    def new_wallet_token(request: Request):
        """„Link erstellen“ / „Link erneuern“ (step-up): a new link, shown this once; the old one stops working."""
        if state.config.test_instance:
            raise HTTPException(403, "In der Testversion gibt es keinen Apple-Pay-Link.")
        require_step_up(request)  # security-model §3.7
        token = secrets.token_urlsafe(24)
        with db.transaction():
            db.execute("DELETE FROM settings WHERE key IN ('wallet_token', ?)", (emergency.WALLET_REVOKED,))
            db.set_setting("wallet_token_hash", wallet_token_hash(token))
        return {"path": f"/api/hooks/wallet/{token}", "detail": WALLET_LINK_ONCE}

    @app.patch("/api/wallet")
    async def patch_wallet(request: Request):
        data = await json_object(request)
        return await run_blocking(patch_wallet_work, request, data)

    def patch_wallet_work(request: Request, data: dict):
        if set(data) - {"mapping", "default_account"}:
            # The iCloud text file is gone (security-model §3.15); a path is never set over the network.
            raise HTTPException(400, "Dieses Feld lässt sich hier nicht ändern.")
        if "mapping" in data:
            db.set_setting("wallet_cards", {str(k)[:60]: _id(v, "Konto nicht gefunden.")
                                            for k, v in body_of(data["mapping"]).items() if v})
        if "default_account" in data:
            db.set_setting("wallet_default_account", _optional_id(data["default_account"], "Konto nicht gefunden."))
        return {"ok": True}

    @app.post("/api/hooks/wallet/{token}")
    async def wallet_hook(token: str, request: Request):
        expected = db.get_setting("wallet_token_hash")
        if state.config.test_instance or not isinstance(expected, str) or len(token) > 128 or \
                not hmac.compare_digest(wallet_token_hash(token), expected):
            return JSONResponse({"detail": "Unbekannter Link."}, status_code=404)
        if not wallet_rate_ok():
            return JSONResponse({"detail": "Zu viele Zahlungen in kurzer Zeit. Später noch einmal."}, status_code=429)
        raw = await request.body()
        if len(raw) > 20000:
            return JSONResponse({"detail": "Zu groß."}, status_code=413)
        return await run_blocking(wallet_hook_work, raw)

    def wallet_hook_work(raw: bytes):
        result = wallet.ingest(db, raw)
        if result is None:
            return JSONResponse({"detail": "Kein Betrag erkannt."}, status_code=422)
        refresh_insights(db)
        return {"ok": True, "transaction_id": result["transaction_id"]}

    # -- demo and maintenance ----------------------------------------------------------------

    @app.post("/api/demo/load")
    def demo_load():
        if state.mac_mode:
            # Sample data never enters a real installation (api-contract §3.13): the test copy shows it.
            raise HTTPException(403, DEMO_NOT_ON_MAC)
        if db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1"):
            raise ValueError("Beispieldaten gibt es nur, solange keine echten Konten verbunden sind.")
        return load_demo(db)

    @app.post("/api/demo/remove")
    def demo_remove():
        if state.config.test_instance:
            # The sample household is shared by every visitor of the test copy (security-model §3.20).
            raise HTTPException(403, "In der Testversion bleiben die Beispieldaten für alle Besucher.")
        remove_demo(db)
        return {"ok": True}

    @app.post("/api/refresh")
    def refresh_all():
        return refresh(db, full=True)

    # -- static web app ----------------------------------------------------------------------
    # From memory: `/` is index.html; index.html and sw.js carry the build id; every file says no-cache (the phone
    # revalidates with the ETag) and text files over 1 KB go out gzip-compressed when the client accepts it.

    app.state.web = WebBundle(WEB_DIR, PROGRAM_VERSION)
    app.mount("/", WebFiles(app.state.web), name="web")
    return app


def to_day(value: str) -> int:
    return int(str(value)[8:10])


_LEGAL_FORM = re.compile(r"(?i)(?<![\w.])(gmbh|mbh|ag|ohg|kg|se|ug|ltd|inc|e\.\s?v)(?![\w])\.?")
SAME_COMPANY = 0.8  # Jaccard similarity of two company lines' words from which they name the same company


def _company_words(text: Any) -> set[str]:
    """The words of a company line: folded (case, umlauts, accents), „+“, „&“ and „und“ the same word, no punctuation."""
    folded = fold(str(text or "")).replace("+", " und ").replace("&", " und ")
    return set(re.findall(r"[a-z0-9]+", folded))


def _same_line(a: Any, b: Any) -> bool:
    """Two address lines that name the same company (SW-03): equal word sets, or a Jaccard similarity ≥ 0.8.
    „Telefonica Germany GmbH + Co. OHG“ = „Telefónica Germany GmbH & Co. OHG“."""
    first, second = _company_words(a), _company_words(b)
    if not first or not second:
        return False
    return first == second or len(first & second) / len(first | second) >= SAME_COMPANY


def _legal_form(line: Any) -> bool:
    """The line names a company: it holds a legal form (GmbH, mbH, AG, OHG, KG, SE, UG, e.V., Ltd, Inc)."""
    return bool(_LEGAL_FORM.search(str(line or "")))


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# The page after the bank in the app's own look (OWN-10): the system font, the colours of web/styles.css (--bg, --ink,
# --tint, light and dark), an inline check mark, no external resource (CSP: style-src 'unsafe-inline', img data: only).
CHECK_MARK = ('<svg class="mark" viewBox="0 0 64 64" width="64" height="64" aria-hidden="true">'
              '<circle cx="32" cy="32" r="30" fill="currentColor"/>'
              '<path d="M19 33.5 28 42 45 23" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" '
              'stroke-linejoin="round"/></svg>')
PAGE_STYLE = (":root{--bg:#f2f2f7;--ink:#1d1d1f;--ink-2:#6e6e73;--tint:#0066cc;--ok:#248a3d;color-scheme:light dark}"
              "@media(prefers-color-scheme:dark){:root{--bg:#000000;--ink:#f5f5f7;--ink-2:#a1a1a6;--tint:#2997ff;--ok:#30d158}}"
              "body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);"
              "color:var(--ink);font:17px/1.47 -apple-system,BlinkMacSystemFont,system-ui,'Helvetica Neue',sans-serif;"
              "-webkit-text-size-adjust:100%}main{max-width:26rem;padding:2rem 1.5rem;text-align:center}"
              ".mark{color:var(--ok);display:block;margin:0 auto 1.25rem}"
              "h1{font-size:1.65rem;line-height:1.2;font-weight:700;letter-spacing:-.01em;margin:0 0 .6rem}"
              "p{margin:0;color:var(--ink-2)}a{color:var(--tint)}")


def _page(title: str, body: str, *, success: bool = False) -> str:
    """A short page in the app's look; `body` is already escaped. No link and no script."""
    mark = CHECK_MARK if success else ""
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><title>{_esc(title)} · Kassensturz</title><style>{PAGE_STYLE}</style>
</head><body><main>{mark}<h1>{_esc(title)}</h1><p>{body}</p></main></body></html>"""
