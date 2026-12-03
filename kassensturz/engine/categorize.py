"""Assign a category to every transaction.

Order of precedence: a category the user picked by hand is never touched; then the user's
own rules; then the brand table and keyword lists. Refunds from a shop land in the shop's
category, so they reduce that category's spending instead of showing up as income.
"""

from __future__ import annotations

import re
from typing import Optional

from ..db import Database, utcnow
from .merchants import Merchant, normalize_merchant
from .taxonomy import FALLBACK_EXPENSE, FALLBACK_INCOME, Categories
from .text import alnum_key, fold, mask_ibans_in_text, squash, strip_bidi

# Keyword lists run on the folded "counterparty purpose booking-text". First match wins.
_INCOME_FIRST = [
    (r"\b(lohn|gehalt|gehaelter|bezuege|besoldung|verguetung|salary|payroll|entgelt|gehaltszahlung|lohnabrechnung|ausbildungsverguetung)\b|lohn/gehalt|lohn u\.? gehalt", "gehalt"),
    (r"kindergeld|familienkasse|elterngeld|agentur fuer arbeit|arbeitsagentur|jobcenter|bafoeg|wohngeld|deutsche rentenversicherung|\brente\b|buergergeld|unterhaltsvorschuss|arbeitslosengeld|krankengeld|\bpension\b|landesamt fuer", "staat"),
    (r"zinsen|zinsgutschrift|habenzins|zinsertrag|dividende|ertraegnis|ausschuettung|\bkupon\b|\binterest\b", "kapitalertrag"),
]
_INCOME_LATE = [
    (r"erstattung|rueckerstattung|rueckzahlung|\brefund\b|storno|retoure|rueckueberweisung|\bguthaben\b|finanzamt|gutschrift aus", "erstattung"),
    (r"honorar|rechnung nr|rechnungsnr|provision|nebenjob|minijob|aushilfe|trinkgeld|kleinanzeigen|vinted|verkauf", "nebeneinkunft"),
]
# A cash withdrawal: its category „Bargeldabhebung“ and its merchant „Geldautomat“ (never the bank, FR4-08).
_WITHDRAWAL = r"bargeldauszahlung|geldautomat|\batm\b|barauszahlung|auszahlung ga\b|cash withdrawal|\bbargeld\b|\bga nr"
_WITHDRAWAL_TEXT = re.compile(_WITHDRAWAL)
WITHDRAWAL_MERCHANT = Merchant("Geldautomat", "geldautomat", "abhebung", None)
_EXPENSE = [
    (r"kreditkartenabrechnung|visa-?abrechnung|kartenabrechnung|ausgleich kreditkarte|kreditkarten-?ausgleich", "kreditkartenabrechnung"),
    (r"\b(miete|kaltmiete|warmmiete|mietzahlung|wohnungsmiete|untermiete|garagenmiete|stellplatzmiete|miete\+nk)\b", "miete"),
    (r"nebenkosten|betriebskosten|hausgeld|heizkosten|nk-?abrechnung|muellabfuhr|abwasser", "nebenkosten"),
    (r"rundfunk", "rundfunk"),
    (_WITHDRAWAL, "abhebung"),
    (r"kontofuehrung|kontogebuehr|entgeltabschluss|abschluss per|kartenentgelt|jahresentgelt|auslandseinsatz|fremdwaehrungs|sollzins|ueberziehungszins|dispozins|kartenpreis|depotgebuehr|\bentgelt\b", "bankgebuehren"),
    (r"darlehen|kreditrate|\btilgung\b|ratenkredit|leasingrate", "kredit"),
    (r"einkommensteuer|kfz-?steuer|umsatzsteuer|steuernummer|steuer-?nr|vorauszahlung est", "steuern"),
    (r"\bspende", "spende"),
    (r"sparplan|wertpapier|sparrate|vermoegenswirksam|bausparen|\betf\b|\bdepot\b|tagesgeld|festgeld", "sparen"),
    (r"\babschlag\b|\bstrom\b|erdgas|\bgas\b|fernwaerme", "strom_gas"),
]
_ANY = [
    (r"umbuchung|uebertrag|eigenuebertrag|kontouebertrag", "umbuchung"),
]
# Money the user sends to or receives from an own account that is not connected (Tagesgeld elsewhere).
_SAVINGS_TEXT = re.compile(r"tagesgeld|festgeld|sparkonto|sparbuch|sparen|sparrate|sparplan|ruecklage|notgroschen|\bdepot\b|\betf\b")


def _compile(table: list[tuple[str, str]]) -> list[tuple[re.Pattern[str], str]]:
    return [(re.compile(pattern), category) for pattern, category in table]


_INCOME_FIRST_C, _INCOME_LATE_C, _EXPENSE_C, _ANY_C = (_compile(t) for t in (_INCOME_FIRST, _INCOME_LATE, _EXPENSE, _ANY))


