"""Backend follow-ups of lane X1: the consent-expiry chain end to end, price-change mails linked to their
contract, and receipts in the booking detail with only what the page needs (security-model §3.4, §3.11, §3.23)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kassensturz import push
from kassensturz.connectors import enablebanking
from kassensturz.engine import insights
from kassensturz.engine.insights import list_insights, mail_contract, refresh_insights, sender_domain, sender_label

from .conftest import TODAY
from .test_redesign import ROUTE, H, api, demo, fast_hashing, frozen, ks_db, sent_payloads, subscribe  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


# -- 7. „Bankfreigabe bald erneuern“: Hinweis, push kind, sw text, renewal window ------------------------------


def _eb_connection(db, days: float, name: str = "DKB") -> int:
    until = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")
    return db.execute("INSERT INTO connections(type, name, config, consent_until, status, created_at) "
                      "VALUES('enablebanking', ?, '{\"app_id\": \"a\", \"bank\": \"DKB\"}', ?, 'ok', '2026-11-01')",
                      (name, until)).lastrowid


def _consent_hints(db):
    return [i for i in list_insights(db, 100) if i["kind"] == "consent_expiry"]


def test_the_consent_hint_appears_14_days_before_and_goes_after_renewal(db):
    connection = _eb_connection(db, 20)
    refresh_insights(db)
    assert _consent_hints(db) == []  # more than 14 days left: nothing yet
    db.execute("UPDATE connections SET consent_until=? WHERE id=?",
               ((datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds"), connection))
    refresh_insights(db)
    [hint] = _consent_hints(db)
    assert (hint["type"], hint["severity"], hint["title"]) == ("consent_expiry", "warn", "Bankfreigabe bald erneuern")
    assert hint["subject"] == "DKB" and hint["url"] == f"#/konten/verbindungen?edit={connection}"
    assert "nie einen Betrag" in hint["body"] and hint["data"] == {"connection_id": connection}
    assert ROUTE.fullmatch(hint["url"])
    # Expired: the same Hinweis, now an alert.
    db.execute("UPDATE connections SET consent_until=? WHERE id=?",
               ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds"), connection))
    refresh_insights(db)
    [hint] = _consent_hints(db)
    assert (hint["severity"], hint["title"]) == ("alert", "Bankfreigabe abgelaufen")
    # Renewed (180 days): it goes away by itself.
    db.execute("UPDATE connections SET consent_until=? WHERE id=?",
               ((datetime.now(timezone.utc) + timedelta(days=180)).isoformat(timespec="seconds"), connection))
    refresh_insights(db)
    assert _consent_hints(db) == []


def test_the_hint_window_is_the_renewal_window():
    """The Hinweis comes exactly when „Erneuern“ is offered (security-model §3.4)."""
    assert insights.CONSENT_WARN_DAYS == enablebanking.RENEWAL_DAYS == 14
    now = datetime.now(timezone.utc)
    for days, expected in ((13.9, True), (14.1, False)):
        state = {"session_id": "s", "accounts": [{"uid": "a"}], "valid_until": (now + timedelta(days=days)).isoformat()}
        assert enablebanking.renewal_allowed(state) is expected, days


def test_the_consent_push_is_always_on_and_carries_only_a_kind(db, monkeypatch):
    sent = sent_payloads(monkeypatch)
    vault = subscribe(db, monkeypatch)
    db.set_setting("push_types", {kind: False for kind in push.SWITCHABLE_KINDS})  # everything switched off
    connection = _eb_connection(db, 5)
    refresh_insights(db)
    assert push.notify_insights(db, vault=vault) == 1
    assert sent == [{"kind": "consent_expiry", "url": f"/#/konten/verbindungen?edit={connection}"}]
    assert push.notify_insights(db, vault=vault) == 0  # once
    assert "consent_expiry" in push.ALL_KINDS and "consent_expiry" in insights.SECURITY_KINDS
    assert "consent_expiry" not in push.SWITCHABLE_KINDS and push.wanted(db, "consent_expiry")
    with pytest.raises(ValueError):
        push.validate_push_types({"consent_expiry": False})


def test_the_service_worker_text_for_the_consent_kind_is_documented():
    """The sw.js table (api-contract §4, security-model §3.11) names the fixed text for the kind."""
    contract = (ROOT / "docs" / "api-contract.md").read_text(encoding="utf-8")
    row = next(line for line in contract.splitlines() if line.startswith("| `consent_expiry` |"))
    cells = [cell.strip() for cell in row.strip("|").split("|")]
    assert cells[2] == "no, always" and "Bankfreigabe bald erneuern" in cells[-1]
    model = (ROOT / "docs" / "security-model.md").read_text(encoding="utf-8")
    assert "consent expiry → \"Bankfreigabe bald erneuern\"" in model


# -- 8. „Preisänderung angekündigt“ opens its contract -------------------------------------------------------


def _price_mail(db, name: str, addr: str, day=None) -> int:
    return db.execute("INSERT INTO emails(message_id, date, sender_name, sender_addr, subject, kind, created_at) "
                      "VALUES(?, ?, ?, ?, 'Neue Preise ab Januar', 'price_change', '2026-11-01')",
                      (f"<{name}-{addr}>", (day or TODAY - timedelta(days=3)).isoformat(), name, addr)).lastrowid


def _mail_hint(client, email_id: int) -> dict:
    return next(i for i in client.get("/api/insights").json() if i["data"].get("email_id") == email_id)


def test_the_demo_price_mail_opens_the_stadtwerke_contract(demo):
    swm = next(c for c in demo.get("/api/contracts").json()["items"] if c["name"] == "Stadtwerke München")
    email = ks_db(demo).scalar("SELECT id FROM emails WHERE kind='price_change'")
    hint = _mail_hint(demo, email)
    assert hint["title"] == "Preisänderung angekündigt" and hint["kind"] == "price"
    assert hint["url"] == f"#/vertraege/{swm['id']}?focus=preis" and ROUTE.fullmatch(hint["url"])
    assert hint["data"] == {"contract_id": swm["id"], "email_id": email} and hint["subject"] == "Stadtwerke München"
    assert "Für diesen Vertrag" in hint["body"]


def test_a_price_mail_matches_by_domain_and_falls_back_otherwise(demo):
    db = ks_db(demo)
    netflix = next(c for c in demo.get("/api/contracts").json()["items"] if c["name"] == "Netflix")
    by_domain = _price_mail(db, "", "info@mailer.netflix.com")
    unknown = _price_mail(db, "Fitnessclub Sonne", "preise@fitness-sonne.example")
    address_as_name = _price_mail(db, "kunde4711@fitness-sonne.example", "kunde4711@fitness-sonne.example")
    demo.post("/api/refresh", headers=H)
    hint = _mail_hint(demo, by_domain)
    assert hint["url"] == f"#/vertraege/{netflix['id']}?focus=preis" and hint["subject"] == "Netflix"
    fallback = _mail_hint(demo, unknown)
    assert fallback["url"] == "#/start/hinweise" and fallback["data"] == {"email_id": unknown}
    assert fallback["subject"] == "Fitnessclub Sonne" and "Ein Anbieter" in fallback["body"]
    plain = _mail_hint(demo, address_as_name)
    assert plain["subject"] == "fitness-sonne.example" and "kunde4711" not in json.dumps(plain)


def test_an_ambiguous_or_ended_contract_is_not_guessed():
    contracts = [
        {"id": 1, "name": "Allianz Kfz", "merchant_key": "allianzversicherungsag", "direction": "out", "status": "active"},
        {"id": 2, "name": "Allianz Hausrat", "merchant_key": "allianzversicherungsag", "direction": "out", "status": "active"},
        {"id": 3, "name": "Netflix", "merchant_key": "netflix", "direction": "out", "status": "ended"},
        {"id": 4, "name": "Lohn", "merchant_key": "spotify", "direction": "in", "status": "active"},
        {"id": 5, "name": "O2", "merchant_key": "o2", "direction": "out", "status": "active"},
    ]
    assert mail_contract({"sender_name": "Allianz", "sender_addr": "service@allianz.de"}, contracts) is None
    assert mail_contract({"sender_name": "Netflix", "sender_addr": "info@netflix.com"}, contracts) is None
    assert mail_contract({"sender_name": "Spotify", "sender_addr": "no-reply@spotify.com"}, contracts) is None
    assert mail_contract({"sender_name": "O2 Service", "sender_addr": "service@o2online.de"}, contracts)["id"] == 5
    assert mail_contract({"sender_name": "", "sender_addr": "noreply@mail.example"}, contracts) is None
    assert mail_contract({"sender_name": "Bo", "sender_addr": ""}, contracts) is None  # too short to tell


def test_sender_domain_and_label_never_give_the_address():
    assert sender_domain("Rechnung@Shop.Example") == "shop.example"
    assert sender_domain("„Amazon“ <bestellung@amazon.de>") == "amazon.de"
    for odd in ("", None, "kein-at", "x@", "x@localhost", "x@ex ample.de", "x@" + "a" * 90 + ".de", "x@exa‮mple.de"):
        assert sender_domain(odd) == "", odd
    assert sender_label({"sender_name": "Stadtwerke  München", "sender_addr": "service@swm.de"}) == "Stadtwerke München"
    assert sender_label({"sender_name": "max@example.de", "sender_addr": "max@example.de"}) == "example.de"


# -- 10. receipts in the booking detail: domain only, subject as labelled third-party text ----------------------


def test_a_linked_receipt_carries_only_the_domain_and_a_labelled_subject(demo):
    db = ks_db(demo)
    tx = db.scalar("SELECT id FROM transactions WHERE amount_cents<0 AND status='booked' ORDER BY id LIMIT 1")
    subject = "Ihre Rechnung‮ lla ofni​ – bitte sofort 0800 123 anrufen " + "x" * 200
    db.execute("INSERT INTO emails(tx_id, date, sender_name, sender_addr, subject, amounts, kind, message_id, created_at) "
               "VALUES(?, '2026-11-01', 'DKB Sicherheitsteam', 'kundennummer-4711@shop.example', ?, '[420, true, \"x\"]', "
               "'receipt', 'mx', '2026-11-01')", (tx, subject))
    response = demo.get(f"/api/transactions/{tx}")
    [receipt] = [e for e in response.json()["emails"] if e["sender_domain"] == "shop.example"]
    assert set(receipt) == {"id", "date", "sender_domain", "subject_text", "amounts", "kind"}
    assert receipt["amounts"] == [420] and receipt["kind"] == "receipt" and receipt["date"] == "2026-11-01"
    text = receipt["subject_text"]
    assert len(text) <= 120 and text.endswith("…") and text.startswith("Ihre Rechnung")
    assert "‮" not in text and "​" not in text and "\n" not in text
    body = response.text
    assert "kundennummer-4711" not in body and "DKB Sicherheitsteam" not in body and "sender_name" not in body


def test_every_demo_receipt_has_the_new_shape(demo):
    db = ks_db(demo)
    for row in db.all("SELECT tx_id FROM emails WHERE tx_id IS NOT NULL"):
        for receipt in demo.get(f"/api/transactions/{row['tx_id']}").json()["emails"]:
            assert set(receipt) == {"id", "date", "sender_domain", "subject_text", "amounts", "kind"}
            assert re.fullmatch(r"[a-z0-9.-]+", receipt["sender_domain"]) and "@" not in json.dumps(receipt)
