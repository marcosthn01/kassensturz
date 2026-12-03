"""The owner docs and the security model describe what is built (security-model §5 `readme-security`, §8).

- Every endpoint the security model names exists, except the ones it names as removed, which must stay gone.
- Every label the owner docs tell him to tap exists in the web app, and every Terminal text they quote exists
  in the code, so a renamed button or prompt turns this red instead of leaving a stale step.
- The README names every Terminal command meant for the owner and the five tabs of the app.
- Tailnet Lock is „dringend empfohlen“ with a stored decision, consistently across the docs.
"""

import re
import tempfile
from pathlib import Path

import pytest

from kassensturz.__main__ import build_parser

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
GUIDE = ROOT / "docs" / "mac-einrichtung.md"
MODEL = ROOT / "docs" / "security-model.md"
WEB = ROOT / "kassensturz" / "web"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(path: Path) -> str:
    """A doc with its line wraps undone, so a quoted text may span two lines of the Markdown source."""
    return re.sub(r"\s+", " ", _text(path))


def _web_source() -> str:
    return "\n".join(_text(p) for p in sorted(WEB.rglob("*.js")))


def _terminal_source() -> str:
    files = sorted((ROOT / "kassensturz").rglob("*.py")) + sorted((ROOT / "kassensturz_mail").rglob("*.py"))
    files.append(ROOT / "install-mac.command")
    return "\n".join(_text(p) for p in files)


# -- endpoints named in the security model ----------------------------------------------------------------

ENDPOINT = re.compile(r"\b(GET|POST|PATCH|PUT|DELETE)(?:\|[A-Z]+)? (/api/[A-Za-z0-9_/{}<>.-]*[A-Za-z0-9_}>])")
REMOVED = {  # named in the security model as removed (§3.2, §3.3, §3.13): they must not come back
    ("GET", "/api/export/backup"),
    ("GET", "/api/export/transactions.csv"),
    ("POST", "/api/connections"),
    ("POST", "/api/connections/{}/authorize/complete"),
    ("POST", "/api/jobs/{}/answer"),
}


def _shape(path: str) -> str:
    return re.sub(r"<[^>]+>|\{[^}]+\}", "{}", path)


def _routes() -> set:
    from kassensturz.api.app import create_app
    from kassensturz.config import Config
    from kassensturz.db import Database

    db = Database(":memory:")
    try:
        app = create_app(Config(data_dir=Path(tempfile.mkdtemp())), db=db, scheduler=False)
        return {(method, _shape(route.path)) for route in app.routes for method in getattr(route, "methods", None) or ()}
    finally:
        db.close()


def test_the_security_model_names_only_endpoints_that_exist():
    named = {(method, _shape(path)) for method, path in ENDPOINT.findall(_text(MODEL))}
    routes = _routes()
    assert ("POST", "/api/auth/lock") in named, "the lock endpoint (§3.7) is documented"
    assert REMOVED <= named, "the removed routes are still named as removed"
    assert sorted(named - routes - REMOVED) == [], "documented endpoints that do not exist"
    assert sorted(REMOVED & routes) == [], "removed endpoints are back"


def test_the_endpoint_pattern_reads_placeholders():
    found = ENDPOINT.findall("`POST /api/hooks/wallet/<token>` and `GET|DELETE /api/x/{id}`.")
    assert [(m, _shape(p)) for m, p in found] == [("POST", "/api/hooks/wallet/{}"), ("GET", "/api/x/{}")]


# -- labels the owner taps ------------------------------------------------------------------------------------

# (text in the owner docs, where it must be, the source pattern in kassensturz/web). The DKB buttons are built
# from the bank's name, so the web pattern has the placeholder.
LABELS = [
    ("Bankverbindungen", (GUIDE, README), r'title: "Bankverbindungen"'),
    ("„Lesezugriff bei der Bank erlauben“", (GUIDE, README), r'"Lesezugriff bei der Bank erlauben"'),
    ("„Weiter zur DKB“", (GUIDE,), r">Weiter zur \$\{bank\}<"),
    ("„Zur DKB“", (GUIDE,), r">Zur \$\{bank\}</a>"),
    ("„Lesezugriff erneuern“", (GUIDE,), r'\? "Lesezugriff erneuern" :'),
    ("Apple Pay →", (GUIDE, README), r'title: "Apple Pay"'),
    ("„Link erstellen“ (oder „Link erneuern“, falls schon einer besteht)", (GUIDE, README),
     r'hasLink \? "Link erneuern" : "Link erstellen"'),
    ("„Link kopieren“", (GUIDE,), r"\}Link kopieren</button>"),
    ("„Mitteilungen auf diesem Gerät“", (GUIDE,), r'label: "Mitteilungen auf diesem Gerät"'),
    ("„Probe-Mitteilung senden“", (GUIDE,), r'title: "Probe-Mitteilung senden"'),
    ("Import & Export", (GUIDE, README), r'title: "Import & Export"'),
    ("Import & Export → CSV-Datei wählen", (GUIDE,), r">CSV-Datei wählen<"),
    ("Sicherheit", (GUIDE, README), r'title: "Sicherheit"'),
    ("„Notfall-Sperre auslösen“", (GUIDE,), r'title: "Notfall-Sperre auslösen"'),
    ("„Abrufen“", (GUIDE, README), r'title: "Abrufen"'),
    ("Angaben", (README,), r'title: "Angaben"'),
    ("„Belege aus dem Postfach“", (README,), r">Belege aus dem Postfach<"),
    ("„Betreff (Text des Absenders)“", (README,), r">Betreff \(Text des Absenders\)<"),
    ("„E-Mail-Belege“", (README,), r'groupHead\("E-Mail-Belege"\)'),
]


