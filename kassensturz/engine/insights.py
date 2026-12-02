"""The notification feed ("Hinweise"): salary arrived, a contract got more expensive, a debit looks doubled...

Every insight has a stable key. Regenerating never brings back one the user dismissed, and
conditions that no longer hold (a budget back in range) disappear on their own.

Titles are fixed wording (security-model §3.23). A counterparty, merchant, contract or account
name never appears in a title or body; it goes into the separate `subject` (at most 40
characters), which the app shows as data ("Betrifft: …"). So a 1-cent transfer with a "hotline"
in its text cannot make Kassensturz itself appear to say something.

Each insight maps to a push kind (`insight_kind`, design-spec §7.5) and a deep link into the app
(`insight_url`).
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from ..db import Database, utcnow
from . import recurring
from .analysis import Classifier, first_booking, load_transactions, summarize
from .budgets import budget_status
from .forecast import build_forecast, current_period, periods_before, salary_contract, salary_late
from .goals import list_goals
from .taxonomy import HABIT_CATEGORIES, Categories
from .text import (add_months, alnum_key, format_day_de, format_eur, format_eur_whole, mask_ibans_in_text, month_name_de,
                   subject_text, to_date)

MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
# Conditions that disappear as soon as they no longer hold.
VOLATILE = {"forecast", "budget", "overdue", "overdrawn", "notice", "low_balance", "consent_expiry"}

# Push kinds of insights (design-spec §7.5); the owner can switch each one on or off.
INSIGHT_KINDS = ("salary", "salary_missing", "forecast", "overdrawn", "low_balance", "unusual", "duplicate", "refund",
                 "contract_new", "price", "overdue", "notice", "review", "budget", "goal")
# Security warnings (security-model §3.4, §3.23): always pushed, no switch.
SECURITY_KINDS = ("consent_expiry", "new_creditor", "mini_transfer")
TYPE_TO_KIND = {"contract": "contract_new"}
CONSENT_WARN_DAYS = 14
NEW_CREDITOR_DAYS = 14
NEW_CREDITOR_HISTORY_DAYS = 45
MINI_TRANSFER_CENTS = 100
MONTH = re.compile(r"\d{4}-\d{2}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MERCHANT_KEY = re.compile(r"[a-z0-9]{1,40}")
DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", re.ASCII)
# Words in a sender's display name that say nothing about who it is.
SENDER_NOISE = re.compile(r"(?i)\b(kundenservice|kundenbetreuung|kundendienst|service|team|support|no-?reply|info|"
                          r"newsletter|shop|online|kontakt|mail|e-?mail|gmbh|ag|se|kg|co|ohg|ug|mbh|deutschland|germany)\b")
# Domain labels that are not a company name (mail.example.de → example).
GENERIC_LABELS = {"mail", "email", "e-mail", "info", "service", "news", "newsletter", "noreply", "no-reply", "kontakt",
                  "kunden", "kundenservice", "online", "web", "www", "post", "rechnung", "rechnungen", "billing"}
SECOND_LEVEL = {"co", "com", "net", "org", "gv", "ac"}  # example.co.uk, example.com.au


def sender_domain(address: Any) -> str:
    """The domain of a sender's mail address, lower-case (`amazon.de`); '' when it does not look like one.
    Never the part before the @ (it can hold a customer number or a name, security-model §3.23)."""
    text = str(address or "").strip().lower()
    if "@" not in text:
        return ""
    domain = text.rsplit("@", 1)[1].strip(" <>.")
    return domain if len(domain) <= 80 and DOMAIN.fullmatch(domain) else ""


def sender_label(email: dict) -> str:
    """Who a mail is from, for a Hinweis `subject`: the display name, or the domain when the name is empty or
    holds an address. Never the address itself."""
    name = " ".join(str(email.get("sender_name") or "").split())
    if name and "@" not in name:
        return name
    return sender_domain(email.get("sender_addr"))


def _sender_keys(email: dict) -> set:
    """Comparable keys for the sender of a mail: its display name and merchant hint without noise words,
    and the company label of its domain (`swm` for `service@swm.de`)."""
    keys = set()
    for text in (email.get("sender_name"), email.get("merchant_hint")):
        key = alnum_key(SENDER_NOISE.sub(" ", str(text or "")))
        if len(key) >= 2:
            keys.add(key)
    labels = sender_domain(email.get("sender_addr")).split(".")
    if len(labels) >= 2:
        label = labels[-3] if len(labels) >= 3 and labels[-2] in SECOND_LEVEL else labels[-2]
        key = alnum_key(label)
        if len(key) >= 2 and label not in GENERIC_LABELS:
            keys.add(key)
    return keys


def _contract_keys(contract: dict) -> set:
    return {k for k in (contract.get("merchant_key") or "", alnum_key(contract.get("name")),
                        alnum_key(contract.get("user_name"))) if len(k) >= 2}


def _same_company(a: str, b: str) -> bool:
    """Equal, or the shorter key (at least 5 characters) inside the longer one („netflix“ / „netflixcom“)."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 5 and short in long_


