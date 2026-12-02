"""Backend fixes, round 1: API-level checks (search, hardening, static files, imports, sync budget)."""
from __future__ import annotations

from datetime import date

import pytest

import kassensturz
from kassensturz import selfcheck
from kassensturz.db import Database
from kassensturz.config import Config

from .test_redesign import H, api, demo, fast_hashing, frozen, ks_db  # noqa: F401 - fixtures


# -- B19 small hardening --------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/transactions/99999999999999999999999", "/api/contracts/9223372036854775808",
                                  "/api/goals/-99999999999999999999"])
def test_huge_ids_are_not_found(api, path):
    response = api.get(path)
    assert response.status_code == 404 and response.json() == {"detail": "Nicht gefunden."}
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_the_packages_check_runs_once_per_lockfile(tmp_path, monkeypatch):
    calls = []
    real = selfcheck._check_packages
    monkeypatch.setattr(selfcheck, "_check_packages", lambda path: calls.append(path) or real(path))
    selfcheck._PACKAGES_CACHE.clear()
    lock = tmp_path / "uv.lock"
    lock.write_text('version = 1\n')
    env = selfcheck.Env(config=Config(data_dir=tmp_path), db=None, tools=None, home=tmp_path)
    first = selfcheck.check_packages(env, lock)
    assert selfcheck.check_packages(env, lock) == first and len(calls) == 1
    lock.write_text('version = 1\n\n')  # a new lockfile: checked again
    selfcheck.check_packages(env, lock)
    assert len(calls) == 2
    mac = selfcheck.Env(config=Config(data_dir=tmp_path, mode="mac"), db=None, tools=None, home=tmp_path)
    selfcheck.check_packages(mac, lock)
    selfcheck.check_packages(mac, lock)
    assert len(calls) == 4  # the real installation always checks
    selfcheck._PACKAGES_CACHE.clear()


def test_two_security_status_calls_check_the_packages_once(api, monkeypatch):
    calls = []
    real = selfcheck._check_packages
    monkeypatch.setattr(selfcheck, "_check_packages", lambda path: calls.append(path) or real(path))
    selfcheck._PACKAGES_CACHE.clear()
    assert api.get("/api/security/status").status_code == 200
    assert api.get("/api/security/status").status_code == 200
    assert len(calls) <= 1
    selfcheck._PACKAGES_CACHE.clear()


# -- B17 the search is no IBAN oracle -------------------------------------------------------------------------


def _hits(client, term: str) -> int:
    return client.get("/api/transactions", params={"q": term, "limit": 1}).json()["total"]


def test_the_search_cannot_recover_a_masked_iban(api):
    secret = "DE02120300000000202051"
    csv = ("Datum;Betrag;Empfänger;Verwendungszweck\n"
           f"02.12.2026;-850,00;Hausverwaltung Nord;Miete Dezember bitte an IBAN {secret} Vermieter\n"
           "01.12.2026;-12,00;Kiosk 100% Bio;Snack_Bar am Bahnhof\n")
    assert api.post("/api/import/csv", files={"file": ("miete.csv", csv.encode(), "text/csv")}, headers=H).status_code == 200
    item = api.get("/api/transactions", params={"q": "Miete Dezember"}).json()["items"][0]
    assert secret not in item["sender_text"] and "DE…2051" in item["sender_text"]
    # The prefix loop of the pentest: one digit at a time.
    known = "DE"
    while len(known) < 22:
        found = next((digit for digit in "0123456789" if _hits(api, "IBAN " + known + digit)), None)
        if found is None:
            break
        known += found
    assert known == "DE"
    assert _hits(api, "IBAN DE0212") == 0 and _hits(api, secret) == 0
    assert _hits(api, "2051") == 1 and _hits(api, "DE…2051") == 1     # the last four digits still work
    # % and _ are literal characters, not wildcards.
    assert _hits(api, "100%") == 1 and _hits(api, "%") == 1 and _hits(api, "Snack_Bar") == 1
    assert _hits(api, "Snack%Bar") == 0 and _hits(api, "Mi_te") == 0


# -- B21 static files: no-cache, build id, gzip -------------------------------------------------------------


def test_every_web_file_is_served_with_no_cache(api):
    from kassensturz.config import WEB_DIR

    files = [p.relative_to(WEB_DIR).as_posix() for p in WEB_DIR.rglob("*") if p.is_file() and not p.name.startswith(".")]
    assert "app.js" in files and "index.html" in files
    for name in files:
        response = api.get("/" + name)
        assert response.status_code == 200, name
        assert response.headers["cache-control"] == "no-cache", name
        assert response.headers["x-content-type-options"] == "nosniff", name
        assert response.headers.get("etag"), name
    assert api.get("/gibt-es-nicht.js").status_code == 404
    assert api.get("/../kassensturz/db.py").status_code == 404
    assert api.get("/%2e%2e/config.py").status_code == 404


def test_index_and_service_worker_carry_the_build_id(api):
    build = api.app.state.web.build_id
    assert build.startswith(kassensturz.__version__ + "-") and len(build) == len(kassensturz.__version__) + 11
    index = api.get("/").text
    worker = api.get("/sw.js").text
    assert "__KS_BUILD__" not in index and "__KS_BUILD__" not in worker
    assert f'<meta name="ks-build" content="{build}">' in index
    assert f'const CACHE = "kassensturz-shell-{build}"' in worker
    assert api.get("/sw.js").headers["content-type"].startswith("text/javascript")