@pytest.mark.parametrize("label, docs, pattern", LABELS, ids=[item[0] for item in LABELS])
def test_every_label_the_owner_taps_exists_in_the_app(label, docs, pattern):
    for doc in docs:
        assert label in _flat(doc), f"{doc.name} no longer names {label}"
    assert re.search(pattern, _web_source()), f"the app has no {label} any more; update the owner docs"


def test_the_old_apple_pay_step_is_gone():
    # A first-time owner has no link yet: the button then reads „Link erstellen“ (verbindungen.js).
    for doc in (GUIDE, README):
        text = _flat(doc)
        for match in re.finditer(r"„Link erneuern[“\"]", text):
            nearby = text[max(0, match.start() - 80):match.end() + 80]
            assert "Link erstellen" in nearby, f"{doc.name}: „Link erneuern“ without „Link erstellen“ next to it"


# -- texts the Terminal shows ---------------------------------------------------------------------------------

TERMINAL_TEXTS = [
    "Kassensturz einrichten",
    "FileVault ist an.",
    "Tailscale ist installiert.",
    "Zum Laden von Kassensturz fehlen Apples Entwicklerwerkzeuge (Git)",
    "Ein altes Kassensturz läuft noch",
    "Alter Hintergrunddienst gefunden",
    "Alte Kopie gefunden",
    "Welche Geräte dürfen Kassensturz öffnen?",
    "Dein bisheriges Kassensturz-Passwort",
    "Neues Kassensturz-Passwort",
    "Automatisch weiter abrufen? (ja/nein, Enter = ja)",
    "Lege jetzt dein Kassensturz-Passwort fest",
    "Dein Kassensturz-Passwort",
    "Programm neu laden (deine Daten bleiben)?",
    "Tailscale läuft nicht",
    "Du hast die App-Store-Version von Tailscale",
    "Ein Programmteil ließ sich auf diesem Mac nicht installieren",
    "Kassensturz läuft weiter wie bisher.",
    "Kassensturz läuft; die Hinweise oben solltest du dir ansehen.",
    "Auch das Hilfsprogramm uv und seinen Zwischenspeicher entfernen?",
    "FileVault wird beim nächsten Neustart eingeschaltet",
    "FileVault verschlüsselt gerade",
    "Lokale Schnappschüsse jetzt löschen?",
    "Ohne Sandbox weitermachen?",
    "Ohne Tailnet Lock weitermachen?",
    "Alle Tailscale-Freigaben auf diesem Mac zurücksetzen?",
    "Kassensturz prüft sich jetzt selbst (bis zu einer Minute) …",
    "Fertig. Kassensturz läuft im Hintergrund, auch nach einem Neustart, sobald du am Mac angemeldet bist.",
    "Alles in Ordnung.",
    "Wird noch geprüft",
    "Erzeuge einen neuen Schlüssel",
    "Bitte zuerst die Einrichtung abschließen",
    "Der Test-Abruf hat geklappt. Enable Banking ist eingerichtet.",
    "Alle Punkte erledigt.",
    "Deine Yahoo-Adresse",
    "App-Passwort von Yahoo",
    "Die Anmeldung klappt, und Yahoo hat das Postfach nur zum Lesen geöffnet.",
    "Das App-Passwort liegt jetzt im geschützten Ordner des Belege-Programms.",
    "Yahoo hat die Anmeldung abgelehnt",
    "Das Belege-Programm ohne Sandbox einrichten?",
    "Es gibt noch keine freigegebene Version von Kassensturz",
    "Kassensturz antwortet noch nicht",
    "Neues Gerät in deinem Tailscale",
    "Belege aus dem Yahoo-Postfach",
    "Seit über 2 Stunden kein Abruf",
    # Review round 3: the page for an unpinned device and the plain row when Enable Banking cannot be reached.
    "Dieses Gerät ist für Kassensturz nicht freigegeben.",
    "Enable Banking war gerade nicht erreichbar",
    "Der Test-Abruf hat geklappt. Enable Banking ist eingerichtet.",
]


