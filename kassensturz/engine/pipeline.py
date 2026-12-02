"""Everything that has to happen after new data arrived, in the right order."""

from __future__ import annotations

from datetime import date
from typing import Optional

from ..db import Database
from .categorize import normalize_and_categorize
from .insights import refresh_insights
from .locks import PIPELINE_LOCK
from .matching import match_emails, match_wallet
from .recurring import detect_contracts
from .transfers import detect_transfers


def refresh(db: Database, today: Optional[date] = None, *, full: bool = False) -> dict:
    """Categorise, pair transfers, link receipts, detect contracts, update the feed. Never two runs at once
    (`PIPELINE_LOCK`, shared by the requests and the bank syncs)."""
    with PIPELINE_LOCK:
        return _refresh(db, today, full=full)


def _refresh(db: Database, today: Optional[date] = None, *, full: bool = False) -> dict:
    today = today or date.today()
    stats = {"categorized": normalize_and_categorize(db, only_new=not full)}
    stats["transfers"] = detect_transfers(db)
    # Bookings that stopped being transfers need a category again.
    stats["categorized"] += normalize_and_categorize(db, only_new=True)
    stats["wallet_matched"] = match_wallet(db, today)
    stats["emails_matched"] = match_emails(db, today)
    if stats["emails_matched"]:
        normalize_and_categorize(db, only_new=True)
    stats["contracts"] = detect_contracts(db, today)
    stats["insights"] = refresh_insights(db, today)
    return stats
