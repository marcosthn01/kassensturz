"""DKB through the PSD2 account-information interface (AIS) of Enable Banking. Read-only.

Enable Banking is free for private individuals reading their own accounts. The owner creates a
production "application" in the Enable Banking Control Panel; the key pair for it is made on the
Mac with `kassensturz bank` (the private key lives only in the vault). After a consent in the
DKB app Kassensturz can read balances and bookings for up to 180 days.

Hardening (security-model §3.4):
- `EBClient.call` only sends the exact methods and paths in `net.EB_ROUTES`; anything else
  raises before any network I/O, and `net.py` checks the same list again.
- Enable Banking's own error texts never reach the user: `EBError` carries a fixed German
  sentence chosen by HTTP status and error code; the provider's text goes only to the log.
- The authorization URL must be https on enablebanking.com; the `state` is 128-bit random,
  single use and expires after 30 minutes.
- A consent can be renewed only when there is none, or it expires within 14 days.

API: https://enablebanking.com/docs/api/reference/ . Requests are signed with a JWT (RS256)
made from the application's private key.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Optional
from urllib.parse import urlsplit

from .. import net
from ..engine.text import strip_bidi
from ..net import NetError
from ..jobs import NeedsUser
from .base import Connector

log = logging.getLogger("kassensturz.eb")

ACCOUNT_TYPES = {"CACC": "giro", "SVGS": "savings", "CARD": "credit", "LOAN": "other", "MOMA": "giro", "TRAN": "giro"}
BALANCE_PREFERENCE = ["ITBD", "CLBD", "XPCD", "ITAV", "CLAV", "OPBD", "PRCD"]

RENEWAL_DAYS = 14  # a consent may be renewed only in its last 14 days (or when there is none)
MAX_CONSENT_DAYS = 180
STATE_LIFETIME = 30 * 60  # seconds a started authorization stays valid
MAX_PAGES = 100

APP_ID = re.compile(r"[A-Za-z0-9-]{1,64}", re.ASCII)
SESSION_ID = re.compile(net.ID_PATTERN, re.ASCII)
STATE_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,64}", re.ASCII)
SESSION_ERRORS = ("SESSION", "CONSENT", "ACCESS")

MESSAGES = {
    "missing_credentials": "Für diese Verbindung fehlt der Enable-Banking-Schlüssel. Am Mac im Terminal: kassensturz bank",
    "bad_app_id": "Die Application-ID sieht nicht richtig aus. Sie steht im Control Panel von Enable Banking bei deiner Application.",
    "bad_key": "Der gespeicherte Enable-Banking-Schlüssel ist unbrauchbar. Am Mac: kassensturz bank --neuer-schluessel",
    "blocked": "Diese Anfrage an Enable Banking ist in Kassensturz nicht erlaubt.",
    "rate_limit": "Die Bank lässt gerade keine weiteren Abrufe zu (Tageslimit). Später erneut versuchen.",
    "unauthorized": "Enable Banking hat den Zugang abgelehnt. Stimmen Application-ID und Zertifikat? Am Mac: kassensturz bank",
    "bad_request": "Enable Banking hat die Anfrage abgelehnt.",
    "not_found": "Enable Banking kennt diese Freigabe nicht (mehr).",
    "bank_error": "Die Bank antwortet gerade nicht richtig. Später erneut versuchen.",
    "unavailable": "Enable Banking ist gerade nicht erreichbar. Später erneut versuchen.",
    "bad_answer": "Enable Banking hat eine unerwartete Antwort geschickt.",
    "auth_url": "Die Freigabe-Adresse von Enable Banking sieht nicht richtig aus. Kassensturz hat sie nicht geöffnet.",
}
SESSION_GONE = "Die Freigabe bei der Bank ist abgelaufen oder wurde beendet. Bitte neu freigeben."
PARTIAL_SYNC = "{failed} von {total} Konten konnten gerade nicht abgerufen werden. Die anderen sind aktuell."
# When the bank refuses the long first history (730 days): these shorter periods, in this order.
HISTORY_FALLBACK_DAYS = (365, 89)
NO_CONSENT = "Bitte zuerst bei der Bank freigeben."
CONSENT_EXPIRED = "Freigabe abgelaufen. Bitte bei der Bank neu freigeben."


class EBError(ValueError):
    """An Enable Banking problem with a fixed German text (never the provider's own words)."""

    def __init__(self, code: str, status: Optional[int] = None):
        self.code = code if code in MESSAGES else "bad_answer"
        self.status = status
        super().__init__(MESSAGES[self.code])


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_jwt(app_id: str, private_key_pem: str, lifetime: int = 3600) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(private_key_pem.strip().encode(), password=None)
    now = int(time.time())
    header = {"typ": "JWT", "alg": "RS256", "kid": app_id.strip()}
    claims = {"iss": "enablebanking.com", "aud": "api.enablebanking.com", "iat": now, "exp": now + lifetime}
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}.{_b64(json.dumps(claims, separators=(',', ':')).encode())}"
    signature = key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64(signature)}"


