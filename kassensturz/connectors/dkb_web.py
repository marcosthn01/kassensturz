"""DKB through its web banking, using the dkb-robo library (optional extra).

Works right away without any registration and also reads the Visa credit card. Every sync is
a full web login: a Chrome window opens briefly for DKB's captcha, then you approve the login
in the DKB app. Install with:  uv pip install dkb-robo   (or the starter's "DKB Web" option).
"""

from __future__ import annotations

from typing import Any, Optional

from ..engine.text import parse_amount, parse_date
from ..jobs import NeedsUser
from .base import Connector, Field


def _get(item: Any, *names: str) -> Any:
    for name in names:
        if isinstance(item, dict):
            for key in (name, name.lower()):
                if item.get(key) not in (None, ""):
                    return item[key]
        elif getattr(item, name, None) not in (None, ""):
            return getattr(item, name)
    return None


def map_dkb_transaction(tx: dict, card: bool) -> Optional[dict]:
    amount = _get(tx, "amount")
    cents = parse_amount(amount) if not isinstance(amount, (int, float)) else int(round(float(amount) * 100))
    day = parse_date(_get(tx, "bdate", "date", "vdate"))
    if cents is None or day is None:
        return None
    if card:
        text = str(_get(tx, "text") or "")
        return {"booking_date": day, "value_date": parse_date(_get(tx, "vdate")) or day, "amount_cents": cents,
                "counterparty": text[:80], "purpose": text, "booking_text": "Kreditkarte"}
    return {
        "booking_date": day,
        "value_date": parse_date(_get(tx, "vdate")) or day,
        "amount_cents": cents,
        "counterparty": str(_get(tx, "peer") or ""),
        "counterparty_iban": _get(tx, "peeraccount"),
        "purpose": str(_get(tx, "reasonforpayment", "text") or ""),
        "booking_text": str(_get(tx, "postingtext") or ""),
        "creditor_id": _get(tx, "peerid"),
        "mandate_ref": _get(tx, "mandatereference"),
        "e2e_ref": _get(tx, "customerreference"),
    }


class DKBWebConnector(Connector):
    type = "dkb_web"
    label = "DKB Web-Login (inkl. Kreditkarte)"
    institution = "DKB"
    description = (
        "Meldet sich wie im Browser beim DKB-Banking an. Sofort nutzbar, liest auch die Visa-Kreditkarte. "
        "Bei jedem Abruf öffnet sich kurz ein Chrome-Fenster und du gibst in der DKB-App frei."
    )
    fields = [
        Field("user", "Anmeldename"),
        Field("password", "Passwort", type="password", secret=True),
        Field("mfa_device", "Gerät für die Freigabe", type="number", default=1, advanced=True,
              help="Nummer des Geräts, wenn mehrere für die DKB-App registriert sind (1 = erstes)."),
    ]
    auto_hours = None
    secret_bound_fields = ("user",)

    @classmethod
    def available(cls) -> Optional[str]:
        try:
            import dkb_robo  # noqa: F401
        except ImportError:
            return "Erweiterung fehlt: im Projektordner „uv pip install dkb-robo“ ausführen (oder Starter mit DKB-Web-Option)."
        return None

    def sync(self) -> dict:
        if not self.job.interactive:
            raise NeedsUser("Der DKB-Web-Login braucht jedes Mal eine Freigabe in der App.")
        from dkb_robo import DKBRobo

        self.job.waiting("Ein Chrome-Fenster öffnet sich für die DKB-Sicherheitsabfrage. Danach bitte in der DKB-App freigeben.", app="DKB")
        since = self.since(first_days=730)
        inserted = 0
        with DKBRobo(dkb_user=self.config["user"], dkb_password=self.secrets["password"],
                     mfa_device=int(self.config.get("mfa_device") or 1)) as dkb:
            self.job.done_waiting()
            for _key, account in (dkb.account_dic or {}).items():
                self.job.check()
                kind = str(_get(account, "type") or "account")
                card = kind in ("creditcard", "debitcard")
                if kind == "depot":
                    continue
                external = str(_get(account, "iban", "maskedpan", "account", "id"))
                name = str(_get(account, "name") or ("DKB Kreditkarte" if card else "DKB Konto"))
                account_type = "credit" if kind == "creditcard" else ("savings" if "tagesgeld" in name.lower() else "giro")
                if kind == "debitcard":
                    continue  # debit card bookings appear on the current account
                holders = str(_get(account, "holderName", "holdername:", "holdername") or "")
                account_id = self.account(external, name if name.lower().startswith("dkb") else f"DKB {name}", account_type,
                                          iban=_get(account, "iban"), holders=holders)
                self.job.say(f"Lade {name} …")
                rows = dkb.get_transactions(_get(account, "transactions"), kind, since.strftime("%d.%m.%Y"),
                                            self.ctx.today.strftime("%d.%m.%Y"))
                bookings = [b for b in (map_dkb_transaction(r, card) for r in rows or []) if b]
                inserted += self.store(account_id, bookings)["inserted"]
                amount = _get(account, "amount")
                cents = parse_amount(amount) if not isinstance(amount, (int, float)) else int(round(float(amount) * 100))
                if cents is not None:
                    self.balance(account_id, cents)
        self.state["history_loaded"] = True
        return {"buchungen_neu": inserted}

