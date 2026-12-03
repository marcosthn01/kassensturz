"""Review round 4, backend: the CSV import's own-account rules (SEC4-01 … SEC4-04), the IBAN mask of account names
(SEC4-06), the budget projection without one-off purchases (RN4-01), cash purchases before the cash book (RN4-03) and
the Geldautomat merchant (FR4-08)."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from kassensturz.api import app as app_module
from kassensturz.api.app import (FINANZGURU_SAME_ACCOUNT, FINANZGURU_TOO_MANY, OTHER_ACCOUNT_REFUSED)
from kassensturz.connectors.csv_import import IMPLAUSIBLE_BALANCE, parse_csv, parse_csv_parts
from kassensturz.engine import budgets
from kassensturz.engine.analysis import Classifier, load_transactions
from kassensturz.engine.importer import ensure_account, set_balance, upsert_transactions
from kassensturz.engine.pipeline import refresh
from kassensturz.engine.reports import _top_merchants
from kassensturz.engine.text import _IBAN_IN_TEXT, account_label, normalize_iban

from .test_review3_backend import (DKB_FILE, FG_HEADER, FULL_IBAN, ING_GIRO, book, category_id, fg_row,
                                   finanzguru_file, freeze, giro, plain, upload)  # noqa: F401 - fixtures
from .test_redesign import H, fast_hashing, ks_db  # noqa: F401 - fixtures

DKB_IBAN = "DE02120300000012345678"
TAGESGELD_IBAN = "DE12500105170648489890"
ZW = chr(0x200B)  # built from code points: no invisible character in this file
WJ = chr(0x2060)
# A DKB Visa export of the card ··1234 (preamble „Karte“, no IBAN).
DKB_VISA = ('"Karte";"Visa Kreditkarte";"4930 •••• •••• 1234"\n""\n"Saldo vom 07.12.2024:";"-1407,28 EUR"\n""\n'
            '"Belegdatum";"Wertstellung";"Status";"Beschreibung";"Umsatztyp";"Betrag (€)";"Fremdwährungsbetrag"\n'
            '"05.12.24";"06.12.24";"Gebucht";"AMAZON.DE";"Im Geschäft";"-37,8 EUR";""\n').encode("utf-8")
AMAZON_VISA = fg_row("20.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-49,90", "-312,40", "Amazon", "", "Bestellung 1",
                     "Shopping", "Online")
SCALABLE_ROWS = (
    fg_row("21.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "250,00", "8400,00", "Zinsen", "",
           "Zinsgutschrift", "Einnahmen", "Zinsen"),
    fg_row("15.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "-1000,00", "", "Max Muster", "",
           "Umbuchung", "Sonstiges", "Sonstiges"),
)


def fg_file(*rows: str) -> bytes:
    return (FG_HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


def counts(db) -> tuple[int, int]:
    return db.scalar("SELECT COUNT(*) FROM accounts"), db.scalar("SELECT COUNT(*) FROM transactions")


def tagesgeld(db, iban=TAGESGELD_IBAN) -> int:
    account = ensure_account(db, connection_id=None, external_id=f"csv:{iban or 'tg'}", name="DKB Tagesgeld",
                             institution="DKB", type="savings", iban=iban)
    set_balance(db, account, 1200000, "2026-11-20")
    return account


# -- SEC4-01 Finanzguru accounts without IBAN -------------------------------------------------------------------


def test_a_card_and_a_tagesgeld_with_the_same_last_digits_stay_two_accounts(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    data = fg_file(
        fg_row("20.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-49,90", "-312,40", "Amazon", "", "Bestellung 1",
               "Shopping", "Online"),
        fg_row("18.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-19,99", "", "Spotify", "", "Abo", "Freizeit",
               "Streaming"),
        fg_row("21.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "250,00", "8400,00", "Zinsen", "",
               "Zinsgutschrift", "Einnahmen", "Zinsen"),
        fg_row("15.11.2026", "Depot 123-457311", "Scalable Capital Tagesgeld", "-1000,00", "", "Max Muster", "",
               "Umbuchung", "Sonstiges", "Sonstiges"),
    )
    card, savings = parse_csv_parts(data)
    assert (card.account_type, card.card_last4) == ("credit", "7311")
    assert (savings.account_type, savings.card_last4) == ("savings", None)  # only a card is keyed by its digits
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    ids = [a["id"] for a in body["accounts"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    db = ks_db(plain)
    accounts = {a["id"]: a for a in plain.get("/api/accounts").json()}
    assert accounts[ids[0]]["balance_cents"] == -31240 and accounts[ids[0]]["type"] == "credit"
    assert accounts[ids[1]]["balance_cents"] == 840000 and accounts[ids[1]]["type"] == "savings"
    booked = {row["account_id"]: sorted(row["amounts"].split(",")) for row in db.all(
        "SELECT account_id, GROUP_CONCAT(amount_cents) AS amounts FROM transactions GROUP BY account_id")}
    assert booked == {ids[0]: sorted(["-4990", "-1999"]), ids[1]: sorted(["25000", "-100000"])}
    assert db.scalar("SELECT external_id FROM accounts WHERE id=?", (ids[1],)) == "csv:finanzguru:scalablecapitaltagesgeld"
    # The same file again finds both accounts.
    again = upload(plain, data).json()
    assert [a["id"] for a in again["accounts"]] == ids and again["inserted"] == 0


def test_two_accounts_that_cannot_be_told_apart_are_refused_and_nothing_is_stored(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    giro(db)
    before = counts(db)
    data = fg_file(
        fg_row("20.11.2026", "Depot 111", "Tagesgeld 1", "10,00", "100,00", "Zinsen", "", "x", "Einnahmen", "Zinsen"),
        fg_row("20.11.2026", "Depot 222", "Tagesgeld-1", "20,00", "200,00", "Zinsen", "", "y", "Einnahmen", "Zinsen"),
    )
    answer = upload(plain, data)
    assert answer.status_code == 400
    assert answer.json()["detail"] == FINANZGURU_SAME_ACCOUNT == (
        "Zwei Konten in dieser Datei lassen sich nicht auseinanderhalten. Exportiere sie in Finanzguru einzeln und "
        "importiere sie nacheinander.")
    assert counts(db) == before


def test_two_parts_that_would_land_in_one_existing_account_are_refused(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    # An earlier import made the account by name; now a card of a second Referenzkonto has the same key.
    ensure_account(db, connection_id=None, external_id="csv:card:7311", name="Amazon Visa", institution="Import",
                   type="credit")
    before = counts(db)
    data = fg_file(
        fg_row("20.11.2026", "4930 XXXX XXXX 7311", "Amazon Visa", "-1,00", "", "A", "", "x", "Shopping", "Online"),
        fg_row("20.11.2026", "5100 XXXX XXXX 7311", "Lufthansa Kreditkarte", "-2,00", "", "B", "", "y", "Shopping", "Online"),
    )
    answer = upload(plain, data)
    assert answer.status_code == 400 and answer.json()["detail"] == FINANZGURU_SAME_ACCOUNT
    assert counts(db) == before


def legacy_account(db, name="Scalable Capital Tagesgeld", kind="savings", last4="7311") -> int:
    """A Girokonto/Tagesgeld without IBAN as a Finanzguru import before round 4 (b13f2c9) made it: keyed by the last
    four digits of its reference, csv:card:{last4}, with the 15.11. booking and the 21.11. balance."""
    account = ensure_account(db, connection_id=None, external_id=f"csv:card:{last4}", name=name, institution="Import",
                             type=kind)
    upsert_transactions(db, account, [{"booking_date": "2026-11-15", "value_date": "2026-11-15", "amount_cents": -100000,
                                       "counterparty": "Max Muster", "purpose": "Umbuchung"}], "finanzguru",
                        replace_pending=False)
    set_balance(db, account, 840000, "2026-11-21")
    return account


@pytest.mark.parametrize("name, kind", [("Scalable Capital Tagesgeld", "savings"), ("Bunq Girokonto", "giro")])
def test_a_giro_or_tagesgeld_an_older_import_keyed_by_its_digits_is_found_again(plain, monkeypatch, name, kind):
    """V4-back-01: re-importing the same Finanzguru export after round 4 finds the account the b13f2c9 key scheme made
    (csv:card:{last4}): no second account, the known booking skipped, net worth counts it once."""
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    legacy = legacy_account(db, name, kind)
    rows = [row.replace("Scalable Capital Tagesgeld", name) for row in SCALABLE_ROWS]
    part, = parse_csv_parts(fg_file(*rows))
    assert (part.account_type, part.card_last4, part.ref_last4) == (kind, None, "7311")
    answer = upload(plain, fg_file(*rows))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert [a["id"] for a in body["accounts"]] == [legacy] and body["created"] is False
    assert (body["inserted"], body["skipped"]) == (1, 1)
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 1
    row = db.one("SELECT external_id, balance_cents, type FROM accounts WHERE id=?", (legacy,))
    assert (row["external_id"], row["balance_cents"], row["type"]) == ("csv:card:7311", 840000, kind)  # keeps its key
    again = upload(plain, fg_file(*rows)).json()
    assert [a["id"] for a in again["accounts"]] == [legacy] and (again["inserted"], again["skipped"]) == (0, 2)
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 1


def test_the_name_key_is_preferred_over_an_older_digits_key(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    legacy = legacy_account(db)
    named = ensure_account(db, connection_id=None, external_id="csv:finanzguru:scalablecapitaltagesgeld",
                           name="Scalable Capital Tagesgeld", institution="Import", type="savings")
    answer = upload(plain, fg_file(*SCALABLE_ROWS))
    assert answer.status_code == 200, answer.text
    assert [a["id"] for a in answer.json()["accounts"]] == [named]
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE account_id=?", (legacy,)) == 1  # untouched


def test_a_card_never_lands_in_an_older_tagesgeld_with_the_same_digits(plain, monkeypatch):
    """V4-back-01: the old Tagesgeld under csv:card:7311 and a file with that Tagesgeld and a card ending in 7311: the
    Tagesgeld rows go into the old account, the card gets its own account (csv:kreditkarte:7311), found again later."""
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    legacy = legacy_account(db)
    data = fg_file(AMAZON_VISA, *SCALABLE_ROWS)
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    ids = [a["id"] for a in body["accounts"]]
    assert len(ids) == 2 and ids[1] == legacy and ids[0] != legacy
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 2
    card = db.one("SELECT external_id, type, balance_cents FROM accounts WHERE id=?", (ids[0],))
    assert (card["external_id"], card["type"], card["balance_cents"]) == ("csv:kreditkarte:7311", "credit", -31240)
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (legacy,)) == 840000
    booked = {row["account_id"]: sorted(row["amounts"].split(",")) for row in db.all(
        "SELECT account_id, GROUP_CONCAT(amount_cents) AS amounts FROM transactions GROUP BY account_id")}
    assert booked == {ids[0]: ["-4990"], legacy: sorted(["25000", "-100000"])}
    again = upload(plain, data).json()
    assert [a["id"] for a in again["accounts"]] == ids and again["inserted"] == 0
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 2


def test_a_card_with_an_iban_and_a_card_with_the_same_last_digits_stay_two_accounts(plain, monkeypatch):
    """SEC4-01: the destinations are resolved once, before the import; the card made first (with an IBAN ending in
    7311) is never found by the second card's last four digits."""
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    data = fg_file(
        fg_row("20.11.2026", "DE02120300000012347311", "DKB Visa Kreditkarte", "-10,00", "-100,00", "A", "", "x",
               "Shopping", "Online"),
        AMAZON_VISA,
    )
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    ids = [a["id"] for a in answer.json()["accounts"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    balances = {row["id"]: row["balance_cents"] for row in db.all("SELECT id, balance_cents FROM accounts")}
    assert balances == {ids[0]: -10000, ids[1]: -31240}
    booked = {row["account_id"]: row["amounts"] for row in db.all(
        "SELECT account_id, GROUP_CONCAT(amount_cents) AS amounts FROM transactions GROUP BY account_id")}
    assert booked == {ids[0]: "-1000", ids[1]: "-4990"}
    again = upload(plain, data)
    assert again.status_code == 200, again.text
    assert [a["id"] for a in again.json()["accounts"]] == ids and again.json()["inserted"] == 0
    assert db.scalar("SELECT COUNT(*) FROM accounts") == 2


# -- SEC4-02 a file of another account --------------------------------------------------------------------------


@pytest.mark.parametrize("reference", [f"DE89{ZW}370400440532013000", f"DE89370400440532013000{ZW}",
                                       f"DE89{WJ}3704{WJ}00440532013000", chr(0xFEFF) + ING_GIRO,
                                       f"DE89{chr(0xAD)}370400440532013000"])
def test_an_iban_with_invisible_characters_is_still_the_files_iban(plain, monkeypatch, reference):
    freeze(monkeypatch, date(2026, 11, 30))
    assert normalize_iban(reference) == ING_GIRO
    db = ks_db(plain)
    target = tagesgeld(db)
    data = fg_file(fg_row("26.11.2026", reference, "ING Girokonto", "-37,70", "381,31", "REWE", "", "x", "Lebensmittel",
                          "Supermarkt"))
    answer = upload(plain, data, account_id=target)
    assert answer.status_code == 400
    assert answer.json()["detail"] == OTHER_ACCOUNT_REFUSED.format(masked="DE…3000")
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (target,)) == 1200000
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0


def test_a_card_file_never_goes_into_a_tagesgeld_or_another_cards_account(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    target = tagesgeld(db)
    card = ensure_account(db, connection_id=None, external_id="csv:card:1234", name="DKB Kreditkarte ··1234",
                          institution="DKB", type="credit")
    other_card = ensure_account(db, connection_id=None, external_id="csv:card:9999", name="DKB Kreditkarte ··9999",
                                institution="DKB", type="credit")
    before = counts(db)
    answer = upload(plain, fg_file(AMAZON_VISA), account_id=target)
    assert answer.status_code == 400
    assert answer.json()["detail"] == OTHER_ACCOUNT_REFUSED.format(masked="··7311") == (
        "Diese Datei gehört zu einem anderen Konto (··7311). Wähl „Automatisch erkennen“ oder das passende Konto.")
    for account in (target, other_card):
        answer = upload(plain, DKB_VISA, account_id=account)
        assert answer.status_code == 400 and answer.json()["detail"] == OTHER_ACCOUNT_REFUSED.format(masked="··1234")
    assert counts(db) == before
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (target,)) == 1200000
    # Its own card account takes it.
    answer = upload(plain, DKB_VISA, account_id=card)
    assert answer.status_code == 200, answer.text
    assert answer.json()["accounts"][0]["id"] == card and answer.json()["inserted"] == 1


def test_a_finanzguru_file_of_another_iban_never_goes_into_the_chosen_account(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    target = tagesgeld(db)
    before = counts(db)
    data = fg_file(fg_row("26.11.2026", ING_GIRO, "ING Girokonto", "-37,70", "381,31", "REWE", "", "REWE SAGT DANKE",
                          "Lebensmittel", "Supermarkt"))
    answer = upload(plain, data, account_id=target)
    assert answer.status_code == 400
    detail = answer.json()["detail"]
    assert detail == OTHER_ACCOUNT_REFUSED.format(masked="DE…3000") == (
        "Diese Datei gehört zu einem anderen Konto (DE…3000). Wähl „Automatisch erkennen“ oder das passende Konto.")
    assert not FULL_IBAN.search(detail)
    assert counts(db) == before
    row = db.one("SELECT balance_cents, balance_date FROM accounts WHERE id=?", (target,))
    assert (row["balance_cents"], row["balance_date"]) == (1200000, "2026-11-20")


def test_a_bank_csv_of_another_iban_is_refused_and_its_own_account_takes_it(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    target = tagesgeld(db)
    answer = upload(plain, DKB_FILE, account_id=target)
    assert answer.status_code == 400 and answer.json()["detail"].startswith("Diese Datei gehört zu einem anderen Konto (DE…5678).")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (target,)) == 1200000
    # Its own account (same IBAN) takes the file and its dated balance.
    own = ensure_account(db, connection_id=None, external_id="csv:own", name="DKB Giro", institution="DKB", type="giro",
                         iban=DKB_IBAN)
    answer = upload(plain, DKB_FILE, account_id=own)
    assert answer.status_code == 200, answer.text
    assert answer.json()["accounts"][0]["id"] == own and answer.json()["inserted"] == 2
    row = db.one("SELECT balance_cents, balance_date FROM accounts WHERE id=?", (own,))
    assert (row["balance_cents"], row["balance_date"]) == (500001, "2026-11-30")


def test_a_chosen_account_without_iban_is_refused_when_another_account_has_the_files_iban(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    ensure_account(db, connection_id=None, external_id="csv:own", name="DKB Giro", institution="DKB", type="giro",
                   iban=DKB_IBAN)
    plain_account = giro(db, name="Haushaltskonto")  # no IBAN
    answer = upload(plain, DKB_FILE, account_id=plain_account)
    assert answer.status_code == 400 and "(DE…5678)" in answer.json()["detail"]
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    # Nobody else has the IBAN: an account without IBAN takes the file as before.
    db.execute("UPDATE accounts SET iban=NULL WHERE external_id='csv:own'")
    answer = upload(plain, DKB_FILE, account_id=plain_account)
    assert answer.status_code == 200, answer.text
    assert db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (plain_account,)) == 500001


# -- SEC4-03 implausible balances, all or nothing ---------------------------------------------------------------


@pytest.mark.parametrize("balance", ["99999999999999999999999,00", "9000000000000000,00", "-10000000,01"])
def test_an_implausible_finanzguru_balance_is_not_taken(plain, monkeypatch, balance):
    freeze(monkeypatch, date(2026, 11, 30))
    data = fg_file(fg_row("26.11.2026", ING_GIRO, "ING Giro", "-37,70", balance, "REWE", "", "x", "Lebensmittel",
                          "Supermarkt"))
    answer = upload(plain, data)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["warnings"] == [IMPLAUSIBLE_BALANCE] == ["Ein Kontostand in der Datei ist unplausibel und wurde nicht "
                                                         "übernommen."]
    account = next(a for a in plain.get("/api/accounts").json() if a["id"] == body["account_id"])
    assert account["balance_cents"] is None
    assert plain.get("/api/overview").status_code == 200


def test_an_older_plausible_finanzguru_balance_is_used_instead():
    data = fg_file(
        fg_row("26.11.2026", ING_GIRO, "ING Giro", "-37,70", "9000000000000000,00", "REWE", "", "x", "", ""),
        fg_row("20.11.2026", ING_GIRO, "ING Giro", "-10,00", "1234,56", "REWE", "", "y", "", ""),
    )
    part, = parse_csv_parts(data)
    assert (part.balance_cents, part.balance_date) == (123456, "2026-11-20")
    assert part.warnings.count(IMPLAUSIBLE_BALANCE) == 1


def test_an_implausible_balance_of_a_bank_csv_is_not_taken():
    data = DKB_FILE.replace("5.000,01 EUR".encode(), "99.999.999.999,00 EUR".encode())
    parsed = parse_csv(data)
    assert parsed.transactions and (parsed.balance_cents, parsed.balance_date) == (None, None)
    assert IMPLAUSIBLE_BALANCE in parsed.warnings


def test_a_failing_part_leaves_nothing_of_the_file(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    before = counts(db)
    calls = []
    real = app_module.set_balance

    def failing(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise ValueError("Testfehler im zweiten Konto.")
        return real(*args, **kwargs)

    monkeypatch.setattr(app_module, "set_balance", failing)
    answer = upload(plain, finanzguru_file())
    assert answer.status_code == 400 and answer.json()["detail"] == "Testfehler im zweiten Konto."
    assert len(calls) == 2
    assert counts(db) == before  # no account and no booking of the first part either


# -- SEC4-04 at most 20 accounts per file -----------------------------------------------------------------------


@pytest.mark.parametrize("many, status", [(21, 400), (20, 200)])
def test_a_finanzguru_file_creates_at_most_20_accounts(plain, monkeypatch, many, status):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    rows = [fg_row("20.11.2026", f"DE{index:020d}", f"Konto {index}", "-1,00", "", "REWE", "", "x", "", "")
            for index in range(1, many + 1)]
    answer = upload(plain, fg_file(*rows))
    assert answer.status_code == status, answer.text
    if status == 400:
        assert answer.json()["detail"] == FINANZGURU_TOO_MANY == (
            "Diese Datei enthält mehr als 20 Konten. Exportiere in Finanzguru nur deine eigenen Konten.")
        assert counts(db) == (0, 0)
    else:
        assert len({a["id"] for a in answer.json()["accounts"]}) == 20
        assert db.scalar("SELECT COUNT(*) FROM accounts") == 20


# -- SEC4-06 account names: squash, then mask -------------------------------------------------------------------


def test_an_iban_split_by_invisible_characters_is_masked_in_one_pass(plain):
    zw = chr(0x200B)
    name = f"Giro DE89{zw} 3704{zw} 0044{zw} 0532{zw} 0130{zw} 00"
    # An invisible character inside a 4-digit group or the country code is dropped, never turned into a space that
    # would split the group (SEC4-06).
    inside = [f"Giro DE8937{zw}0400440532013000", f"Giro DE89 37{zw}04 0044 0532 0130 00",
              f"Giro D{zw}E89370400440532013000", f"Giro DE89{chr(0x2060)}3704{chr(0xFEFF)}0044{chr(0xAD)}0532 0130 00",
              f"Giro DE89{chr(0x202E)}370400440532013000"]
    for text in [name, *inside]:
        label = account_label(text)
        assert label == "Giro DE…3000", (text, label)
        assert _IBAN_IN_TEXT.search(label) is None  # the module's own full-IBAN pattern finds nothing
        assert not FULL_IBAN.search(label.replace(" ", ""))
    for text in (name, *inside, "Mein Girokonto", "Konto zwei"):
        assert account_label(account_label(text)) == account_label(text)
    assert account_label("Konto zwei\x07drei") == "Konto zwei drei"  # other non-printables still become a space
    db = ks_db(plain)
    account = giro(db)
    for text in (name, inside[0]):
        assert plain.patch(f"/api/accounts/{account}", json={"name": text}, headers=H).status_code == 200
        stored = db.scalar("SELECT name FROM accounts WHERE id=?", (account,))
        assert stored == "Giro DE…3000"
        assert not FULL_IBAN.search(json.dumps(plain.get("/api/accounts").json()).replace(" ", ""))


# -- RN4-01 budget projection without one-off big purchases -----------------------------------------------------


def test_the_budget_projection_leaves_one_off_big_purchases_out(plain, monkeypatch):
    today = date(2026, 11, 10)
    freeze(monkeypatch, today)
    db = ks_db(plain)
    account = giro(db)
    shopping = category_id(db, "shopping")
    normal = [4100, 4300, 4500, 4650, 4700, 4824, 5000, 5050]  # 8 ordinary purchases, 37124 ct together
    assert sum(normal) == 37124
    for index, cents in enumerate(normal):
        book(db, account, date(2026, 8, 10) + timedelta(days=9 * index), -cents, f"Laden {index}", "Einkauf")
    book(db, account, date(2026, 10, 1), -64900, "Elektromarkt", "Fernseher")  # ≥ 4 × median and ≥ 100 €
    book(db, account, date(2026, 11, 5), -2000, "Laden 9", "Einkauf")  # this period
    refresh(db)
    db.execute("UPDATE transactions SET category_id=?, category_src='user'", (shopping,))
    budgets.set_budget(db, shopping, 30000, False, today=today)
    item = next(b for b in budgets.budget_status(db, today) if b["category_id"] == shopping)
    days_left = (date(2026, 11, 30) - today).days
    assert item["spent"] == 2000
    assert item["projected"] == int(2000 + 37124 / 90 * days_left)  # the 649 € TV is no usual spending
    # Without the rule the TV would count: the projection would be far higher.
    assert item["projected"] < int(2000 + (37124 + 64900) / 90 * days_left)


# -- RN4-03 cash purchases before the cash account's first day --------------------------------------------------


def test_a_cash_purchase_before_the_cash_account_existed_is_refused(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    cash = plain.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "60,00"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-30T09:00:00Z' WHERE id=?", (cash,))
    balance = lambda: db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (cash,))  # noqa: E731
    answer = plain.post("/api/transactions", json={"account_id": cash, "amount": "20,00", "date": "2026-11-29",
                                                    "counterparty": "Wochenmarkt"}, headers=H)
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Dein Bargeld-Konto gibt es erst seit dem 30. Nov. 2026. Was du davor bar "
                                       "bezahlt hast, zählt schon über die Abhebung.")
    assert balance() == 6000 and db.scalar("SELECT COUNT(*) FROM transactions") == 0
    answer = plain.post("/api/transactions", json={"account_id": cash, "amount": "20,00", "date": "2026-11-30",
                                                    "counterparty": "Wochenmarkt"}, headers=H)
    assert answer.status_code == 200, answer.text
    assert balance() == 4000
    # Another manual account takes an older booking as before.
    other = plain.post("/api/accounts", json={"name": "Spardose", "type": "giro"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-30T09:00:00Z' WHERE id=?", (other,))
    answer = plain.post("/api/transactions", json={"account_id": other, "amount": "5,00", "date": "2026-11-01"}, headers=H)
    assert answer.status_code == 200, answer.text


def test_the_csv_import_into_the_cash_book_keeps_the_same_rule(plain, monkeypatch):
    """RN4-03 for the other write path: a bank export never goes into the Bargeld-Konto, and no imported booking is
    dated before its first day; nothing is stored then."""
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    cash = plain.post("/api/accounts", json={"name": "Bargeld", "type": "cash", "balance": "60,00"}, headers=H).json()["id"]
    db.execute("UPDATE accounts SET created_at='2026-11-30T09:00:00Z' WHERE id=?", (cash,))
    balance = lambda: db.scalar("SELECT balance_cents FROM accounts WHERE id=?", (cash,))  # noqa: E731
    answer = upload(plain, DKB_FILE, account_id=cash)
    assert answer.status_code == 400
    assert answer.json()["detail"] == OTHER_ACCOUNT_REFUSED.format(masked="DE…5678")
    answer = upload(plain, DKB_VISA, account_id=cash)
    assert answer.status_code == 400 and "(··1234)" in answer.json()["detail"]
    earlier = "Datum;Betrag;Empfänger;Verwendungszweck\n30.11.2026;-9,99;Kiosk;Zeitung\n29.11.2026;-5,00;Bäcker;Brötchen\n"
    answer = upload(plain, earlier.encode("utf-8"), account_id=cash)
    assert answer.status_code == 400
    assert answer.json()["detail"] == ("Dein Bargeld-Konto gibt es erst seit dem 30. Nov. 2026. Was du davor bar "
                                       "bezahlt hast, zählt schon über die Abhebung.")
    assert balance() == 6000 and db.scalar("SELECT COUNT(*) FROM transactions") == 0
    # A file without IBAN or card number, only from the first day on: taken.
    answer = upload(plain, "Datum;Betrag;Empfänger;Verwendungszweck\n30.11.2026;-9,99;Kiosk;Zeitung\n".encode("utf-8"),
                    account_id=cash)
    assert answer.status_code == 200, answer.text
    assert answer.json()["accounts"][0]["id"] == cash and answer.json()["inserted"] == 1


# -- FR4-08 a cash withdrawal is no merchant --------------------------------------------------------------------


def test_a_withdrawal_gets_the_geldautomat_and_is_no_merchant(plain, monkeypatch):
    freeze(monkeypatch, date(2026, 11, 30))
    db = ks_db(plain)
    account = giro(db)
    book(db, account, "2026-11-20", -6000, "DKB AG", "Bargeldauszahlung Geldautomat")
    book(db, account, "2026-11-21", -3500, "REWE Markt GmbH", "REWE SAGT DANKE inkl. Bargeld")  # cash back at the till
    refresh(db)
    withdrawal = db.one("SELECT merchant, merchant_key, category_id FROM transactions WHERE amount_cents=-6000")
    assert (withdrawal["merchant"], withdrawal["merchant_key"]) == ("Geldautomat", "geldautomat")
    assert withdrawal["category_id"] == category_id(db, "abhebung")
    rewe = db.one("SELECT merchant, category_id FROM transactions WHERE amount_cents=-3500")
    assert rewe["merchant"] != "Geldautomat" and rewe["category_id"] != category_id(db, "abhebung")
    classifier = Classifier(db)
    names = [m["name"] for m in _top_merchants(classifier, load_transactions(db, date(2026, 11, 1), date(2026, 11, 30)), None)]
    assert "Geldautomat" not in names and "DKB" not in names and names
    ranking = plain.get("/api/analysis/merchants").json()
    assert all(item["key"] != "geldautomat" and item["name"] != "DKB" for item in ranking["items"])
    assert all(m["name"] not in ("DKB", "Geldautomat") for m in plain.get("/api/analysis/period").json()["merchants"])
