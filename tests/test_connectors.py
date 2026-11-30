import base64
import json
from datetime import datetime

import pytest

from kassensturz.connectors import wallet
from kassensturz.connectors.base import is_joint, split_iban_prefix
from kassensturz.connectors.csv_import import parse_csv
from kassensturz.connectors.dkb_web import map_dkb_transaction
from kassensturz.connectors.email_imap import classify, extract_amounts, html_to_text, is_candidate
from kassensturz.connectors.enablebanking import make_jwt, map_transaction, pick_balance
from kassensturz.connectors.fints_dkb import map_mt940
from kassensturz.connectors.traderepublic import map_event

# ---------------------------------------------------------------- DKB CSV

DKB_GIRO = (
    '﻿"Girokonto";"DE02120300000012345678"\n""\n"Kontostand vom 30.11.2026:";"5.000,01 EUR"\n""\n'
    '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";"Verwendungszweck";"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz"\n'
    '"28.11.26";"28.11.26";"Gebucht";"Max Mustermann";"REWE Markt GmbH";"VISA Debitkartenumsatz";"Ausgang";"DE12500105170648489890";"-23,45";"";"";""\n'
    '"27.11.26";"27.11.26";"Gebucht";"Muster GmbH";"Max Mustermann";"Lohn 11/2026";"Eingang";"DE75512108001245126199";"2.950";"";"";""\n'
    '"29.11.26";"29.11.26";"Vorgemerkt";"Max Mustermann";"Netflix";"Netflix Monthly";"Ausgang";"";"-15,99";"NL44ZZZ123456780000";"NFLX-1";""\n'
)

DKB_VISA = (
    '"Karte";"Visa Kreditkarte";"4930 •••• •••• 1234"\n""\n"Saldo vom 07.12.2024:";"-1407,28 EUR"\n""\n'
    '"Belegdatum";"Wertstellung";"Status";"Beschreibung";"Umsatztyp";"Betrag (€)";"Fremdwährungsbetrag"\n'
    '"05.12.24";"06.12.24";"Gebucht";"AMAZON.DE";"Im Geschäft";"-37,8 EUR";""\n'
    '"06.12.24";"07.12.24";"Vorgemerkt";"SHELL 1234";"Im Geschäft";"-1.080";""\n'
)

DKB_OLD = (
    '"Kontonummer:";"DE02120300000012345678 / Girokonto";\n\n"Von:";"01.01.2022";\n"Bis:";"31.01.2022";\n'
    '"Kontostand vom 31.01.2022:";"1.234,56 EUR";\n\n'
    '"Buchungstag";"Wertstellung";"Buchungstext";"Auftraggeber / Begünstigter";"Verwendungszweck";"Kontonummer";"BLZ";"Betrag (EUR)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz";\n'
    '"31.01.2022";"31.01.2022";"Lastschrift";"Stadtwerke München";"Abschlag Strom";"DE89370400440532013000";"COBADEFFXXX";"-68,00";"DE55ZZZ00000012345";"SWM-1";"";\n'
).encode("cp1252")


def test_dkb_current_account_csv():
    parsed = parse_csv(DKB_GIRO.encode("utf-8"))
    assert parsed.format == "dkb_giro"
    assert parsed.iban == "DE02120300000012345678"
    assert parsed.balance_cents == 500001 and parsed.balance_date == "2026-11-30"
    rewe, salary, netflix = parsed.transactions
    assert rewe["counterparty"] == "REWE Markt GmbH" and rewe["amount_cents"] == -2345
    assert salary["counterparty"] == "Muster GmbH" and salary["amount_cents"] == 295000
    assert netflix["status"] == "pending" and netflix["creditor_id"] == "NL44ZZZ123456780000"


def test_dkb_visa_csv():
    parsed = parse_csv(DKB_VISA.encode("utf-8"))
    assert parsed.format == "dkb_card" and parsed.account_type == "credit"
    assert parsed.card.endswith("1234")
    assert parsed.balance_cents == -140728
    assert [t["amount_cents"] for t in parsed.transactions] == [-3780, -108000]
    assert parsed.transactions[1]["status"] == "pending"


