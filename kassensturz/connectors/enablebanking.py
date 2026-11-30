"""DKB (and almost every other European bank) through the PSD2 interface of Enable Banking.

Enable Banking is free for private individuals reading their own accounts. You register an
"application" once on enablebanking.com, approve the access in the DKB app, and Kassensturz
can then read balances and bookings on its own for up to 180 days.

API: https://enablebanking.com/docs/api/reference/ . Requests are signed with a JWT (RS256)
made from the application's private key.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import requests

from ..engine.text import parse_amount
from ..jobs import NeedsUser
from .base import Connector, Field

API = "https://api.enablebanking.com"
ACCOUNT_TYPES = {"CACC": "giro", "SVGS": "savings", "CARD": "credit", "LOAN": "other", "MOMA": "giro", "TRAN": "giro"}
BALANCE_PREFERENCE = ["ITBD", "CLBD", "XPCD", "ITAV", "CLAV", "OPBD", "PRCD"]


class EBError(ValueError):
    pass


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


class EBClient:
    def __init__(self, app_id: str, private_key: str):
        if not app_id or not private_key:
            raise EBError("Application-ID und privater Schlüssel von Enable Banking fehlen.")
        self.app_id = app_id
        self.private_key = private_key
        self.http = requests.Session()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {make_jwt(self.app_id, self.private_key)}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, *, params: Optional[dict] = None, body: Optional[dict] = None) -> Any:
        response = self.http.request(method, API + path, params=params, json=body, headers=self._headers(), timeout=60)
        if response.status_code == 429:
            raise EBError("Die Bank lässt gerade keine weiteren Abrufe zu (Tageslimit). Später erneut versuchen.")
        if response.status_code in (401, 403) and path.startswith(("/accounts", "/sessions")):
            raise NeedsUser("Die Freigabe bei der Bank ist abgelaufen. Bitte neu freigeben.")
        if response.status_code >= 400:
            try:
                detail = response.json()
                message = detail.get("message") or detail.get("detail") or detail.get("error") or json.dumps(detail)[:300]
            except ValueError:
                message = response.text[:300]
            raise EBError(f"Enable Banking: {message} (HTTP {response.status_code})")
        return response.json() if response.content else {}

    def banks(self, country: str = "DE") -> list[dict]:
        return self.call("GET", "/aspsps", params={"country": country}).get("aspsps", [])

    def start_authorization(self, bank: str, country: str, redirect_url: str, state: str, valid_days: int) -> dict:
        valid_until = (datetime.now(timezone.utc) + timedelta(days=valid_days)).isoformat(timespec="seconds")
        return self.call(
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

    def create_session(self, code: str) -> dict:
        return self.call("POST", "/sessions", body={"code": code})

    def balances(self, uid: str) -> list[dict]:
        return self.call("GET", f"/accounts/{uid}/balances").get("balances", [])

    def transactions(self, uid: str, date_from: date) -> list[dict]:
        out: list[dict] = []
        params: dict[str, Any] = {"date_from": date_from.isoformat()}
        for _page in range(100):
            data = self.call("GET", f"/accounts/{uid}/transactions", params=params)
            out.extend(data.get("transactions") or [])
            key = data.get("continuation_key")
            if not key:
                break
            params["continuation_key"] = key
        return out


def _name(party: Optional[dict]) -> str:
    return (party or {}).get("name") or ""


def _iban(account: Optional[dict]) -> Optional[str]:
    return (account or {}).get("iban") or ((account or {}).get("other") or {}).get("identification")


def map_transaction(tx: dict) -> Optional[dict]:
    amount = parse_amount((tx.get("transaction_amount") or {}).get("amount"))
    if amount is None:
        return None
    debit = (tx.get("credit_debit_indicator") or "").upper() == "DBIT"
    cents = -abs(amount) if debit else abs(amount)
    if debit:
        counterparty, iban = _name(tx.get("creditor")), _iban(tx.get("creditor_account"))
    else:
        counterparty, iban = _name(tx.get("debtor")), _iban(tx.get("debtor_account"))
    remittance = tx.get("remittance_information") or []
    purpose = " ".join(remittance) if isinstance(remittance, list) else str(remittance)
    code = tx.get("bank_transaction_code") or {}
    booking_text = code.get("description") or tx.get("note") or ""
    booking_date = tx.get("booking_date") or tx.get("value_date") or tx.get("transaction_date")
    if not booking_date:
        return None
    if not counterparty:
        # Card payments often carry the shop only in the text.
        counterparty = (remittance[0] if isinstance(remittance, list) and remittance else "")[:80]
    uid = tx.get("entry_reference") or tx.get("transaction_id")
    raw_status = (tx.get("status") or "BOOK").upper()
    if raw_status in ("CNCL", "RJCT"):
        return None  # cancelled or rejected: never happened
    status = "booked" if raw_status == "BOOK" else "pending"
    return {
        "uid": f"{uid}" if uid and status == "booked" else None,
        "booking_date": booking_date[:10],
        "value_date": (tx.get("value_date") or booking_date)[:10],
        "amount_cents": cents,
        "currency": (tx.get("transaction_amount") or {}).get("currency") or "EUR",
        "counterparty": counterparty,
        "counterparty_iban": iban,
        "purpose": purpose,
        "booking_text": booking_text,
        "mandate_ref": tx.get("mandate_id") or None,
        "creditor_id": tx.get("creditor_id") or None,
        "e2e_ref": tx.get("end_to_end_id") or None,
        "status": status,
    }


def pick_balance(balances: list[dict]) -> Optional[int]:
    by_type = {(b.get("balance_type") or "").upper(): b for b in balances}
    for wanted in BALANCE_PREFERENCE:
        if wanted in by_type:
            return parse_amount((by_type[wanted].get("balance_amount") or {}).get("amount"))
    if balances:
        return parse_amount((balances[0].get("balance_amount") or {}).get("amount"))
    return None


class EnableBankingConnector(Connector):
    type = "enablebanking"
    label = "DKB über PSD2 (Enable Banking)"
    institution = "DKB"
    description = (
        "Offizielle Bank-Schnittstelle. Einmal in der DKB-App freigeben, danach holt Kassensturz Kontostand und Umsätze "
        "180 Tage lang automatisch. Kostenlos für private Nutzung, braucht ein kostenloses Konto bei enablebanking.com. "
        "Funktioniert auch mit fast jeder anderen Bank."
    )
    fields = [
        Field("app_id", "Application-ID", placeholder="z. B. 9a7c1f0e-…", help="Steht im Enable-Banking-Kontrollzentrum bei deiner Application."),
        Field("private_key", "Privater Schlüssel (.pem)", type="textarea", secret=True,
              help="Inhalt der .pem-Datei, die Enable Banking beim Anlegen der Application heruntergeladen hat."),
        Field("bank", "Bank", default="DKB", help="Name der Bank wie bei Enable Banking, z. B. DKB, ING, Sparkasse München."),
        Field("country", "Land", default="DE", advanced=True),
        Field("redirect_url", "Redirect-URL", default="http://localhost:8484/api/eb/callback", advanced=True,
              help="Muss genau so in der Application bei Enable Banking eingetragen sein."),
    ]
    auto_hours = 6
    needs_authorization = True
    secret_bound_fields = ("app_id",)

    def client(self) -> EBClient:
        return EBClient(self.config.get("app_id", ""), self.secrets.get("private_key", ""))

    # -- authorisation (called directly by the API, not inside a sync) ----------------------

    def start_authorization(self) -> str:
        client = self.client()
        state = secrets.token_urlsafe(16)
        bank, country = self.config.get("bank") or "DKB", self.config.get("country") or "DE"
        days = 180
        try:
            info = next((b for b in client.banks(country) if b.get("name", "").lower() == bank.lower()), None)
            if info and info.get("maximum_consent_validity"):
                days = max(1, int(info["maximum_consent_validity"]) // 86400)
            if info:
                bank = info["name"]
        except EBError:
            pass
        answer = client.start_authorization(bank, country, self.config.get("redirect_url") or "http://localhost:8484/api/eb/callback", state, days)
        self.state["auth_state"] = state
        return answer["url"]

    def complete_authorization(self, code_or_url: str) -> dict:
        code = code_or_url.strip()
        if "code=" in code:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(code).query or code.split("?", 1)[-1])
            if query.get("error"):
                raise EBError(f"Die Bank hat die Freigabe abgelehnt: {query.get('error_description', query['error'])[0]}")
            code = query.get("code", [""])[0]
        if not code:
            raise EBError("In der Adresse ist kein Code enthalten.")
        session = self.client().create_session(code)
        self.state["session_id"] = session.get("session_id")
        self.state["accounts"] = session.get("accounts") or []
        self.state["valid_until"] = (session.get("access") or {}).get("valid_until")
        self.state["authorized_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.state.pop("history_loaded", None)
        return {"accounts": len(self.state["accounts"]), "valid_until": self.state["valid_until"]}

    # -- sync ----------------------------------------------------------------------------------

    def sync(self) -> dict:
        if not self.state.get("session_id") or not self.state.get("accounts"):
            raise NeedsUser("Bitte zuerst bei der Bank freigeben.")
        valid_until = self.state.get("valid_until")
        if valid_until and valid_until[:19] < datetime.now(timezone.utc).isoformat()[:19]:
            raise NeedsUser("Die Freigabe ist abgelaufen (180 Tage). Bitte neu freigeben.")
        client = self.client()
        fresh = self.state.get("authorized_at", "") >= (datetime.now(timezone.utc) - timedelta(minutes=50)).isoformat()
        since = self.ctx.today - timedelta(days=730) if (fresh and not self.state.get("history_loaded")) else self.since(first_days=89)
        inserted = 0
        for account in self.state["accounts"]:
            self.job.check()
            uid = account.get("uid")
            iban = (account.get("account_id") or {}).get("iban")
            kind = ACCOUNT_TYPES.get((account.get("cash_account_type") or "").upper(), "giro")
            bank = self.config.get("bank") or "DKB"
            holders = account.get("name") or ""
            status = (account.get("psu_status") or "").lower()
            if re.search(r"\bco[- ]?(account[- ]?)?holder|mitinhaber", status) and holders and "und" not in holders.lower():
                holders += " (Gemeinschaftskonto)"
            product = account.get("product") or account.get("details") or {"giro": "Girokonto", "savings": "Tagesgeld", "credit": "Kreditkarte"}.get(kind, "Konto")
            label = f"{bank} {product}".strip() if bank.lower() not in product.lower() else product
            if iban:
                label += f" ··{iban[-4:]}"
            account_id = self.account(uid, label, kind, iban=iban, currency=account.get("currency") or "EUR", holders=holders)
            self.job.say(f"Lade {label} …")
            bookings = [b for b in (map_transaction(t) for t in client.transactions(uid, since)) if b]
            inserted += self.store(account_id, bookings)["inserted"]
            balance = pick_balance(client.balances(uid))
            if balance is not None:
                self.balance(account_id, balance)
        self.state["history_loaded"] = True
        return {"buchungen_neu": inserted, "konten": len(self.state["accounts"])}
