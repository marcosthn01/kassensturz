"""Trade Republic: the cash account (card payments, transfers, interest, trades) and the depot.

The Trade Republic web app talks to api.traderepublic.com: a REST login and a websocket for
data. Login and subscription handling follow pytr (MIT License, Copyright (c) 2020 nborrmann,
https://github.com/pytr-org/pytr). Kassensturz uses the login that the web app itself uses
today: Trade Republic sends a push to the phone and the login is confirmed in the app.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import platform
import ssl
import time
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import certifi
import requests

from ..jobs import NeedsUser
from .base import Connector, Field

HOST = "https://api.traderepublic.com"
WS_URL = "wss://api.traderepublic.com"
DEFAULT_APP_VERSION = "2.2631.13"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
)
LOGIN_ERRORS = {
    "PROCESS_GONE": "Die Anmeldung ist abgelaufen. Bitte noch einmal starten.",
    "ALREADY_PROCESSED": "Die Anmeldung wurde abgelehnt oder schon verwendet.",
    "NOT_FOUND": "Trade Republic kennt diese Anmeldung nicht.",
    "TOO_MANY_REQUESTS": "Zu viele Versuche. Bitte etwas warten.",
    "VALIDATION_CODE_INVALID": "Der Code aus der Authenticator-App stimmt nicht.",
    "VALIDATION_CODE_ALREADY_USED": "Dieser Code wurde schon verwendet.",
    "MOBILE_APP_VERSION_NOT_SUPPORTED": "Trade Republic lehnt die App-Version ab. Unter „Erweitert“ eine neuere Version eintragen.",
    "MISSING_REQUIRED_HEADER": "Trade Republic hat das Anmeldeverfahren geändert. Bitte Kassensturz aktualisieren.",
}


class TRError(ValueError):
    pass


def _berlin_date(timestamp: str) -> str:
    """'2025-10-21T17:30:01.281+0000' -> local date in Germany."""
    text = timestamp.strip()
    if len(text) > 5 and text[-5] in "+-" and text[-3] != ":":
        text = text[:-2] + ":" + text[-2:]
    text = text.replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        return moment.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat()
    except Exception:
        return (moment.astimezone(timezone.utc) + timedelta(hours=1)).date().isoformat()


class TRClient:
    def __init__(self, phone: str, pin: str, *, cookies: Optional[list] = None, app_version: Optional[str] = None,
                 device_seed: str = "", locale: str = "de"):
        self.phone = phone.replace(" ", "")
        self.pin = pin
        self.locale = locale
        self.app_version = app_version or os.environ.get("KASSENSTURZ_TR_APP_VERSION") or DEFAULT_APP_VERSION
        self.device_seed = device_seed or uuid.uuid4().hex
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.process_id: Optional[str] = None
        self._session_checked = 0.0
        self._ws: Any = None
        self._sub_counter = 0
        self._previous: dict[str, str] = {}
        for cookie in cookies or []:
            self.session.cookies.set(
                cookie["name"], cookie["value"], domain=cookie.get("domain"), path=cookie.get("path", "/"),
                expires=cookie.get("expires"), secure=cookie.get("secure", True),
            )

    # -- cookies and login ------------------------------------------------------------------

    def export_cookies(self) -> list[dict]:
        return [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path, "expires": c.expires, "secure": c.secure}
            for c in self.session.cookies
        ]

    def _login_headers(self) -> dict:
        offset = datetime.now().astimezone().utcoffset()
        device = {
            "stableDeviceId": hashlib.sha512(self.device_seed.encode()).hexdigest(),
            "browser": "Chrome",
            "browserVersion": "146.0.0.0",
            "os": platform.system() or "Linux",
            "osVersion": platform.release() or "",
            "timezone": "Europe/Berlin",
            "timezoneOffset": -int(offset.total_seconds() // 60) if offset else -60,
            "screen": "1920x1080x24",
            "preferredLanguages": [self.locale],
            "numberOfCores": os.cpu_count() or 4,
        }
        return {
            "X-TR-Device-Info": base64.b64encode(json.dumps(device).encode()).decode(),
            "X-TR-App-Version": self.app_version,
            "X-Tr-Platform": "web-pro",
            "Accept-Language": self.locale,
        }

    def _raise_login_error(self, response: requests.Response) -> None:
        if response.status_code < 400:
            return
        try:
            code = response.json()["errors"][0]["errorCode"]
        except (ValueError, KeyError, IndexError, TypeError):
            if response.status_code == 405 and "awselb" in response.headers.get("server", "").lower():
                raise TRError("Trade Republic blockiert die Anmeldung gerade (Bot-Schutz). Bitte später erneut versuchen.") from None
            raise TRError(f"Anmeldung fehlgeschlagen (HTTP {response.status_code}).") from None
        raise TRError(LOGIN_ERRORS.get(code, f"Anmeldung fehlgeschlagen: {code}"))

    def refresh_session(self) -> None:
        if time.time() - self._session_checked < 240:
            return
        response = self.session.get(f"{HOST}/api/v1/auth/web/session", timeout=20)
        response.raise_for_status()
        self._session_checked = time.time()

    def account(self) -> dict:
        self.refresh_session()
        response = self.session.get(f"{HOST}/api/v2/auth/account", timeout=20)
        response.raise_for_status()
        return response.json()

    def resume(self) -> bool:
        if not len(self.session.cookies):
            return False
        try:
            self.account()
            return True
        except requests.RequestException:
            self.session.cookies.clear()
            return False

    def start_login(self) -> dict:
        response = self.session.post(
            f"{HOST}/api/v2/auth/web/login",
            json={"phoneNumber": self.phone, "pin": self.pin},
            headers=self._login_headers(),
            timeout=20,
        )
        self._raise_login_error(response)
        data = response.json()
        self.process_id = data.get("processId")
        if not self.process_id:
            raise TRError("Trade Republic hat keine Anmeldung gestartet.")
        return self.process()

    def process(self) -> dict:
        response = self.session.get(
            f"{HOST}/api/v2/auth/web/login/processes/{self.process_id}", headers=self._login_headers(), timeout=20
        )
        self._raise_login_error(response)
        return response.json()

    def verify_authenticator(self, code: str) -> None:
        response = self.session.post(
            f"{HOST}/api/v2/auth/web/login/processes/{self.process_id}/authenticator-verification",
            json={"code": code.strip()},
            headers=self._login_headers(),
            timeout=20,
        )
        self._raise_login_error(response)

    # -- websocket ------------------------------------------------------------------------------

    async def connect(self) -> None:
        import websockets

        cookie_header = "; ".join(f"{c.name}={c.value}" for c in self.session.cookies if c.domain.endswith("traderepublic.com"))
        context = ssl.create_default_context(cafile=certifi.where())
        self._ws = await websockets.connect(WS_URL, ssl=context, additional_headers={"Cookie": cookie_header}, max_size=2**24)
        message = {
            "locale": self.locale,
            "platformId": "webtrading",
            "platformVersion": "chrome - 146.0.0",
            "clientId": "app.traderepublic.com",
            "clientVersion": "5582",
        }
        await self._ws.send(f"connect 31 {json.dumps(message)}")
        answer = await self._ws.recv()
        if answer != "connected":
            raise TRError(f"Verbindung zu Trade Republic fehlgeschlagen: {answer!r}")

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
            self._ws = None

    def _delta(self, sub_id: str, payload: str) -> str:
        previous = self._previous.get(sub_id, "")
        index, out = 0, []
        for diff in payload.split("\t"):
            if not diff:
                continue
            sign = diff[0]
            if sign == "+":
                out.append(urllib.parse.unquote_plus(diff[1:]).strip())
            elif sign in "-=":
                if sign == "=":
                    out.append(previous[index:index + int(diff[1:])])
                index += int(diff[1:])
        return "".join(out)

    async def request(self, payload: dict, timeout: float = 25) -> Any:
        """Subscribe, take the first complete answer, unsubscribe."""
        self._sub_counter += 1
        sub_id = str(self._sub_counter)
        await self._ws.send(f"sub {sub_id} {json.dumps(payload)}")
        deadline = time.time() + timeout
        try:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TRError(f"Keine Antwort von Trade Republic auf {payload.get('type')}.")
                message = await asyncio.wait_for(self._ws.recv(), remaining)
                space = message.find(" ")
                rid, code, body = message[:space], message[space + 1:space + 2], message[space + 2:].lstrip()
                if rid != sub_id:
                    continue
                if code == "A":
                    self._previous[sub_id] = body
                    return json.loads(body) if body else {}
                if code == "D":
                    body = self._delta(sub_id, body)
                    self._previous[sub_id] = body
                    return json.loads(body)
                if code == "E":
                    raise TRError(f"Trade Republic meldet einen Fehler bei {payload.get('type')}: {body[:200]}")
        finally:
            try:
                await self._ws.send(f"unsub {sub_id}")
            except Exception:
                pass
            self._previous.pop(sub_id, None)


# -- mapping timeline events to bookings ------------------------------------------------------

CARD_TYPES = {"CARD_TRANSACTION", "CARD_SUCCESSFUL_TRANSACTION", "CARD_REFUND", "CARD_TR_REFUND", "CARD_SUCCESSFUL_OCT"}
TRANSFER_TYPES = {
    "INCOMING_TRANSFER", "INCOMING_TRANSFER_DELEGATION", "BANK_TRANSACTION_INCOMING", "ACCOUNT_TRANSFER_INCOMING",
    "OUTGOING_TRANSFER", "OUTGOING_TRANSFER_DELEGATION", "BANK_TRANSACTION_OUTGOING", "PAYMENT_OUTBOUND", "JUNIOR_P2P_TRANSFER",
    "PAYMENT_INBOUND_SEPA_DIRECT_DEBIT", "PAYMENT-SERVICE-IN-PAYMENT-DIRECT-DEBIT",
}
TOPUP_TYPES = {"PAYMENT_INBOUND", "PAYMENT_INBOUND_APPLE_PAY", "PAYMENT_INBOUND_GOOGLE_PAY", "PAYMENT_INBOUND_CREDIT_CARD"}
INTEREST_TYPES = {"INTEREST_PAYOUT", "INTEREST_PAYOUT_CREATED"}
TRADE_TYPES = {
    "ORDER_EXECUTED", "TRADING_TRADE_EXECUTED", "TRADE_INVOICE", "TRADE_CORRECTED", "SAVINGS_PLAN_EXECUTED",
    "SAVINGS_PLAN_INVOICE_CREATED", "TRADING_SAVINGSPLAN_EXECUTED", "BENEFITS_SPARE_CHANGE_EXECUTION", "SPARE_CHANGE_AGGREGATE",
    "IPO_TRADE_EXECUTED", "IPO_SUBSCRIPTION_ALLOCATION", "PRIVATE_MARKETS_ORDER_CREATED", "PRIVATE_MARKETS_TRADE_EXECUTED",
    "PRIVATE_MARKET_FUND_TRADE_EXECUTED", "SSP_CORPORATE_ACTION_CASH_AND_STOCK",
}
TAX_TYPES = {"TAX_CORRECTION", "TAX_REFUND", "SSP_TAX_CORRECTION", "SSP_TAX_CORRECTION_INVOICE"}
NO_CASH_TYPES = {
    "BENEFITS_SAVEBACK_EXECUTION", "SAVEBACK_AGGREGATE", "ACQUISITION_TRADE_PERK", "IPO_SUBSCRIPTION_CREATED",
    "IPO_SUBSCRIPTION_CANCELLED", "TRADING_SAVINGSPLAN_EXECUTION_PENDING", "CARD_FAILED_TRANSACTION", "CARD_VERIFICATION",
    "CARD_SUCCESSFUL_VERIFICATION", "CARD_FAILED_VERIFICATION",
}
DIVIDEND_SUBTITLES = {"Bardividende", "Bardividende korrigiert", "Dividende", "Dividende Wahlweise", "Aktienprämiendividende", "Tilgung", "Ausschüttung"}
CORPORATE_SUBTITLES = {
    "Aktiendividende", "Spin-off", "Bonusaktien", "Zwischenvertrieb von Wertpapieren", "Reverse Split", "Zusammenschluss",
    "Tausch", "Aktiensplit", "Teilrückzahlung ohne Reduzierung des Poolfaktors",
}
TRADE_SUBTITLES = {
    "Kauforder", "Verkaufsorder", "Limit-Buy-Order", "Limit-Sell-Order", "Stop-Sell-Order", "Sparplan ausgeführt", "Round up",
    "Limit Verkauf-Order neu abgerechnet", "Wertlos", "IPO", "IPO Zuteilung", "1 % Bonus", "Aufruf von Zwischenpapieren",
}


def map_event(event: dict) -> Optional[dict]:
    """One timeline event as a booking of the cash account, or None if it moves no cash."""
    amount = (event.get("amount") or {}).get("value")
    if amount is None or event.get("deleted") or event.get("hidden"):
        return None
    status = (event.get("status") or "EXECUTED").upper()
    if status in ("CANCELED", "CANCELLED", "FAILED", "REJECTED"):
        return None
    event_type = (event.get("eventType") or "").upper()
    if event_type in NO_CASH_TYPES:
        return None
    title = (event.get("title") or "").strip()
    subtitle = (event.get("subtitle") or "").strip()
    if subtitle == "Saveback":
        return None
    cents = int(round(float(amount) * 100))
    if cents == 0:
        return None

    icon = (event.get("icon") or (event.get("avatar") or {}).get("asset") or "").lower()
    positive = cents > 0
    hint: Optional[str] = None
    counterparty = title
    if title == "Zinsen" or event_type in INTEREST_TYPES:
        booking_text, hint, counterparty = "Zinsen", "kapitalertrag", "Trade Republic Zinsen"
    elif title == "Steuerkorrektur" or event_type in TAX_TYPES:
        booking_text, hint = "Steuerkorrektur", "steuern"
    elif title == "Einzahlung" or event_type in TOPUP_TYPES:
        booking_text, hint = "Einzahlung", "umbuchung"
    elif title == "Trade Republic Card" or event_type == "CARD_ORDER_BILLED":
        booking_text, hint = "Kartengebühr", "bankgebuehren"
    elif event_type == "CARD_SUCCESSFUL_ATM_WITHDRAWAL":
        booking_text, hint = "Bargeldabhebung", "abhebung"
    elif event_type in CARD_TYPES:
        booking_text = "Erstattung" if positive else "Kartenzahlung"
    elif event_type in TRANSFER_TYPES or subtitle in ("Fertig", "Gesendet"):
        booking_text = "Überweisung"
    elif subtitle == "Vorabpauschale":
        booking_text, hint = "Vorabpauschale", "steuern"
    elif event_type == "CREDIT" or subtitle in DIVIDEND_SUBTITLES:
        booking_text, hint = subtitle or "Dividende", ("kapitalertrag" if positive else "steuern")
    elif event_type in TRADE_TYPES or subtitle in TRADE_SUBTITLES or "Order" in subtitle or subtitle.startswith("Sparplan"):
        booking_text, hint = subtitle or "Wertpapiergeschäft", "sparen"
    elif event_type.startswith("SSP_CORPORATE_ACTION") or subtitle in CORPORATE_SUBTITLES:
        booking_text, hint = subtitle or "Kapitalmaßnahme", ("kapitalertrag" if positive else "steuern")
    elif "contacts" in icon:
        booking_text = "Überweisung"
    elif "merchant" in icon or (not event_type and not subtitle):
        booking_text = "Erstattung" if positive else "Kartenzahlung"
    else:
        booking_text = subtitle or "Trade Republic"
    return {
        "uid": event["id"],
        "booking_date": _berlin_date(event["timestamp"]),
        "amount_cents": cents,
        "counterparty": counterparty,
        "purpose": subtitle or booking_text,
        "booking_text": booking_text,
        "category_hint": hint,
        "status": "reserved" if status == "PENDING" else "booked",
    }


class TradeRepublicConnector(Connector):
    type = "traderepublic"
    label = "Trade Republic"
    institution = "Trade Republic"
    description = (
        "Verrechnungskonto mit Kartenzahlungen, Überweisungen, Zinsen und Sparplänen, dazu das Depot mit Kursen. "
        "Bei der Anmeldung schickt Trade Republic eine Bestätigung an dein Handy."
    )
    fields = [
        Field("phone", "Handynummer", placeholder="+4917612345678", help="Die Nummer, mit der du dich bei Trade Republic anmeldest."),
        Field("pin", "PIN", type="password", secret=True, help="Deine vierstellige Trade-Republic-PIN."),
        Field("app_version", "App-Version", required=False, advanced=True, placeholder=DEFAULT_APP_VERSION,
              help="Nur ändern, wenn die Anmeldung mit „App-Version wird nicht unterstützt“ scheitert."),
    ]
    auto_hours = 6
    secret_bound_fields = ("phone",)

    def _client(self) -> TRClient:
        seed = self.state.setdefault("device_seed", uuid.uuid4().hex)
        return TRClient(
            self.config["phone"], self.secrets["pin"], cookies=self.state.get("cookies"),
            app_version=self.config.get("app_version") or None, device_seed=seed,
        )

    def _login(self, client: TRClient) -> None:
        if not self.job.interactive:
            raise NeedsUser("Trade Republic: Bitte neu anmelden.")
        self.job.say("Melde mich bei Trade Republic an …")
        process = client.start_login()
        if process.get("requiredAction") == "AUTHENTICATOR_VERIFICATION":
            code = self.job.ask("Code aus deiner Authenticator-App für Trade Republic", kind="code")
            client.verify_authenticator(code)
        else:
            self.job.waiting("Bitte bestätige die Anmeldung in der Trade-Republic-App auf deinem Handy.", app="Trade Republic")
            expires = process.get("expiresAt")
            try:
                deadline = expires / 1000 if isinstance(expires, (int, float)) and expires > 1e11 else (
                    float(expires) if isinstance(expires, (int, float)) else
                    datetime.fromisoformat(str(expires).replace("Z", "+00:00")).timestamp())
            except (TypeError, ValueError):
                deadline = time.time() + 120
            while True:
                status = process.get("status")
                if status in ("CONFIRMED", "COMPLETED"):
                    break
                if status not in (None, "PENDING"):
                    raise TRError(f"Anmeldung nicht bestätigt ({status}).")
                if time.time() > deadline:
                    raise TRError("Die Anmeldung wurde nicht rechtzeitig bestätigt.")
                self.job.sleep(2)
                process = client.process()
            self.job.done_waiting()
        self.state["cookies"] = client.export_cookies()

    async def _fetch(self, client: TRClient, not_before: date) -> dict:
        await client.connect()
        try:
            events: list[dict] = []
            after = None
            for _page in range(200):
                self.job.check()
                response = await client.request({"type": "timelineTransactions", "after": after})
                batch = response.get("items") or []
                events.extend(batch)
                after = (response.get("cursors") or {}).get("after")
                if not after or not batch or _berlin_date(batch[-1]["timestamp"]) < not_before.isoformat():
                    break
            account = client.account()
            cash = await client.request({"type": "cash"})
            positions: list[dict] = []
            sec_acc = account.get("securitiesAccountNumber")
            if sec_acc:
                portfolio = await client.request({"type": "compactPortfolioByType", "secAccNo": sec_acc})
                for category in portfolio.get("categories") or []:
                    for position in category.get("positions") or []:
                        positions.append(position)
            for position in positions:
                isin = position.get("isin") or position.get("instrumentId")
                position["isin"] = isin
                try:
                    instrument = await client.request({"type": "instrument", "id": isin})
                    position["name"] = instrument.get("shortName") or instrument.get("name") or isin
                    position["typeId"] = instrument.get("typeId")
                    exchanges = instrument.get("exchangeIds") or []
                    if exchanges:
                        ticker = await client.request({"type": "ticker", "id": f"{isin}.{exchanges[0]}"}, timeout=10)
                        price = float((ticker.get("last") or {}).get("price"))
                        position["price"] = price / 100 if position.get("typeId") == "bond" else price
                except (TRError, TypeError, ValueError, asyncio.TimeoutError):
                    position.setdefault("name", isin)
            return {"events": events, "account": account, "cash": cash, "positions": positions}
        finally:
            await client.close()

    def sync(self) -> dict:
        client = self._client()
        if not client.resume():
            self._login(client)
        self.job.say("Lade Umsätze und Depot …")
        data = asyncio.run(self._fetch(client, self.since(first_days=3650)))
        self.state["cookies"] = client.export_cookies()

        account_info = data["account"]
        iban = None
        for key in ("cashAccountIban", "iban"):
            if account_info.get(key):
                iban = account_info[key]
        cash_id = self.account("cash", "Trade Republic Konto", "giro", iban=iban)
        bookings = [b for b in (map_event(e) for e in data["events"]) if b]
        stats = self.store(cash_id, bookings)
        cash = data["cash"]
        if isinstance(cash, list) and cash:
            eur = next((c for c in cash if c.get("currencyId") == "EUR"), cash[0])
            self.balance(cash_id, int(round(float(eur.get("amount", 0)) * 100)))

        depot_id = self.account("depot", "Trade Republic Depot", "depot")
        total = 0
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        seen = set()
        with self.db.transaction():
            for position in data["positions"]:
                quantity = float(position.get("netSize") or 0)
                if quantity == 0 or not position.get("isin"):
                    continue
                price = position.get("price") or float(position.get("averageBuyIn") or 0)
                value = int(round(quantity * price * 100))
                cost = int(round(quantity * float(position.get("averageBuyIn") or 0) * 100))
                total += value
                seen.add(position["isin"])
                self.db.execute(
                    """INSERT INTO positions(account_id, isin, name, quantity, price, value_cents, cost_cents, currency, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, 'EUR', ?)
                       ON CONFLICT(account_id, isin) DO UPDATE SET name=excluded.name, quantity=excluded.quantity,
                       price=excluded.price, value_cents=excluded.value_cents, cost_cents=excluded.cost_cents, updated_at=excluded.updated_at""",
                    (depot_id, position["isin"], position.get("name") or position["isin"], quantity, price, value, cost, now),
                )
            for row in self.db.all("SELECT isin FROM positions WHERE account_id=?", (depot_id,)):
                if row["isin"] not in seen:
                    self.db.execute("DELETE FROM positions WHERE account_id=? AND isin=?", (depot_id, row["isin"]))
        self.balance(depot_id, total)
        self.state["history_loaded"] = True
        return {"buchungen_neu": stats["inserted"], "positionen": len(seen)}
