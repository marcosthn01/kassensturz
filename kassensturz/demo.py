"""Realistic sample data: 14 months of a Munich household with DKB and Trade Republic.

Used to try the app before connecting real accounts, and by the tests. Everything created
here is marked so that it can be removed again without touching real data.
"""

from __future__ import annotations

import json
import random
import uuid
from datetime import date, datetime, time, timedelta
from typing import Optional

from .db import Database, utcnow
from .engine.importer import ensure_account, set_balance, upsert_transactions
from .engine.pipeline import refresh
from .engine.text import add_months, days_in_month, next_business_day, previous_business_day

OWNER = "Max Mustermann"
PARTNER = "Lena Schneider"
IBAN_GIRO = "DE02120300000012345678"
IBAN_JOINT = "DE02120300000055667788"
IBAN_PARTNER = "DE91500105175407324931"
IBAN_TAGESGELD = "DE02120300000087654321"
IBAN_TR = "DE48100123450000112233"
# Budgets of the sample household: (main category, amount in cents, carry the rest over). The two in
# TIGHT_BUDGETS are fitted to the spending on the day the demo is loaded (tighten_budgets).
DEMO_BUDGETS = (("lebensmittel", 65000, 1), ("essen", 24000, 0), ("shopping", 30000, 0), ("freizeit", 25000, 0))
# The sample depot's positions: ISIN, name, quantity, price, cost.
DEMO_POSITIONS = (
    ("IE00B4L5Y983", "iShares Core MSCI World", 92.4317, 107.52, 860020),
    ("IE00BK5BQT80", "Vanguard FTSE All-World", 23.8812, 138.11, 302000),
    ("US0378331005", "Apple", 5.0, 211.85, 101240),
)
DEMO_WALLET = "raw LIKE '%\"demo\": true%'"  # Apple-Pay events of the sample household (raw {"demo": true})
DEMO_WALLET_W = "COALESCE(w.raw, '') LIKE '%\"demo\": true%'"
TIGHT_BUDGETS = ("essen", "freizeit")


def _prev_business_day(d: date) -> date:
    return previous_business_day(d)


