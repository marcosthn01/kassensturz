"""The secure web shell (security-model §3.6–§3.12, §5 web-shared items; api-contract §1, §4).

Static guard rails over ``kassensturz/web/**`` (CSP-ready markup, pinned raw-HTML sinks, storage
allowlist, no network outside the API client), the Node tests in ``tests/web/*.test.mjs`` (sw.js text
table and safeTarget, lib/api.js activity header, step-up retry and wipe), and one Chromium run of
``tests/web/browser_shell.cjs`` against a real server (idle wipe, polling without the activity
header, step-up sheet, blocked screens, privacy cover, logout wipe, zero CSP violations), plus one of
``tests/web/browser_shared.cjs`` for the shared pieces (each page's cleanup runs exactly once when its
view leaves, also under view transitions; menus in sheets; sheet heads; dom.js, charts.js and
shared.js helpers). Guards for third-party text (Hinweis and receipt subjects). The Node and browser
parts skip when node or Playwright is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from kassensturz import push

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "kassensturz" / "web"
NODE_TESTS = sorted((ROOT / "tests" / "web").glob("*.test.mjs"))
BROWSER_TEST = ROOT / "tests" / "web" / "browser_shell.cjs"
SHARED_TEST = ROOT / "tests" / "web" / "browser_shared.cjs"
TEXT_SUFFIXES = {".js", ".mjs", ".css", ".html", ".webmanifest", ".json", ".svg"}


def web_files(*suffixes: str) -> list[Path]:
    wanted = set(suffixes) or TEXT_SUFFIXES
    return sorted(p for p in WEB.rglob("*") if p.is_file() and p.suffix in wanted)


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def code_lines(path: Path):
    """(number, line) without whole-line comments."""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(("//", "*", "/*")):
            continue
        yield number, line


# -- CSP-ready markup (security-model §3.8) ----------------------------------------------------------


def test_index_html_loads_only_its_own_module():
    text = (WEB / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", text, flags=re.S | re.I)
    assert scripts == [(' type="module" src="app.js"', "")], scripts
    assert not re.search(r"\son[a-z]+\s*=", text, flags=re.I)
    assert not re.search(r"https?://", text)
    assert "<base" not in text.lower()
    assert "javascript:" not in text.lower()


INLINE_HANDLER = re.compile(r"""\son[a-z]{3,}\s*=\s*["'`$\\]""")


def test_no_inline_event_handlers_or_javascript_urls():
    found = []
    for path in web_files(".js", ".html", ".svg"):
        for number, line in code_lines(path):
            if INLINE_HANDLER.search(line) or "javascript:" in line.lower():
                found.append(f"{rel(path)}:{number}: {line.strip()[:120]}")
    assert found == []


def test_no_eval_or_string_code():
    found = []
    pattern = re.compile(r"\beval\(|new Function\(|set(?:Timeout|Interval)\(\s*[\"'`]")
    for path in web_files(".js"):
        for number, line in code_lines(path):
            if pattern.search(line):
                found.append(f"{rel(path)}:{number}")
    assert found == []


SVG_NAMESPACE = re.compile(r"https?://www\.w3\.org/")
ABSOLUTE_URL = re.compile(r"https?://", re.I)
# Places in JS where an absolute URL would load something (links in markup are navigations, not loads).
LOADING = re.compile(r"\bfetch\(|\bimport\(|\bfrom\s+[\"']|\.src\s*=|\bsrc=|\burl\(|new (?:Worker|SharedWorker|WebSocket|EventSource)\(|"
                     r"\.register\(|sendBeacon|XMLHttpRequest|@import")


def test_nothing_is_loaded_from_another_server():
    found = []
    for path in web_files(".css", ".webmanifest", ".json", ".svg", ".html"):
        for number, line in code_lines(path):
            if ABSOLUTE_URL.search(SVG_NAMESPACE.sub("", line)):
                found.append(f"{rel(path)}:{number}: {line.strip()[:120]}")
        if path.suffix == ".css" and "@import" in path.read_text(encoding="utf-8"):
            found.append(f"{rel(path)}: @import")
    for path in web_files(".js"):
        for number, line in code_lines(path):
            if ABSOLUTE_URL.search(SVG_NAMESPACE.sub("", line)) and LOADING.search(line):
                found.append(f"{rel(path)}:{number}: {line.strip()[:120]}")
            if re.search(r"XMLHttpRequest|new WebSocket|new EventSource|sendBeacon", line):
                found.append(f"{rel(path)}:{number}: other network API")
    assert found == []


