import base64
import json
from datetime import datetime

import pytest

from kassensturz.connectors import wallet
from kassensturz.connectors.base import is_joint, split_iban_prefix
from kassensturz.connectors.csv_import import parse_csv
from kassensturz.connectors.enablebanking import make_jwt, map_transaction, pick_balance
from kassensturz.engine.receipts import classify, extract_amounts, html_to_text, is_candidate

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


# ---------------------------------------------------------------- Enable Banking hardening (security-model §3.4)

from kassensturz.connectors import enablebanking as eb  # noqa: E402
from kassensturz.jobs import NeedsUser  # noqa: E402

from .eb_fake import FakeEB, FakeResponse, in_days, signing_key  # noqa: E402


def _client(routes=None):
    fake = FakeEB(routes)
    return eb.EBClient("app-123", signing_key(), http=fake), fake


@pytest.mark.parametrize("method, path", [
    ("POST", "/payments"),
    ("POST", "/payments/x/submit"),
    ("GET", "/payments/x"),
    ("GET", "/accounts/x%2F..%2F..%2Fpayments/balances"),
    ("GET", "/accounts/x/../../payments/abc/balances"),
    ("GET", "/accounts/x.y/balances"),
    ("GET", "/accounts/" + "a" * 65 + "/balances"),
    ("GET", "/accounts/x/balances/"),
    ("GET", "/accounts//balances"),
    ("GET", "/aspsps\n"),
    ("GET", "/Aspsps"),
    ("GET", "/aspsps?x=1"),
    ("PUT", "/sessions/abc"),
    ("POST", "/sessions/abc"),
    ("DELETE", "/sessions"),
    ("POST", "/aspsps"),
    ("GET", "https://evil.example/aspsps"),
    ("GET", "/accounts/ä/balances"),
])
def test_eb_client_sends_only_read_only_paths(method, path):
    client, fake = _client()
    with pytest.raises(eb.EBError) as caught:
        client.call(method, path)
    assert caught.value.code == "blocked"
    assert fake.calls == []  # refused before any network I/O


def test_a_stored_account_uid_cannot_reach_another_path():
    client, fake = _client()
    for uid in ("x/../../payments/abc", "x%2F..", "x?y", "x#y", "../sessions/s"):
        with pytest.raises(eb.EBError):
            client.balances(uid)
        with pytest.raises(eb.EBError):
            client.transactions(uid, datetime(2026, 1, 1).date())
    with pytest.raises(eb.EBError):
        client.delete_session("s/../../payments")
    assert fake.calls == []


def test_eb_allowed_calls_go_out():
    client, fake = _client({
        ("GET", "/aspsps"): FakeResponse(200, {"aspsps": [{"name": "DKB"}]}),
        ("GET", "/application"): FakeResponse(200, {"environment": "PRODUCTION"}),
        ("DELETE", "/sessions/sess-1"): FakeResponse(200, {}),
        ("GET", "/accounts/acc-1/balances"): FakeResponse(200, {"balances": []}),
    })
    assert client.banks() == [{"name": "DKB"}]
    assert client.application()["environment"] == "PRODUCTION"
    client.delete_session("sess-1")
    client.balances("acc-1")
    assert fake.paths() == ["GET /aspsps", "GET /application", "DELETE /sessions/sess-1", "GET /accounts/acc-1/balances"]


def test_auth_body_has_exactly_the_read_only_keys():
    client, fake = _client({("POST", "/auth"): FakeResponse(200, {"url": "https://tilisy.enablebanking.com/welcome?x=1"})})
    url = client.start_authorization("DKB", "DE", "https://mac.tail1234.ts.net/api/eb/callback", "s" * 22, 180)
    assert url.startswith("https://tilisy.enablebanking.com/")
    body = fake.calls[0]["body"]
    assert set(body) == {"access", "aspsp", "state", "redirect_url", "psu_type"}
    assert set(body["access"]) == {"valid_until"}
    assert body["psu_type"] == "personal" and body["aspsp"] == {"name": "DKB", "country": "DE"}


