"""Docs guard rails (security-model §5 `readme-security`), proposed for tests/test_docs.py.

- Every `kassensturz …` command named in the owner docs and the security model exists in the parser.
- README.md and docs/mac-einrichtung.md contain no instruction that stores a bank PIN or a mail password,
  binds to the LAN, links the removed export routes or puts a real password into an environment variable.
"""

import re
from pathlib import Path

import pytest

from kassensturz.__main__ import build_parser

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", ROOT / "docs" / "mac-einrichtung.md", ROOT / "docs" / "security-model.md"]
OWNER_DOCS = DOCS[:2]
PLACEHOLDERS = {"<datei>": "x.kbak", "<name>": "iphone", "[datei]": "x.csv", "[--jahr 2026]": "--jahr 2026"}


def _snippets():
    found = set()
    for doc in DOCS:
        for snippet in re.findall(r"`(kassensturz [^`\n]*)`", doc.read_text(encoding="utf-8")):
            found.add(snippet)
    return sorted(found)


@pytest.mark.parametrize("snippet", _snippets())
def test_every_documented_command_exists(snippet):
    text = snippet
    for key, value in PLACEHOLDERS.items():
        text = text.replace(key, value)
    alternatives = [text]
    if "|" in text:  # "auto-entsperren an|aus"
        head, *rest = text.split("|")
        stem = head.rsplit(" ", 1)[0]
        alternatives = [head] + [f"{stem} {alt.strip()}" for alt in rest]
    for candidate in alternatives:
        try:
            build_parser().parse_args(candidate.split()[1:])
        except SystemExit as exc:
            assert exc.code == 0, f"{snippet!r} is not a kassensturz command"


FORBIDDEN = [
    (r"0\.0\.0\.0|--host\b", "a LAN bind"),
    (r"\.netzwerk|\.dkb-web", "an old WLAN or DKB-web switch"),
    (r"(?i)handynummer und pin|fints|produkt-id", "a bank PIN or FinTS"),
    (r"(?i)app-passwort erstellen|apppasswords", "a mail app password"),
    (r"KASSENSTURZ_INITIAL_PASSWORD=\S", "a password value in an environment variable"),
    (r"/api/export", "the removed export routes"),
    (r"(?i)im (selben|gleichen) wlan", "WLAN access"),
]


@pytest.mark.parametrize("doc", OWNER_DOCS, ids=lambda p: p.name)
def test_owner_docs_hold_no_forbidden_instruction(doc):
    text = doc.read_text(encoding="utf-8")
    for pattern, meaning in FORBIDDEN:
        assert not re.search(pattern, text), f"{doc.name} contains {meaning}"
    assert "kassensturz-demo" in (ROOT / "README.md").read_text(encoding="utf-8")


# -- the owner docs name only labels and Terminal texts that exist (lead:doc-label-test) --------------------
#
# The owner follows docs/mac-einrichtung.md and README.md word by word („Zahnrad → Apple Pay → „Link erstellen““).
# If a page or a Terminal prompt is renamed, the guide silently goes stale. Each entry below is a label the docs
# name; the test fails when the docs still name it but the code no longer has it (or the docs dropped it, so the
# list stays honest).

GUIDE = ROOT / "docs" / "mac-einrichtung.md"
README = ROOT / "README.md"

# (doc, label as the doc names it, the exact text in the web code)
APP_LABELS = [
    (GUIDE, "„Lesezugriff bei der Bank erlauben“", "Lesezugriff bei der Bank erlauben"),
    (GUIDE, "„Weiter zur DKB“", "Weiter zur ${bank}"),
    (GUIDE, "„Willkommen bei Kassensturz“", "Willkommen bei Kassensturz"),
    (GUIDE, "„Konto verbinden“", ">Konto verbinden<"),
    (GUIDE, "(oder „Später“)", 'data-welcome="later">Später<'),
    (GUIDE, "„DKB ist eingerichtet“", "${b.name} ist eingerichtet"),
    (GUIDE, "„Zur DKB“", "Zur ${bank}</a>"),
    (GUIDE, "„Lesezugriff erneuern“", "\"Lesezugriff erneuern\""),
    (GUIDE, "„Link erstellen“", "\"Link erstellen\""),
    (GUIDE, "„Link erneuern“", "\"Link erneuern\""),
    (GUIDE, "„Link kopieren“", "Link kopieren"),
    (GUIDE, "„Notfall-Sperre auslösen“", "Notfall-Sperre auslösen"),
    (GUIDE, "„Mitteilungen auf diesem Gerät“", "Mitteilungen auf diesem Gerät"),
    (GUIDE, "„Probe-Mitteilung senden“", "Probe-Mitteilung senden"),
    (GUIDE, "Zahnrad → Import & Export → CSV-Datei wählen", "CSV-Datei wählen"),
    (GUIDE, "Bankverbindungen → „Abrufen“", "title: \"Abrufen\""),
    (README, "„Automatisch sperren“", "Automatisch sperren"),
    (README, "„Nur Gemeinschaftskonto“", "Nur Gemeinschaftskonto"),
    (README, "„Nur private Konten“", "Nur private Konten"),
    (README, "„E-Mail-Belege“", "E-Mail-Belege"),
    (README, "„Belege aus dem Postfach“", "Belege aus dem Postfach"),
    (README, "„Betreff (Text des Absenders)“", "Betreff (Text des Absenders)"),
    (README, "„Spätestens kündigen bis …“", "Spätestens kündigen bis"),
    (README, "„Das ist kein Vertrag“", "Das ist kein Vertrag"),
]