# Only the API client and the service worker talk to the network. Every page is rebuilt on lib/api.js:
# no exceptions are left, and a new file with fetch() fails.
FETCH_ALLOWED = {"kassensturz/web/lib/api.js", "kassensturz/web/sw.js"}
FETCH_PENDING_REBUILD: set[str] = set()


def test_only_the_api_client_fetches():
    found = []
    for path in web_files(".js"):
        if rel(path) in FETCH_ALLOWED | FETCH_PENDING_REBUILD:
            continue
        for number, line in code_lines(path):
            if re.search(r"(?<![\w.])fetch\(", line):
                found.append(f"{rel(path)}:{number}")
    assert found == []


def test_fetch_allowlist_has_no_stale_entries():
    for name in FETCH_ALLOWED:
        assert (ROOT / name).is_file(), name
        assert re.search(r"(?<![\w.])fetch\(", (ROOT / name).read_text(encoding="utf-8")), f"{name} no longer fetches: drop it"
    assert FETCH_PENDING_REBUILD == set()


# -- pinned raw-HTML sinks (security-model §3.8, T10) ----------------------------------------------------
#
# Every line in web/**.js that writes markup without the escaping html`` template is pinned here by the
# SHA-256 of its stripped text (first 12 hex digits). raw("constant") with a plain string literal is always
# fine. A new or changed sink line fails until someone reviewed it and pinned the hash the failure prints.

SINK = re.compile(r"\braw\(|\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|createContextualFragment|\bsrcdoc\b|"
                  r"setHTMLUnsafe|parseHTMLUnsafe|\bDOMParser\b")
CONSTANT_RAW = re.compile(r"""\braw\((?:"[^"\\$`]*"|'[^'\\$`]*'|`[^`\\$]*`)\)""")

# {file: {hash: (how many such statements, why it is safe)}}. Exact: a sink that went away must leave this
# table too (test_pinned_sinks_are_exact), so a pin can never cover a later, different line by accident.
# No page writes raw HTML: every page renders through html`` and mount().
PINNED_SINKS = {
    "kassensturz/web/lib/charts.js": {
        "88033c5d0880": (1, "line chart: aria-hidden svg built from numbers and esc(), caption parts through esc()"),
        "60313bc6f977": (2, "column chart and ranked bars: svg built from numbers and esc()"),
        "a2b686b63331": (1, "legend key colour through safeColor()"),
        "5af1fafb133d": (1, "segmented bar colour through safeColor()"),
        "a79c764ae905": (1, "meter aria-valuetext through esc()"),
    },
    "kassensturz/web/lib/dom.js": {
        "3f967ec60145": (1, "the raw() definition"),
        "c8a7904c9777": (1, "mount(): innerHTML of an html`` result"),
        "82689b9002b5": (1, "dataAttrs(): keys [a-z0-9-], values esc()"),
        "1413c128faa9": (1, "icon(): own SVG paths, numbers, esc(cls)"),
        "9accea6415fc": (1, "LOGO constant"),
        "e04232c62e56": (1, "avatar colour: groupColor() token"),
        "14f6898e3154": (1, "section id through esc()"),
        "de4bce4ea29c": (1, "group tag name from a fixed list, esc(cls)"),
        "8694f4e2ff61": (1, "row aria-label through esc()"),
        "e44b1c4d737c": (1, "chips aria-label through esc()"),
        "37a792d55c73": (1, "menu popover: html`` result"),
        "a23c1e8a694f": (1, "toast icon"),
        "198c0d34ae95": (1, "sheet head button: fixed slot name"),
        "f6b69a8b6538": (1, "sheet overlay: html`` result"),
        "ea9a328c55ae": (1, "sheet aria attributes through esc()"),
        "4c6cc4577844": (1, "action sheet overlay: html`` result"),
    },
}