def mail_contract(email: dict, contracts: list) -> Optional[dict]:
    """The contract a price-change mail is about: the one outgoing, not ended contract whose merchant or name
    matches the sender. None when none matches or several do (then the Hinweis keeps its general link)."""
    keys = _sender_keys(email)
    if not keys:
        return None
    found = {c["id"]: c for c in contracts
             if c.get("direction") == "out" and c.get("status") != "ended" and c.get("user_state") != "ignored"
             and any(_same_company(s, k) for s in keys for k in _contract_keys(c))}
    return next(iter(found.values())) if len(found) == 1 else None


def _dot(text: str) -> str:
    """End a sentence after a date: „2. Dez.“ already ends with its dot, „3. Jan. 2027“ gets one."""
    return text if text.endswith(".") else text + "."


def _eur_sentence(cents: int) -> str:
    """Whole euros in a budget sentence, like the budget rows (design-spec §1.5): „6 €“; a positive amount under
    1 € reads „weniger als 1 €“ instead of „0 €“ or „1 €“."""
    return "weniger als 1 €" if 0 < cents < 100 else format_eur_whole(cents)


def _pct(new: int, old: int) -> str:
    if not old:
        return ""
    return f"{(abs(new) - abs(old)) / abs(old) * 100:+.0f} %".replace(".", ",")