def check_auth_url(url: Any) -> str:
    """The consent URL must be https on enablebanking.com; otherwise it is not opened."""
    if not isinstance(url, str) or len(url) > 4096 or any(ord(ch) < 33 for ch in url) or "\\" in url:
        raise EBError("auth_url")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise EBError("auth_url") from None
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.username is not None or parts.password is not None or port not in (None, 443)
            or not (host == "enablebanking.com" or host.endswith(".enablebanking.com"))):
        raise EBError("auth_url")
    return url


def parse_time(value: Any) -> Optional[datetime]:
    """An ISO timestamp from Enable Banking as an aware UTC datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        try:
            moment = datetime.fromisoformat(text[:19])
        except ValueError:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def consent_status(state: dict, now: Optional[datetime] = None) -> str:
    """What the server's own state says about the consent.

    'none' (no usable consent), 'expired', 'expiring' (at most 14 days left) or 'valid'.
    """
    now = now or datetime.now(timezone.utc)
    if not state.get("session_id") or not state.get("accounts") or state.get("session_invalid"):
        return "none"
    until = parse_time(state.get("valid_until"))
    if until is None:
        return "none"
    if until <= now:
        return "expired"
    if until - now <= timedelta(days=RENEWAL_DAYS):
        return "expiring"
    return "valid"


def renewal_allowed(state: dict, now: Optional[datetime] = None) -> bool:
    """A new consent may be started only when there is none, or it ends within 14 days."""
    return consent_status(state, now) != "valid"


class EBClient:
    def __init__(self, app_id: str, private_key: str, *, http: Any = None):
        app_id = (app_id or "").strip()
        if not app_id or not private_key:
            raise EBError("missing_credentials")
        if not APP_ID.fullmatch(app_id):
            raise EBError("bad_app_id")
        self.app_id = app_id
        self.private_key = private_key
        self.http = http if http is not None else net.session()

    def _headers(self) -> dict:
        try:
            token = make_jwt(self.app_id, self.private_key)
        except (ValueError, TypeError) as exc:
            raise EBError("bad_key") from exc
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, *, params: Optional[dict] = None, body: Optional[dict] = None) -> Any:
        method = (method or "").upper()
        if not net.eb_route_allowed(method, path):
            # Before any network I/O: only the read-only calls exist.
            raise EBError("blocked")
        try:
            response = self.http.request(method, net.EB_BASE + path, params=params, json=body, headers=self._headers(),
                                         timeout=net.DEFAULT_TIMEOUT)
        except NetError as exc:
            # Name the service that did not answer (OWN-09), never „der Server“ (it sounds like the Mac).
            raise net.service_error(exc) from exc
        status = response.status_code
        if status >= 400:
            self._fail(status, path, response)
        if not response.content:
            return {}
        try:
            data = response.json()
        except ValueError:
            raise EBError("bad_answer", status) from None
        if not isinstance(data, dict):
            raise EBError("bad_answer", status)
        return data

    @staticmethod
    def _fail(status: int, path: str, response: Any) -> None:
        error_code, message = "", ""
        try:
            detail = response.json()
            if isinstance(detail, dict):
                error_code = str(detail.get("error") or "")[:60]
                message = str(detail.get("message") or detail.get("detail") or "")[:300]
        except ValueError:
            pass
        # Enable Banking's own words go to the log only, never to the user.
        log.warning("Enable Banking antwortet mit HTTP %s (%s): %s", status, error_code or "-", message or "-")
        upper = error_code.upper()
        session_path = path.startswith(("/accounts/", "/sessions/"))
        if status == 429 or "RATE_LIMIT" in upper:
            raise EBError("rate_limit", status)
        if session_path and (status in (401, 403) or (status in (400, 404, 422) and any(s in upper for s in SESSION_ERRORS))):
            raise NeedsUser(SESSION_GONE)
        if status in (401, 403):
            raise EBError("unauthorized", status)
        if status == 404:
            raise EBError("not_found", status)
        if "ASPSP" in upper or status in (502, 504):
            raise EBError("bank_error", status)
        if status >= 500 or status == 408:
            raise EBError("unavailable", status)
        raise EBError("bad_request", status)

    # -- the read-only calls -------------------------------------------------------------------

    def banks(self, country: str = "DE") -> list[dict]:
        items = self.call("GET", "/aspsps", params={"country": country}).get("aspsps") or []
        return [b for b in items if isinstance(b, dict)]

    def application(self) -> dict:
        return self.call("GET", "/application")

    def start_authorization(self, bank: str, country: str, redirect_url: str, state: str, valid_days: int) -> str:
        valid_until = (datetime.now(timezone.utc) + timedelta(days=valid_days)).isoformat(timespec="seconds")
        answer = self.call(
            "POST",
            "/auth",
            body={
                "access": {"valid_until": valid_until},
                "aspsp": {"name": bank, "country": country},
                "state": state,
                "redirect_url": redirect_url,
                "psu_type": "personal",
            },
        )
        return check_auth_url(answer.get("url"))

    def create_session(self, code: str) -> dict:
        return self.call("POST", "/sessions", body={"code": code})

    def session(self, session_id: str) -> dict:
        return self.call("GET", f"/sessions/{session_id}")

    def delete_session(self, session_id: str) -> dict:
        return self.call("DELETE", f"/sessions/{session_id}")

    def balances(self, uid: str) -> list[dict]:
        items = self.call("GET", f"/accounts/{uid}/balances").get("balances") or []
        return [b for b in items if isinstance(b, dict)]

    def transactions(self, uid: str, date_from: date) -> list[dict]:
        """All pages since date_from. Stops when Enable Banking repeats a continuation key."""
        pages: list[list] = []
        params: dict[str, Any] = {"date_from": date_from.isoformat()}
        seen_keys: set[str] = set()
        for _page in range(MAX_PAGES):
            data = self.call("GET", f"/accounts/{uid}/transactions", params=params)
            page = data.get("transactions") or []
            pages.append([t for t in page if isinstance(t, dict)] if isinstance(page, list) else [])
            key = data.get("continuation_key")
            if not key or not isinstance(key, str) or len(key) > 4096 or key in seen_keys:
                break
            seen_keys.add(key)
            params["continuation_key"] = key
        return dedupe_pages(pages)


def dedupe_pages(pages: list[list[dict]]) -> list[dict]:
    """Drop bookings a later page repeats.

    A booking with an id (entry_reference or transaction_id) counts once. One without an id is
    dropped only when a later page repeats it exactly; identical bookings on the same page (two
    coffees for 2,50 € on one day) are kept.
    """
    out: list[dict] = []
    seen_ids: set[str] = set()
    first_page: dict[str, int] = {}
    for number, page in enumerate(pages):
        for tx in page:
            ident = tx.get("entry_reference") or tx.get("transaction_id")
            if ident:
                key = f"id:{ident}"
                if key in seen_ids:
                    continue
                seen_ids.add(key)
            else:
                key = "raw:" + json.dumps(tx, sort_keys=True, default=str)
                if first_page.setdefault(key, number) != number:
                    continue
            out.append(tx)
    return out


def _dict(value: Any) -> dict:
    """A nested object of the answer, or {} when it is anything else (a string where an object belongs)."""
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _name(party: Any) -> str:
    return _str(_dict(party).get("name"))


def _iban(account: Any) -> Optional[str]:
    account = _dict(account)
    return _str(account.get("iban")) or _str(_dict(account.get("other")).get("identification")) or None


def api_amount(value: Any) -> Optional[int]:
    """An amount of the API (dot as decimal separator, „1234.567“) in cents, rounded half up. Never the German
    parser: „1.234“ here is one euro twenty-three, not 1234 euros."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or abs(amount) > MAX_API_AMOUNT:
        return None
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _remittance_text(lines: list) -> str:
    """The purpose from its lines. SEPA cuts the text into lines of 35 (or 140) characters, often inside a word:
    after a line of exactly that length the next one follows without a space."""
    out = ""
    for index, line in enumerate(str(item) for item in lines):
        out += line
        if index < len(lines) - 1 and len(line) not in (35, 140):
            out += " "
    return out