def _statement(lines: list[str], index: int, start: int) -> str:
    """The sink's line plus the following lines until the parenthesis opened at the sink closes (≤ 15 lines)."""
    depth = 0
    out = []
    for offset, line in enumerate(lines[index:index + 15]):
        text = line[start:] if offset == 0 else line
        out.append(line.strip())
        depth += text.count("(") - text.count(")")
        if depth <= 0:
            break
    return "\n".join(out)


def _sink_lines():
    for path in web_files(".js"):
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if line.strip().startswith(("//", "*", "/*")):
                continue  # a comment that names raw() writes nothing
            if SINK.search(CONSTANT_RAW.sub("", line)):
                start = SINK.search(line).start() if SINK.search(line) else 0
                statement = _statement(lines, index, start)
                yield rel(path), index + 1, statement, hashlib.sha256(statement.encode("utf-8")).hexdigest()[:12]


def test_raw_html_sinks_are_pinned():
    counts: dict[tuple[str, str], int] = {}
    problems = []
    for path, number, text, digest in _sink_lines():
        counts[(path, digest)] = counts.get((path, digest), 0) + 1
        pinned = PINNED_SINKS.get(path, {}).get(digest)
        if pinned is None or counts[(path, digest)] > pinned[0]:
            problems.append(f'{path}:{number}: "{digest}": {text.splitlines()[0][:100]}')
    assert problems == [], "new or changed raw-HTML sink; review it, then pin its hash:\n" + "\n".join(problems)


def test_pinned_sinks_are_exact():
    counts: dict[tuple[str, str], int] = {}
    for path, _number, _text, digest in _sink_lines():
        counts[(path, digest)] = counts.get((path, digest), 0) + 1
    stale = [f"{path}: {digest} pinned {pin[0]}×, found {counts.get((path, digest), 0)}×"
             for path, pins in PINNED_SINKS.items() for digest, pin in pins.items() if counts.get((path, digest), 0) != pin[0]]
    assert stale == [], "remove or correct these pins:\n" + "\n".join(stale)


def test_no_page_writes_raw_html():
    assert [entry for entry in _sink_lines() if entry[0].startswith("kassensturz/web/pages/")] == []


def test_the_shell_itself_writes_no_raw_html():
    shell = {"kassensturz/web/app.js", "kassensturz/web/lib/api.js", "kassensturz/web/lib/jobs.js", "kassensturz/web/lib/push.js",
             "kassensturz/web/sw.js"}
    assert [entry for entry in _sink_lines() if entry[0] in shell] == []


# -- third-party text (security-model §3.23, item third-party-text-ui) ------------------------------------
#
# What a bank, a merchant or a mail sender wrote (Hinweis subjects, receipt subjects) is shown as data under
# its own label, never as the title of a row or inside a sentence of the app.

TITLE_WITH_SUBJECT = re.compile(
    r"""class=["'][^"']*\btitle\b[^"']*["'][^>]*>[^<]*\$\{[^}]*\bsubject(?:_text)?\b"""  # <span class="title">${x.subject}
    r"""|\btitle\s*:\s*[^,}]*\.subject(?:_text)?\b""",  # row({title: item.subject})
)


def test_hinweis_subject_is_shown_as_data():
    text = (WEB / "pages" / "hinweise.js").read_text(encoding="utf-8")
    assert re.search(r'class="subject">Betrifft: \$\{subject\}<', text), "hinweise.js must render „Betrifft: <subject>“ in its own line"
    assert "Betrifft: ${subject}" in text


def test_no_page_puts_a_subject_into_a_title():
    found = []
    for path in sorted((WEB / "pages").glob("*.js")):
        for number, line in code_lines(path):
            if "navigator.share(" in line:
                continue  # the system share sheet's title is the letter's own subject (our text), not a row
            if TITLE_WITH_SUBJECT.search(line):
                found.append(f"{rel(path)}:{number}: {line.strip()[:120]}")
    assert found == []


