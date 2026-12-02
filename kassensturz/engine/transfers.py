"""Recognise money moving between the user's own accounts.

Such bookings are neither income nor spending. A pair is two bookings with opposite amounts
on two own accounts a few days apart, where at least one side looks like a transfer (it names
an own IBAN, the account holder, the other bank, or uses words like "Umbuchung"). A booking
that names an own IBAN is a transfer even when the other side is not imported.
"""

from __future__ import annotations

import re
from datetime import timedelta

from ..db import Database, utcnow
from .taxonomy import Categories
from .text import fold, normalize_iban, to_date

_TRANSFER_WORDS = re.compile(
    r"umbuchung|uebertrag|eigenuebertrag|kontouebertrag|eigenes konto|eigene konten|einzahlung|auszahlung|"
    r"kreditkartenabrechnung|kartenabrechnung|ausgleich|tagesgeld|sparkonto|festgeld|verrechnungskonto|"
    r"gutschrift von|sparplan|depot"
)
_INSTITUTION_WORDS = {
    "dkb": ["dkb", "deutsche kreditbank"],
    "trade republic": ["trade republic", "traderepublic"],
}
NEUTRAL_KEYS = {"umbuchung", "kreditkartenabrechnung", "sparen"}
MAX_DAYS = 4


def _signal(tx: dict, own_ibans: dict[str, int], owner: str, other_institutions: list[str], neutral_ids: set[int]) -> int:
    """How strongly a booking looks like a transfer: 2 strong, 1 weak, 0 none."""
    iban = normalize_iban(tx["counterparty_iban"])
    if iban and own_ibans.get(iban) not in (None, tx["account_id"]):
        return 2
    text = fold(f"{tx['counterparty']} {tx['purpose']} {tx['booking_text']}")
    if owner and len(owner) > 4 and owner in fold(tx["counterparty"]):
        return 1
    if tx["category_id"] in neutral_ids:
        return 1
    if _TRANSFER_WORDS.search(text):
        return 1
    return 1 if any(word in text for word in other_institutions) else 0


def detect_transfers(db: Database) -> int:
    """Mark transfer pairs. Returns the number of bookings whose transfer state changed."""
    categories = Categories.load(db)
    neutral_ids = {categories.id(key) for key in NEUTRAL_KEYS if key in categories.by_key}
    accounts = {a["id"]: a for a in db.all("SELECT id, iban, institution, type FROM accounts")}
    own_ibans = {normalize_iban(a["iban"]): a["id"] for a in accounts.values() if a["iban"]}
    owner = fold(db.get_setting("owner_name", "") or "")

    institution_words: dict[int, list[str]] = {}
    for account_id in accounts:
        words = []
        for other_id, other in accounts.items():
            if other_id == account_id:
                continue
            inst = fold(other["institution"])
            words.extend(_INSTITUTION_WORDS.get(inst, [inst] if len(inst) > 3 else []))
        institution_words[account_id] = words

    txs = db.all(
        """SELECT id, account_id, booking_date, amount_cents, counterparty, counterparty_iban, purpose,
                  booking_text, category_id, category_src, is_transfer, transfer_peer_id, transfer_account_id
           FROM transactions WHERE status='booked' AND excluded=0 ORDER BY booking_date, id"""
    )
    by_amount: dict[int, list[dict]] = {}
    for tx in txs:
        by_amount.setdefault(tx["amount_cents"], []).append(tx)

    result: dict[int, tuple[int, int | None, int | None]] = {}
    signals: dict[int, int] = {}

    def signal(tx: dict) -> int:
        """Computed only for bookings that have a counterpart (the text work is the expensive part)."""
        value = signals.get(tx["id"])
        if value is None:
            value = signals[tx["id"]] = _signal(tx, own_ibans, owner, institution_words[tx["account_id"]], neutral_ids)
        return value

    def names_own_iban(tx: dict) -> bool:
        iban = normalize_iban(tx["counterparty_iban"])
        return bool(iban and own_ibans.get(iban) not in (None, tx["account_id"]))

    for tx in txs:
        tx["_day"] = to_date(tx["booking_date"])
    for tx in txs:
        if tx["id"] in result or tx["category_src"] == "user" or tx["amount_cents"] == 0:
            continue
        day = tx["_day"]
        candidates = [other for other in by_amount.get(-tx["amount_cents"], [])
                      if other["id"] not in result and other["account_id"] != tx["account_id"]
                      and other["category_src"] != "user" and abs((other["_day"] - day).days) <= MAX_DAYS]
        if not candidates:
            if names_own_iban(tx):  # names an own IBAN: a transfer even without the other side
                result[tx["id"]] = (1, None, own_ibans[normalize_iban(tx["counterparty_iban"])])
            continue
        if signal(tx) == 0:
            continue
        best = None
        for other in candidates:
            gap = abs((other["_day"] - day).days)
            mine = normalize_iban(accounts[tx["account_id"]]["iban"])
            theirs = normalize_iban(accounts[other["account_id"]]["iban"])
            tx_cp, other_cp = normalize_iban(tx["counterparty_iban"]), normalize_iban(other["counterparty_iban"])
            if (tx_cp and theirs and tx_cp != theirs) or (other_cp and mine and other_cp != mine):
                # A named counter account that is not the other side: e.g. the partner paying into the joint account.
                continue
            cross = bool((mine and other_cp == mine) or (theirs and tx_cp == theirs))
            score = (cross, signal(other) > 0, -gap)
            if best is None or score > best[0]:
                best = (score, other)
        if best is not None:
            other = best[1]
            result[tx["id"]] = (1, other["id"], other["account_id"])
            result[other["id"]] = (1, tx["id"], tx["account_id"])
        elif signal(tx) == 2:
            result[tx["id"]] = (1, None, own_ibans[normalize_iban(tx["counterparty_iban"])])

    umbuchung_id = categories.id("umbuchung")
    now = utcnow()
    changed = 0
    with db.transaction():
        for tx in txs:
            if tx["category_src"] == "user":
                continue
            new = result.get(tx["id"])
            if new:
                if (tx["is_transfer"], tx["transfer_peer_id"], tx["transfer_account_id"]) == new and tx["category_src"] == "transfer":
                    continue
                category_id = tx["category_id"] if tx["category_id"] in neutral_ids else umbuchung_id
                db.execute(
                    """UPDATE transactions SET is_transfer=1, transfer_peer_id=?, transfer_account_id=?,
                       category_id=?, category_src='transfer', updated_at=? WHERE id=?""",
                    (new[1], new[2], category_id, now, tx["id"]),
                )
                changed += 1
            elif tx["is_transfer"] or tx["category_src"] == "transfer":
                # No longer a transfer: let the categoriser look at it again.
                db.execute(
                    """UPDATE transactions SET is_transfer=0, transfer_peer_id=NULL, transfer_account_id=NULL,
                       category_src=NULL, merchant_key=NULL, updated_at=? WHERE id=?""",
                    (now, tx["id"]),
                )
                changed += 1
    return changed


def window(days: int = MAX_DAYS) -> timedelta:
    return timedelta(days=days)