# Booked; pending (vorgemerkt: PDNG, HOLD). INFO, SCHD (planned) and OTHR are no money that moved: skipped, like
# cancelled (CNCL) and rejected (RJCT) ones.
PENDING_STATUSES = ("PDNG", "HOLD")
MAX_API_AMOUNT = Decimal("100000000")


def map_transaction(tx: dict) -> Optional[dict]:
    if not isinstance(tx, dict):
        return None
    money = _dict(tx.get("transaction_amount"))
    amount = api_amount(money.get("amount"))
    if amount is None:
        return None
    indicator = _str(tx.get("credit_debit_indicator")).upper()
    if indicator == "DBIT":
        cents = -abs(amount)
    elif indicator == "CRDT":
        cents = abs(amount)
    else:
        cents = amount  # without an indicator the amount keeps its own sign
    debit = cents < 0
    if debit:
        counterparty, iban = _name(tx.get("creditor")), _iban(tx.get("creditor_account"))
    else:
        counterparty, iban = _name(tx.get("debtor")), _iban(tx.get("debtor_account"))
    remittance = tx.get("remittance_information") or []
    if isinstance(remittance, list):
        purpose = _remittance_text([r for r in remittance if isinstance(r, (str, int, float))])
    else:
        purpose = _str(remittance)
    code = _dict(tx.get("bank_transaction_code"))
    booking_text = _str(code.get("description")) or _str(tx.get("note"))
    booking_date = tx.get("booking_date") or tx.get("value_date") or tx.get("transaction_date")
    if not booking_date or not isinstance(booking_date, str):
        return None
    if not counterparty:
        # Card payments often carry the shop only in the text.
        counterparty = (str(remittance[0]) if isinstance(remittance, list) and remittance else "")[:80]
    uid = tx.get("entry_reference") or tx.get("transaction_id")
    uid = uid if isinstance(uid, (str, int)) and not isinstance(uid, bool) else None
    raw_status = (_str(tx.get("status")) or "BOOK").upper()
    if raw_status == "BOOK":
        status = "booked"
    elif raw_status in PENDING_STATUSES:
        status = "pending"
    else:
        return None  # INFO, SCHD, OTHR, CNCL, RJCT: no booking (yet, or ever)
    value_date = tx.get("value_date") if isinstance(tx.get("value_date"), str) else None
    return {
        "uid": f"{uid}" if uid and status == "booked" else None,
        "booking_date": booking_date[:10],
        "value_date": (value_date or booking_date)[:10],
        "amount_cents": cents,
        "currency": _str(money.get("currency")) or "EUR",
        "counterparty": counterparty,
        "counterparty_iban": iban,
        "purpose": purpose,
        "booking_text": booking_text,
        "mandate_ref": _str(tx.get("mandate_id")) or None,
        "creditor_id": _str(tx.get("creditor_id")) or None,
        "e2e_ref": _str(tx.get("end_to_end_id")) or None,
        "status": status,
    }


