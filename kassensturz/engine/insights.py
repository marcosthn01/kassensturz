"""The notification feed: salary arrived, a contract got more expensive, a debit looks doubled...

Every insight has a stable key. Regenerating never brings back one the user dismissed, and
conditions that no longer hold (a budget back in range) disappear on their own.
"""

from __future__ import annotations

import json
import statistics
from datetime import date, timedelta
from typing import Optional

from ..db import Database, utcnow
from . import recurring
from .analysis import Classifier, load_transactions, summarize
from .budgets import budget_status
from .forecast import build_forecast
from .taxonomy import HABIT_CATEGORIES
from .text import add_months, format_date_de, format_eur, month_bounds, to_date

MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
VOLATILE = {"forecast", "budget", "overdue", "overdrawn", "notice"}


def _pct(new: int, old: int) -> str:
    if not old:
        return ""
    return f"{(abs(new) - abs(old)) / abs(old) * 100:+.0f} %".replace("+", "+").replace(".", ",")


def generate(db: Database, today: Optional[date] = None) -> list[dict]:
    today = today or date.today()
    out: list[dict] = []

    def add(key: str, type_: str, severity: str, title: str, body: str, on: date, **data) -> None:
        out.append({"key": key, "type": type_, "severity": severity, "title": title, "body": body, "date": on.isoformat(), "data": data})

    contracts = [recurring.effective(c) for c in db.all("SELECT * FROM contracts WHERE user_state<>'ignored'")]
    classifier = Classifier(db)

    # Salary arrived.
    for c in contracts:
        if c["is_salary"] and c["last_date"] and (today - to_date(c["last_date"])).days <= 4:
            add(f"salary:{c['id']}:{c['last_date']}", "salary", "good", "Dein Gehalt ist da",
                f"{format_eur(c['amount_cents'])} von {c['name']} sind eingegangen.", to_date(c["last_date"]), contract_id=c["id"])

    # Price changes, new and overdue contracts, notice periods.
    for c in contracts:
        history = json.loads(c["price_history"] or "[]")
        if history:
            change = history[-1]
            changed_on = to_date(change["date"])
            if (today - changed_on).days <= 60 and abs(change["new"]) > abs(change["old"]) and c["direction"] == "out":
                interval = recurring.BY_KEY.get(c["interval"])
                per_year = (abs(change["new"]) - abs(change["old"])) * (interval.per_year if interval else 12)
                add(f"price:{c['id']}:{change['date']}", "price", "warn", f"{c['name']} ist teurer geworden",
                    f"Statt {format_eur(abs(change['old']))} jetzt {format_eur(abs(change['new']))} ({_pct(change['new'], change['old'])}). "
                    f"Das sind {format_eur(int(per_year))} mehr im Jahr.", changed_on, contract_id=c["id"])
        if c["first_date"] and (today - to_date(c["first_date"])).days <= 75 and c["direction"] == "out" and not c["user_state"] and c["status"] == "active":
            interval = recurring.BY_KEY.get(c["interval"])
            add(f"newcontract:{c['id']}", "contract", "info", f"Neuer Vertrag erkannt: {c['name']}",
                f"{format_eur(abs(c['amount_cents']))} {interval.label if interval else ''}. Passt das so?", to_date(c["last_date"]), contract_id=c["id"])
        if c["status"] == "overdue" and c["direction"] == "out" and c["user_state"] != "cancelled":
            add(f"overdue:{c['id']}:{c['next_date']}", "overdue", "info", f"{c['name']} wurde nicht abgebucht",
                f"Erwartet war {format_eur(abs(c['amount_cents']))} um den {format_date_de(c['next_date'])}. Gekündigt oder nur verspätet?",
                to_date(c["next_date"]), contract_id=c["id"])
        if c["status"] == "overdue" and c["is_salary"]:
            add(f"overdue:{c['id']}:{c['next_date']}", "overdue", "warn", "Gehalt noch nicht da",
                f"Erwartet war es um den {format_date_de(c['next_date'])}.", to_date(c["next_date"]), contract_id=c["id"])
        elif c["status"] == "overdue" and c["direction"] == "in":
            add(f"overdue:{c['id']}:{c['next_date']}", "overdue", "info", f"Noch nicht eingegangen: {c['name']}",
                f"Erwartet waren {format_eur(c['amount_cents'])} um den {format_date_de(c['next_date'])}.",
                to_date(c["next_date"]), contract_id=c["id"])
        if c.get("cancel_notice_days") and c.get("term_end") and c["user_state"] != "cancelled":
            deadline = to_date(c["term_end"]) - timedelta(days=int(c["cancel_notice_days"]))
            if 0 <= (deadline - today).days <= 30:
                add(f"notice:{c['id']}:{deadline.isoformat()}", "notice", "warn", f"Kündigungsfrist für {c['name']} läuft ab",
                    f"Wer kündigen will, muss das bis {format_date_de(deadline.isoformat())} tun. Sonst verlängert sich der Vertrag.",
                    today, contract_id=c["id"])

    recent = load_transactions(db, today - timedelta(days=35), today)
    # Doubled debits: same merchant, same amount, within three days.
    outgoing = [t for t in recent if t["amount_cents"] < 0 and not t["is_transfer"] and t["status"] == "booked"]
    for i, a in enumerate(outgoing):
        for b in outgoing[i + 1:]:
            if b["merchant_key"] != a["merchant_key"] or b["amount_cents"] != a["amount_cents"]:
                continue
            if (to_date(b["booking_date"]) - to_date(a["booking_date"])).days > 3:
                continue
            key = classifier.categories.key(a["category_id"])
            if key in HABIT_CATEGORIES and not a["contract_id"]:
                continue
            if a["contract_id"] or abs(a["amount_cents"]) >= 2000:
                add(f"dup:{a['id']}:{b['id']}", "duplicate", "warn", f"Doppelt abgebucht? {a['merchant']}",
                    f"Zweimal {format_eur(abs(a['amount_cents']))} am {format_date_de(a['booking_date'])} und {format_date_de(b['booking_date'])}.",
                    to_date(b["booking_date"]), transaction_ids=[a["id"], b["id"]])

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
        add(f"unusual:{t['id']}", "unusual", "info", f"Größere Ausgabe bei {t['merchant']}",
            f"{format_eur(-t['amount_cents'])} für {classifier.categories.name(t['category_id'])}. Eine Ausgabe ist sonst meist um {format_eur(int(typical))}.",
            to_date(t["booking_date"]), transaction_ids=[t["id"]])

    # Refunds.
    for t in recent:
        if t["amount_cents"] >= 1000 and classifier.kind(t) == "expense" and (today - to_date(t["booking_date"])).days <= 10:
            add(f"refund:{t['id']}", "refund", "good", f"Geld zurück von {t['merchant']}",
                f"{format_eur(t['amount_cents'])} wurden erstattet.", to_date(t["booking_date"]), transaction_ids=[t["id"]])

    # Budgets.
    for b in budget_status(db, today):
        if b["state"] == "over":
            body = (f"{format_eur(b['spent'])} von {format_eur(b['available'])} ausgegeben." if b["available"] > 0 else
                    f"Durch Überziehungen der Vormonate liegt das Budget schon {format_eur(-b['available'])} im Minus.")
            add(f"budget:{b['category_id']}:over", "budget", "warn", f"Budget {b['name']} überschritten", body, today,
                category_id=b["category_id"])
        elif b["state"] == "warn":
            if b["projected"] > b["available"] and b["ratio"] < 0.8:
                title = f"Budget {b['name']} wird knapp"
                body = (f"Bei deinem Tempo gibst du bis zum Ende des Zeitraums {format_eur(b['projected'])} aus, "
                        f"{format_eur(b['projected'] - b['available'])} mehr als geplant. Noch {format_eur(b['left'])} übrig.")
            else:
                title = f"Budget {b['name']} fast aufgebraucht"
                body = f"{format_eur(b['spent'])} von {format_eur(b['available'])} ausgegeben, noch {format_eur(b['left'])} übrig."
            add(f"budget:{b['category_id']}:warn", "budget", "info", title, body, today, category_id=b["category_id"])

    # Forecast.
    if db.scalar("SELECT 1 FROM accounts WHERE include_liquid=1 AND hidden=0 AND balance_cents IS NOT NULL"):
        forecast = build_forecast(db, today, horizon_days=120)
        end = format_date_de(forecast["period"]["end"])
        if forecast["status"] == "short":
            add(f"forecast:{forecast['period']['start']}:short", "forecast", "alert", "Es wird knapp",
                f"Wenn du so weitermachst, fehlen bis {end} etwa {format_eur(forecast['shortfall'])}.", today)
        elif forecast["status"] == "tight":
            add(f"forecast:{forecast['period']['start']}:tight", "forecast", "warn", "Wenig Spielraum",
                f"Bis {end} bleiben voraussichtlich nur {format_eur(forecast['projected_end'])} übrig.", today)

    # Overdrawn accounts.
    for account in db.all("SELECT * FROM accounts WHERE hidden=0 AND type='giro' AND balance_cents<0"):
        add(f"overdrawn:{account['id']}", "overdrawn", "alert", f"{account['name']} im Minus",
            f"Kontostand {format_eur(account['balance_cents'])}. Dispozinsen sind teuer.", today, account_id=account["id"])

    # Monthly review in the first week of a month.
    if today.day <= 7:
        last_month_end = today.replace(day=1) - timedelta(days=1)
        start, end = month_bounds(last_month_end.strftime("%Y-%m"))
        if db.scalar("SELECT MIN(booking_date) FROM transactions") and db.scalar("SELECT MIN(booking_date) FROM transactions") <= start.isoformat():
            s = summarize(db, start, end, classifier)
            if s["income"] or s["expenses"]:
                top = s["groups"][0]["name"] if s["groups"] else None
                body = f"{format_eur(s['income'])} rein, {format_eur(s['expenses'])} ausgegeben, {format_eur(s['saved'])} gespart."
                if top:
                    body += f" Am meisten ging für {top} drauf."
                add(f"review:{start.strftime('%Y-%m')}", "review", "info", f"Dein {MONTHS_DE[start.month - 1]} im Rückblick", body, today, month=start.strftime("%Y-%m"))

    # Price change announcements found in e-mails.
    for email in db.all("SELECT * FROM emails WHERE kind='price_change' AND date>=?", ((today - timedelta(days=45)).isoformat(),)):
        add(f"mailprice:{email['id']}", "price", "warn", f"Preisänderung angekündigt: {email['sender_name'] or email['sender_addr']}",
            email["subject"], to_date(email["date"]), email_id=email["id"])

    return out