@pytest.mark.parametrize("url", [
    "http://tilisy.enablebanking.com/x", "https://evil.example/x", "https://enablebanking.com.evil.example/x",
    "https://evil-enablebanking.com/x", "https://user@tilisy.enablebanking.com/x", "https://tilisy.enablebanking.com:8443/x",
    "javascript:alert(1)", "https://tilisy.enablebanking.com/x y", None, 42, "",
])
def test_authorization_url_must_be_https_on_enablebanking(url):
    with pytest.raises(eb.EBError) as caught:
        eb.check_auth_url(url)
    assert caught.value.code == "auth_url"


def test_a_foreign_authorization_url_is_not_passed_on():
    client, _fake = _client({("POST", "/auth"): FakeResponse(200, {"url": "https://dkb-freigabe.example/login"})})
    with pytest.raises(eb.EBError) as caught:
        client.start_authorization("DKB", "DE", "https://x.ts.net/api/eb/callback", "s" * 22, 180)
    assert caught.value.code == "auth_url"
    assert eb.check_auth_url("https://enablebanking.com/a") and eb.check_auth_url("https://tilisy.enablebanking.com:443/a")


@pytest.mark.parametrize("status, data, path, expected", [
    (400, {"message": "Ruf uns an: +49 30 123456", "error": "WRONG_REQUEST"}, "/aspsps", "bad_request"),
    (401, {"message": "Ruf uns an: +49 30 123456"}, "/aspsps", "unauthorized"),
    (403, None, "/application", "unauthorized"),
    (404, {"message": "Ruf uns an: +49 30 123456"}, "/aspsps", "not_found"),
    (429, {"message": "Ruf uns an: +49 30 123456"}, "/accounts/a/balances", "rate_limit"),
    (500, {"message": "Ruf uns an: +49 30 123456"}, "/aspsps", "unavailable"),
    (503, {"error": "ASPSP_ERROR", "message": "Ruf uns an: +49 30 123456"}, "/accounts/a/balances", "bank_error"),
    (200, None, "/aspsps", "bad_answer"),
])
def test_eb_errors_are_fixed_texts(status, data, path, expected):
    response = FakeResponse(status, data, text="<html>Ruf uns an: +49 30 123456</html>" if data is None else None)
    client, _fake = _client({("GET", path): response})
    with pytest.raises(eb.EBError) as caught:
        client.call("GET", path)
    assert caught.value.code == expected
    assert str(caught.value) == eb.MESSAGES[expected]
    assert "+49" not in str(caught.value) and "Ruf" not in str(caught.value)


@pytest.mark.parametrize("status, data, path", [
    (401, {"message": "x"}, "/accounts/a/transactions"),
    (403, {"message": "x"}, "/sessions/s"),
    (422, {"error": "EXPIRED_SESSION", "message": "Ruf an"}, "/accounts/a/balances"),
    (400, {"error": "REVOKED_SESSION"}, "/sessions/s"),
])
def test_a_gone_consent_asks_for_a_new_one(status, data, path):
    client, _fake = _client({("GET", path): FakeResponse(status, data)})
    with pytest.raises(NeedsUser) as caught:
        client.call("GET", path)
    assert str(caught.value) == eb.SESSION_GONE


def test_pagination_stops_when_a_continuation_key_repeats():
    pages = iter([
        {"transactions": [{"entry_reference": "1"}], "continuation_key": "a"},
        {"transactions": [{"entry_reference": "2"}], "continuation_key": "b"},
        {"transactions": [{"entry_reference": "3"}], "continuation_key": "a"},
        {"transactions": [{"entry_reference": "4"}], "continuation_key": "c"},
    ])
    client, fake = _client({("GET", "/accounts/acc/transactions"): lambda params, body: FakeResponse(200, next(pages))})
    result = client.transactions("acc", datetime(2026, 1, 1).date())
    assert [t["entry_reference"] for t in result] == ["1", "2", "3"]
    assert len(fake.calls) == 3
    assert [c["params"].get("continuation_key") for c in fake.calls] == [None, "a", "b"]