def _first(table: list[tuple[re.Pattern[str], str]], text: str) -> Optional[str]:
    for pattern, category in table:
        if pattern.search(text):
            return category
    return None


def guess_category(amount_cents: int, merchant: Merchant, text: str) -> str:
    """Category key from the built-in knowledge alone (no user rules)."""
    if amount_cents > 0:
        return (
            _first(_INCOME_FIRST_C, text)
            or merchant.category
            or _first(_INCOME_LATE_C, text)
            or _first(_ANY_C, text)
            or FALLBACK_INCOME
        )
    return merchant.category or _first(_EXPENSE_C, text) or _first(_ANY_C, text) or FALLBACK_EXPENSE


def partner_names(db: Database) -> list[str]:
    """Folded names of the partner(s) sharing an account: the setting plus co-holders of shared accounts."""
    names = {fold(n) for n in re.split(r"[,;]", db.get_setting("partner_name", "") or "") if len(n.strip()) > 2}
    owner = fold(db.get_setting("owner_name", "") or "")
    for row in db.all("SELECT holders FROM accounts WHERE shared=1 AND holders<>''"):
        for holder in re.split(r",| und | & |;", row["holders"]):
            holder = fold(holder)
            if len(holder) > 2 and holder != owner and not (owner and (holder in owner or owner in holder)):
                names.add(holder)
    return sorted(names)


def is_partner(partners: list[str], counterparty: str) -> bool:
    if not partners:
        return False
    name = fold(counterparty)
    for partner in partners:
        parts = partner.split()
        # "Lena Schneider" matches "Schneider, Lena" and "LENA SCHNEIDER" but not just "Schneider GmbH".
        if partner in name or (len(parts) >= 2 and all(part in name for part in parts)):
            return True
    return False


def is_owner(owner: str, partners: list[str], counterparty: str) -> bool:
    """The user is the other side: a transfer to or from an own account elsewhere.

    Not a joint account ("Max und Lena"): money paid into it is the household's, not a transfer to oneself.
    """
    if len(owner) <= 4 or not is_partner([owner], counterparty) or is_partner(partners, counterparty):
        return False
    return not re.search(r"\bund\b|&|\+", fold(counterparty))


def rule_matches(rule: dict, tx: dict, text: str) -> bool:
    sign = rule["amount_sign"]
    if sign and (tx["amount_cents"] > 0) != (sign > 0):
        return False
    pattern = rule["pattern"]
    if rule["field"] == "merchant":
        return (tx.get("merchant_key") or "") == pattern
    if rule["field"] == "iban":
        return (tx.get("counterparty_iban") or "").replace(" ", "").upper() == pattern.replace(" ", "").upper()
    if rule["op"] == "regex":
        try:
            return re.search(pattern, text) is not None
        except re.error:
            return False
    if rule["op"] == "equals":
        return text == fold(pattern)
    return fold(pattern) in text


def match_text(tx: dict) -> str:
    return fold(f"{tx.get('counterparty') or ''} {tx.get('purpose') or ''} {tx.get('booking_text') or ''}")


def override_merchant(text: str) -> Merchant:
    """The merchant the owner typed for one booking (api-contract §3.4), verbatim (spaces squeezed): its key is its
    own letters and digits, its category guess the brand's (if the text names a brand), no payment service."""
    name = squash(text)[:80]
    brand = normalize_merchant(name, "")
    return Merchant(name, alnum_key(name)[:40] or "unbekannt", brand.category, None)