def test_dkb_csv_before_2023():
    parsed = parse_csv(DKB_OLD)
    assert parsed.format == "dkb_giro_old"
    assert parsed.iban == "DE02120300000012345678"
    tx = parsed.transactions[0]
    assert tx["counterparty"] == "Stadtwerke München"
    assert tx["amount_cents"] == -6800 and tx["mandate_ref"] == "SWM-1"


def test_trade_republic_csv():
    text = (
        "datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,original_amount,"
        "original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,payment_reference,mcc_code\n"
        "2026-11-03T10:00:00Z,2026-11-03,CASH,CARD,CARD_TRANSACTION,,,,,,-12.50,,,EUR,,,,REWE,abc-1,REWE,,,5411\n"
        "2026-11-04T08:00:00Z,2026-11-04,CASH,TRADING,SAVINGS_PLAN,ETF,MSCI World,IE00B4L5Y983,1.2,100,-250.00,,,EUR,,,,,abc-2,,,,\n"
    )
    parsed = parse_csv(text.encode())
    assert parsed.format == "traderepublic"
    card, plan = parsed.transactions
    assert card["amount_cents"] == -1250 and card["counterparty"] == "REWE" and card["uid"] == "abc-1"
    assert plan["amount_cents"] == -25000 and plan["category_hint"] == "sparen"


def test_generic_bank_csv():
    text = (
        "Buchung;Valuta;Auftraggeber/Empfänger;Buchungstext;Verwendungszweck;Saldo;Währung;Betrag;Währung\n"
        "28.11.2026;28.11.2026;Lidl sagt Danke;Lastschrift;Einkauf;1.000,00;EUR;-19,99;EUR\n"
    )
    parsed = parse_csv(text.encode("utf-8"))
    assert parsed.format == "generic"
    assert parsed.transactions[0]["amount_cents"] == -1999
    assert parsed.transactions[0]["counterparty"] == "Lidl sagt Danke"


# ---------------------------------------------------------------- Trade Republic

def test_trade_republic_events():
    card = {"id": "e1", "timestamp": "2025-10-21T23:30:01.281+0000", "title": "Coop Pronto", "subtitle": None,
            "amount": {"currency": "EUR", "value": -12.16, "fractionDigits": 2}, "status": "EXECUTED",
            "eventType": "card_successful_transaction", "icon": "logos/merchant-fallback-groceries/v2"}
    booking = map_event(card)
    # 23:30 UTC is already the next day in Germany.
    assert booking["booking_date"] == "2025-10-22"
    assert booking["amount_cents"] == -1216 and booking["counterparty"] == "Coop Pronto"
    plan = {"id": "e2", "timestamp": "2025-10-23T10:00:00.000+0000", "title": "DroneShield", "subtitle": "Sparplan ausgeführt",
            "amount": {"value": -19.0}, "status": "EXECUTED", "eventType": "trading_savingsplan_executed"}
    assert map_event(plan)["category_hint"] == "sparen"
    interest = {"id": "e3", "timestamp": "2025-07-01T05:00:00.000+0000", "title": "Zinsen", "subtitle": "2 % p.a.",
                "amount": {"value": 4.87}, "status": "EXECUTED", "eventType": "INTEREST_PAYOUT"}
    assert map_event(interest)["category_hint"] == "kapitalertrag"
    saveback = {"id": "e4", "timestamp": "2025-07-01T05:00:00.000+0000", "title": "S&P 500", "subtitle": "Saveback",
                "amount": {"value": -15.0}, "status": "EXECUTED", "eventType": "benefits_saveback_execution"}
    assert map_event(saveback) is None
    cancelled = dict(card, id="e5", status="CANCELED")
    assert map_event(cancelled) is None


# ---------------------------------------------------------------- Enable Banking

