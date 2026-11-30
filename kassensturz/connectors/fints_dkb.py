"""DKB (or any German bank) via FinTS/HBCI with python-fints.

FinTS is the classic home-banking interface of German banks. It needs a product ID, which the
German banking industry hands out for free (https://www.fints.org/de/hersteller/produktregistrierung,
about two to three weeks). DKB asks for an approval in the DKB app when a sync starts.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Optional

from ..jobs import NeedsUser
from .base import Connector, Field, split_iban_prefix

DKB_SERVER = "https://fints.dkb.de/fints"
DKB_BLZ = "12030000"


def map_mt940(data: dict) -> Optional[dict]:
    """A python-fints / mt940 transaction (its .data dict) as a booking."""
    amount = data.get("amount")
    if amount is None:
        return None
    value = getattr(amount, "amount", amount)
    cents = int(round(float(value) * 100))
    booking = data.get("date") or data.get("entry_date")
    if booking is None:
        return None
    iban = data.get("applicant_iban")
    name = data.get("applicant_name") or ""
    if not iban:
        iban, name = split_iban_prefix(name)
    purpose = data.get("purpose") or data.get("transaction_details") or ""
    return {
        "booking_date": str(booking)[:10],
        "value_date": str(data.get("entry_date") or booking)[:10],
        "amount_cents": cents,
        "currency": data.get("currency") or "EUR",
        "counterparty": name,
        "counterparty_iban": iban,
        "purpose": purpose,
        "booking_text": data.get("posting_text") or "",
        "creditor_id": data.get("applicant_creditor_id"),
        "mandate_ref": data.get("additional_position_reference"),
        "e2e_ref": data.get("end_to_end_reference"),
    }


class FinTSConnector(Connector):
    type = "fints"
    label = "DKB über FinTS/HBCI"
    institution = "DKB"
    description = (
        "Klassisches Online-Banking-Verfahren. Braucht eine kostenlose Produkt-ID (Antrag bei fints.org, ca. 2–3 Wochen). "
        "Bei jedem Abruf fragt die DKB eine Freigabe in der DKB-App ab. Kreditkarten am besten per CSV ergänzen."
    )
    fields = [
        Field("user", "Anmeldename", help="Dein Anmeldename für das DKB-Banking."),
        Field("pin", "Passwort", type="password", secret=True),
        Field("product_id", "FinTS-Produkt-ID", help="Kostenlos bei fints.org beantragen (Formular „Produktregistrierung“)."),
        Field("blz", "Bankleitzahl", default=DKB_BLZ, advanced=True),
        Field("server", "FinTS-Server", default=DKB_SERVER, advanced=True),
        Field("tan_mechanism", "TAN-Verfahren", default="940", advanced=True, help="DKB: 940 = Freigabe in der DKB-App."),
    ]
    auto_hours = None
    secret_bound_fields = ("server", "blz", "user")

    @classmethod
    def validate(cls, config: dict) -> None:
        server = (config.get("server") or DKB_SERVER).strip()
        if not server.lower().startswith("https://"):
            raise ValueError("Der FinTS-Server muss mit https:// beginnen.")

    @classmethod
    def available(cls) -> Optional[str]:
        try:
            import fints  # noqa: F401
        except ImportError:
            return "Das Paket „fints“ fehlt."
        return None

    def _resolve(self, client: Any, response: Any) -> Any:
        """Answer TAN requests until the bank returns the actual result."""
        from fints.client import NeedTANResponse

        started = time.time()
        while isinstance(response, NeedTANResponse):
            if response.decoupled:
                self.job.waiting("Bitte gib den Zugriff in deiner DKB-App frei.", app="DKB")
                if time.time() - started > 300:
                    raise NeedsUser("Die Freigabe in der DKB-App kam nicht rechtzeitig.")
                self.job.sleep(3)
                response = client.send_tan(response, "")
            else:
                image = None
                if response.challenge_matrix:
                    mime, data = response.challenge_matrix
                    image = f"data:{mime};base64,{base64.b64encode(data).decode()}"
                tan = self.job.ask(response.challenge or "Bitte TAN eingeben", kind="code", image=image)
                response = client.send_tan(response, tan)
        self.job.done_waiting()
        return response

    def sync(self) -> dict:
        from fints.client import FinTS3PinTanClient

        if not self.job.interactive:
            raise NeedsUser("FinTS braucht bei der DKB für jeden Abruf eine Freigabe.")
        blob = base64.b64decode(self.state["client_data"]) if self.state.get("client_data") else None
        client = FinTS3PinTanClient(
            self.config.get("blz") or DKB_BLZ,
            self.config["user"],
            self.secrets["pin"],
            self.config.get("server") or DKB_SERVER,
            product_id=self.config["product_id"],
            from_data=blob,
        )
        wanted = self.config.get("tan_mechanism") or "940"
        if not client.get_current_tan_mechanism():
            client.fetch_tan_mechanisms()
            mechanisms = client.get_tan_mechanisms()
            if wanted in mechanisms:
                client.set_tan_mechanism(wanted)
            elif mechanisms:
                options = [f"{key}: {value.name}" for key, value in mechanisms.items()]
                choice = self.job.ask("Welches TAN-Verfahren?", kind="choice", options=options)
                client.set_tan_mechanism(choice.split(":", 1)[0])
        if client.selected_tan_medium is None and client.is_tan_media_required():
            _usage, media = client.get_tan_media()
            if len(media) == 1:
                client.set_tan_medium(media[0])
            elif not media:
                client.selected_tan_medium = ""
            else:
                names = [m.tan_medium_name for m in media]
                choice = self.job.ask("Welches Gerät für die Freigabe?", kind="choice", options=names)
                client.set_tan_medium(media[names.index(choice)])

        since = self.since(first_days=365)
        inserted = 0
        accounts_done = 0
        with client:
            if client.init_tan_response:
                client.init_tan_response = self._resolve(client, client.init_tan_response)
            sepa_accounts = self._resolve(client, client.get_sepa_accounts())
            details = {}
            try:
                for info in client.get_information().get("accounts", []):
                    if info.get("iban"):
                        details[info["iban"]] = info
            except Exception:
                pass
            for sepa in sepa_accounts:
                self.job.check()
                self.job.say(f"Lade Konto {sepa.iban} …")
                info = details.get(sepa.iban, {})
                owners = info.get("owner_name") or []
                holders = " und ".join(owners) if isinstance(owners, list) else str(owners)
                product = info.get("product_name") or "Konto"
                kind = "savings" if "tagesgeld" in product.lower() else "giro"
                account_id = self.account(sepa.iban, f"DKB {product} ··{sepa.iban[-4:]}", kind, iban=sepa.iban, holders=holders)
                transactions = self._resolve(client, client.get_transactions(sepa, since, self.ctx.today))
                bookings = [b for b in (map_mt940(dict(t.data)) for t in transactions or []) if b]
                inserted += self.store(account_id, bookings)["inserted"]
                balance = self._resolve(client, client.get_balance(sepa))
                if balance is not None and getattr(balance, "amount", None) is not None:
                    self.balance(account_id, int(round(float(balance.amount.amount) * 100)))
                accounts_done += 1
        self.state["client_data"] = base64.b64encode(client.deconstruct(including_private=True)).decode()
        self.state["history_loaded"] = True
        return {"buchungen_neu": inserted, "konten": accounts_done}

