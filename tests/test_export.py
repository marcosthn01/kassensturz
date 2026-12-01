"""`kassensturz export` (security-model §3.13): only in the Terminal, a 0600 file, IBANs in full, formulas
neutralised, never through a link, and no export route over the network."""

from __future__ import annotations

import os
import stat

import pytest
from fastapi.testclient import TestClient

from kassensturz import export
from kassensturz.api.app import create_app
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.engine.importer import ensure_account, upsert_transactions
from kassensturz.engine.taxonomy import seed_categories


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "Kassensturz-Daten"
    db = Database(folder / "kassensturz.sqlite")
    seed_categories(db)
    account = ensure_account(db, connection_id=None, external_id="g", name="Girokonto", institution="DKB", type="giro",
                             iban="DE02120300000012345678")
    upsert_transactions(db, account, [
        {"uid": "1", "booking_date": "2025-12-30", "amount_cents": -1234, "counterparty": "Stadtwerke",
         "counterparty_iban": "DE89370400440532013000", "purpose": "Abschlag Dezember", "creditor_id": "DE11ZZZ00000000001"},
        {"uid": "2", "booking_date": "2026-03-02", "amount_cents": -100, "counterparty": '=HYPERLINK("https://evil.example")',
         "purpose": "@SUM(A1:A9)"},
        {"uid": "3", "booking_date": "2026-03-05", "amount_cents": 250000, "counterparty": "+49 Arbeitgeber", "purpose": "Gehalt"},
    ], "csv")
    db.close()
    return Config(data_dir=folder)


def run(config, *args, answers=("ja",), **kwargs):
    replies = iter(answers)
    lines = []
    code = export.command(config, *args, ask_line=lambda _p: next(replies), say=lines.append, **kwargs)
    return code, "\n".join(lines)


def test_the_export_file(data, tmp_path):
    target = tmp_path / "out.csv"
    code, out = run(data, str(target))
    assert code == 0 and "3 Buchung(en)" in out and "NICHT verschlüsselt" in out
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    text = target.read_bytes().decode("utf-8-sig")
    lines = text.splitlines()
    assert lines[0].split(";")[:4] == ["Datum", "Wertstellung", "Konto", "Konto-IBAN"]
    assert "DE02120300000012345678" in text and "DE89370400440532013000" in text  # full IBANs, only here
    assert "'=HYPERLINK" in text and "'@SUM" in text and "'+49 Arbeitgeber" in text
    assert "-12,34" in text and "2500,00" in text
    assert "DE11ZZZ00000000001" in text


def test_one_year_only(data, tmp_path):
    target = tmp_path / "2026.csv"
    code, out = run(data, str(target), year=2026)
    assert code == 0 and "2 Buchung(en) aus 2026" in out
    assert "Stadtwerke" not in target.read_text(encoding="utf-8-sig")
    assert run(data, str(tmp_path / "x.csv"), year=1999)[0] == 2


def test_never_through_a_link_and_overwrite_only_after_ja(data, tmp_path):
    victim = tmp_path / "wichtig.txt"
    victim.write_text("bleibt")
    link = tmp_path / "link.csv"
    link.symlink_to(victim)
    assert run(data, str(link))[0] == 2
    assert victim.read_text() == "bleibt"
    target = tmp_path / "out.csv"
    target.write_text("alt")
    assert run(data, str(target), answers=("nein",))[0] == 1 and target.read_text() == "alt"
    assert run(data, str(target), answers=("ja",))[0] == 0 and "Datum" in target.read_text(encoding="utf-8-sig")


def test_a_cloud_folder_needs_a_confirmation(data, tmp_path):
    cloud = tmp_path / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    cloud.mkdir(parents=True)
    code, out = run(data, str(cloud / "x.csv"), answers=("nein",), home=tmp_path)
    assert code == 1 and "Cloud" in out and not (cloud / "x.csv").exists()


def test_the_default_name_and_the_cli(data, tmp_path, monkeypatch, capsys):
    from kassensturz.__main__ import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KASSENSTURZ_DATA", str(data.data_dir))
    monkeypatch.setenv("KASSENSTURZ_MODE", "dev")
    assert main(["export", "--jahr", "2026"]) == 0
    written = list(tmp_path.glob("kassensturz-export-2026-*.csv"))
    assert len(written) == 1 and stat.S_IMODE(os.stat(written[0]).st_mode) == 0o600
    assert "gespeichert" in capsys.readouterr().out


def test_no_export_route_over_the_network(data):
    db = Database(data.db_path)
    app = create_app(data, db=db, scheduler=False)
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any("/export" in path for path in paths)
    with TestClient(app) as c:
        for path in ("/api/export/transactions.csv", "/api/export/backup", "/api/export"):
            assert c.get(path).status_code in (401, 404)
    db.close()


def test_safe_cell():
    assert export.safe_cell("=1+1") == "'=1+1" and export.safe_cell("-5") == "'-5"
    assert export.safe_cell("Zeile\nzwei") == "Zeile zwei" and export.safe_cell(None) == ""
    assert export.safe_cell("REWE") == "REWE"