def test_enable_banking_mapping():
    debit = {
        "transaction_amount": {"amount": "23.45", "currency": "EUR"}, "credit_debit_indicator": "DBIT", "status": "BOOK",
        "booking_date": "2026-11-28", "value_date": "2026-11-28", "creditor": {"name": "REWE Markt GmbH"},
        "creditor_account": {"iban": "DE12500105170648489890"}, "remittance_information": ["Einkauf", "Filiale 1234"],
        "entry_reference": "ref-1",
    }
    mapped = map_transaction(debit)
    assert mapped["amount_cents"] == -2345 and mapped["counterparty"] == "REWE Markt GmbH"
    assert mapped["purpose"] == "Einkauf Filiale 1234" and mapped["uid"] == "ref-1"
    credit = dict(debit, credit_debit_indicator="CRDT", debtor={"name": "Lena Schneider"}, status="PDNG")
    mapped = map_transaction(credit)
    assert mapped["amount_cents"] == 2345 and mapped["counterparty"] == "Lena Schneider" and mapped["status"] == "pending"
    assert pick_balance([{"balance_type": "XPCD", "balance_amount": {"amount": "10.00"}},
                         {"balance_type": "CLBD", "balance_amount": {"amount": "1234.56"}}]) == 123456


def test_enable_banking_jwt_is_valid_rs256():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    token = make_jwt("app-123", pem)
    header_b64, claims_b64, signature_b64 = token.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    header = json.loads(base64.urlsafe_b64decode(pad(header_b64)))
    claims = json.loads(base64.urlsafe_b64decode(pad(claims_b64)))
    assert header == {"typ": "JWT", "alg": "RS256", "kid": "app-123"}
    assert claims["iss"] == "enablebanking.com" and claims["aud"] == "api.enablebanking.com"
    assert claims["exp"] > claims["iat"]
    key.public_key().verify(base64.urlsafe_b64decode(pad(signature_b64)), f"{header_b64}.{claims_b64}".encode(),
                            padding.PKCS1v15(), hashes.SHA256())


# ---------------------------------------------------------------- FinTS / MT940

def test_fints_mt940_mapping():
    import mt940

    statement = (
        ":20:STARTUMS\n:25:12030000/1234567890\n:28C:0\n:60F:C261125EUR1000,00\n"
        ":61:2611281128DR13,99N005NONREF\n"
        ":86:105?00FOLGELASTSCHRIFT?109248?20EREF+NFLX123?21MREF+M-123456?22CRED+LU12ZZZ0000000000000000001"
        "?23SVWZ+Netflix Monthly?30COBADEFFXXX?31DE89370400440532013000?32Netflix International B.V.\n"
        ":62F:C261128EUR986,01\n-"
    )
    tx = mt940.parse(statement)[0]
    mapped = map_mt940(dict(tx.data))
    assert mapped["amount_cents"] == -1399
    assert mapped["counterparty_iban"] == "DE89370400440532013000"
    assert mapped["counterparty"] == "Netflix International B.V."
    assert mapped["mandate_ref"] == "M-123456" and mapped["booking_date"] == "2026-11-28"


# ---------------------------------------------------------------- DKB web (dkb-robo)

def test_dkb_web_mapping():
    giro = {"amount": -42.5, "bdate": "2026-11-20", "vdate": "2026-11-20", "peer": "Stadtwerke", "reasonforpayment": "Abschlag",
            "postingtext": "Lastschrift", "peeraccount": "DE89370400440532013000", "mandatereference": "M1", "peerid": "DE55ZZZ1"}
    mapped = map_dkb_transaction(giro, card=False)
    assert mapped["amount_cents"] == -4250 and mapped["mandate_ref"] == "M1" and mapped["counterparty"] == "Stadtwerke"
    card = {"amount": "-12,30", "bdate": "21.11.2026", "text": "AMAZON.DE"}
    assert map_dkb_transaction(card, card=True)["booking_date"] == "2026-11-21"


# ---------------------------------------------------------------- Apple Pay

@pytest.mark.parametrize(
    "payload, merchant, cents",
    [
        ('{"amount": "12,34 €", "merchant": "REWE", "card": "DKB Visa"}', "REWE", 1234),
        ({"Betrag": "1.234,00 €", "Händler": "MediaMarkt"}, "MediaMarkt", 123400),
        ('{"title": "Apple Pay", "body": "Du hast 7,80 € bei Café Frischhut bezahlt."}', "Café Frischhut", 780),
        ("2026-11-30T09:41|Bäckerei Ziegler|3,20 €|DKB Visa", "Bäckerei Ziegler", 320),
        ('{"amount": "$12.50", "merchant": "Starbucks"}', "Starbucks", 1250),
    ],
)
def test_apple_pay_payloads(payload, merchant, cents):
    parsed = wallet.parse_payload(payload)
    assert parsed["merchant"] == merchant and parsed["amount_cents"] == cents