def test_the_guard_sees_a_subject_in_a_title():
    assert TITLE_WITH_SUBJECT.search('html`<span class="title">${item.subject}</span>`')
    assert TITLE_WITH_SUBJECT.search("row({ title: hint.subject, meta })")
    assert TITLE_WITH_SUBJECT.search('<p class="item title big">Neu: ${e.subject_text}</p>')
    assert not TITLE_WITH_SUBJECT.search('html`<span class="subject">Betrifft: ${subject}</span>`')


def test_receipt_subjects_only_under_their_label():
    # Mail subjects (`subject_text`) are rendered in exactly two places, each under the label „Betreff (Text des
    # Absenders)": receipts in the booking sheet and the price announcement on a contract (api-contract §2.9, W29).
    users = sorted(rel(p) for p in web_files(".js") if "subject_text" in p.read_text(encoding="utf-8"))
    assert users == ["kassensturz/web/lib/shared.js", "kassensturz/web/pages/vertraege.js"], users
    shared = (WEB / "lib" / "shared.js").read_text(encoding="utf-8")
    assert re.search(r'receipt-label">Betreff \(Text des Absenders\)</span><span class="title receipt-subject">\$\{subject\}', shared)
    contracts = (WEB / "pages" / "vertraege.js").read_text(encoding="utf-8")
    assert re.search(r'vt-sender-label">Betreff \(Text des Absenders\)</p><p class="vt-sender-text">\$\{pn\.subject\}</p>', contracts)
    assert contracts.count("subject_text") == 1  # read once into price_notice.subject, never into a title


# -- storage (security-model §3.12) -------------------------------------------------------------------


def test_storage_allowlist():
    found = []
    for path in web_files(".js"):
        for number, line in code_lines(path):
            for key in re.findall(r"localStorage\.setItem\(\s*([^,)]*)", line):
                if key.strip() != '"ks-theme"':
                    found.append(f"{rel(path)}:{number}: localStorage key {key.strip()}")
            if re.search(r"\bindexedDB\b|openDatabase\(|document\.cookie|\bcookieStore\b", line):
                found.append(f"{rel(path)}:{number}: forbidden storage")
            if "caches.open" in line and rel(path) != "kassensturz/web/sw.js":
                found.append(f"{rel(path)}:{number}: caches.open outside sw.js")
            if re.search(r"localStorage\[|localStorage\.\w+\s*=(?!=)", line):
                found.append(f"{rel(path)}:{number}: localStorage written without setItem")
    assert found == []


def test_the_shell_stores_no_deep_link_and_registers_only_its_worker():
    app = (WEB / "app.js").read_text(encoding="utf-8")
    code = "\n".join(line for _, line in code_lines(WEB / "app.js"))
    assert re.findall(r'\.register\(\s*([^,)]*)', code) == ["SW_URL"]
    assert 'const SW_URL = "/sw.js";' in app
    assert "sessionStorage.setItem" not in app


def test_jobs_never_ask_and_never_send_activity():
    code = "\n".join(line for _, line in code_lines(WEB / "lib" / "jobs.js"))
    assert not re.search(r"prompt|answer|<input|<form|<img", code, flags=re.I)  # no question of any kind
    assert re.search(r'api\.get\(`/api/jobs/\$\{id\}`, \{ passive: true \}\)', code)
    assert "/cancel" in code


# -- Node tests (sw.js, lib/api.js) --------------------------------------------------------------------


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node ist nicht installiert")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout.strip().lstrip("v")
    if int(version.split(".")[0] or 0) < 20:
        pytest.skip(f"node {version} ist zu alt (mindestens 20)")
    return node


def test_node_unit_tests():
    node = _node()
    assert NODE_TESTS, "tests/web/*.test.mjs fehlen"
    result = subprocess.run([node, "--test", *map(str, NODE_TESTS)], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-3000:]
    assert re.search(r"^# fail 0$", result.stdout, flags=re.M), result.stdout[-3000:]