class Builder:
    def __init__(self, today: date, seed: int = 7):
        self.today = today
        self.rng = random.Random(seed)
        self.start = add_months(today.replace(day=1), -13)
        self.books: dict[str, list[dict]] = {"giro": [], "joint": [], "visa": [], "tagesgeld": [], "tr": []}

    def add(self, book: str, day: date, amount: float, counterparty: str, purpose: str = "", **extra) -> Optional[dict]:
        if day > self.today or day < self.start:
            return None
        tx = {
            "booking_date": day.isoformat(),
            "value_date": day.isoformat(),
            "amount_cents": int(round(amount * 100)),
            "counterparty": counterparty,
            "purpose": purpose,
        }
        tx.update(extra)
        self.books[book].append(tx)
        return tx

    def monthly(self, day_of_month: int, months_back_from: Optional[date] = None):
        month = self.start
        while month <= self.today:
            day = date(month.year, month.month, min(day_of_month, days_in_month(month.year, month.month)))
            yield next_business_day(day)
            month = add_months(month, 1)

    def card(self, book: str, day: date, amount: float, merchant: str, city: str = "MUENCHEN") -> None:
        if book in ("giro", "joint"):
            self.add(book, day, -amount, f"{merchant}", f"VISA Debitkartenumsatz {city}", booking_text="Kartenzahlung")
        elif book == "visa":
            self.add("visa", day, -amount, f"{merchant}", f"{merchant} {city}", booking_text="Im Geschäft")
        else:
            self.add("tr", day, -amount, merchant, "Kartenzahlung", uid=str(uuid.UUID(int=self.rng.getrandbits(128))), booking_text="Kartenzahlung")

    def ago(self, months: int, day: int = 1) -> date:
        """Day `day` of the month `months` months before this one (so the household works on any date)."""
        return add_months(self.today.replace(day=1), -months) + timedelta(days=day - 1)

    def build(self) -> None:
        r = self.rng
        today = self.today

        # --- income
        for month in self._months():
            payday = _prev_business_day(date(month.year, month.month, 27))
            amount = 2950.00 if payday < self.ago(8) else 3038.50
            self.add("giro", payday, amount, "Muster Technologies GmbH", f"Lohn/Gehalt {payday.month:02d}/{payday.year}",
                     counterparty_iban="DE75512108001245126199", booking_text="Gehalt")

        # --- fixed costs on the current account
        # --- the joint account: both pay in, rent and household costs go out
        # Built from each month itself (ST-07): Max transfers on the business day after his payday, Lena pays on the
        # 25th (a weekend moves it earlier). Never derived from a shifted 28th, which can fall into the next month.
        for month in self._months():
            payday = next_business_day(_prev_business_day(date(month.year, month.month, 27)) + timedelta(days=1))
            self.add("giro", payday, -1150.00, OWNER, "Haushalt Gemeinschaftskonto", counterparty_iban=IBAN_JOINT, booking_text="Dauerauftrag")
            self.add("joint", payday, 1150.00, OWNER, "Haushalt Gemeinschaftskonto", counterparty_iban=IBAN_GIRO, booking_text="Gutschrift")
            self.add("joint", _prev_business_day(date(month.year, month.month, 25)), 1150.00, PARTNER, "Haushalt Lena",
                     counterparty_iban=IBAN_PARTNER, booking_text="Gutschrift")
        for day in self.monthly(1):
            self.add("joint", day, -1650.00, "Hausverwaltung Schmid GmbH", "Miete Wohnung 3. OG links inkl. NK",
                     counterparty_iban="DE60700202700012345678", booking_text="Dauerauftrag")
        for day in self.monthly(15):
            amount = 89.00 if day < self.ago(6) else 96.00
            self.add("joint", day, -amount, "Stadtwerke München GmbH", "Abschlag Strom Vertragskonto 4711",
                     creditor_id="DE55ZZZ00000012345", mandate_ref="SWM-4711-01", booking_text="Lastschrift")
        for day in self.monthly(5):
            self.add("joint", day, -39.99, "Telefonica Germany GmbH + Co. OHG", "o2 my Home M Kundennr 801234567",
                     creditor_id="DE79ZZZ00000025555", mandate_ref="O2-801234567", booking_text="Lastschrift")
        for day in self.monthly(2):
            self.add("giro", day, -15.00, "congstar", "congstar Allnet Flat S Rechnung",
                     creditor_id="DE11ZZZ00000077777", mandate_ref="CS-99812", booking_text="Lastschrift")
        for day in self.monthly(1):
            amount = 79.00 if day < self.ago(2) else 84.00
            self.add("giro", day, -amount, "Urban Sports GmbH", "Mitgliedschaft M USC-123456",
                     creditor_id="DE31ZZZ00001234567", mandate_ref="USC-123456", booking_text="Lastschrift")
        for day in self.monthly(1):
            self.add("giro", day, -63.00 if day >= self.ago(10) else -58.00, "MVG Muenchner Verkehrsgesellschaft", "Deutschlandticket Abo",
                     creditor_id="DE21ZZZ00000099999", mandate_ref="MVG-DT-5521", booking_text="Lastschrift")
        for day in self.monthly(10):
            amount = 13.99 if day < self.ago(1) else 15.99
            self.add("giro", day, -amount, "Netflix International B.V.", "Netflix Monthly Subscription",
                     creditor_id="NL44ZZZ123456780000", mandate_ref="NFLX-332211", booking_text="Lastschrift")
        for day in self.monthly(12):
            self.add("giro", day, -11.99, "PayPal Europe S.a.r.l. et Cie S.C.A",
                     "1044409918822 PP.4412.PP . Spotify AB, Ihr Einkauf bei Spotify AB",
                     creditor_id="LU96ZZZ0000000000000000058", mandate_ref="4RX2224LJ7Y8A", booking_text="Lastschrift")
        for day in self.monthly(20):
            self.add("giro", day, -68.30, "Alte Leipziger Lebensversicherung a.G.", "BU-Versicherung Vertrag 77/221144",
                     creditor_id="DE52ZZZ00000002222", mandate_ref="AL-77221144", booking_text="Lastschrift")
        for day in self.monthly(1):
            self.add("giro", day, -5.90, "Getsafe Digital GmbH", "Hausratversicherung Police GS-88121",
                     creditor_id="DE88ZZZ00002020202", mandate_ref="GS-88121", booking_text="Lastschrift")
        for month in self._months():
            if month.month in (1, 4, 7, 10):
                self.add("joint", next_business_day(date(month.year, month.month, 15)), -55.08,
                         "Rundfunk ARD, ZDF, DRadio", "Rundfunkbeitrag Beitragsnr. 123456789",
                         creditor_id="DE61ZZZ00000040404", mandate_ref="BS-123456789", booking_text="Lastschrift")
            if month.month == 3:
                self.add("giro", next_business_day(date(month.year, 3, 1)), -62.40, "HUK-COBURG", "Privathaftpflicht Vers.-Nr. 811/222",
                         creditor_id="DE11ZZZ00000001111", mandate_ref="HUK-811222", booking_text="Lastschrift")
        # A yearly contract (for the "Rücklage für Jahresverträge"): car insurance, paid once a year.
        first_kfz = self.start + timedelta(days=20)
        for day in (next_business_day(first_kfz), next_business_day(add_months(first_kfz, 12))):
            self.add("giro", day, -412.00, "Allianz Versicherungs-AG", "Kfz-Versicherung M-KS 2024 Vers.-Nr. AS-4471123",
                     creditor_id="DE09ZZZ00000004711", mandate_ref="AZ-4471123", booking_text="Lastschrift")

        # Urban Sports booked twice this month (shows up as a doubled debit).
        last_usc = max((t for t in self.books["giro"] if t["counterparty"] == "Urban Sports GmbH"), key=lambda t: t["booking_date"])
        dup_day = date.fromisoformat(last_usc["booking_date"]) + timedelta(days=1)
        self.add("giro", next_business_day(dup_day), last_usc["amount_cents"] / 100, "Urban Sports GmbH", last_usc["purpose"],
                 creditor_id="DE31ZZZ00001234567", mandate_ref="USC-123456", booking_text="Lastschrift")

        # --- savings: Tagesgeld and Trade Republic
        for day in self.monthly(2):
            self.add("giro", day, -200.00, OWNER, "Sparen Tagesgeld", counterparty_iban=IBAN_TAGESGELD, booking_text="Dauerauftrag")
            self.add("tagesgeld", day, 200.00, OWNER, "Sparen Tagesgeld", counterparty_iban=IBAN_GIRO, booking_text="Gutschrift")
        for day in self.monthly(3):
            self.add("giro", day, -300.00, OWNER, "Einzahlung Trade Republic", counterparty_iban=IBAN_TR, booking_text="Dauerauftrag")
            self.add("tr", day + timedelta(days=1 if day.weekday() < 4 else 3), 300.00, OWNER, "Einzahlung",
                     uid=str(uuid.UUID(int=r.getrandbits(128))), booking_text="Eingehende Überweisung")
        for day in self.monthly(2):
            plan_day = next_business_day(day + timedelta(days=2))
            self.add("tr", plan_day, -250.00, "iShares Core MSCI World", "Sparplan ausgeführt",
                     uid=str(uuid.UUID(int=r.getrandbits(128))), category_hint="sparen", booking_text="Sparplan")
        self.add("tr", self.ago(8, 17), -1012.40, "Apple", "Kauforder", uid="demo-apple-buy", category_hint="sparen", booking_text="Kauf")
        for month in self._months():
            first = next_business_day(month)
            if month > self.start:
                self.add("tr", first, round(r.uniform(2.6, 3.9), 2), "Zinsen", "Zinszahlung", uid=f"demo-int-{month:%Y%m}",
                         category_hint="kapitalertrag", booking_text="Zinsen")
            if month.month in (3, 6, 9, 12):
                self.add("tr", next_business_day(date(month.year, month.month, 26)), round(r.uniform(11, 16), 2), "Vanguard FTSE All-World",
                         "Ausschüttung", uid=f"demo-div-{month:%Y%m}", category_hint="kapitalertrag", booking_text="Dividende")
            last = date(month.year, month.month, days_in_month(month.year, month.month))
            self.add("tagesgeld", last, round(r.uniform(7.5, 9.5), 2), "DKB AG", "Zinsen", booking_text="Abschluss")

        # --- everyday spending
        day = self.start
        while day <= today:
            weekday = day.weekday()
            is_weekend = weekday >= 5
            if weekday < 6 and r.random() < 0.16:
                shop = r.choice(["REWE Markt GmbH", "REWE SAGT DANKE", "EDEKA Schmidt", "Lidl Dienstleistung GmbH & Co. KG", "ALDI SUED", "Vollcorner Biomarkt"])
                self.card("giro", day, round(r.uniform(6, 38), 2), shop)
            if weekday in (1, 4, 5) and r.random() < 0.42:
                shop = r.choice(["REWE Markt GmbH", "EDEKA Schmidt", "Vollcorner Biomarkt", "Lidl Dienstleistung GmbH & Co. KG"])
                self.card("joint", day, round(r.uniform(28, 112), 2), shop)
            if r.random() < 0.03:
                self.card("joint", day, round(r.uniform(9, 140), 2), r.choice(["IKEA Muenchen-Eching", "Bauhaus Muenchen", "dm-drogerie markt"]))
            if r.random() < 0.07:
                self.card("giro", day, round(r.uniform(6, 34), 2), r.choice(["dm-drogerie markt", "ROSSMANN 2231"]))
            if not is_weekend and r.random() < 0.18:
                self.card("giro", day, round(r.uniform(2.4, 7.9), 2), r.choice(["Rischart Backhaus", "Hofpfisterei", "Starbucks Coffee", "Zoettl Baeckerei"]))
            if r.random() < (0.26 if weekday in (4, 5) else 0.05):
                self.card("giro", day, round(r.uniform(16, 58), 2), r.choice(["Pizzeria da Mario", "Vapiano", "Augustiner Braeustuben", "Sushi Bar Hikari", "L Osteria Leopoldstr"]))
            if r.random() < 0.06:
                self.card("giro", day, round(r.uniform(16, 38), 2), "Lieferando.de", "BERLIN")
            if r.random() < 0.025:
                self.card("giro", day, round(r.uniform(9, 26), 2), "UBER *TRIP", "AMSTERDAM")
            if r.random() < 0.035:
                self.add("giro", day, -float(r.choice([50, 60, 100])), "DKB AG", "Bargeldauszahlung Geldautomat", booking_text="Bargeld")
            if r.random() < 0.035:
                self.card("giro", day, round(r.uniform(7, 24), 2), r.choice(["Apotheke am Rotkreuzplatz", "Stern Apotheke"]))
            if day.day == 18 and r.random() < 0.75:
                self.card("giro", day, 38.00, "Friseur Haarscharf")
            if r.random() < 0.03:
                self.card("giro", day, round(r.uniform(11, 32), 2), r.choice(["Mathaeser Filmpalast", "Muenchner Kammerspiele"]))
            if r.random() < 0.045:
                self.card("visa", day, round(r.uniform(12, 89), 2), "AMZN Mktp DE*" + "".join(r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(9)), "LUXEMBOURG")
            if r.random() < 0.025:
                self.card("visa", day, round(r.uniform(25, 120), 2), r.choice(["Zalando SE", "H&M 812", "Uniqlo Muenchen", "Decathlon Muenchen"]))
            if r.random() < 0.06:
                self.card("tr", day, round(r.uniform(3, 42), 2), r.choice(["Lidl", "ALDI SUED", "Backwerk", "Edeka Center", "Shell"]))
            if r.random() < 0.015:
                self.card("visa", day, round(r.uniform(19, 79), 2), "DB Vertrieb GmbH", "FRANKFURT")
            if day.day == 6:
                self.card("visa", day, 2.99, "APPLE.COM/BILL", "CORK")
            # Seasonal: Christmas presents, summer holiday, a flight in May.
            if day.month == 12 and 5 <= day.day <= 23 and r.random() < 0.25:
                self.card("visa", day, round(r.uniform(19, 95), 2), r.choice(["Thalia Buecher", "Galeria Muenchen", "AMZN Mktp DE*XMAS", "Ludwig Beck"]))
            day += timedelta(days=1)

        self.card("visa", self.ago(9, 14), 89.90, "Amazon Prime*R72KD", "LUXEMBOURG")
        self.card("visa", self.ago(21, 14), 89.90, "Amazon Prime*K11AB", "LUXEMBOURG")
        # Last summer's trip to Crete: tagged "Urlaub Kreta" below (Stichwörter als Sammlung).
        self.card("visa", self.ago(6, 6), 143.98, "RYANAIR DAC", "DUBLIN")
        self.card("visa", self.ago(3, 2), 486.00, "Booking.com Hotel at Booking", "AMSTERDAM")
        self.card("visa", self.ago(3, 9), 61.40, "Taverna Agios Nikolaos", "KRETA")
        self.card("giro", self.today - timedelta(days=10), 649.00, "MediaMarkt Muenchen-Pasing")
        self.add("visa", self.today - timedelta(days=4), 59.95, "Zalando SE", "Erstattung Retoure", booking_text="Gutschrift")
        self.add("giro", self.today - timedelta(days=17), -89.00, "PayPal Europe S.a.r.l. et Cie S.C.A", "1044409918899 PP.8812.PP . PayPal Zahlung",
                 booking_text="Lastschrift", creditor_id="LU96ZZZ0000000000000000058", mandate_ref="4RX2224LJ7Y8A")

        # --- credit card statements: cut on the 21st, settled from the current account on the 22nd
        for month in self._months():
            cut = date(month.year, month.month, 21)
            begin = add_months(cut, -1) + timedelta(days=1)
            total = -sum(t["amount_cents"] for t in self.books["visa"] if begin.isoformat() <= t["booking_date"] <= cut.isoformat() and t["amount_cents"] < 0)
            # Real refunds only: the previous statement's own settlement credit („Ausgleich“) is no refund (ST-06).
            refunds = sum(t["amount_cents"] for t in self.books["visa"] if begin.isoformat() <= t["booking_date"] <= cut.isoformat()
                          and t["amount_cents"] > 0 and t["counterparty"] != "Ausgleich")
            due = total - refunds
            settle = next_business_day(cut + timedelta(days=1))
            if due > 0 and settle <= today:
                self.add("giro", settle, -due / 100, "DKB AG", "Kreditkartenabrechnung 4930 **** **** 1234", booking_text="Kreditkarte")
                self.add("visa", settle, due / 100, "Ausgleich", "Ausgleich Kreditkarte durch Lastschrift", booking_text="Gutschrift")

    def _months(self):
        month = self.start
        while month <= self.today:
            yield month
            month = add_months(month, 1)