@pytest.mark.parametrize("text", TERMINAL_TEXTS)
def test_every_terminal_text_the_guide_quotes_exists(text):
    assert text in _flat(GUIDE), f"the guide no longer quotes {text!r}"
    assert text in _terminal_source(), f"the Terminal no longer says {text!r}; update docs/mac-einrichtung.md"


def test_the_check_symbols_the_guide_explains_are_the_real_ones():
    from kassensturz import selfcheck

    guide = _text(GUIDE)
    for symbol in [*selfcheck.SYMBOLS.values(), selfcheck.PENDING_SYMBOL, selfcheck.NEUTRAL_SYMBOL,
                   f"`{selfcheck.INFO_SYMBOL}`"]:
        assert symbol in guide, f"the guide does not explain the symbol {symbol}"


# -- README --------------------------------------------------------------------------------------------------

DEVELOPER_COMMANDS = {"serve", "demo", "refresh", "update-pruefen"}  # not for the owner's Terminal table


def _subcommands(parser) -> dict:
    action = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
    return dict(action.choices)


def test_the_readme_lists_every_owner_command():
    readme = _text(README)
    commands = _subcommands(build_parser())
    for name in sorted(set(commands) - DEVELOPER_COMMANDS):
        assert f"`kassensturz {name}" in readme, f"README.md: Befehle am Mac lacks kassensturz {name}"
    yahoo = next(a for a in commands["yahoo"]._actions if a.dest != "help" and a.choices)
    for action in yahoo.choices:
        assert f"yahoo {action}" in readme, f"README.md lacks kassensturz yahoo {action}"


def test_the_readme_names_the_five_tabs():
    app = _text(WEB / "app.js")
    block = app[app.index("const TABS = ["):app.index("];", app.index("const TABS = ["))]
    tabs = re.findall(r'label: "([^"]+)"', block)
    assert len(tabs) == 5
    readme = _text(README)
    assert "fünf Bereiche" in readme
    for tab in tabs:
        assert f"| **{tab}** |" in readme, f"README.md does not describe the tab {tab}"


def test_export_and_password_are_terminal_only_in_the_readme():
    readme = _text(README)
    assert "`kassensturz export`" in readme and "`kassensturz passwort`" in readme
    assert "Beides geht nur am Mac" in readme


# -- Tailnet Lock: strongly recommended, with a stored decision ----------------------------------------------


def test_tailnet_lock_reads_the_same_everywhere():
    model, guide, readme = _flat(MODEL), _flat(GUIDE), _flat(README)
    assert not re.search(r"Tailnet Lock(:)? (MUST|Pflicht)|Tailnet Lock: \*\*Pflicht", model)
    assert "Tailnet Lock: dringend empfohlen" in model
    assert "Tailnet Lock einschalten (dringend empfohlen)" in guide and "dringend empfohlen" in readme
    for doc in (model, guide):
        assert "Ohne Tailnet Lock weitermachen?" in doc
    row = next(line for line in _text(MODEL).splitlines() if line.startswith("| Tailnet Lock off"))
    assert "`kassensturz setup`" in row and "`kassensturz check`" in row and "warn" in row
    assert "not done yet" not in model and "tailnet_lock_optional` for V13" not in model


def test_the_security_model_has_no_stale_web_lane_note():
    model = _text(MODEL)
    assert "Until F2 lands" not in model and "strict xfail in `tests/test_security_model.py` turns red" not in model
    assert "on the Sicherheit page." not in model  # push devices are confirmed in Einstellungen › Mitteilungen
    assert "V1 shows that local traffic carries no identity" not in model
    assert "logs/terminal.log" in model.split("### 3.15")[0].split("### 3.14")[1]


def test_the_documented_client_lock_and_activity_ping_are_the_built_ones():
    """§3.7 as built: the idle wipe fires POST /api/auth/lock through lockSession(); reading pings GET /api/onboarding
    with the activity header at most once a minute, triggered by real input only."""
    model = _flat(MODEL)
    section = model.split("### 3.7")[1].split("### 3.8")[0]
    assert "`lockSession()`" in section and "`GET /api/onboarding`" in section and "at most once a minute" in section
    app = _text(WEB / "app.js")
    api = _text(WEB / "lib" / "api.js")
    check_idle = app[app.index("function checkIdle()"):app.index("}", app.index("lockNow();", app.index("function checkIdle()")))]
    assert check_idle.index("lockSession();") < check_idle.index("lockNow();"), "the server lock starts before the wipe"
    assert 'fetch("/api/auth/lock"' in api and '"X-Kassensturz-Activity"' not in api[api.index("export function lockSession"):
                                                                                     api.index("export async function logout")]
    assert 'const PING_PATH = "/api/onboarding";' in api and "const PING_EVERY_MS = 60000;" in api
    for event in ("pointerdown", "keydown", "touchstart", "wheel"):
        assert f"`{event}`" in section and f'"{event}"' in api
