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
PLANNED = {"kassensturz yahoo einrichten", "kassensturz yahoo entfernen"}  # build-plan §4, not built yet
PLACEHOLDERS = {"<datei>": "x.kbak", "<name>": "iphone", "[datei]": "x.csv", "[--jahr 2026]": "--jahr 2026"}


def _snippets():
    found = set()
    for doc in DOCS:
        for snippet in re.findall(r"`(kassensturz [^`\n]*)`", doc.read_text(encoding="utf-8")):
            if snippet not in PLANNED:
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