def _sw_exports() -> dict:
    node = _node()
    script = (
        "const vm = require('vm'); const fs = require('fs'); const module = {exports: {}};"
        "vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {module, URL});"
        "process.stdout.write(JSON.stringify({texts: module.exports.TEXTS, shell: module.exports.SHELL, cache: module.exports.CACHE}));"
    )
    result = subprocess.run([node, "-e", script, str(WEB / "sw.js")], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_sw_has_a_text_for_every_push_kind_the_server_sends():
    texts = _sw_exports()["texts"]
    assert set(texts) == set(push.ALL_KINDS)
    assert texts["insight"] == "Neuer Hinweis"


def test_sw_cache_allowlist_is_real_shell_files():
    shell = _sw_exports()["shell"]
    assert len(shell) == len(set(shell))
    for path in shell:
        assert path.startswith("/") and not path.startswith("/api/") and "/pages/" not in path
        file = WEB / ("index.html" if path == "/" else path.lstrip("/"))
        assert file.is_file(), path
    # everything app.js imports at start is there, so the offline screen works
    for imported in re.findall(r'from "\./(lib/[a-z]+\.js)"', (WEB / "app.js").read_text(encoding="utf-8")):
        assert f"/{imported}" in shell, imported


# -- Chromium against a real server ----------------------------------------------------------------------


def _playwright_env() -> dict:
    node = _node()
    env = dict(os.environ)
    try:
        root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        root = ""
    if root:
        env["NODE_PATH"] = os.pathsep.join(filter(None, [root, env.get("NODE_PATH", "")]))
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True, env=env, timeout=60)
    if probe.returncode != 0:
        pytest.skip("Playwright ist nicht installiert")
    return env


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live_server(tmp_path):
    port = _free_port()
    password = "web-shell-test-1"
    env = dict(os.environ, KASSENSTURZ_DATA=str(tmp_path / "data"), KASSENSTURZ_PORT=str(port), KASSENSTURZ_DEMO="1",
               KASSENSTURZ_INITIAL_PASSWORD=password, KASSENSTURZ_MODE="dev")
    env.pop("KASSENSTURZ_TEST_INSTANCE", None)
    log = open(tmp_path / "server.log", "wb")  # noqa: SIM115 - closed below
    process = subprocess.Popen([sys.executable, "-m", "kassensturz", "serve"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as answer:  # noqa: S310 - loopback
                    if answer.status == 200:
                        break
            except OSError:
                time.sleep(0.25)
        else:
            pytest.fail("Server startete nicht")
        if process.poll() is not None:
            pytest.fail((tmp_path / "server.log").read_text(errors="replace")[-3000:])
        yield port, password
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


def _run_browser(script: Path, live_server, timeout: int = 240) -> dict:
    env = _playwright_env()
    port, password = live_server
    result = subprocess.run([shutil.which("node"), str(script), str(port), password], capture_output=True, text=True,
                            env=env, timeout=timeout, cwd=ROOT)
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout)


def test_shared_pieces_in_chromium(live_server):
    """Page lifetime under view transitions, popovers in sheets, sheet heads and the shared helpers."""
    report = _run_browser(SHARED_TEST, live_server, timeout=300)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "lifetime_view_transitions_used", "lifetime_sequential_tabs", "lifetime_page_still_reacts", "lifetime_double_tap_before_render",
        "lifetime_shown_before_render_finished", "lifetime_tap_during_transition", "lifetime_skipped_transitions",
        "lifetime_without_transitions", "lifetime_refresh", "lifetime_wipe", "popover_above_sheets", "popover_below_toasts",
        "popover_tap_in_sheet_picks", "sheet_grabber_44", "sheet_grabber_leaves_buttons", "sheet_long_title", "sheet_long_title_text130",
        "search_field_target_44", "removable_chip_calm", "gear_label", "table_rows_lazy", "attention_rows", "tx_rows",
        "copy_text_success", "copy_text_failure", "booking_sheet_receipts", "setting_row_title_whole", "line_axis_labels",
        "column_chart_axis_and_average", "sidebar_theme_not_cut", "settings_theme_not_cut_text160",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


def test_the_shell_in_chromium(live_server):
    env = _playwright_env()
    port, password = live_server
    result = subprocess.run([shutil.which("node"), str(BROWSER_TEST), str(port), password], capture_output=True, text=True,
                            env=env, timeout=240, cwd=ROOT)
    assert result.returncode == 0, result.stderr[-3000:]
    report = json.loads(result.stdout)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert failed == {}
    assert report["csp"] == []
    assert report["errors"] == []
    assert len(report["checks"]) >= 25
