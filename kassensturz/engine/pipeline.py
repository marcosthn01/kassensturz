"""Everything that has to happen after new data arrived, in the right order."""

from __future__ import annotations

from datetime import date
from typing import Optional

from ..db import Database
from .analysis import cash_accounts, cash_book_for
from .categorize import normalize_and_categorize
from .importer import set_balance
from .insights import refresh_insights
from .locks import PIPELINE_LOCK
from .matching import match_emails, match_wallet
from .recurring import detect_contracts
from .taxonomy import Categories
from .transfers import detect_transfers


def refresh(db: Database, today: Optional[date] = None, *, full: bool = False) -> dict:
    """Categorise, pair transfers, link receipts, detect contracts, update the feed. Never two runs at once
    (`PIPELINE_LOCK`, shared by the requests and the bank syncs)."""
    with PIPELINE_LOCK:
        return _refresh(db, today, full=full)


def credit_cash_withdrawals(db: Database, today: date) -> int:
    """SW-02 (api-contract §2.7): each cash withdrawal that the owner's cash account takes over (booked, not excluded,
    on another visible account, on or after the cash account's first day) adds its amount once to the cash balance.
    Never twice (`cash_credited`); a withdrawal deleted or excluded later is not taken back. Returns how many."""
    accounts = {a["id"]: a for a in db.all("SELECT * FROM accounts")}
    cash = cash_accounts(accounts)
    withdrawal = Categories.load(db).by_key.get("abhebung")
    if not cash or withdrawal is None:
        return 0
    rows = db.all("""SELECT id, account_id, booking_date, amount_cents FROM transactions
                     WHERE category_id=? AND amount_cents<0 AND status='booked' AND excluded=0 AND is_transfer=0
                       AND cash_credited=0""", (withdrawal["id"],))
    credits: dict[int, int] = {}
    done: list[int] = []
    for tx in rows:
        account = accounts.get(tx["account_id"])
        book = cash_book_for(cash, accounts, tx)
        if book is None or account is None or account["hidden"]:
            continue
        credits[book["id"]] = credits.get(book["id"], 0) - tx["amount_cents"]
        done.append(tx["id"])
    if not done:
        return 0
    with db.transaction():
        for account_id, amount in credits.items():
            balance = db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (account_id,)) or 0
            set_balance(db, account_id, balance + amount, today.isoformat())
        db.executemany("UPDATE transactions SET cash_credited=1 WHERE id=?", [(tx_id,) for tx_id in done])
    return len(done)


def _refresh(db: Database, today: Optional[date] = None, *, full: bool = False) -> dict:
    today = today or date.today()
    stats = {"categorized": normalize_and_categorize(db, only_new=not full)}
    stats["transfers"] = detect_transfers(db)
    # Bookings that stopped being transfers need a category again.
    stats["categorized"] += normalize_and_categorize(db, only_new=True)
    stats["cash_credited"] = credit_cash_withdrawals(db, today)
    stats["wallet_matched"] = match_wallet(db, today)
    stats["emails_matched"] = match_emails(db, today)
    if stats["emails_matched"]:
        normalize_and_categorize(db, only_new=True)
    stats["contracts"] = detect_contracts(db, today)
    stats["insights"] = refresh_insights(db, today)
    return stats