def test_apple_pay_payload_without_amount_is_rejected():
    assert wallet.parse_payload('{"merchant": "REWE", "amount": ""}') is None


def test_apple_pay_text_file_is_read_incrementally(db, tmp_path):
    path = tmp_path / "applepay.txt"
    db.set_setting("wallet_file", str(path))
    path.write_text("2026-11-30T09:41|REWE|12,34 €|Visa\n")
    assert wallet.import_file(db, tmp_path) == 1
    assert wallet.import_file(db, tmp_path) == 0
    with path.open("a") as handle:
        handle.write("2026-11-30T12:00|Bäcker|2,10 €|Visa\n2026-11-30T12:05|Unvollständ")
    assert wallet.import_file(db, tmp_path) == 1  # the unfinished last line waits for its newline
    assert db.scalar("SELECT COUNT(*) FROM wallet_events") == 2


def test_apple_pay_file_must_stay_in_allowed_folders(tmp_path):
    with pytest.raises(ValueError):
        wallet.check_wallet_path("~/.ssh/id_ed25519", tmp_path)
    with pytest.raises(ValueError):
        wallet.check_wallet_path(str(tmp_path / "x.sqlite"), tmp_path)
    assert wallet.check_wallet_path(str(tmp_path / "applepay.txt"), tmp_path).name == "applepay.txt"


# ---------------------------------------------------------------- e-mail receipts

def test_paypal_mail_names_the_shop():
    info = classify("PayPal", "service@paypal.de", "Sie haben eine Zahlung an Fahrradladen Huber gesendet",
                    "Sie haben 89,00 € EUR an Fahrradladen Huber gesendet.")
    assert info["kind"] == "paypal" and info["merchant_hint"] == "Fahrradladen Huber" and info["amounts"][0] == 8900


def test_receipt_amounts_prefer_the_total():
    text = html_to_text("<p>Artikel 1: 9,99 €</p><p>Versand: 3,99 €</p><p><b>Gesamtbetrag:</b> 13,98 €</p>")
    assert extract_amounts(text)[0] == 1398
    assert classify("Zalando", "info@zalando.de", "Deine Bestellung", text)["kind"] == "receipt"


def test_price_change_mail():
    info = classify("Stadtwerke München", "service@swm.de", "Preisanpassung zum 1. Januar 2027", "Ihr neuer Arbeitspreis …")
    assert info["kind"] == "price_change" and info["amounts"] == []


def test_mail_prefilter():
    assert is_candidate("noreply@amazon.de", "Ihre Bestellung")
    assert not is_candidate("friend@example.com", "Wochenende?")


# ---------------------------------------------------------------- helpers

def test_joint_account_holders():
    assert is_joint("Max Mustermann und Lena Schneider")
    assert is_joint("Max Mustermann, Lena Schneider")
    assert not is_joint("Mustermann, Max")
    assert not is_joint("Max Mustermann")


def test_iban_prefix_split():
    assert split_iban_prefix("DE02120300000000202051Muster GmbH") == ("DE02120300000000202051", "Muster GmbH")
    assert split_iban_prefix("Muster GmbH") == (None, "Muster GmbH")


def test_wallet_event_time_is_kept(db):
    from kassensturz.engine.importer import ensure_account

    ensure_account(db, connection_id=None, external_id="g", name="Giro", institution="DKB", type="giro")
    result = wallet.ingest(db, {"amount": "5,00 €", "merchant": "Kiosk", "date": "2026-11-29T18:30:00"})
    assert result is not None
    assert db.scalar("SELECT booking_date FROM transactions WHERE id=?", (result["transaction_id"],)) == "2026-11-29"
    assert datetime.fromisoformat(db.scalar("SELECT ts FROM wallet_events")).hour == 18