def pick_balance(balances: list[dict]) -> Optional[int]:
    balances = [b for b in balances if isinstance(b, dict)]
    by_type = {_str(b.get("balance_type")).upper(): b for b in balances}
    for wanted in BALANCE_PREFERENCE:
        if wanted in by_type:
            return api_amount(_dict(by_type[wanted].get("balance_amount")).get("amount"))
    if balances:
        return api_amount(_dict(balances[0].get("balance_amount")).get("amount"))
    return None


class EnableBankingConnector(Connector):
    type = "enablebanking"
    label = "DKB über PSD2 (Enable Banking)"
    institution = "DKB"
    description = (
        "Offizielle Bank-Schnittstelle, nur lesen. Eingerichtet wird sie am Mac im Terminal mit „kassensturz bank“. "
        "Danach gibst du die Freigabe in der DKB-App; Kassensturz holt dann Kontostand und Umsätze bis zu 180 Tage lang."
    )
    fields = []  # nothing is entered over the network; set up with `kassensturz bank`
    auto_hours = 6
    needs_authorization = True

    def client(self) -> EBClient:
        return EBClient(self.config.get("app_id", ""), self.secrets.get("private_key", ""))

    # -- authorisation (called directly by the API, not inside a sync) ----------------------

    def start_authorization(self, redirect_url: str) -> str:
        client = self.client()
        token = secrets.token_urlsafe(16)  # 128 bit
        bank, country = self.config.get("bank") or "DKB", self.config.get("country") or "DE"
        days = MAX_CONSENT_DAYS
        reported = None  # the bank's own maximum, when Enable Banking's bank list names it
        info = next((b for b in client.banks(country) if str(b.get("name", "")).lower() == bank.lower()), None)
        if info:
            bank = str(info.get("name") or bank)
            try:
                seconds = int(info.get("maximum_consent_validity") or 0)
            except (TypeError, ValueError):
                seconds = 0
            if seconds > 0:
                days = max(1, min(MAX_CONSENT_DAYS, seconds // 86400))
                reported = days
        # The longest consent this bank gives Kassensturz (never more than MAX_CONSENT_DAYS), for the app's text
        # „gilt höchstens … Tage“; absent when the bank list did not say.
        if reported is None:
            self.state.pop("consent_max_days", None)
        else:
            self.state["consent_max_days"] = reported
        url = client.start_authorization(bank, country, redirect_url, token, days)
        self.state["auth_state"] = token
        self.state["auth_state_expires"] = time.time() + STATE_LIFETIME
        return url

    def complete_authorization(self, code: str) -> dict:
        """Turn the code from the bank's redirect into a session (the caller checked `state`)."""
        code = (code or "").strip()
        if not code or len(code) > 1024:
            raise EBError("bad_request")
        client = self.client()
        session = client.create_session(code)
        session_id = session.get("session_id")
        if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
            raise EBError("bad_answer")
        accounts = [a for a in (session.get("accounts") or []) if isinstance(a, dict)]
        previous = self.state.get("session_id")
        self.state["session_id"] = session_id
        self.state["accounts"] = accounts
        self.state["valid_until"] = (session.get("access") or {}).get("valid_until")
        self.state["authorized_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for key in ("history_loaded", "session_invalid"):
            self.state.pop(key, None)
        if isinstance(previous, str) and previous != session_id:
            # A renewal: the old consent is not needed any more, so end it (best effort).
            try:
                client.delete_session(previous)
            except (EBError, NeedsUser, net.NetError):
                log.warning("Die vorherige Freigabe ließ sich nicht beenden; sie läuft von selbst ab.")
        return {"accounts": len(accounts), "valid_until": self.state["valid_until"]}

    def revoke(self) -> str:
        """End the consent at Enable Banking ("Freigabe beenden").

        Returns 'revoked' or 'no_session'. Raises when Enable Banking could not be reached; then
        nothing is wiped, so the owner can try again.
        """
        session_id = self.state.get("session_id")
        if session_id:
            try:
                self.client().delete_session(session_id)
            except NeedsUser:
                pass  # already ended or unknown at the bank: nothing left to end
            except EBError as exc:
                if exc.code != "not_found":
                    raise
        for key in ("session_id", "accounts", "valid_until", "auth_state", "auth_state_expires", "authorized_at", "session_invalid"):
            self.state.pop(key, None)
        return "revoked" if session_id else "no_session"

    # -- sync ----------------------------------------------------------------------------------

    def sync(self) -> dict:
        if not self.state.get("session_id") or not self.state.get("accounts"):
            raise NeedsUser(NO_CONSENT)
        if self.state.get("session_invalid"):
            raise NeedsUser(SESSION_GONE)
        status = consent_status(self.state)
        if status in ("expired", "none"):
            raise NeedsUser(CONSENT_EXPIRED)
        client = self.client()
        try:
            return self._sync(client)
        except NeedsUser:
            # Enable Banking says the consent no longer works: the renewal window opens.
            self.state["session_invalid"] = True
            raise

    def _transactions(self, client: EBClient, uid: str, since: date, long: bool) -> tuple[list[dict], bool]:
        """The bookings since `since`. When the bank refuses the first long period (730 days), shorter ones (365,
        then 89 days): (bookings, whole period loaded)."""
        periods = [since] + ([self.ctx.today - timedelta(days=d) for d in HISTORY_FALLBACK_DAYS] if long else [])
        for index, start in enumerate(periods):
            try:
                return client.transactions(uid, start), index == 0
            except EBError as exc:
                if exc.code not in ("bad_request", "bank_error") or index == len(periods) - 1:
                    raise
                log.info("Die Bank lehnt %s Tage Verlauf ab, versuche weniger", (self.ctx.today - start).days)
        return [], False

    def _sync(self, client: EBClient) -> dict:
        fresh = self.state.get("authorized_at", "") >= (datetime.now(timezone.utc) - timedelta(minutes=50)).isoformat()
        long = bool(fresh and not self.state.get("history_loaded"))
        since = self.ctx.today - timedelta(days=730) if long else self.since(first_days=89)
        inserted = 0
        complete = True
        failed: list[EBError | NetError | ValueError] = []
        accounts = [a for a in self.state["accounts"] if isinstance(a, dict) and isinstance(a.get("uid"), str)]
        for account in accounts:
            self.job.check()
            try:
                added, whole = self._sync_account(client, account, since, long)
            except (EBError, NetError, ValueError, TypeError, KeyError) as exc:
                if isinstance(exc, EBError) and exc.code == "rate_limit":
                    raise  # the bank's daily limit: no further account today either
                log.warning("Konto %s nicht abgerufen: %s", len(failed) + 1, type(exc).__name__)
                failed.append(exc)
                continue
            inserted += added
            complete = complete and whole
        if accounts and len(failed) == len(accounts):
            first = failed[0]
            raise first if isinstance(first, (EBError, NetError)) else EBError("bad_answer")
        if complete and not failed:
            self.state["history_loaded"] = True  # else the long history is tried again next time
        result = {"buchungen_neu": inserted, "konten": len(self.state["accounts"])}
        if failed:
            result["text"] = PARTIAL_SYNC.format(failed=len(failed), total=len(accounts))
            self.job.say(result["text"])
        return result

    def _sync_account(self, client: EBClient, account: dict, since: date, long: bool) -> tuple[int, bool]:
        """One account: its bookings and balance. (new bookings, whole period loaded)."""
        uid = account["uid"]
        iban = _str(_dict(account.get("account_id")).get("iban")) or None
        kind = ACCOUNT_TYPES.get(_str(account.get("cash_account_type")).upper(), "giro")
        bank = self.config.get("bank") or "DKB"
        holders = _str(account.get("name"))
        status = _str(account.get("psu_status")).lower()
        if re.search(r"\bco[- ]?(account[- ]?)?holder|mitinhaber", status) and holders and "und" not in holders.lower():
            holders += " (Gemeinschaftskonto)"
        product = (_str(account.get("product")) or _str(account.get("details"))
                   or {"giro": "Girokonto", "savings": "Tagesgeld", "credit": "Kreditkarte"}.get(kind, "Konto"))
        product = strip_bidi(str(product))  # third-party text: no direction marks in a name (QA-11)
        label = f"{bank} {product}".strip() if bank.lower() not in str(product).lower() else str(product)
        if iban:
            label += f" ··{iban[-4:]}"
        account_id = self.account(uid, label, kind, iban=iban, currency=_str(account.get("currency")) or "EUR", holders=holders)
        self.job.say(f"Lade {label} …")
        found, whole = self._transactions(client, uid, since, long)
        bookings = [b for b in (map_transaction(t) for t in found) if b]
        added = self.store(account_id, bookings)["inserted"]
        balance = pick_balance(client.balances(uid))
        if balance is not None:
            self.balance(account_id, balance)
        return added, whole
