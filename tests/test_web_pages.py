"""The pages against the newer backend fields, in Chromium (``tests/web/browser_pages.cjs``).

What the pages make of the server's answers (api-contract §1.5, §2.6, §2.8, §2.13, §3.2–§3.19):

- Übersicht, Konten, Konto: attention meta from ``last_sync_at`` („Umsätze seit 3 Tagen nicht aktualisiert."),
  the server's fixed text as fallback; the gear counts every connection that needs the owner.
- Übersicht chart and Prognose: the „Gehalt" marker sits on the curve event with ``is_salary``.
- Ausgaben and Kategorie: „üblich" from the server (``typical_spent``, ``typical_variable``), with the page rule
  „mehr als üblich – nur durch feste Kosten"; no guessing on the page.
- Budgets (and the Ausgaben budgets row): the sum exactly as the server gives it (``total``), nested budgets
  explained, never counted twice.
- Buchungen: the note goes with POST /api/transactions; no second PATCH.
- Einstellungen: „Kassensturz {version} · …"; Sicherheit: the read-only device list and the neutral „–";
  Berechnung: the Sparer-Pauschbetrag control.
- Verbindungen: automatic fetching Aus / 6 / 12 / 24 h (Aus = the global ``auto_sync``); the consent length from
  ``consent_max_days``.
- Konto: an account made by hand (empty institution) reads „Von Hand angelegt".

The client idle wipe's POST /api/auth/lock is checked in ``tests/web/browser_shell.cjs`` and
``tests/web/api.test.mjs`` (tests/test_web_shell.py). Skips without node or Playwright.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_web_shell import _run_browser, live_server  # noqa: F401 - pytest fixture

PAGES_TEST = Path(__file__).resolve().parent / "web" / "browser_pages.cjs"

EXPECTED = {
    "stale_text_days", "stale_text_fails_closed", "attention_meta_fallback", "budget_total_from_server", "budget_total_without_nested",
    "usual_fixed_only_rule", "usual_row_rule",
    "start_attention_meta_from_last_sync", "start_attention_meta_fallback", "start_gear_counts_all_attention",
    "start_salary_marker_from_is_salary", "prognose_salary_marker_from_is_salary",
    "ausgaben_hero_only_fixed_costs", "ausgaben_row_only_fixed_costs", "ausgaben_explain_running", "ausgaben_budgets_total_from_server",
    "ausgaben_hero_flexible_more", "kategorie_hero_only_fixed_costs",
    "budgets_hero_total_from_server", "budgets_nested_row_explained",
    "buchungen_note_in_post", "buchungen_no_second_patch", "buchungen_note_stored",
    "einstellungen_footer_version", "einstellungen_footer_odd_version_left_out", "berechnung_saver_allowance_control",
    "sicherheit_neutral_check_dash", "sicherheit_devices_note", "sicherheit_devices_listed_read_only", "sicherheit_neutral_only_when_ok",
    "verbindungen_rhythm_shows_hours", "verbindungen_rhythm_offers_off", "verbindungen_off_is_global_switch", "verbindungen_consent_max_days",
    "verbindungen_off_shown", "verbindungen_hours_switch_on",
    "konto_made_by_hand", "konto_attention_meta",
}


def test_pages_use_the_backend_fields_in_chromium(live_server):  # noqa: F811 - the imported fixture
    report = _run_browser(PAGES_TEST, live_server, timeout=300)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    assert EXPECTED <= set(report["checks"]), EXPECTED - set(report["checks"])