def _parse_moment(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _low_balance(db: Database, today: date, add) -> None:
    """Kontowecker: an everyday account fell below its threshold (one Hinweis per crossing)."""
    since: dict = db.get_setting("low_balance_since", {}) or {}
    if not isinstance(since, dict):
        since = {}
    default = db.get_setting("low_balance_cents")
    kept: dict = {}
    for account in db.all("SELECT * FROM accounts WHERE hidden=0 AND include_liquid=1 AND type IN ('giro', 'cash') ORDER BY id"):
        threshold = account["low_balance_cents"] if account["low_balance_cents"] is not None else default
        if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0 or account["balance_cents"] is None:
            continue
        if account["balance_cents"] >= threshold:
            continue
        if account["type"] == "giro" and account["balance_cents"] < 0:
            continue  # „Konto im Minus“ already says it, one Hinweis per state
        key = str(account["id"])
        first = since.get(key) if isinstance(since.get(key), str) else today.isoformat()
        kept[key] = first
        add(f"low_balance:{account['id']}:{first}", "low_balance", "warn", f"Kontostand unter {format_eur_whole(threshold)}",
            f"Kontostand {format_eur(account['balance_cents'])}.", to_date(first), subject=account["name"],
            account_id=account["id"], amount_cents=account["balance_cents"])
    if kept != since:
        db.set_setting("low_balance_since", kept)


def _consents(db: Database, today: date, add, now: Optional[datetime] = None) -> None:
    """The bank consent ends within 14 days (or ended): renew it in the app (security-model §3.4).

    Compared with the real moment in UTC (`now`, for tests), never the local date with the UTC time of day."""
    now = now or datetime.now(timezone.utc)
    for row in db.all("SELECT id, name, consent_until FROM connections WHERE type='enablebanking' AND consent_until IS NOT NULL"):
        until = _parse_moment(row["consent_until"])
        if until is None or until - now > timedelta(days=CONSENT_WARN_DAYS):
            continue
        day = until.date().isoformat()
        if until <= now:
            add(f"consent:{row['id']}:{day}", "consent_expiry", "alert", "Bankfreigabe abgelaufen",
                "Kassensturz kann diese Konten erst wieder abrufen, wenn du die Freigabe erneuerst: Konten › Bankverbindungen.",
                today, subject=row["name"], connection_id=row["id"])
        else:
            add(f"consent:{row['id']}:{day}", "consent_expiry", "warn", "Bankfreigabe bald erneuern",
                f"Die Lese-Freigabe endet am {_dot(format_day_de(day, today))} Erneuern kannst du sie unter Konten › Bankverbindungen. "
                "Die DKB-App zeigt dabei nur einen Zugriff auf Kontoinformationen, nie einen Betrag.",
                today, subject=row["name"], connection_id=row["id"])


def _subtree(categories: Categories, key: str) -> set[int]:
    """The id of a category and of its sub-categories."""
    if key not in categories.by_key:
        return set()
    root = categories.id(key)
    return {root} | {row["id"] for row in categories.rows if row["parent_id"] == root}


def _days_text(days: list[str], today: date) -> str:
    """„am 1. Dez. und 2. Dez.“, „am 30. Nov., 1. Dez. und 2. Dez.“"""
    parts = [format_day_de(day, today) for day in days]
    return "am " + (parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " und " + parts[-1])


def _same_debit(a: dict, b: dict) -> bool:
    """Same merchant and amount, and nothing that tells the two apart (two Kita mandates are two contracts)."""
    if b["merchant_key"] != a["merchant_key"] or b["amount_cents"] != a["amount_cents"]:
        return False
    for field in ("mandate_ref", "e2e_ref"):
        if a.get(field) and b.get(field) and str(a[field]).strip() != str(b[field]).strip():
            return False
    return True


def _fraud_warnings(db: Database, today: date, add) -> None:
    """New SEPA creditor and tiny incoming transfers with a text (security-model §3.23)."""
    recent_start = (today - timedelta(days=NEW_CREDITOR_DAYS)).isoformat()
    account_start = {r["account_id"]: r["first"] for r in db.all(
        "SELECT account_id, MIN(booking_date) AS first FROM transactions GROUP BY account_id")}
    first_seen = {r["creditor_id"]: r["first"] for r in db.all(
        "SELECT creditor_id, MIN(booking_date) AS first FROM transactions WHERE creditor_id IS NOT NULL AND creditor_id<>'' "
        "GROUP BY creditor_id")}
    for tx in db.all(
        """SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.creditor_id, t.merchant, t.counterparty
           FROM transactions t JOIN accounts a ON a.id=t.account_id
           WHERE a.hidden=0 AND t.amount_cents<0 AND t.status='booked' AND t.creditor_id IS NOT NULL AND t.creditor_id<>''
             AND t.booking_date>=? AND t.booking_date<=? ORDER BY t.booking_date, t.id""", (recent_start, today.isoformat())):
        if first_seen.get(tx["creditor_id"]) != tx["booking_date"]:
            continue
        begin = account_start.get(tx["account_id"])
        if not begin or (to_date(tx["booking_date"]) - to_date(begin)).days < NEW_CREDITOR_HISTORY_DAYS:
            continue  # the account's history is too short to call anything "new"
        first_seen[tx["creditor_id"]] = "done"  # one Hinweis per creditor
        add(f"newcreditor:{tx['id']}", "new_creditor", "warn", "Neue Lastschrift von einem unbekannten Gläubiger",
            "Prüf, ob du sie kennst. Falls nicht: bei deiner Bank zurückholen (8 Wochen lang, ohne Mandat 13 Monate) und "
            "dort melden.", to_date(tx["booking_date"]), subject=tx["merchant"] or tx["counterparty"],
            transaction_ids=[tx["id"]], amount_cents=tx["amount_cents"])

    capital = _subtree(Categories.load(db), "kapitalertrag")
    for tx in db.all(
        """SELECT t.id, t.booking_date, t.amount_cents, t.counterparty, t.counterparty_iban, t.purpose, t.category_id
           FROM transactions t JOIN accounts a ON a.id=t.account_id
           WHERE a.hidden=0 AND t.amount_cents>0 AND t.amount_cents<? AND t.status='booked' AND t.is_transfer=0
             AND t.booking_date>=? AND t.booking_date<=? AND TRIM(t.purpose)<>'' ORDER BY t.booking_date, t.id""",
            (MINI_TRANSFER_CENTS, recent_start, today.isoformat())):
        if tx["category_id"] in capital:
            continue  # interest and dividends
        if not str(tx["counterparty"] or "").strip() and not tx["counterparty_iban"]:
            continue  # no sender at all: the bank's own booking (Abschluss … Habenzinsen)
        if tx["counterparty_iban"]:
            known = db.scalar("SELECT 1 FROM transactions WHERE counterparty_iban=? AND id<>? AND booking_date<=? LIMIT 1",
                              (tx["counterparty_iban"], tx["id"], tx["booking_date"]))
        else:
            name = alnum_key(tx["counterparty"])
            known = bool(name) and any(alnum_key(r["counterparty"]) == name for r in db.all(
                "SELECT counterparty FROM transactions WHERE id<>? AND booking_date<=? AND counterparty<>''",
                (tx["id"], tx["booking_date"])))
        if known:
            continue
        add(f"mini:{tx['id']}", "mini_transfer", "warn", "Mini-Überweisung mit Text",
            "Ein typischer Betrugstrick. Ruf keine Nummer daraus an und öffne keinen Link daraus.",
            to_date(tx["booking_date"]), subject=tx["counterparty"], transaction_ids=[tx["id"]], amount_cents=tx["amount_cents"])


def generate(db: Database, today: Optional[date] = None, now: Optional[datetime] = None) -> list[dict]:
    today = today or date.today()
    out: list[dict] = []

    def add(key: str, type_: str, severity: str, title: str, body: str, on: date, *, subject: Any = None, **data) -> None:
        out.append({"key": key, "type": type_, "severity": severity, "title": title, "body": body, "date": on.isoformat(),
                    "subject": subject_text(subject), "data": data})

    contracts = [recurring.effective(c) for c in db.all(
        f"SELECT * FROM contracts WHERE user_state<>'ignored' AND {recurring.SHOWN_CONTRACT_SQL}")]
    classifier = Classifier(db)

    # Salary arrived.
    for c in contracts:
        if c["is_salary"] and c["direction"] == "in" and c["last_date"] and 0 <= (today - to_date(c["last_date"])).days <= 4:
            # What was booked that day (with Weihnachtsgeld in it, more than the contract amount).
            booked = db.scalar("SELECT SUM(amount_cents) FROM transactions WHERE contract_id=? AND booking_date=? "
                               "AND amount_cents>0 AND excluded=0", (c["id"], c["last_date"])) or c["amount_cents"]
            add(f"salary:{c['id']}:{c['last_date']}", "salary", "good", "Dein Gehalt ist da",
                f"{format_eur(booked)} sind eingegangen.", to_date(c["last_date"]), subject=c["name"],
                contract_id=c["id"], amount_cents=booked)

    # „Gehalt noch nicht da": the salary contract and the rule of the forecast (`salary_late`), nothing else.
    salary = salary_contract(db)
    late = salary_late(db, today) if salary else None

    # Price changes, new and overdue contracts, notice periods.
    for c in contracts:
        try:
            history = json.loads(c["price_history"] or "[]")
        except ValueError:
            history = []
        if history:
            change = history[-1]
            changed_on = to_date(change["date"])
            if 0 <= (today - changed_on).days <= 60 and abs(change["new"]) > abs(change["old"]) and c["direction"] == "out":
                interval = recurring.BY_KEY.get(c["interval"])
                per_year = (abs(change["new"]) - abs(change["old"])) * (interval.per_year if interval else 12)
                add(f"price:{c['id']}:{change['date']}", "price", "warn", "Teurer geworden",
                    f"Statt {format_eur(abs(change['old']))} jetzt {format_eur(abs(change['new']))} ({_pct(change['new'], change['old'])}). "
                    f"Das sind {format_eur(int(per_year))} mehr im Jahr.", changed_on, subject=c["name"], contract_id=c["id"],
                    amount_cents=abs(change["new"]) - abs(change["old"]))
        if c["first_date"] and (today - to_date(c["first_date"])).days <= 75 and c["direction"] == "out" and not c["user_state"] and c["status"] == "active":
            interval = recurring.BY_KEY.get(c["interval"])
            add(f"newcontract:{c['id']}", "contract", "info", "Neuer Vertrag erkannt",
                f"{format_eur(abs(c['amount_cents']))} {interval.label if interval else ''}. Passt das so?".replace(" .", "."),
                to_date(c["last_date"]), subject=c["name"], contract_id=c["id"], amount_cents=c["amount_cents"])
        if c["status"] == "overdue" and c["direction"] == "out" and c["user_state"] != "cancelled":
            add(f"overdue:{c['id']}:{c['next_date']}", "overdue", "info", "Nicht abgebucht",
                f"Erwartet war {format_eur(abs(c['amount_cents']))} um den {_dot(format_day_de(c['next_date'], today))} "
                "Gekündigt oder nur verspätet?",
                to_date(c["next_date"]), subject=c["name"], contract_id=c["id"], amount_cents=c["amount_cents"])
        if salary is not None and c["id"] == salary["id"]:
            if late:
                add(f"overdue:{c['id']}:{late['expected']}", "overdue", "warn", "Gehalt noch nicht da",
                    f"Erwartet war es um den {_dot(format_day_de(late['expected'], today))}", to_date(late["expected"]),
                    subject=c["name"], contract_id=c["id"], salary=True)
        elif c["status"] == "overdue" and c["direction"] == "in":
            add(f"overdue:{c['id']}:{c['next_date']}", "overdue", "info", "Noch nicht eingegangen",
                f"Erwartet waren {format_eur(c['amount_cents'])} um den {_dot(format_day_de(c['next_date'], today))}",
                to_date(c["next_date"]), subject=c["name"], contract_id=c["id"], amount_cents=c["amount_cents"])
        notice = recurring.notice(c, today)
        if notice["cancel_by"] and c["user_state"] != "cancelled" and c["status"] != "ended":
            deadline = to_date(notice["cancel_by"])
            if 0 <= (deadline - today).days <= 30:
                after = ("sonst läuft der Vertrag danach weiter – dann monatlich kündbar." if notice["notice_kind"] == "min_term"
                         else "sonst verlängert sich der Vertrag.")
                add(f"notice:{c['id']}:{deadline.isoformat()}", "notice", "warn", "Kündigungsfrist läuft ab",
                    f"Bis {format_day_de(deadline, today)} kündigen, {after}",
                    today, subject=c["name"], contract_id=c["id"])

    recent = load_transactions(db, today - timedelta(days=35), today)
    # Doubled debits: same merchant, same amount, within three days (whole bookings, never the parts of a split).
    # Bookings that follow each other within three days are one cluster and one Hinweis („Dreimal …“).
    outgoing = [t for t in load_transactions(db, today - timedelta(days=35), today, parts=False)
                if t["amount_cents"] < 0 and not t["is_transfer"] and t["status"] == "booked"]
    refs = {r["id"]: r for r in db.all(
        "SELECT id, mandate_ref, e2e_ref FROM transactions WHERE booking_date BETWEEN ? AND ? AND amount_cents<0",
        ((today - timedelta(days=35)).isoformat(), today.isoformat()))}
    for t in outgoing:
        t.update({key: refs.get(t["id"], {}).get(key) for key in ("mandate_ref", "e2e_ref")})
    clustered: set[int] = set()
    words = {2: "Zweimal", 3: "Dreimal", 4: "Viermal", 5: "Fünfmal"}
    for i, a in enumerate(outgoing):
        if a["id"] in clustered:
            continue
        cluster = [a]
        for b in outgoing[i + 1:]:
            if (to_date(b["booking_date"]) - to_date(cluster[-1]["booking_date"])).days > 3:
                continue
            if b["id"] not in clustered and all(_same_debit(c, b) for c in cluster):
                cluster.append(b)
        if len(cluster) < 2:
            continue
        clustered.update(t["id"] for t in cluster)
        key = classifier.categories.key(a["category_id"])
        if key in HABIT_CATEGORIES and not a["contract_id"]:
            continue
        if a["contract_id"] or abs(a["amount_cents"]) >= 2000:
            last = cluster[-1]
            # All bookings in one list: the merchant between the first and the last day (api-contract §2.10).
            link = {"merchant_key": a["merchant_key"], "start": a["booking_date"], "end": last["booking_date"]} \
                if MERCHANT_KEY.fullmatch(a["merchant_key"] or "") else {}
            count = words.get(len(cluster), f"{len(cluster)}-mal")
            add(f"dup:{a['id']}", "duplicate", "warn", "Doppelt abgebucht?",
                f"{count} {format_eur(abs(a['amount_cents']))}, {_dot(_days_text([t['booking_date'] for t in cluster], today))} "
                "Ist eine davon falsch, hol sie bei deiner Bank zurück – bei einer Lastschrift geht das 8 Wochen lang.",
                to_date(last["booking_date"]), subject=a["merchant"], transaction_ids=[t["id"] for t in cluster],
                amount_cents=a["amount_cents"], **link)

    # Unusually large spending: far above what this category usually costs.
    history = load_transactions(db, today - timedelta(days=365), today - timedelta(days=15))
    by_category: dict[int, list[int]] = {}
    for t in history:
        if t["amount_cents"] < 0 and classifier.kind(t) == "expense":
            by_category.setdefault(t["category_id"], []).append(-t["amount_cents"])
    unusual = []
    everything = [v for values in by_category.values() for v in values]
    for t in recent:
        if t["amount_cents"] >= 0 or t["contract_id"] or classifier.kind(t) != "expense" or (today - to_date(t["booking_date"])).days > 14:
            continue
        values = by_category.get(t["category_id"], [])
        if len(values) >= 5:
            typical = statistics.median(values)
            if -t["amount_cents"] >= max(4 * typical, 10000):
                unusual.append((t, typical))
        elif everything and -t["amount_cents"] >= 25000:
            # Hardly any history in this category: compare with spending overall.
            unusual.append((t, statistics.median(everything)))
    for t, typical in sorted(unusual, key=lambda x: x[0]["amount_cents"])[:3]:
        add(f"unusual:{t['id']}", "unusual", "info", "Größere Ausgabe",
            f"{format_eur(-t['amount_cents'])} für {classifier.categories.name(t['category_id'])} – sonst meist um "
            f"{format_eur_whole(int(typical))}.",
            to_date(t["booking_date"]), subject=t["merchant"], transaction_ids=[t["id"]], amount_cents=t["amount_cents"])

    # Refunds.
    for t in recent:
        if t["amount_cents"] >= 1000 and classifier.kind(t) == "expense" and (today - to_date(t["booking_date"])).days <= 10:
            add(f"refund:{t['id']}", "refund", "good", "Geld zurück", f"{format_eur(t['amount_cents'])} wurden erstattet.",
                to_date(t["booking_date"]), subject=t["merchant"], transaction_ids=[t["id"]], amount_cents=t["amount_cents"])

    # Budgets. „Bis wann“ in the words of the period mode (design-spec §1.4: never „Zeitraum“ outside the settings).
    # Every amount in whole euros, like the budget rows on Übersicht, Ausgaben and Budgets (design-spec §1.5).
    period = current_period(db, today)
    until = {"salary": "bis zum Gehalt", "calendar": "bis Monatsende"}.get(period.mode,
                                                                          f"bis {format_day_de(period.end, today)}")
    for b in budget_status(db, today, period):
        if b["state"] == "over":
            body = (f"{_eur_sentence(b['spent'])} von {_eur_sentence(b['available'])} ausgegeben." if b["available"] > 0 else
                    "Durch Überziehungen der Vormonate ist für diesen Zeitraum nichts mehr übrig.")
            add(f"budget:{b['category_id']}:over", "budget", "warn", "Budget überschritten", body, today, subject=b["name"],
                category_id=b["category_id"])
        elif b["state"] == "warn":
            if b["projected"] > b["available"] and b["ratio"] < 0.8:
                title = "Budget wird knapp"
                body = (f"{_eur_sentence(b['projected'] - b['available'])} über Plan, wenn du so weitermachst. "
                        f"Noch {_eur_sentence(b['left'])} übrig {_dot(until)}")
            else:
                title = "Budget fast aufgebraucht"
                body = (f"{_eur_sentence(b['spent'])} von {_eur_sentence(b['available'])} ausgegeben, "
                        f"noch {_eur_sentence(b['left'])} übrig.")
            add(f"budget:{b['category_id']}:warn", "budget", "info", title, body, today, subject=b["name"], category_id=b["category_id"])

    # Forecast.
    if db.scalar("SELECT 1 FROM accounts WHERE include_liquid=1 AND hidden=0 AND balance_cents IS NOT NULL"):
        forecast = build_forecast(db, today, horizon_days=120)
        end = format_day_de(forecast["period"]["end"], today)
        if forecast["status"] == "short":
            add(f"forecast:{forecast['period']['start']}:short", "forecast", "alert", "Es wird knapp",
                f"Wenn du so weitermachst, fehlen bis {end} etwa {format_eur(forecast['shortfall'])}.", today,
                amount_cents=-forecast["shortfall"])
        elif forecast["status"] == "tight":
            add(f"forecast:{forecast['period']['start']}:tight", "forecast", "warn", "Wenig Spielraum",
                f"Bis {end} bleiben voraussichtlich nur {format_eur(forecast['projected_end'])} übrig.", today,
                amount_cents=forecast["projected_end"])

    # Overdrawn accounts and the Kontowecker.
    for account in db.all("SELECT * FROM accounts WHERE hidden=0 AND type='giro' AND balance_cents<0"):
        add(f"overdrawn:{account['id']}", "overdrawn", "alert", "Konto im Minus",
            f"Kontostand {format_eur(account['balance_cents'])}. Dispozinsen sind teuer.", today, subject=account["name"],
            account_id=account["id"], amount_cents=account["balance_cents"])
    _low_balance(db, today, add)

    # Rückblick: in the first 7 days of a period, for the period before (design-spec §7.5).
    begin = first_booking(db)
    if period.days_elapsed(today) <= 7 and begin is not None:
        before = periods_before(db, period, 1, today)
        if before and before[0].start >= begin:
            previous = before[0]
            s = summarize(db, previous.start, previous.end, classifier)
            if s["income"] or s["expenses"]:
                top = s["groups"][0]["name"] if s["groups"] else None
                # The order and words of the Rückblick tiles, in whole euros.
                body = (f"Rein {format_eur_whole(s['income'])}, raus {format_eur_whole(s['expenses'])}, "
                        f"gespart {format_eur_whole(s['saved'])}.")
                if top:
                    body += f" Am meisten ging für {top} drauf."
                # The key holds the period's start: two periods never share one Rückblick, even if labels moved.
                add(f"review:{previous.start.isoformat()}:{previous.label_month}", "review", "info",
                    f"Dein {month_name_de(previous.label_month)} im Rückblick", body, today, month=previous.label_month)

    # Price change announcements found in e-mails (the sender's own words are never shown). When the sender is
    # one of the contracts, the Hinweis is about that contract and opens it; otherwise it opens the Hinweise.
    for email in db.all("SELECT * FROM emails WHERE kind='price_change' AND date>=?", ((today - timedelta(days=45)).isoformat(),)):
        contract = mail_contract(email, contracts)
        if contract is not None:
            add(f"mailprice:{email['id']}", "price", "warn", "Preisänderung angekündigt",
                "Für diesen Vertrag wurde per E-Mail eine Preisänderung angekündigt. Bis die neuen Preise gelten, darfst "
                "du meist kündigen.",
                to_date(email["date"]), subject=contract["name"], contract_id=contract["id"], email_id=email["id"])
        else:
            add(f"mailprice:{email['id']}", "price", "warn", "Preisänderung angekündigt",
                "Ein Anbieter hat per E-Mail eine Preisänderung angekündigt. Bis die neuen Preise gelten, darfst du meist "
                "kündigen.",
                to_date(email["date"]), subject=sender_label(email), email_id=email["id"])

    # Sparziele reached.
    for goal in list_goals(db, today):
        if goal["status"] == "done":
            add(f"goal:{goal['id']}:done", "goal", "good", "Sparziel erreicht",
                f"{format_eur_whole(goal['target'])} sind zusammen – geschafft.", today, subject=goal["name"],
                goal_id=goal["id"], amount_cents=goal["target"])

    _consents(db, today, add, now)
    _fraud_warnings(db, today, add)
    return out


def insight_kind(row: dict) -> str:
    """The push kind of a stored insight (design-spec §7.5)."""
    type_ = row.get("type") or ""
    data = row.get("data") if isinstance(row.get("data"), dict) else _data(row)
    if type_ == "overdue" and (data.get("salary") or row.get("title") == "Gehalt noch nicht da"):
        return "salary_missing"
    kind = TYPE_TO_KIND.get(type_, type_)
    return kind if kind in INSIGHT_KINDS or kind in SECURITY_KINDS else "insight"


def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def insight_url(row: dict) -> str:
    """The app route a Hinweis opens (design-spec §7.5); the first match wins."""
    data = row.get("data") if isinstance(row.get("data"), dict) else _data(row)
    type_ = row.get("type")
    if _int(data.get("contract_id")):
        return f"#/vertraege/{data['contract_id']}" + ("?focus=preis" if type_ == "price" else "")
    if type_ == "duplicate" and MERCHANT_KEY.fullmatch(str(data.get("merchant_key") or "")) \
            and all(isinstance(data.get(k), str) and DAY.fullmatch(data[k]) for k in ("start", "end")):
        # „Doppelt abgebucht?“: both bookings in one list (design-spec §2.3 route parameters).
        return f"#/buchungen?merchant={data['merchant_key']}&start={data['start']}&end={data['end']}"
    ids = data.get("transaction_ids")
    if isinstance(ids, list) and ids and _int(ids[0]):
        return f"#/buchungen?tx={ids[0]}"
    if type_ == "budget":
        return "#/ausgaben/budgets"
    if isinstance(data.get("month"), str) and MONTH.fullmatch(data["month"]):
        return f"#/ausgaben/rueckblick/{data['month']}"
    if _int(data.get("account_id")):
        return f"#/konten/{data['account_id']}"
    if _int(data.get("goal_id")):
        return f"#/konten/ziel/{data['goal_id']}"
    if _int(data.get("connection_id")):
        return f"#/konten/verbindungen?edit={data['connection_id']}"
    if type_ == "forecast":
        return "#/start/prognose"
    return "#/start/hinweise"


def _data(row: dict) -> dict:
    try:
        data = json.loads(row.get("data") or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def refresh_insights(db: Database, today: Optional[date] = None) -> int:
    """Store the current Hinweise: new ones are added, changed ones updated, gone volatile ones removed. Only
    differences are written (a refresh with nothing new writes nothing). Never two runs at once."""
    from .locks import PIPELINE_LOCK

    with PIPELINE_LOCK:
        today = today or date.today()
        items = generate(db, today)
        keys = {item["key"] for item in items}
        now = utcnow()
        stored = {row["key"]: row for row in db.all("SELECT id, key, type, severity, title, subject, body, data, date FROM insights")}
        with db.transaction():
            for item in items:
                data = json.dumps(item["data"])
                old = stored.get(item["key"])
                if old is None:
                    db.execute(
                        """INSERT INTO insights(key, type, severity, title, subject, body, data, date, created_at)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (item["key"], item["type"], item["severity"], item["title"], item["subject"], item["body"], data,
                         item["date"], now))
                elif (old["title"], old["subject"], old["body"], old["severity"], old["data"]) != (
                        item["title"], item["subject"], item["body"], item["severity"], data):
                    db.execute("UPDATE insights SET title=?, subject=?, body=?, severity=?, data=? WHERE id=?",
                               (item["title"], item["subject"], item["body"], item["severity"], data, old["id"]))
            for row in stored.values():
                if row["key"] in keys:
                    continue
                if row["type"] in VOLATILE or row["date"] < (today - timedelta(days=60)).isoformat():
                    db.execute("DELETE FROM insights WHERE id=?", (row["id"],))
        return len(items)


INSIGHT_FIELDS = ("id", "type", "severity", "title", "subject", "body", "date", "dismissed")


def public_insight(row: dict) -> dict:
    """The fields of a Hinweis the app gets: explicit, with `kind`, `url` and the parsed `data`."""
    data = _data(row)
    out = {key: row[key] for key in INSIGHT_FIELDS}
    out["dismissed"] = bool(out["dismissed"])
    out["subject"] = mask_ibans_in_text(out["subject"])  # a counterparty can hold an IBAN (security-model §3.23)
    out["data"] = data
    out["kind"] = insight_kind({**row, "data": data})
    out["url"] = insight_url({**row, "data": data})
    return out


def list_insights(db: Database, limit: int = 50) -> list[dict]:
    order = "CASE severity WHEN 'alert' THEN 0 WHEN 'warn' THEN 1 WHEN 'good' THEN 2 ELSE 3 END"
    rows = db.all(f"SELECT * FROM insights WHERE dismissed=0 ORDER BY date DESC, {order}, id DESC LIMIT ?", (limit,))
    return [public_insight(row) for row in rows]


def count_insights(db: Database) -> int:
    return int(db.scalar("SELECT COUNT(*) FROM insights WHERE dismissed=0") or 0)


__all__ = ["generate", "refresh_insights", "list_insights", "count_insights", "public_insight", "insight_kind",
           "insight_url", "INSIGHT_KINDS", "SECURITY_KINDS", "add_months", "mail_contract", "sender_domain", "sender_label"]