# Terminal messages the guide quotes („…“): each must still be printed by a command or a .command script.
TERMINAL_TEXTS = [
    "Ohne Tailnet Lock weitermachen?",
    "Ohne Sandbox weitermachen?",
    "Automatisch weiter abrufen? (ja/nein, Enter = ja)",
    "Welche Geräte dürfen Kassensturz öffnen?",
    "Kassensturz prüft sich jetzt selbst (bis zu einer Minute) …",
    "Fertig. Kassensturz läuft im Hintergrund, auch nach einem Neustart, sobald du am Mac angemeldet bist.",
    "Alles in Ordnung.",
    "Der Test-Abruf hat geklappt. Enable Banking ist eingerichtet.",
    "Deine Yahoo-Adresse",
    "App-Passwort von Yahoo",
    "Die Anmeldung klappt, und Yahoo hat das Postfach nur zum Lesen geöffnet.",
    "Das Belege-Programm ohne Sandbox einrichten?",
    "Alle Punkte erledigt.",
]


def _folded(path):
    """The doc's text with line breaks and runs of spaces folded, so a label wrapped across lines still matches."""
    return " ".join(path.read_text(encoding="utf-8").split())


def _web_code():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "kassensturz" / "web").rglob("*.js")))


def _python_and_scripts():
    files = sorted((ROOT / "kassensturz").rglob("*.py")) + sorted((ROOT / "kassensturz_mail").rglob("*.py")) + sorted(ROOT.glob("*.command"))
    return "\n".join(p.read_text(encoding="utf-8") for p in files)


@pytest.mark.parametrize("doc,label,code", APP_LABELS, ids=[label for _, label, _ in APP_LABELS])
def test_owner_docs_name_existing_app_labels(doc, label, code):
    assert label in _folded(doc), f"{doc.name} no longer names {label}; drop it from APP_LABELS"
    assert code in _web_code(), f"{doc.name} names {label}, but no page has it any more"


@pytest.mark.parametrize("text", TERMINAL_TEXTS)
def test_owner_guide_names_existing_terminal_texts(text):
    assert f"„{text}“" in _folded(GUIDE), f"the guide no longer quotes {text!r}"
    assert text in _python_and_scripts(), f"the guide quotes {text!r}, but no Terminal command prints it"


def test_terminal_app_and_guide_use_the_same_words():
    """OWN-17: „Control Panel (Kontrollzentrum)“ once, then „Control Panel“; „Passwort generieren“; the guide's step
    number instead of a docs/ path; step 9 and 13 of the guide as the app shows them."""
    from types import SimpleNamespace

    from kassensturz import cli_bank, cli_yahoo

    guide_text = GUIDE.read_text(encoding="utf-8")
    guide = _folded(GUIDE)
    assert "### 18. Belege aus deinem Yahoo-Postfach" in guide_text
    assert "in der Anleitung, Schritt 18" in cli_yahoo.HOW_TO and "docs/" not in cli_yahoo.HOW_TO
    assert "„Passwort generieren“" in cli_yahoo.HOW_TO and "**Passwort generieren**" in guide
    lines = []
    cli_bank._Setup.instructions(SimpleNamespace(say=lines.append, redirect="https://x/api/eb/callback"), None)
    text = "\n".join(lines)
    assert text.count("Kontrollzentrum") == 1 and "Control Panel (Kontrollzentrum)" in text
    source = (ROOT / "kassensturz" / "cli_bank.py").read_text(encoding="utf-8")
    assert "Application-ID aus dem Control Panel" in source and "Enable-Banking-Kontrollzentrum" not in source
    assert "**Control Panel** (Kontrollzentrum)" in guide and guide.count("Kontrollzentrum") == 1
    assert "Passwort bestätigen, falls Kassensturz fragt" in guide
    assert "✓ Du siehst „Willkommen bei Kassensturz“ – tippe „Konto verbinden“ (oder „Später“)." in guide


def test_the_guide_puts_the_bank_at_the_mac_before_the_iphone():
    """OWN-01: Teil 1–3 at the Mac (the DKB key and application included), then the iPhone; no sample data on the
    real installation; the missing-release paragraph right at step 7 (lead decision 1)."""
    text = GUIDE.read_text(encoding="utf-8")
    order = [text.index(h) for h in ("## Teil 1:", "## Teil 2:", "## Teil 3: DKB vorbereiten (Mac", "### 9. Schlüssel",
                                      "### 11. Application-ID", "## Teil 4: iPhone", "### 12. Kassensturz auf den Home",
                                      "### 13. Freigabe", "## Teil 5:")]
    assert order == sorted(order)
    assert "Erst Teil 1–3 am Mac, dann das iPhone (Teil 4) – dann siehst du beim ersten Öffnen schon" in _folded(GUIDE)
    assert "Beispieldaten" not in text
    release = ("https://github.com/marcosthn01/kassensturz/releases/new?tag=v1.0.0&target=main&title=Kassensturz%201.0.0, "
               "melde dich bei GitHub an und tippe „Publish release“")
    step7 = _folded(GUIDE).split("### 7.")[1].split("### 8.")[0]
    assert release in step7 and release in _folded(README)
    assert "Needs approval" in _folded(GUIDE).split("### 4.")[1].split("### 5.")[0]
    assert "Needs approval" in _folded(GUIDE).split("**Neues iPhone:**")[1]
    lid = ("MacBook: aufgeklappt und am Strom lassen; das Display darf ausgehen. Zugeklappt schläft er, dann erreichst du "
           "Kassensturz unterwegs nicht, und es gibt keinen Abruf und keine Sicherung.")
    assert lid in _folded(GUIDE).replace("> ", "").replace("**", "") and lid in _folded(README).replace("**", "")
    assert "Per AirDrop ans iPhone" in _folded(GUIDE) and "Per AirDrop ans iPhone" in _folded(README)