def load_demo(db: Database, today: Optional[date] = None) -> dict:
    """Create the sample household. Returns counts."""
    today = today or date.today()
    if db.scalar("SELECT 1 FROM accounts WHERE demo=1"):
        remove_demo(db)
    builder = Builder(today)
    builder.build()
    now = utcnow()
    connection_id = db.execute(
        # last_sync_at: the sample accounts read as "aktuell" (Konten strips, Übersicht › Konten).
        "INSERT INTO connections(type, name, config, status, auto_sync, created_at, last_sync_at) "
        "VALUES('demo', 'Beispieldaten', '{}', 'ok', 0, ?, ?)",
        (now, now),
    ).lastrowid
    accounts = {
        "giro": ensure_account(db, connection_id=connection_id, external_id="giro", name="DKB Girokonto", institution="DKB",
                               type="giro", iban=IBAN_GIRO, demo=True),
        "joint": ensure_account(db, connection_id=connection_id, external_id="joint", name="DKB Gemeinschaftskonto", institution="DKB",
                                type="giro", iban=IBAN_JOINT, demo=True, shared=True, holders=f"{OWNER} und {PARTNER}"),
        "visa": ensure_account(db, connection_id=connection_id, external_id="visa", name="DKB Visa Kreditkarte", institution="DKB",
                               type="credit", demo=True),
        "tagesgeld": ensure_account(db, connection_id=connection_id, external_id="tagesgeld", name="DKB Tagesgeld", institution="DKB",
                                    type="savings", iban=IBAN_TAGESGELD, demo=True),
        "tr": ensure_account(db, connection_id=connection_id, external_id="tr-cash", name="Trade Republic Konto", institution="Trade Republic",
                             type="giro", iban=IBAN_TR, demo=True),
        "depot": ensure_account(db, connection_id=connection_id, external_id="tr-depot", name="Trade Republic Depot", institution="Trade Republic",
                                type="depot", demo=True),
    }
    targets = {"giro": 289417, "joint": 312846, "tagesgeld": 652381, "tr": 211954}
    counts = {}
    for book, account_id in accounts.items():
        if book == "depot":
            continue
        txs = builder.books[book]
        counts[book] = upsert_transactions(db, account_id, txs, "demo")["inserted"]
        total = sum(t["amount_cents"] for t in txs)
        if book == "visa":
            balance = total  # starts at zero: card debt since the last statement
        else:
            balance = targets[book]
        set_balance(db, account_id, balance, today.isoformat())
        if book != "visa":
            # Make the reconstructed history start from a plausible balance.
            db.execute("UPDATE accounts SET balance_cents=? WHERE id=?", (balance, account_id))

    # Depot: positions and a month-end value history.
    depot_value = 0
    for isin, name, quantity, price, cost in DEMO_POSITIONS:
        value = int(round(quantity * price * 100))
        depot_value += value
        db.execute(
            """INSERT INTO positions(account_id, isin, name, quantity, price, value_cents, cost_cents, currency, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, 'EUR', ?)""",
            (accounts["depot"], isin, name, quantity, price, value, cost, now),
        )
    rng = random.Random(3)
    value = depot_value
    month_end = today
    for _ in range(14):
        set_balance(db, accounts["depot"], value, month_end.isoformat())
        month_end = month_end.replace(day=1) - timedelta(days=1)
        value = int((value - 25000) / (1 + rng.uniform(-0.025, 0.035)))
    set_balance(db, accounts["depot"], depot_value, today.isoformat())

    # Receipt e-mails and Apple Pay events.
    amazon = max((t for t in builder.books["visa"] if t["counterparty"].startswith("AMZN")), key=lambda t: t["booking_date"])
    emails = [
        (f"<demo-amazon@{today.isoformat()}>", (date.fromisoformat(amazon["booking_date"]) - timedelta(days=1)).isoformat(), "Amazon.de",
         "bestellbestaetigung@amazon.de", "Ihre Amazon.de-Bestellung: Anker USB-C Ladegerät und 2 weitere Artikel",
         "Vielen Dank für Ihre Bestellung. Gesamtbetrag: " + f"{-amazon['amount_cents'] / 100:.2f}".replace(".", ",") + " €",
         [-amazon["amount_cents"]], "Amazon", "receipt"),
        (f"<demo-paypal@{today.isoformat()}>", (today - timedelta(days=18)).isoformat(), "PayPal", "service@paypal.de",
         "Sie haben eine Zahlung an Fahrradladen Huber gesendet", "Sie haben 89,00 € EUR an Fahrradladen Huber gesendet.",
         [8900], "Fahrradladen Huber", "paypal"),
        (f"<demo-swm@{today.isoformat()}>", (today - timedelta(days=6)).isoformat(), "Stadtwerke München", "service@swm.de",
         "Preisanpassung: Ihre neuen Strompreise ab 1. Januar 2027", "Ab dem 01.01.2027 ändert sich Ihr Arbeitspreis.",
         [], None, "price_change"),
    ]
    for message_id, day, name, addr, subject, snippet, amounts, hint, kind in emails:
        db.execute(
            """INSERT INTO emails(connection_id, message_id, date, sender_name, sender_addr, subject, snippet, amounts, merchant_hint, kind, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (connection_id, message_id, day, name, addr, subject, snippet, json.dumps(amounts), hint, kind, now),
        )
    rewe = max((t for t in builder.books["giro"] if "REWE" in t["counterparty"] and t["booking_date"] < today.isoformat()), key=lambda t: t["booking_date"])
    db.execute(
        "INSERT INTO wallet_events(ts, merchant, amount_cents, card, raw, created_at) VALUES(?, 'REWE', ?, 'DKB Visa Debit', ?, ?)",
        (datetime.combine(date.fromisoformat(rewe["booking_date"]), time(18, 12)).isoformat(), rewe["amount_cents"], json.dumps({"demo": True}), now),
    )
    db.set_setting("wallet_cards", {"DKB Visa Debit": accounts["giro"]})
    from .engine.matching import record_wallet_event

    record_wallet_event(db, merchant="Café Frischhut", amount_cents=780, card="DKB Visa Debit",
                        when=datetime.combine(today, time(9, 41)), raw={"demo": True})

    # Budgets and one contract with a notice period.
    groups = {row["key"]: row["id"] for row in db.all("SELECT id, key FROM categories WHERE parent_id IS NULL")}
    demo_budgets = []
    for key, amount, rollover in DEMO_BUDGETS:
        db.execute(
            "INSERT OR REPLACE INTO budgets(category_id, amount_cents, rollover, created_at) VALUES(?, ?, ?, ?)",
            (groups[key], amount, rollover, add_months(today.replace(day=1), -3).isoformat()),
        )
        demo_budgets.append(groups[key])
    db.set_setting("demo_budgets", demo_budgets)
    db.set_setting("owner_name", db.get_setting("owner_name") or OWNER)

    # Stichwörter: the bookings of last summer's holiday form a collection.
    for counterparty in ("RYANAIR DAC", "Booking.com Hotel at Booking", "Taverna Agios Nikolaos"):
        db.execute("UPDATE transactions SET tags='Urlaub Kreta' WHERE account_id=? AND counterparty=?", (accounts["visa"], counterparty))
    # Kontowecker on the joint account: warn below 3.500 € (the balance is a little under it).
    db.execute("UPDATE accounts SET low_balance_cents=? WHERE id=?", (350000, accounts["joint"]))
    # A Sparziel: the next holiday, saved by hand.
    goal_id = db.execute(
        "INSERT INTO goals(name, target_cents, saved_cents, account_id, deadline, created_at, icon, archived, sort) "
        "VALUES('Urlaub Kreta', 200000, 124000, NULL, ?, ?, 'plane', 0, 1)",
        (date(today.year + 1, 6, 30).isoformat(), (today - timedelta(days=150)).isoformat()),
    ).lastrowid
    db.set_setting("demo_goals", [goal_id])

    stats = refresh(db, today, full=True)
    # The budgets begin with a whole Gehaltsmonat three periods back (ST-02): the carry and the Rückblick start there.
    from .engine.forecast import period_list

    periods = period_list(db, today, 3)
    start = periods[-1].start.isoformat()
    marks = ",".join("?" * len(demo_budgets))
    db.execute(f"UPDATE budgets SET created_at=? WHERE category_id IN ({marks})", (start, *demo_budgets))
    db.execute(f"UPDATE budget_amounts SET valid_from=? WHERE category_id IN ({marks})", (start, *demo_budgets))
    tighten_budgets(db, today)
    db.execute("UPDATE contracts SET user_name='Kfz-Versicherung' WHERE name LIKE 'Allianz%' AND interval='yearly'")
    o2 = db.one("SELECT id FROM contracts WHERE merchant_key='o2' LIMIT 1")
    if o2:
        # "1 Monat zum Laufzeitende", the deadline in 11 days: shows "Jetzt wichtig" and a Hinweis.
        db.execute("UPDATE contracts SET notice_kind='term_end', cancel_notice_days=30, term_end=?, "
                   "provider_address=? WHERE id=?",
                   ((today + timedelta(days=41)).isoformat(), "Telefónica Germany GmbH & Co. OHG\nKundenbetreuung\n90345 Nürnberg",
                    o2["id"]))
    refresh(db, today)  # the Hinweise for the fitted budgets and the notice period
    return {"transactions": counts, "pipeline": stats}


def tight_amount(spent: int, projected: int) -> Optional[int]:
    """A budget in whole 10 € that reads „wird knapp“ (engine/budgets.py): not over (spent ≤ amount), and either
    at least 80 % used or the usual spending until the period end goes over it. None when there is no such
    amount of at least 50 € (nothing spent and nothing usual)."""
    upper = max(spent / 0.8 if spent > 0 else 0, projected - 1)  # every amount up to here is „wird knapp“
    amount = int(upper // 1000) * 1000
    if amount < spent:
        amount = -(-spent // 1000) * 1000  # the next 10 € above what was spent
    if amount < 5000 or spent > amount or not (spent >= 0.8 * amount or projected > amount):
        return None
    return amount


def tighten_budgets(db: Database, today: date) -> None:
    """Fit two budgets of the sample household close to its spending on the day it is loaded (never over; under the
    calm „wird knapp“ rule of api-contract §2.8 they usually read calm, §3.13). Lebensmittel (with carry-over) and Shopping
    keep their fixed amounts."""
    from .engine.budgets import budget_status

    for item in budget_status(db, today):
        if item["key"] in TIGHT_BUDGETS and not item["rollover"]:
            amount = tight_amount(item["spent"], item["projected"])
            if amount is not None:
                # The fitted amount is the budget's amount since it began: budget and history stay in step, so every
                # period shows the amount its history row holds (ST-02).
                with db.transaction():
                    db.execute("UPDATE budgets SET amount_cents=? WHERE category_id=?", (amount, item["category_id"]))
                    db.execute("UPDATE budget_amounts SET amount_cents=? WHERE category_id=?",
                               (amount, item["category_id"]))


def _keep_real_data(db: Database) -> list[int]:
    """Safety net of the demo removal (api-contract §3.13): never delete a real booking. A sample account that holds
    anything that is not sample data — a booking typed by hand, an Apple-Pay payment, a CSV booking (any `source`
    other than 'demo', except the sample household's own Apple-Pay booking), a real Apple-Pay event or a depot
    position that is not one of the sample positions — becomes a normal account (demo 0, no connection). Only its
    sample bookings, sample positions and balance history are deleted there; its balance is then the sum of the
    bookings that stay. Returns the ids of the accounts kept."""
    demo_wallet = {row["id"] for row in db.all(
        f"SELECT tx_id AS id FROM wallet_events WHERE {DEMO_WALLET} AND tx_id IS NOT NULL "
        f"UNION SELECT pending_tx_id FROM wallet_events WHERE {DEMO_WALLET} AND pending_tx_id IS NOT NULL")}
    demo_isins = [isin for isin, *_ in DEMO_POSITIONS]
    kept = []
    for account in db.all("SELECT id FROM accounts WHERE demo=1"):
        account_id = account["id"]
        real = [row["id"] for row in db.all("SELECT id FROM transactions WHERE account_id=? AND source<>'demo'", (account_id,))
                if row["id"] not in demo_wallet]
        real_events = db.scalar(
            f"""SELECT 1 FROM wallet_events w JOIN transactions t ON t.id IN (w.tx_id, w.pending_tx_id)
                WHERE t.account_id=? AND NOT ({DEMO_WALLET_W}) LIMIT 1""", (account_id,))
        real_positions = db.scalar(
            f"SELECT 1 FROM positions WHERE account_id=? AND isin NOT IN ({','.join('?' * len(demo_isins))}) LIMIT 1",
            (account_id, *demo_isins))
        if not (real or real_events or real_positions):
            continue
        keep = set(real)
        sample = [row["id"] for row in db.all("SELECT id FROM transactions WHERE account_id=?", (account_id,))
                  if row["id"] not in keep]
        for start in range(0, len(sample), 500):
            chunk = sample[start:start + 500]
            db.execute(f"DELETE FROM transactions WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        db.execute(f"DELETE FROM positions WHERE account_id=? AND isin IN ({','.join('?' * len(demo_isins))})",
                   (account_id, *demo_isins))
        db.execute("DELETE FROM balance_snapshots WHERE account_id=?", (account_id,))
        balance = db.scalar("SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE account_id=? AND status='booked'",
                            (account_id,)) or 0
        if real_positions:
            balance += db.scalar("SELECT COALESCE(SUM(value_cents), 0) FROM positions WHERE account_id=?", (account_id,)) or 0
        db.execute("UPDATE accounts SET demo=0, connection_id=NULL, external_id=?, low_balance_cents=NULL WHERE id=?",
                   (f"manual:demo-{account_id}", account_id))
        set_balance(db, account_id, balance, date.today().isoformat())
        kept.append(account_id)
    return kept


def remove_demo(db: Database) -> None:
    remove_demo_rows(db)
    refresh(db, full=True)


def remove_demo_rows(db: Database) -> None:
    """The sample household's rows go (one transaction; joins an outer one). No refresh: the caller runs it."""
    with db.transaction():
        demo_budgets = db.get_setting("demo_budgets", []) or []
        for category_id in demo_budgets:
            db.execute("DELETE FROM budgets WHERE category_id=?", (category_id,))
        _keep_real_data(db)
        db.execute(f"DELETE FROM wallet_events WHERE {DEMO_WALLET}")
        for goal_id in db.get_setting("demo_goals", []) or []:
            db.execute("DELETE FROM goals WHERE id=?", (goal_id,))
        db.execute("DELETE FROM accounts WHERE demo=1")
        db.execute("DELETE FROM connections WHERE type='demo'")
        db.execute("DELETE FROM contracts WHERE manual=0 AND id NOT IN (SELECT DISTINCT contract_id FROM transactions WHERE contract_id IS NOT NULL)")
        db.execute("DELETE FROM insights")
        db.execute("DELETE FROM settings WHERE key IN ('demo_budgets', 'demo_goals', 'wallet_cards', 'low_balance_since')")
        if db.get_setting("owner_name") == OWNER:
            db.execute("DELETE FROM settings WHERE key='owner_name'")


def reset_test_instance(db: Database, today: Optional[date] = None) -> dict:
    """Test copy only (security-model §3.20, no visitor can affect another): back to the plain sample household.
    Everything a visitor may have written goes — Sparziele, budgets, contracts, own rules and categories, renamed
    categories, names in the settings, Hinweise — and the sample household is loaded afresh. Never on the Mac."""
    from .engine.taxonomy import TAXONOMY, seed_categories

    if db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1"):
        return {}  # real accounts: a test copy refuses to start with them anyway; never touch them
    with db.transaction():
        for table in ("goals", "budgets", "wallet_events", "emails", "insights"):
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM rules WHERE source='user'")
        db.execute("DELETE FROM settings WHERE key IN ('demo_budgets', 'demo_goals', 'owner_name', 'partner_name', "
                   "'wallet_cards', 'low_balance_since', 'low_balance_cents')")
    with db.transaction():
        # Only sample accounts are here (checked above): all of them go, with every booking a visitor added.
        db.execute("DELETE FROM accounts")
        db.execute("DELETE FROM connections WHERE type='demo'")
        db.execute("DELETE FROM contracts")
        db.execute("UPDATE transactions SET category_id=NULL WHERE category_id IN (SELECT id FROM categories WHERE builtin=0)")
        db.execute("DELETE FROM categories WHERE builtin=0")
        for group_key, group_name, _kind, _icon, children in TAXONOMY:
            db.execute("UPDATE categories SET name=? WHERE key=? AND builtin=1", (group_name, group_key))
            for key, name in children:
                db.execute("UPDATE categories SET name=? WHERE key=? AND builtin=1", (name, key))
    seed_categories(db)
    return load_demo(db, today)