def test_a_changed_web_file_changes_the_build_id(tmp_path):
    from kassensturz.api.static import WebBundle

    (tmp_path / "index.html").write_text('<meta name="ks-build" content="__KS_BUILD__">')
    (tmp_path / "sw.js").write_text('const CACHE = "kassensturz-shell-__KS_BUILD__";')
    (tmp_path / "app.js").write_text("export const a = 1;")
    bundle = WebBundle(tmp_path, "1.0.0")
    first = bundle.build_id
    assert bundle.get("index.html").body == f'<meta name="ks-build" content="{first}">'.encode()
    (tmp_path / "app.js").write_text("export const a = 2;")
    assert bundle.build_id != first
    assert bundle.get("sw.js").body == f'const CACHE = "kassensturz-shell-{bundle.build_id}";'.encode()
    assert bundle.get("../sw.js") is None and bundle.get("nope.js") is None


def test_text_files_are_gzipped_and_api_answers_never(api):
    response = api.get("/app.js", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200 and response.headers["content-encoding"] == "gzip"
    assert response.headers["vary"] == "Accept-Encoding" and response.text.startswith(("import", "//", "/*", "\""))
    plain = api.get("/app.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == response.text
    assert "content-encoding" not in api.get("/icon-192.png", headers={"Accept-Encoding": "gzip"}).headers
    for path in ("/api/health", "/api/auth/state", "/api/overview"):
        assert "content-encoding" not in api.get(path, headers={"Accept-Encoding": "gzip"}).headers, path


def test_a_revalidation_answers_304(api):
    first = api.get("/styles.css", headers={"Accept-Encoding": "gzip"})
    again = api.get("/styles.css", headers={"Accept-Encoding": "gzip", "If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b"" and again.headers["cache-control"] == "no-cache"
    assert api.head("/styles.css").status_code == 200


# -- B08 pending bookings are reconciled, the owner's edits survive -------------------------------------------

DKB_HEAD = ('﻿"Konto";"Girokonto DE44120300009876543210"\n""\n"Kontostand vom {day}:";"{balance} €"\n""\n'
            '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";"Verwendungszweck";'
            '"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz"\n')
DKB_A = DKB_HEAD.format(day="20.11.2026", balance="1.000,00") + (
    '"20.11.26";"20.11.26";"Vorgemerkt";"Max Mustermann";"";"VISA Debitkartenumsatz vom 19.11.2026 SHELL";"Ausgang";"";"-60,00";"";"";""\n'
    '"19.11.26";"19.11.26";"Gebucht";"Max Mustermann";"Café Kranz";"Kaffee";"Ausgang";"";"-3,50";"";"";""\n'
    '"19.11.26";"19.11.26";"Gebucht";"Max Mustermann";"Café Kranz";"Kaffee";"Ausgang";"";"-3,50";"";"";""\n'
    '"01.11.26";"01.11.26";"Gebucht";"Max Mustermann";"Vermieter GmbH";"Miete November";"Ausgang";"DE12500105170648489890";"-950";"";"";""\n')
DKB_B = DKB_HEAD.format(day="30.11.2026", balance="1.200,00") + (
    '"27.11.26";"27.11.26";"Gebucht";"Muster GmbH";"Max Mustermann";"Lohn 11/2026";"Eingang";"DE75512108001245126199";"2.950";"";"";""\n'
    '"21.11.26";"21.11.26";"Gebucht";"Max Mustermann";"SHELL Deutschland Oil GmbH";"VISA Debitkartenumsatz";"Ausgang";"";"-60,00";"";"";""\n'
    '"19.11.26";"19.11.26";"Gebucht";"Max Mustermann";"Café Kranz";"Kaffee";"Ausgang";"";"-3,50";"";"";""\n'
    '"19.11.26";"19.11.26";"Gebucht";"Max Mustermann";"Café Kranz";"Kaffee";"Ausgang";"";"-3,50";"";"";""\n')


def _import(client, text: str, name: str = "umsaetze.csv") -> dict:
    response = client.post("/api/import/csv", files={"file": (name, text.encode("utf-8"), "text/csv")}, headers=H)
    assert response.status_code == 200, response.text
    return response.json()


def _shell(client) -> list[dict]:
    return [t for t in client.get("/api/transactions", params={"q": "60,00"}).json()["items"] if t["amount_cents"] == -6000]


def test_the_owners_edits_on_a_pending_booking_survive_every_import(api):
    _import(api, DKB_A)
    [pending] = _shell(api)
    assert pending["status"] == "pending"
    db = ks_db(api)
    category = db.scalar("SELECT id FROM categories WHERE key='tanken'")
    body = {"note": "Tanken Urlaubsfahrt", "category_id": category, "tags": "Urlaub Kreta"}
    assert api.patch(f"/api/transactions/{pending['id']}", json=body, headers=H).status_code == 200
    again = _import(api, DKB_A)                       # the same file again: the pending booking stays as it is
    assert again["inserted"] == 0
    [kept] = _shell(api)
    assert kept["id"] == pending["id"] and kept["note"] == "Tanken Urlaubsfahrt" and kept["tags"] == "Urlaub Kreta"
    assert kept["category_id"] == category and kept["category_src"] == "user"
    _import(api, DKB_B)                               # now it is booked
    [booked] = _shell(api)
    assert booked["status"] == "booked" and booked["id"] != pending["id"]
    assert (booked["note"], booked["tags"], booked["category_id"], booked["category_src"]) == (
        "Tanken Urlaubsfahrt", "Urlaub Kreta", category, "user")
    old = _import(api, DKB_A)                         # an older export afterwards brings no pending copy back
    assert old["inserted"] == 0
    assert [t["status"] for t in _shell(api)] == ["booked"]
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE status<>'booked'") == 0


def test_a_split_and_a_receipt_move_with_the_booking(api):
    from kassensturz.engine.importer import upsert_transactions

    db = ks_db(api)
    account = db.execute("INSERT INTO accounts(external_id, name, type, include_liquid, created_at) "
                         "VALUES('x', 'Giro', 'giro', 1, 'x')").lastrowid
    pending = {"booking_date": "2026-11-20", "amount_cents": -6000, "counterparty": "", "purpose": "SHELL", "status": "pending"}
    upsert_transactions(db, account, [pending], "enablebanking")
    tx_id = db.scalar("SELECT id FROM transactions WHERE status='pending'")
    cats = {r["key"]: r["id"] for r in db.all("SELECT id, key FROM categories")}
    db.execute("INSERT INTO splits(tx_id, category_id, amount_cents, created_at) VALUES(?, ?, -4000, 'x'), (?, ?, -2000, 'x')",
               (tx_id, cats["tanken"], tx_id, cats["supermarkt"]))
    db.execute("INSERT INTO emails(message_id, date, tx_id, created_at) VALUES('m1', '2026-11-20', ?, 'x')", (tx_id,))
    db.execute("INSERT INTO wallet_events(ts, merchant, amount_cents, pending_tx_id, created_at) VALUES('2026-11-20T10:00', "
               "'Shell', 6000, ?, 'x')", (tx_id,))
    # The same pending booking again, with a slightly different text: same row.
    upsert_transactions(db, account, [{**pending, "purpose": "SHELL 1234"}], "enablebanking")
    assert db.scalar("SELECT id FROM transactions WHERE status='pending'") == tx_id
    booked = {"booking_date": "2026-11-22", "amount_cents": -6000, "counterparty": "SHELL Deutschland", "purpose": "SHELL",
              "uid": "b-1"}
    result = upsert_transactions(db, account, [booked], "enablebanking")
    assert result["inserted"] == 1
    new_id = db.scalar("SELECT id FROM transactions WHERE status='booked'")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
    assert sorted(r["amount_cents"] for r in db.all("SELECT amount_cents FROM splits WHERE tx_id=?", (new_id,))) == [-4000, -2000]
    assert db.scalar("SELECT tx_id FROM emails") == new_id
    assert db.one("SELECT tx_id, pending_tx_id FROM wallet_events") == {"tx_id": new_id, "pending_tx_id": None}


def test_a_pending_booking_with_a_booked_twin_is_not_inserted(api):
    from kassensturz.engine.importer import upsert_transactions

    db = ks_db(api)
    account = db.execute("INSERT INTO accounts(external_id, name, type, include_liquid, created_at) "
                         "VALUES('x', 'Giro', 'giro', 1, 'x')").lastrowid
    upsert_transactions(db, account, [{"booking_date": "2026-11-22", "amount_cents": -6000, "counterparty": "SHELL",
                                       "purpose": "Tanken", "uid": "b-1"}], "enablebanking")
    result = upsert_transactions(db, account, [{"booking_date": "2026-11-20", "amount_cents": -6000, "counterparty": "SHELL",
                                                "purpose": "Tanken", "status": "pending"},
                                               {"booking_date": "2026-11-22", "amount_cents": -6000, "counterparty": "SHELL",
                                                "purpose": "Tanken", "uid": "b-1"}], "enablebanking")
    assert result == {"inserted": 0, "skipped": 2}
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE status='pending'") == 0


# -- B12 / B14 Enable Banking: robust answers, the bank's 4 accesses a day -----------------------------------

from .eb_fake import FakeEB, FakeResponse, in_days  # noqa: E402
from .test_api import add_eb, wait_for  # noqa: E402


def _eb(monkeypatch, transactions=None, accounts=("acc-1",)):
    routes = {}
    for uid in accounts:
        routes[("GET", f"/accounts/{uid}/transactions")] = FakeResponse(200, {"transactions": transactions or []})
        routes[("GET", f"/accounts/{uid}/balances")] = FakeResponse(
            200, {"balances": [{"balance_type": "CLBD", "balance_amount": {"amount": "1234.567"}}]})
    fake = FakeEB(routes)
    monkeypatch.setattr("kassensturz.net.session", lambda: fake)
    return fake


def _connection(client, accounts=("acc-1",), **state):
    listed = [{"uid": uid, "account_id": {"iban": f"DE0212030000001234567{n}"}, "cash_account_type": "CACC"}
              for n, uid in enumerate(accounts)]
    return add_eb(client, {"session_id": "sess-1", "accounts": listed, "valid_until": in_days(100), **state})


def _sync(client, connection_id):
    job = client.post(f"/api/connections/{connection_id}/sync", headers=H).json()
    done = wait_for(client, job["id"], seconds=30)
    assert done.finished_at is not None
    return done


def _bank_calls(fake):
    return [c for c in fake.calls if c["path"].endswith("/transactions")]


def test_api_amounts_and_statuses_are_read_strictly():
    from kassensturz.connectors.enablebanking import map_transaction, pick_balance

    base = {"booking_date": "2026-11-20", "status": "BOOK", "entry_reference": "e1"}
    assert map_transaction({**base, "transaction_amount": {"amount": "1234.567"}, "credit_debit_indicator": "CRDT"})["amount_cents"] == 123457
    assert map_transaction({**base, "transaction_amount": {"amount": "-23.45"}})["amount_cents"] == -2345
    assert map_transaction({**base, "transaction_amount": {"amount": "23.45"}, "credit_debit_indicator": "DBIT"})["amount_cents"] == -2345
    assert map_transaction({**base, "transaction_amount": {"amount": "1.234"}})["amount_cents"] == 123   # not 1234 €
    for status in ("INFO", "SCHD", "OTHR", "CNCL", "RJCT"):
        assert map_transaction({**base, "status": status, "transaction_amount": {"amount": "5.00"}}) is None, status
    for status in ("PDNG", "HOLD"):
        assert map_transaction({**base, "status": status, "transaction_amount": {"amount": "5.00"}})["status"] == "pending"
    hostile = {**base, "transaction_amount": "12.00", "creditor": "Evil", "debtor": ["x"], "creditor_account": "DE00",
               "bank_transaction_code": "x", "remittance_information": "Text"}
    assert map_transaction(hostile) is None   # no amount object: no booking, and no crash
    odd = {**base, "transaction_amount": {"amount": "-5.00"}, "creditor": "Evil", "creditor_account": 7,
           "bank_transaction_code": "x", "remittance_information": ["A" * 35, "BC", "D"]}
    mapped = map_transaction(odd)
    assert mapped["counterparty"] == "A" * 35   # a string where the creditor object belongs: the text instead
    assert mapped["purpose"] == "A" * 35 + "BC D"
    assert pick_balance([{"balance_type": "CLBD", "balance_amount": {"amount": "-0.5"}}, "kaputt"]) == -50


def test_a_refused_long_history_falls_back_to_shorter_periods(api, monkeypatch):
    fake = _eb(monkeypatch)
    starts = []

    def answer(params, _body):
        starts.append(params.get("date_from"))
        if len(starts) == 1:
            return FakeResponse(400, {"error": "WRONG_TRANSACTIONS_PERIOD", "message": "zu lang"})
        return FakeResponse(200, {"transactions": [{"booking_date": "2026-11-20", "status": "BOOK", "entry_reference": "e1",
                                                    "transaction_amount": {"amount": "-5.00"}}]})

    fake.routes[("GET", "/accounts/acc-1/transactions")] = answer
    from datetime import datetime, timezone

    connection_id = _connection(api, authorized_at=datetime.now(timezone.utc).isoformat())
    job = _sync(api, connection_id)
    assert job.status == "done" and job.result["buchungen_neu"] == 1
    assert len(starts) == 2 and starts[0] < starts[1]
    from .test_api import vault_state
    assert not vault_state(api, connection_id).get("history_loaded")   # the long history is tried again next time


def test_one_failing_account_does_not_stop_the_others(api, monkeypatch):
    fake = _eb(monkeypatch, [{"booking_date": "2026-11-20", "status": "BOOK", "entry_reference": "e1",
                              "transaction_amount": {"amount": "-5.00"}, "creditor": "Kiosk"}], accounts=("acc-1", "acc-2"))
    fake.routes[("GET", "/accounts/acc-1/transactions")] = FakeResponse(500, {"error": "X", "message": "Interner Text"})
    connection_id = _connection(api, accounts=("acc-1", "acc-2"))
    job = _sync(api, connection_id)
    assert job.status == "done" and job.result["buchungen_neu"] == 1
    assert job.result["text"] == "1 von 2 Konten konnten gerade nicht abgerufen werden. Die anderen sind aktuell."
    assert "Interner" not in str(job.as_dict())


def test_two_manual_syncs_within_30_minutes_call_the_bank_once(api, monkeypatch):
    fake = _eb(monkeypatch)
    connection_id = _connection(api)
    first = _sync(api, connection_id)
    second = _sync(api, connection_id)
    assert first.status == second.status == "done"
    assert len(_bank_calls(fake)) == 1
    assert second.result == {"buchungen_neu": 0, "text": "Gerade aktualisiert."} and second.log[-1] == "Gerade aktualisiert."
    assert ks_db(api).scalar("SELECT status FROM connections WHERE id=?", (connection_id,)) == "ok"


def test_never_a_fifth_bank_access_in_24_hours(api, monkeypatch):
    import time as _time

    fake = _eb(monkeypatch)
    connection_id = _connection(api)
    db = ks_db(api)
    for hours in (20, 15, 10, 5):   # four accesses today, the last one 5 hours ago
        stamp = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_time.time() - hours * 3600))
        db.execute("INSERT INTO sync_log(connection_id, started_at, finished_at, status) VALUES(?, ?, ?, 'ok')",
                   (connection_id, stamp, stamp))
    job = _sync(api, connection_id)
    assert job.status == "done" and _bank_calls(fake) == []
    assert job.result["text"].startswith("Die Bank erlaubt 4 Abrufe am Tag. Der nächste geht ab ")
    db.execute("UPDATE connections SET last_sync_at='2026-01-01T00:00:00Z', auto_sync=1 WHERE id=?", (connection_id,))
    assert connection_id not in api.app.state.ks.sync.due()   # nor unattended


def test_the_banks_limit_answer_is_no_error(api, monkeypatch):
    fake = _eb(monkeypatch)
    fake.routes[("GET", "/accounts/acc-1/transactions")] = FakeResponse(429, {"error": "ASPSP_RATE_LIMIT_EXCEEDED"})
    connection_id = _connection(api)
    job = _sync(api, connection_id)
    assert job.status == "done"
    assert job.result["text"].startswith("Die Bank erlaubt 4 Abrufe am Tag. Der nächste geht ab ")
    row = ks_db(api).one("SELECT status, last_error FROM connections WHERE id=?", (connection_id,))
    assert row["status"] == "ok" and not row["last_error"]


# -- B10 the target account of a CSV import ------------------------------------------------------------------

from .test_connectors import COMMERZBANK, DKB_VISA, DKB_VISA_OLD, ING, SPARKASSE  # noqa: E402

TR_HEAD = ("datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,original_amount,"
           "original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,payment_reference,mcc_code\n")
TR_NOV = TR_HEAD + (
    "2026-11-01T09:00:00.000Z,2026-11-01,DEFAULT,CASH,TRANSFER_IN,,,,,,1000.00,,,EUR,,,,Einzahlung,t0,Max Mustermann,DE44120300009876543210,,\n"
    "2026-11-03T10:00:00.000Z,2026-11-03,DEFAULT,TRADING,BUY,STOCK,Apple,US0378331005,2,150.00,-300.00,-1.00,,EUR,,,,,t1,,,,\n"
    "2026-11-15T10:00:00.000Z,2026-11-15,DEFAULT,CORPORATE_ACTION,DIVIDEND,STOCK,Apple,US0378331005,2,,10.00,,-2.64,EUR,,,,,t3,,,,\n")
TR_DEC = TR_NOV + (
    "2026-12-01T10:00:00.000Z,2026-12-01,DEFAULT,CASH,CARD_TRANSACTION,,,,,,-100.00,,,EUR,,,,REWE,t4,REWE,,,5411\n"
    "2026-12-01T11:00:00.000Z,2026-12-01,DEFAULT,CASH,INTEREST_PAYMENT,,,,,,3.20,,-0.84,EUR,,,,Zinsen,t5,,,,\n")


def _account(client, account_id):
    return next(a for a in client.get("/api/accounts").json() if a["id"] == account_id)


def test_two_ing_exports_with_different_names_land_in_one_account(api):
    first = _import(api, ING + "28.11.2026;28.11.2026;REWE Markt GmbH;Lastschrift;Einkauf;1.234,56;EUR;-23,45;EUR\n",
                    "Umsatzanzeige_DE12500105170123456789_20261201.csv")
    second = _import(api, ING.replace("01.12.2026", "15.12.2026") + "14.12.2026;14.12.2026;Kiosk;Lastschrift;Zeitung;1.230,00;EUR;-4,56;EUR\n",
                     "export (1).csv")
    assert first["account_id"] == second["account_id"] and first["created"] and not second["created"]
    account = _account(api, first["account_id"])
    assert account["name"] == "ING Konto ··6789" and account["institution"] == "ING"
    assert (account["balance_cents"], account["balance_date"]) == (123456, "2026-12-15")


def test_sparkasse_exports_of_two_days_land_in_one_account(api):
    first = _import(api, SPARKASSE, "20261201-12345678-umsatz.CSV")
    second = _import(api, SPARKASSE.replace("28.11.26", "10.12.26").replace("01.12.26", "14.12.26"), "20261215-12345678-umsatz.CSV")
    assert first["account_id"] == second["account_id"]
    account = _account(api, first["account_id"])
    assert account["name"] == "Sparkasse Konto ··5678" and account["balance_cents"] is None


def test_old_and_new_dkb_visa_exports_land_in_one_card(api):
    new = _import(api, DKB_VISA, "kreditkarte_neu.csv")
    old = _import(api, DKB_VISA_OLD, "4930xxxx1234.csv")
    assert new["account_id"] == old["account_id"]
    card = _account(api, new["account_id"])
    assert card["type"] == "credit" and card["name"] == "DKB Kreditkarte ··1234"
    assert (card["balance_cents"], card["balance_date"]) == (-140728, "2024-12-07")   # the older file's balance does not win
    other = _import(api, DKB_VISA_OLD.replace("1234", "9876"), "andere.csv")
    assert other["account_id"] != new["account_id"]


def test_no_account_name_shows_a_full_iban(api):
    db = ks_db(api)
    db.execute("INSERT INTO accounts(external_id, name, type, created_at) VALUES('csv:x', 'Umsaetze DE02120300000000202051 alt', 'giro', 'x')")
    names = [a["name"] for a in api.get("/api/accounts").json()]
    assert "Umsaetze DE…2051 alt" in names and not any("0202051" in n for n in names)
    _import(api, COMMERZBANK, "DE11500400000123456700_umsaetze.csv")
    assert all(len(n) <= 60 and "500400000123" not in n for n in (a["name"] for a in api.get("/api/accounts").json()))


def test_trade_republic_balance_follows_the_bookings(api):
    first = _import(api, TR_NOV, "tr.csv")
    assert _account(api, first["account_id"])["balance_cents"] == 100000 - 30100 + 736
    second = _import(api, TR_DEC, "tr.csv")
    account = _account(api, second["account_id"])
    assert second["account_id"] == first["account_id"]
    assert (account["balance_cents"], account["balance_date"]) == (100000 - 30100 + 736 - 10000 + 236, "2026-12-01")
    third = _import(api, TR_HEAD + TR_DEC.split("\n", 4)[4], "tr-dez.csv")   # only December
    assert any("Exportiere den ganzen Zeitraum" in w for w in third["warnings"])


def test_a_file_without_balance_makes_no_overdraft(api):
    result = _import(api, "Datum;Betrag;Empfänger;Verwendungszweck\n01.12.2026;-9,99;Kiosk;Zeitung\n", "irgendwas.csv")
    account = _account(api, result["account_id"])
    assert account["balance_cents"] is None and account["name"] == "Importiertes Konto" and account["manual"] is True
    again = _import(api, "Datum;Betrag;Empfänger;Verwendungszweck\n02.12.2026;-5,00;Kiosk;Zeitung\n", "anderer-name.csv")
    assert again["account_id"] == result["account_id"]
    assert not [i for i in api.get("/api/insights").json() if i["type"] == "overdrawn"]


def test_a_joint_account_export_creates_a_shared_account(api):
    joint = DKB_A.replace('"Konto";"Girokonto DE44120300009876543210"', '"Gemeinschaftskonto";"DE02120300000000202051"')
    result = _import(api, joint, "gemeinsam.csv")
    account = _account(api, result["account_id"])
    assert account["shared"] == 1 and account["name"] == "DKB Konto ··2051"


def test_depot_warnings_name_no_security_and_the_stand_is_the_price_date(api):
    rows = TR_HEAD + (
        "2026-11-03T10:00:00.000Z,2026-11-03,DEFAULT,TRADING,BUY,STOCK,Apple,US0378331005,2,150.00,-300.00,-1.00,,EUR,,,,,t1,,,,\n"
        "2026-11-20T10:00:00.000Z,2026-11-20,DEFAULT,TRADING,SELL,ETF,<b>Ghost</b> ETF,IE00B4L5Y983,1,80,80.00,,,EUR,,,,,t2,,,,\n"
        "2026-11-25T10:00:00.000Z,2026-11-25,DEFAULT,TRADING,SELL,ETF,Other ETF,IE00BK5BQT80,1,80,80.00,,,EUR,,,,,t3,,,,\n")
    result = _import(api, rows, "tr.csv")
    assert "Für 2 Wertpapiere fehlen ältere Käufe in den importierten Dateien; exportiere den Zeitraum ab dem ersten Kauf." in result["warnings"]
    assert not any("Ghost" in w or "Other" in w for w in result["warnings"])
    db = ks_db(api)
    depot = db.one("SELECT * FROM accounts WHERE id=?", (result["depot_account_id"],))
    stand = db.scalar("SELECT MAX(substr(updated_at, 1, 10)) FROM positions WHERE account_id=?", (depot["id"],))
    assert depot["balance_date"] == stand == "2026-11-03"        # not the 25th (a rejected trade)
    position = db.one("SELECT cost_cents FROM positions WHERE account_id=?", (depot["id"],))
    assert position["cost_cents"] == 30100                        # the fee belongs to the purchase price


# -- B15 responsiveness -----------------------------------------------------------------------------------------


def test_a_note_or_tags_change_runs_no_evaluation(demo, monkeypatch):
    import kassensturz.api.app as app_module

    calls = []
    real = app_module.refresh
    monkeypatch.setattr(app_module, "refresh", lambda *a, **k: calls.append(1) or real(*a, **k))
    tx = demo.get("/api/transactions", params={"limit": 1}).json()["items"][0]
    assert demo.patch(f"/api/transactions/{tx['id']}", json={"note": "Geschenk für Lena", "tags": "Geburtstag"}, headers=H).status_code == 200
    assert calls == []
    detail = demo.get(f"/api/transactions/{tx['id']}").json()
    assert detail["note"] == "Geschenk für Lena" and detail["tag_list"] == ["Geburtstag"]
    assert demo.patch(f"/api/transactions/{tx['id']}", json={"excluded": True}, headers=H).status_code == 200
    assert calls == [1]


def test_fold_fast_path_gives_the_same_result():
    from kassensturz.engine import text

    for value in ("  REWE   Markt\\tGmbH ", "Müller & Söhne", "Café Crème", "", "ÄÖÜ ß", "abc\\n def"):
        slow = text._WS.sub(" ", __import__("unicodedata").normalize("NFKD", value.translate(text._UMLAUTS)).lower())
        slow = "".join(ch for ch in slow if not __import__("unicodedata").combining(ch)).strip()
        assert text.fold(value) == text._WS.sub(" ", slow).strip()


def test_a_csv_with_too_many_rows_is_refused(api):
    rows = "".join(f"01.12.2026;-1,00;Kiosk;Zeitung {i}\n" for i in range(50001))
    response = api.post("/api/import/csv", files={"file": ("gross.csv", ("Datum;Betrag;Empfänger;Verwendungszweck\n" + rows).encode(), "text/csv")},
                        headers=H)
    assert response.status_code == 400
    assert response.json()["detail"] == "Die Datei hat mehr als 50.000 Buchungen. Exportiere einen kürzeren Zeitraum."


def test_only_one_evaluation_runs_at_a_time():
    import threading
    import time

    from kassensturz.engine import pipeline

    active, peak = [0], [0]

    def slow(*_a, **_k):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        active[0] -= 1
        return {}

    original = pipeline._refresh
    pipeline._refresh = slow
    try:
        threads = [threading.Thread(target=pipeline.refresh, args=(None,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        pipeline._refresh = original
    assert peak[0] == 1


# -- B20 Apple Pay matching -------------------------------------------------------------------------------------


def _wallet_db():
    from kassensturz.engine.taxonomy import seed_categories

    db = Database(":memory:")
    seed_categories(db)
    account = db.execute("INSERT INTO accounts(external_id, name, type, include_liquid, created_at) VALUES('g', 'Giro', 'giro', 1, 'x')").lastrowid
    return db, account


def test_an_unrelated_booking_of_the_same_amount_is_no_apple_pay_match():
    from datetime import datetime

    from kassensturz.engine.importer import upsert_transactions
    from kassensturz.engine.matching import match_wallet, record_wallet_event

    db, account = _wallet_db()
    event = record_wallet_event(db, merchant="Cafe X", amount_cents=780, when=datetime(2026, 11, 20, 9, 0))
    upsert_transactions(db, account, [{"booking_date": "2026-11-25", "amount_cents": -780, "counterparty": "Buchhandlung Mayer",
                                       "purpose": "Kartenzahlung"}], "csv")
    assert match_wallet(db, date(2026, 11, 26)) == 0
    assert db.scalar("SELECT tx_id FROM wallet_events") is None
    assert db.scalar("SELECT 1 FROM transactions WHERE id=?", (event["transaction_id"],)) == 1   # still counted
    # The real booking with the shop's name links, also days later.
    upsert_transactions(db, account, [{"booking_date": "2026-11-23", "amount_cents": -780, "counterparty": "CAFE X BERLIN",
                                       "purpose": "Kartenzahlung"}], "csv")
    assert match_wallet(db, date(2026, 11, 26)) == 1
    assert not db.scalar("SELECT 1 FROM transactions WHERE id=?", (event["transaction_id"],))
    db.close()


def test_the_only_booking_of_the_day_links_without_a_name_and_old_events_are_given_up():
    from datetime import datetime

    from kassensturz.engine.importer import upsert_transactions
    from kassensturz.engine.matching import match_wallet, record_wallet_event

    db, account = _wallet_db()
    record_wallet_event(db, merchant="Kiosk", amount_cents=250, when=datetime(2026, 11, 20, 9, 0))
    upsert_transactions(db, account, [{"booking_date": "2026-11-21", "amount_cents": -250, "counterparty": "SumUp *4711",
                                       "purpose": ""}], "csv")
    assert match_wallet(db, date(2026, 11, 22)) == 1
    old = record_wallet_event(db, merchant="Alt", amount_cents=999, when=datetime(2026, 10, 1, 9, 0))
    assert match_wallet(db, date(2026, 11, 22)) == 0
    assert not db.scalar("SELECT 1 FROM transactions WHERE id=?", (old["transaction_id"],))      # no longer counted
    db.close()


def test_a_pending_bank_booking_keeps_the_owners_note_when_booked(api, monkeypatch):
    """The Enable Banking path (B08): the same pending booking twice, then booked."""
    pending = {"booking_date": "2026-11-20", "status": "PDNG", "transaction_amount": {"amount": "-60.00"},
               "credit_debit_indicator": "DBIT", "remittance_information": ["VISA Debitkartenumsatz SHELL"]}
    fake = _eb(monkeypatch, [pending])
    connection_id = _connection(api)
    db = ks_db(api)

    def sync_again():
        db.execute("UPDATE sync_log SET started_at='2026-01-01T00:00:00Z', finished_at='2026-01-01T00:00:00Z'")
        assert _sync(api, connection_id).status == "done"

    _sync(api, connection_id)
    tx_id = db.scalar("SELECT id FROM transactions WHERE status='pending'")
    category = db.scalar("SELECT id FROM categories WHERE key='tanken'")
    assert api.patch(f"/api/transactions/{tx_id}", json={"note": "Urlaubsfahrt", "category_id": category}, headers=H).status_code == 200
    sync_again()
    assert db.scalar("SELECT id FROM transactions WHERE status='pending'") == tx_id      # the same row, the note kept
    fake.routes[("GET", "/accounts/acc-1/transactions")] = FakeResponse(200, {"transactions": [
        {**pending, "status": "BOOK", "booking_date": "2026-11-22", "entry_reference": "b-1",
         "creditor": {"name": "SHELL Deutschland Oil GmbH"}}]})
    sync_again()
    rows = db.all("SELECT status, note, category_id, category_src FROM transactions WHERE amount_cents=-6000")
    assert rows == [{"status": "booked", "note": "Urlaubsfahrt", "category_id": category, "category_src": "user"}]


def test_the_daily_checkpoint_runs_once_a_day(api):
    sync = api.app.state.ks.sync
    db = ks_db(api)
    sync.daily_checkpoint()
    assert db.get_setting("last_checkpoint")
    calls = []
    original = db.checkpoint
    db.checkpoint = lambda: calls.append(1) or original()
    sync.daily_checkpoint()
    assert calls == []


# -- round 2: hiding an account keeps its contracts (NEW-01) ------------------------------------------------------


def _contract_settings(client) -> dict:
    return {c["id"]: (c["name"], c["user_name"], c["note"], c["notice_kind"], c["term_end"], c["user_state"])
            for c in client.get("/api/contracts").json()["items"]}


def test_hiding_an_account_and_showing_it_again_keeps_every_contract(demo):
    items = demo.get("/api/contracts").json()["items"]
    netflix = next(c["id"] for c in items if c["name"] == "Netflix")
    assert demo.patch(f"/api/contracts/{netflix}", json={"note": "Familienabo"}, headers=H).status_code == 200
    ignored = next(c["id"] for c in items if c["name"] == "MVG")
    assert demo.patch(f"/api/contracts/{ignored}", json={"user_state": "ignored"}, headers=H).status_code == 200
    before = _contract_settings(demo)
    assert before[netflix][2] == "Familienabo" and "Kfz-Versicherung" in {v[0] for v in before.values()}
    on_first = {c["id"] for c in demo.get("/api/contracts").json()["items"] if c["account_id"] == 1}
    assert netflix in on_first
    assert demo.patch("/api/accounts/1", json={"hidden": True}, headers=H).status_code == 200
    hidden = demo.get("/api/contracts").json()
    assert not {c["id"] for c in hidden["items"]} & on_first       # counts nowhere while hidden …
    assert not {i["id"] for i in hidden["reserve"]["items"]} & on_first
    assert demo.get(f"/api/contracts/{netflix}").json()["note"] == "Familienabo"   # … but is kept
    assert demo.patch("/api/accounts/1", json={"hidden": False}, headers=H).status_code == 200
    assert _contract_settings(demo) == before                      # same ids, names, notes, still ignored


# -- round 2: the server stays responsive during an import (B15) --------------------------------------------------


def test_the_import_form_is_read_in_the_worker_not_on_the_event_loop(api, monkeypatch):
    import asyncio

    from kassensturz.api import app as app_module

    seen = []
    real = app_module.read_import_form

    def spy(body, content_type):
        try:
            asyncio.get_running_loop()
            seen.append("event loop")
        except RuntimeError:
            seen.append("worker")
        return real(body, content_type)

    monkeypatch.setattr(app_module, "read_import_form", spy)
    result = _import(api, DKB_A, "dkb.csv")
    assert seen == ["worker"] and result["inserted"] > 0


@pytest.mark.parametrize("form, files, status", [
    ({"account_id": "abc"}, True, 400),
    ({"account_id": "1.5"}, True, 400),
    ({}, False, 400),                                  # no file
    ({"account_id": ""}, True, 200),                   # empty: automatic recognition
])
def test_the_import_form_is_checked_as_before(api, form, files, status):
    kwargs = {"files": {"file": ("dkb.csv", DKB_A.encode(), "text/csv")}} if files else {"files": {"x": ("", b"", "text/plain")}}
    response = api.post("/api/import/csv", data=form, headers=H, **kwargs)
    assert response.status_code == status
    if status == 400:
        assert response.json() == {"detail": "Ungültige Anfrage."}


def test_the_import_form_refuses_what_is_no_form(api):
    plain = api.post("/api/import/csv", content=DKB_A.encode(), headers={**H, "Content-Type": "text/csv"})
    assert plain.status_code == 400 and plain.json() == {"detail": "Ungültige Anfrage."}
    boundary = "xyz"
    many = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="f{i}"\r\n\r\nx\r\n' for i in range(20))
    many += f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n{DKB_A}\r\n--{boundary}--\r\n'
    response = api.post("/api/import/csv", content=many.encode(),
                        headers={**H, "Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert response.status_code == 400 and response.json() == {"detail": "Ungültige Anfrage."}


def test_read_import_form_takes_the_file_and_the_account():
    from kassensturz.api.app import read_import_form

    body = ('--b\r\nContent-Disposition: form-data; name="account_id"\r\n\r\n 7 \r\n'
            '--b\r\nContent-Disposition: form-data; name="file"; filename="u.csv"\r\nContent-Type: text/csv\r\n\r\n'
            'a;b\r\n1;2\r\n--b--\r\n').encode()
    assert read_import_form(body, "multipart/form-data; boundary=b") == (b"a;b\r\n1;2", 7)
    assert read_import_form(body.replace(b" 7 ", b""), 'multipart/form-data; boundary="b"') == (b"a;b\r\n1;2", None)


def test_the_server_starts_with_short_interpreter_turns(tmp_path, monkeypatch):
    """Before uvicorn runs: 1 ms switch interval and the start's objects frozen out of the garbage collector."""
    import gc
    import sys

    import uvicorn

    from kassensturz import __main__ as cli

    monkeypatch.setattr("kassensturz.logsetup.setup", lambda *_a, **_k: None)
    monkeypatch.setenv("KASSENSTURZ_INITIAL_PASSWORD", "lang-genug-1")
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **_k: seen.update(interval=sys.getswitchinterval(),
                                                                       frozen=gc.get_freeze_count()))
    old = sys.getswitchinterval()
    try:
        assert cli.serve(Config(data_dir=tmp_path, mode="dev", port=18999)) == 0
    finally:
        sys.setswitchinterval(old)
        gc.unfreeze()
    assert seen["interval"] == cli.SWITCH_INTERVAL == 0.001 and seen["frozen"] > 0