def normalize_and_categorize(db: Database, *, only_new: bool = False) -> int:
    """Fill merchant fields and categories. Returns the number of changed transactions.

    With only_new, only transactions without a merchant key are looked at (fast path after
    an import); otherwise everything that the user has not categorised by hand is re-evaluated,
    which is needed after rules change.
    """
    categories = Categories.load(db)
    rules = db.all("SELECT * FROM rules ORDER BY (source = 'user') DESC, id DESC")
    partners = partner_names(db)
    owner = fold(db.get_setting("owner_name", "") or "")
    where = "merchant_key IS NULL" if only_new else "1=1"
    rows = db.all(
        f"""SELECT id, amount_cents, counterparty, counterparty_iban, purpose, booking_text,
                   merchant, merchant_key, merchant_override, category_id, category_src, category_hint, is_transfer
            FROM transactions WHERE {where}"""
    )
    updates = []
    for tx in rows:
        before = (tx["merchant"], tx["merchant_key"], tx["category_id"], tx["category_src"])
        if tx["merchant_override"]:
            # Named by the owner (or, brand-normalised, by a matching receipt e-mail): used exactly as written.
            # „Rossmann Drogerie“ stays „Rossmann Drogerie“; only the category guess comes from the brand table.
            merchant = override_merchant(tx["merchant_override"])
        else:
            merchant = normalize_merchant(tx["counterparty"] or "", tx["purpose"] or "")
            text = match_text(tx)
            if tx["amount_cents"] < 0 and _WITHDRAWAL_TEXT.search(text) \
                    and guess_category(tx["amount_cents"], merchant, text) == "abhebung":
                # Cash from a machine: the bank that paid it out is the account, not a merchant (FR4-08). Only when
                # the booking is a withdrawal by its text (a supermarket's cash-back keeps its brand).
                merchant = WITHDRAWAL_MERCHANT
        # A merchant name is shown in many places: an IBAN in a text it came from never appears there in full.
        merchant = Merchant(strip_bidi(mask_ibans_in_text(merchant.name)), merchant.key, merchant.category, merchant.via)
        tx["merchant_key"] = merchant.key
        category_id, src = tx["category_id"], tx["category_src"]
        if src not in ("user", "transfer"):
            text = match_text(tx)
            rule = next((r for r in rules if rule_matches(r, tx, text)), None)
            if rule is not None:
                category_id, src = rule["category_id"], "rule"
            elif tx["amount_cents"] > 0 and is_partner(partners, tx["counterparty"]):
                category_id, src = categories.id("partner"), "auto"
            elif is_owner(owner, partners, tx["counterparty"] or ""):
                category_id, src = categories.id("sparen" if _SAVINGS_TEXT.search(text) else "umbuchung"), "auto"
            elif tx["category_hint"] in categories.by_key:
                # The connector knows better than any guess (Trade Republic trades, dividends).
                category_id, src = categories.id(tx["category_hint"]), "auto"
            else:
                category_id, src = categories.id(guess_category(tx["amount_cents"], merchant, text)), "auto"
        after = (merchant.name, merchant.key, category_id, src)
        if after != before:
            updates.append((*after, utcnow(), tx["id"]))
    if updates:
        db.executemany(
            "UPDATE transactions SET merchant=?, merchant_key=?, category_id=?, category_src=?, updated_at=? WHERE id=?",
            updates,
        )
    return len(updates)


def learn_from_correction(db: Database, tx: dict, category_id: int) -> int:
    """Create (or move) the rule "this merchant always belongs to this category".

    Returns the number of other transactions of the merchant that were re-categorised.
    """
    return learn_with_undo(db, tx, category_id)["changed"]


def learn_with_undo(db: Database, tx: dict, category_id: int) -> dict:
    """`learn_from_correction`, and what it changed, for „Rückgängig“ (SW-09): {changed, category_id, rule_id (the
    rule created, None when nothing was learned), replaced (the rule rows it replaced), bookings [(id, old category,
    old source)] of the re-categorised bookings}."""
    key = tx.get("merchant_key")
    out: dict = {"changed": 0, "category_id": category_id, "rule_id": None, "replaced": [], "bookings": []}
    if not key or key == "unbekannt":
        return out
    with db.transaction():
        out["replaced"] = db.all("SELECT * FROM rules WHERE field='merchant' AND pattern=? AND amount_sign=0", (key,))
        db.execute("DELETE FROM rules WHERE field='merchant' AND pattern=? AND amount_sign=0", (key,))
        out["rule_id"] = db.execute(
            "INSERT INTO rules(field, op, pattern, category_id, amount_sign, source, created_at) VALUES('merchant', 'equals', ?, ?, 0, 'user', ?)",
            (key, category_id, utcnow()),
        ).lastrowid
        rows = db.all("""SELECT id, category_id, category_src FROM transactions
                         WHERE merchant_key=? AND id<>? AND (category_src IS NULL OR category_src IN ('auto', 'rule'))""",
                      (key, tx["id"]))
        out["bookings"] = [(row["id"], row["category_id"], row["category_src"]) for row in rows]
        db.executemany("UPDATE transactions SET category_id=?, category_src='rule', updated_at=? WHERE id=?",
                       [(category_id, utcnow(), row["id"]) for row in rows])
    out["changed"] = len(rows)
    return out


def undo_learning(db: Database, record: dict) -> int:
    """Take back one `learn_with_undo` (SW-09): every listed booking gets its old category and source again, but only
    where it still has the learned category from the rule (a booking the owner changed in between is left alone); the
    created rule goes (if it still exists) and the rule it replaced comes back. Returns the bookings restored."""
    restored = 0
    with db.transaction():
        for tx_id, category_id, source in record["bookings"]:
            restored += db.execute(
                "UPDATE transactions SET category_id=?, category_src=?, updated_at=? WHERE id=? AND category_id IS ? "
                "AND category_src='rule'", (category_id, source, utcnow(), tx_id, record["category_id"])).rowcount
        if record.get("rule_id") is not None:
            db.execute("DELETE FROM rules WHERE id=?", (record["rule_id"],))
        for rule in record.get("replaced") or []:
            columns = [key for key in rule if key != "id"]
            exists = db.scalar("SELECT 1 FROM rules WHERE id=?", (rule["id"],))
            names = columns if exists else ["id", *columns]
            db.execute(f"INSERT OR REPLACE INTO rules({', '.join(names)}) VALUES({', '.join('?' for _ in names)})",
                       [rule[key] for key in names])
    return restored
