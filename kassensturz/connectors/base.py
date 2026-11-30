"""What every data source has in common: its settings form, its stored state, and sync()."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, ClassVar, Optional

from ..db import Database
from ..engine.importer import ensure_account, set_balance, upsert_transactions
from ..jobs import Job

# IBAN lengths of the countries whose accounts show up in German statements most.
IBAN_LENGTHS = {"DE": 22, "AT": 20, "NL": 18, "FR": 27, "LU": 20, "IE": 22, "BE": 16, "ES": 24, "IT": 27, "CH": 21,
                "GB": 22, "PL": 28, "DK": 18, "SE": 24, "FI": 18, "PT": 25, "LT": 20, "EE": 20, "MT": 31, "CY": 28}


def split_iban_prefix(text: str) -> tuple[Optional[str], str]:
    """'DE02120300000000202051Muster GmbH' -> ('DE02120300000000202051', 'Muster GmbH')."""
    text = (text or "").strip()
    match = re.match(r"^([A-Z]{2})(\d{2})", text)
    if match and match.group(1) in IBAN_LENGTHS:
        length = IBAN_LENGTHS[match.group(1)]
        candidate = text[:length]
        if len(candidate) == length and re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", candidate):
            return candidate, text[length:].strip()
    return None, text


def is_joint(holders: str) -> bool:
    """Holder text of a joint account: "A und B", "A, B", "A & B", "Gemeinschaftskonto"."""
    text = (holders or "").lower()
    if len(text) <= 5:
        return False
    if re.search(r"\bund\b|&|;|gemeinschaft|\boder\b", text):
        return True
    # "Mustermann, Max" is one person, "Max Mustermann, Lena Schneider" are two.
    return "," in text and len(re.findall(r"[a-zäöüß]+", text)) >= 4


@dataclass
class Field:
    name: str
    label: str
    type: str = "text"  # text, password, textarea, select, number, checkbox
    secret: bool = False
    required: bool = True
    default: Any = None
    options: Optional[list] = None
    help: str = ""
    placeholder: str = ""
    advanced: bool = False

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class SyncContext:
    db: Database
    connection: dict
    config: dict
    secrets: dict
    state: dict
    job: Job
    today: date = field(default_factory=date.today)


class Connector:
    type: ClassVar[str] = ""
    label: ClassVar[str] = ""
    institution: ClassVar[str] = ""
    description: ClassVar[str] = ""
    fields: ClassVar[list[Field]] = []
    # Run automatically every N hours when no user interaction is needed; None = only by hand.
    auto_hours: ClassVar[Optional[float]] = None
    # The connection needs a browser-based authorisation step (PSD2 consent).
    needs_authorization: ClassVar[bool] = False
    # Settings that decide where the stored password is sent. Changing one requires entering the password again.
    secret_bound_fields: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def validate(cls, config: dict) -> None:
        """Raise ValueError for settings that must not be accepted."""

    def __init__(self, ctx: SyncContext):
        self.ctx = ctx
        self.db = ctx.db
        self.config = ctx.config
        self.secrets = ctx.secrets
        self.state = ctx.state
        self.job = ctx.job

    @classmethod
    def describe(cls) -> dict:
        return {
            "type": cls.type,
            "label": cls.label,
            "institution": cls.institution,
            "description": cls.description,
            "fields": [f.as_dict() for f in cls.fields],
            "auto_hours": cls.auto_hours,
            "needs_authorization": cls.needs_authorization,
            "secret_bound_fields": list(cls.secret_bound_fields),
            "available": cls.available(),
        }

    @classmethod
    def available(cls) -> Optional[str]:
        """None when usable, otherwise the reason why not (a missing extra package)."""
        return None

    # -- helpers for subclasses ---------------------------------------------------------------

    def account(self, external_id: str, name: str, type: str, iban: Optional[str] = None, currency: str = "EUR",
                holders: str = "") -> int:
        """Find or create an account. Several holders ("Max Mustermann und Lena Schneider") mark a joint account."""
        return ensure_account(
            self.db, connection_id=self.ctx.connection["id"], external_id=external_id, name=name,
            institution=self.institution, type=type, iban=iban, currency=currency,
            shared=is_joint(holders), holders=holders if is_joint(holders) else "",
        )

    def store(self, account_id: int, transactions: list[dict], *, replace_pending: bool = True) -> dict:
        return upsert_transactions(self.db, account_id, transactions, self.type, replace_pending=replace_pending)

    def balance(self, account_id: int, cents: int, on: Optional[date] = None) -> None:
        set_balance(self.db, account_id, cents, (on or self.ctx.today).isoformat())

    def since(self, first_days: int = 730, overlap_days: int = 21) -> date:
        """Start date for fetching: everything on the first run, a safety overlap afterwards."""
        from datetime import timedelta

        last = self.ctx.connection.get("last_sync_at")
        if last and self.state.get("history_loaded"):
            return date.fromisoformat(last[:10]) - timedelta(days=overlap_days)
        return self.ctx.today - timedelta(days=first_days)

    def sync(self) -> dict:
        raise NotImplementedError