def test_pagination_has_a_page_limit():
    client, fake = _client({("GET", "/accounts/acc/transactions"):
                            lambda params, body: FakeResponse(200, {"transactions": [], "continuation_key": f"k{len(fake.calls)}"})})
    client.transactions("acc", datetime(2026, 1, 1).date())
    assert len(fake.calls) == eb.MAX_PAGES


def test_bookings_without_ids_are_deduplicated_across_pages_only():
    coffee = {"transaction_amount": {"amount": "2.50"}, "booking_date": "2026-11-28", "credit_debit_indicator": "DBIT"}
    salary = {"entry_reference": "ref-9", "transaction_amount": {"amount": "1000"}, "booking_date": "2026-11-27"}
    result = eb.dedupe_pages([[coffee, dict(coffee), salary], [dict(coffee), dict(salary)], [dict(salary)]])
    # Two identical coffees on one page are two coffees; the later page repeating them is not.
    assert result == [coffee, coffee, salary]


def test_consent_status_and_renewal_window():
    base = {"session_id": "s", "accounts": [{"uid": "a"}]}
    assert eb.consent_status({}) == "none" and eb.renewal_allowed({})
    assert eb.consent_status({**base, "valid_until": in_days(60)}) == "valid"
    assert not eb.renewal_allowed({**base, "valid_until": in_days(15)})
    assert eb.consent_status({**base, "valid_until": in_days(13.9)}) == "expiring"
    assert eb.renewal_allowed({**base, "valid_until": in_days(13.9)})
    assert eb.consent_status({**base, "valid_until": in_days(-1)}) == "expired"
    assert eb.renewal_allowed({**base, "valid_until": in_days(-1)})
    assert eb.consent_status({**base, "valid_until": in_days(60), "session_invalid": True}) == "none"
    assert eb.consent_status({**base, "valid_until": "kaputt"}) == "none"
    assert eb.consent_status({**base, "valid_until": "2099-01-01T00:00:00"}) == "valid"  # naive = UTC


def _connector(state=None, routes=None, secrets=None):
    from kassensturz.connectors.base import SyncContext
    from kassensturz.jobs import Job

    fake = FakeEB(routes)
    ctx = SyncContext(db=None, connection={"id": 1, "last_sync_at": None}, config={"app_id": "app-1", "bank": "DKB"},
                      secrets={"private_key": signing_key()} if secrets is None else secrets, state=dict(state or {}),
                      job=Job("t", interactive=False))
    connector = eb.EnableBankingConnector(ctx)
    connector.client = lambda: eb.EBClient("app-1", ctx.secrets.get("private_key", ""), http=fake)
    return connector, fake


def test_start_authorization_uses_the_banks_consent_length_and_a_fresh_state():
    connector, fake = _connector(routes={
        ("GET", "/aspsps"): FakeResponse(200, {"aspsps": [{"name": "DKB", "maximum_consent_validity": 90 * 86400}]}),
        ("POST", "/auth"): FakeResponse(200, {"url": "https://tilisy.enablebanking.com/a"}),
    })
    connector.start_authorization("https://mac.tail1.ts.net/api/eb/callback")
    body = fake.calls[1]["body"]
    until = eb.parse_time(body["access"]["valid_until"])
    assert 89 <= (until - datetime.now(until.tzinfo)).days <= 90
    token = connector.state["auth_state"]
    assert body["state"] == token and len(token) >= 22  # 128 bit, base64url
    assert 0 < connector.state["auth_state_expires"] - __import__("time").time() <= eb.STATE_LIFETIME


def test_revoke_ends_the_session_and_wipes_it():
    state = {"session_id": "sess-1", "accounts": [{"uid": "a"}], "valid_until": in_days(50), "auth_state": "x" * 22}
    connector, fake = _connector(state, {("DELETE", "/sessions/sess-1"): FakeResponse(200, {})})
    assert connector.revoke() == "revoked"
    assert fake.paths() == ["DELETE /sessions/sess-1"]
    assert not any(connector.state.get(k) for k in ("session_id", "accounts", "valid_until", "auth_state"))