def refresh_insights(db: Database, today: Optional[date] = None) -> int:
    today = today or date.today()
    items = generate(db, today)
    keys = {item["key"] for item in items}
    now = utcnow()
    with db.transaction():
        for item in items:
            db.execute(
                """INSERT INTO insights(key, type, severity, title, body, data, date, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET title=excluded.title, body=excluded.body, severity=excluded.severity,
                   data=excluded.data""",
                (item["key"], item["type"], item["severity"], item["title"], item["body"], json.dumps(item["data"]), item["date"], now),
            )
        for row in db.all("SELECT id, key, type, date FROM insights"):
            if row["key"] in keys:
                continue
            if row["type"] in VOLATILE or row["date"] < (today - timedelta(days=60)).isoformat():
                db.execute("DELETE FROM insights WHERE id=?", (row["id"],))
    return len(items)


def list_insights(db: Database, limit: int = 50) -> list[dict]:
    order = "CASE severity WHEN 'alert' THEN 0 WHEN 'warn' THEN 1 WHEN 'good' THEN 2 ELSE 3 END"
    rows = db.all(f"SELECT * FROM insights WHERE dismissed=0 ORDER BY date DESC, {order}, id DESC LIMIT ?", (limit,))
    for row in rows:
        row["data"] = json.loads(row["data"] or "{}")
    return rows


__all__ = ["generate", "refresh_insights", "list_insights", "add_months"]