def test_revoke_treats_an_unknown_session_as_ended_but_keeps_it_on_network_trouble():
    connector, _fake = _connector({"session_id": "sess-1", "accounts": [{"uid": "a"}]},
                                  {("DELETE", "/sessions/sess-1"): FakeResponse(404, {"message": "weg"})})
    assert connector.revoke() == "revoked" and "session_id" not in connector.state
    from kassensturz.net import NetError

    connector, _fake = _connector({"session_id": "sess-1", "accounts": [{"uid": "a"}]},
                                  {("DELETE", "/sessions/sess-1"): NetError("network")})
    with pytest.raises(NetError):
        connector.revoke()
    assert connector.state["session_id"] == "sess-1"  # nothing wiped: the owner can try again


def test_a_refused_sync_opens_the_renewal_window(db):
    from kassensturz.engine.importer import ensure_account  # noqa: F401  (accounts are created by the connector)

    state = {"session_id": "sess-1", "accounts": [{"uid": "acc-1"}], "valid_until": in_days(100), "history_loaded": True}
    connector, _fake = _connector(state, {("GET", "/accounts/acc-1/transactions"): FakeResponse(401, {"message": "x"})})
    connector.ctx.db = connector.db = db
    db.execute("INSERT INTO connections(id, type, name, created_at) VALUES(1, 'enablebanking', 'DKB', '2026-01-01')")
    assert not eb.renewal_allowed(connector.state)
    with pytest.raises(NeedsUser):
        connector.sync()
    assert connector.state["session_invalid"] is True and eb.renewal_allowed(connector.state)


def test_sync_stops_at_the_end_of_the_consent():
    connector, fake = _connector({"session_id": "s", "accounts": [{"uid": "a"}], "valid_until": in_days(-0.1)})
    with pytest.raises(NeedsUser) as caught:
        connector.sync()
    assert str(caught.value) == eb.CONSENT_EXPIRED and fake.calls == []


def test_the_enable_banking_connector_has_no_form():
    assert eb.EnableBankingConnector.fields == []
    assert eb.EnableBankingConnector.describe()["fields"] == []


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


def test_apple_pay_file_only_from_the_data_folder(tmp_path, db):
    """The iCloud text file is gone (security-model §3.15): only <data>/applepay.txt, never a link, never a
    path from a setting."""
    outside = tmp_path / "icloud"
    outside.mkdir()
    (outside / "applepay.txt").write_text("2026-11-03|Bäcker|4,20 €|Visa\n")
    data = tmp_path / "data"
    data.mkdir()
    db.set_setting("wallet_file", str(outside / "applepay.txt"))  # left over from an older version: ignored
    assert wallet.import_file(db, data) == 0
    (data / "applepay.txt").symlink_to(outside / "applepay.txt")
    assert wallet.import_file(db, data) == 0  # a link is never followed
    (data / "applepay.txt").unlink()
    (data / "applepay.txt").write_text("2026-11-03|Bäcker|4,20 €|Visa\n")
    assert wallet.import_file(db, data) == 1
    assert wallet.import_file(db, data) == 0  # read once
    assert wallet.import_file(db, None) == 0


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


def test_a_renewal_ends_the_previous_session():
    state = {"session_id": "sess-old", "accounts": [{"uid": "a"}], "valid_until": in_days(5)}
    connector, fake = _connector(state, {
        ("POST", "/sessions"): FakeResponse(200, {"session_id": "sess-new", "accounts": [{"uid": "a"}],
                                                  "access": {"valid_until": in_days(180)}}),
        ("DELETE", "/sessions/sess-old"): FakeResponse(503, {"message": "später"}),
    })
    connector.complete_authorization("code-1")  # a failing DELETE does not undo the new consent
    assert connector.state["session_id"] == "sess-new"
    assert fake.paths() == ["POST /sessions", "DELETE /sessions/sess-old"]
    assert fake.calls[0]["body"] == {"code": "code-1"}


def test_a_session_id_from_enable_banking_must_look_like_one():
    connector, _fake = _connector(routes={("POST", "/sessions"): FakeResponse(200, {"session_id": "../payments", "accounts": []})})
    with pytest.raises(eb.EBError):
        connector.complete_authorization("code-1")
    assert "session_id" not in connector.state
