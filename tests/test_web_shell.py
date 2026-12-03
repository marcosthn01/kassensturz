"""The secure web shell (security-model §3.6–§3.12, §5 web-shared items; api-contract §1, §4).

Static guard rails over ``kassensturz/web/**`` (CSP-ready markup, pinned raw-HTML sinks, storage
allowlist, no network outside the API client), the Node tests in ``tests/web/*.test.mjs`` (sw.js text
table and safeTarget, lib/api.js activity header, step-up retry and wipe), and one Chromium run of
``tests/web/browser_shell.cjs`` against a real server (idle wipe, polling without the activity
header, step-up sheet, blocked screens, privacy cover, logout wipe, zero CSP violations), plus one of
``tests/web/browser_shared.cjs`` for the shared pieces (each page's cleanup runs exactly once when its
view leaves, also under view transitions; menus in sheets; sheet heads; dom.js, charts.js and
shared.js helpers), and one of ``tests/web/browser_round.cjs`` for the second review round's page items
(W01–W23). Guards for third-party text (Hinweis and receipt subjects). The Node and browser parts skip
when node or Playwright is missing.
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
ROUND_TEST = ROOT / "tests" / "web" / "browser_round.cjs"
ROUND3_B_TEST = ROOT / "tests" / "web" / "browser_round3_b.cjs"
ROUND3_A_TEST = ROOT / "tests" / "web" / "browser_round3a.cjs"
ROUND3_C_TEST = ROOT / "tests" / "web" / "browser_round3_c.cjs"
ROUND4_B_TEST = ROOT / "tests" / "web" / "browser_round4_b.cjs"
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
        "c141e8992312": (1, "year chart's € axis beside the scroller (PH-03): svg from numbers and textEl() (esc())"),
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


# -- names only where a role allows one (round 2, W11; axe aria-prohibited-attr) ------------------------------
#
# A <p>, <div>, <span> … without a role is "generic"/"paragraph": aria-label is not allowed there and VoiceOver
# reads it unreliably. A spoken amount goes into a .sr-only span with the digits aria-hidden (hero() in dom.js);
# a named box gets a role (status, group, img …).

PLAIN_TAG = re.compile(r"<(p|div|span|code|strong|em|b|i|small|del|ins|sub|sup|pre)\b([^<>]*)>", re.S)


def _plain_names(text: str) -> list[str]:
    return [match.group(0)[:120] for match in PLAIN_TAG.finditer(text)
            if re.search(r"(?<![\w-])aria-label(?:ledby)?=", match.group(2)) and not re.search(r"(?<![\w-])role=", match.group(2))]


def test_no_name_on_an_element_without_a_role():
    found = [f"{rel(path)}: {tag}" for path in web_files(".js", ".html") for tag in _plain_names(path.read_text(encoding="utf-8"))]
    assert found == []


def test_the_name_guard_sees_a_label_on_a_paragraph():
    assert _plain_names('<p class="hero-value" aria-label="${spoken}">') != []
    assert _plain_names('<div class="skeleton-rows" aria-busy="true" aria-label="Wird geladen">') != []
    assert _plain_names('<div class="skeleton-page" role="status"><span class="sr-only">Wird geladen</span>') == []
    assert _plain_names('<span class="spinner" role="img" aria-label="Wird geladen">') == []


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


def test_index_preloads_the_start_modules_and_carries_the_build_id():
    """W05: one build id in index.html and sw.js (the server writes it in), and modulepreload for app.js's imports."""
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<meta name="ks-build" content="__KS_BUILD__">', index)
    assert "const CACHE = \"kassensturz-shell-__KS_BUILD__\";" in (WEB / "sw.js").read_text(encoding="utf-8")
    preloads = set(re.findall(r'<link rel="modulepreload" href="([^"]+)">', index))
    imported = set(re.findall(r'from "\./(lib/[a-z]+\.js)"', (WEB / "app.js").read_text(encoding="utf-8")))
    assert imported and imported <= preloads, imported - preloads
    assert "maximum-scale" not in index and "user-scalable" not in index  # W07: pinch zoom stays possible


def test_manifest_has_a_maskable_icon():
    """W08: icon-512.png once for „any" and once as a maskable icon (Android and the iOS splash)."""
    manifest = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
    big = [(icon["src"], icon.get("purpose")) for icon in manifest["icons"] if icon.get("sizes") == "512x512"]
    assert ("icon-512.png", "any") in big and ("icon-512.png", "maskable") in big
    for icon in manifest["icons"]:
        assert (WEB / icon["src"]).is_file(), icon["src"]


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
        "column_chart_axis_and_average", "sidebar_has_no_theme_control", "settings_theme_not_cut_text160",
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


def test_review_round_in_chromium(live_server):
    """The second review round on the pages (W01–W23): late salary, Mindestlaufzeit, connect texts, push re-enable,
    16 px inputs, focus and names (busy, failed submits, radiogroups, list items), large text, charts, dates, budgets,
    Konten, Hilfe, Mitteilungen, Buchungen controls and the welcome example."""
    report = _run_browser(ROUND_TEST, live_server, timeout=300)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "login_in_main_with_error_described", "login_eye_keeps_its_name", "toast_host_ready_at_start", "busy_keeps_the_focus",
        "error_toast_is_an_alert", "salary_late_start", "salary_late_prognose", "salary_on_time_unchanged", "start_hero_per_day",
        "start_hero_names_the_shared_account", "compact_line_without_area", "compact_line_caption_has_the_amount",
        "compact_line_without_tap_hint", "setup_salary_question", "week_link_is_specific", "row_meters_are_pictures",
        "calc_sheet_pace_and_rest", "prognose_hero_equals_table_end", "prognose_chart_svg_hidden", "segmented_choice_is_a_radiogroup",
        "segmented_arrow_moves_the_choice", "detail_bar_material_when_scrolled", "sentence_strips_a_trailing_period",
        "dates_keep_together", "budget_refund_capped", "budget_used_up_by_carry", "budget_words_one_layout",
        "push_reenable_notice_on_start", "push_reenable_notice_on_mitteilungen", "mitteilungen_groups", "inputs_at_least_16px",
        "buchungen_segmented_and_filter_button", "buchungen_cancel_hidden_while_collapsed", "buchungen_day_groups_lazy",
        "date_row_in_german", "large_text_class_follows_the_size", "ausgaben_groesste_haendler", "budgets_names_start_with_visible_words",
        "wallet_strips_are_list_items_and_links", "notgroschen_foot", "new_goal_name_starts_visible",
        "failed_submit_focuses_the_first_invalid_field", "konto_shared_switch_in_art", "konto_balance_spoken_by_text",
        "minterm_preset_offered", "minterm_future_shows_the_date", "minterm_past_is_monthly", "letter_preview_without_inner_scroll",
        "letter_sheet_returns_the_focus", "reserve_names_quarterly_payments", "other_banks_by_csv",
        "assistant_sentence_only_with_the_bank_interface", "trade_republic_export_path", "csv_guide_names_the_tested_banks", "hilfe_rules", "welcome_example_is_a_picture",
        "push_denied_names_the_iphone_settings",
        # round 2: W11 names only where a role allows one, W20 depot gain wrap, W13b large text, W04b CSV lead
        "no_name_on_plain_elements", "contract_amount_spoken_by_text", "contract_variable_amount_spoken_as_etwa",
        "skeleton_is_a_status_with_text", "depot_gain_breaks_only_between_groups", "large_text_button_flush_without_lead",
        "large_text_command_on_its_own_line", "csv_lead_names_the_bank_as_the_source",
        # round 3: NEW-03 no „teurer" on income, W04b the CSV lead without the bank's name and the inflected step,
        # NEW-02 a stacked value lines up with its title behind a 29 px icon tile
        "income_payments_never_teurer", "csv_step_inflects_the_bank", "large_text_value_flush_with_its_title",
        # round 4: the Apple-Pay card pickers start under their title once they stack (about 150 % text and more)
        "applepay_picker_flush_with_its_title",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


# -- review round 3, web part B ------------------------------------------------------------------------------


def _web_sources():
    return [path for path in sorted(WEB.rglob("*")) if path.suffix in {".js", ".html", ".css"} and path.is_file()]


def test_every_web_module_parses():
    """Two fixers editing one page in parallel can leave a name declared twice: the module then never loads
    („Diese Seite ließ sich nicht laden."). `node --check` as an ES module catches it before a browser does."""
    node = _node()
    problems = []
    for path in sorted(WEB.rglob("*.js")):
        if path.name == "sw.js":
            continue
        result = subprocess.run([node, "--experimental-default-type=module", "--check", str(path)], capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            problems.append(f"{path.relative_to(ROOT)}: {result.stderr.strip().splitlines()[-1] if result.stderr.strip() else result.returncode}")
    assert problems == []


def test_web_texts_use_german_double_quotes():
    """D17: „…" everywhere, never the single ‚…‘ (U+201A / U+2018); the apostrophe ’ stays allowed."""
    found = [f"{path.relative_to(ROOT)}:{n}" for path in _web_sources()
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if "‚" in line or "‘" in line]
    assert found == []


def test_one_unit_phrase_for_a_month():
    """D05: „im Monat" in sentences and rows, „pro Monat" only in heads, never „/ Monat"."""
    found = [f"{path.relative_to(ROOT)}:{n}" for path in _web_sources()
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"/\s?Monat\b", line)]
    assert found == []


def test_one_glyph_per_concept():
    """D09: the concept map in lib/dom.js, and its users never fall back to another picture."""
    dom = (WEB / "lib" / "dom.js").read_text(encoding="utf-8")
    assert 'GLYPH = Object.freeze({ applePay: "card", connections: "link", review: "calendar", priceUp: "arrow-up-right" })' in dom
    source = "\n".join(path.read_text(encoding="utf-8") for path in sorted(WEB.rglob("*.js")))
    # Apple Pay is a card, Bankverbindungen a link: wherever a row or tag stands for them
    assert not re.search(r'iconTile\("(?!card)[a-z-]+"\)[^\n]{0,40}title: "Apple Pay"', source)
    assert not re.search(r'iconTile\("(?!link)[a-z-]+"\)[^\n]{0,40}title: "Bankverbindungen"', source)
    assert not re.search(r'`Apple Pay[^`]*`, "(?!card)[a-z-]+"\)', source)
    hints = (WEB / "pages" / "hinweise.js").read_text(encoding="utf-8")
    assert "price: GLYPH.priceUp" in hints and "review: GLYPH.review" in hints
    # a price increase is never the plain arrow up (that one is the hero's delta)
    for name in ("vertraege.js", "rueckblick.js", "hinweise.js"):
        text = (WEB / "pages" / name).read_text(encoding="utf-8")
        assert not re.search(r'teurer", "arrow-up"\)', text), name


def test_the_reserve_switch_has_one_label():
    """D17: the Rücklage sheet and Einstellungen › Berechnung name the same switch with the same words."""
    label = "Rücklage von „Noch frei“ abziehen"
    assert f'const RESERVE_SWITCH = "{label}";' in (WEB / "pages" / "vertraege.js").read_text(encoding="utf-8")
    assert f'label: "{label}"' in (WEB / "pages" / "mehr.js").read_text(encoding="utf-8")


def test_the_mac_help_sheet_knows_its_command():
    """OWN-11: „So geht das am Mac" carries the command of its block, and the sheet shows it large."""
    shared = (WEB / "lib" / "shared.js").read_text(encoding="utf-8")
    assert "${help ? macHelpButton(cmd) : \"\"}" in shared
    assert 'data-cmd-help="${macCommand(command) || ""}"' in shared
    assert "macHelpSheet(help.getAttribute(\"data-cmd-help\"))" in shared
    assert "klappt mit Handoff" in shared


def test_review_round3_web_b_in_chromium(live_server):
    """Review round 3, web part B: Konto with its balance line and last bookings (SW-06), the depot page (SW-17),
    German months and Teilfreistellung on Konten (D16, ST-12), Notgroschen in the minus (QA-08), overdue goals
    (QA-10), adding to a goal (SW-11), Verträge (SW-04, SW-13, SW-14, SW-16, D05, D12, QA-17, D17), Mitteilungen
    (D11), Apple Pay without a link (OWN-02), the Finanzguru import (SW-01) and the Mac help sheet (OWN-11)."""
    report = _run_browser(ROUND3_B_TEST, live_server, timeout=300)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "konto_data_before_settings", "konto_recent_five_rows_and_all", "konto_balance_chart_90_days", "konto_pending_opens_pending_bookings",
        "konto_chart_hidden_without_history", "depot_value_word_and_switches", "vermoegen_chart_german_months", "notgroschen_in_the_minus",
        "capital_note_teilfreistellung", "goal_row_overdue", "connections_row_link_glyph", "start_goal_overdue", "goal_add_amount",
        "reserve_row_has_a_chevron", "reserve_rows_with_cents_im_monat", "reserve_switch_one_label", "shared_tag_is_neutral",
        "contract_meta_account_one_line", "category_value_wraps", "upcoming_rows_date_title", "contract_rhythm_editable",
        "contract_amount_editable", "mitteilungen_always_on_explained", "applepay_create_state", "applepay_renew_state",
        "settings_applepay_not_set_up", "import_result_per_account", "finanzguru_way", "mac_help_shows_the_command",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


# -- review round 3, web part A ------------------------------------------------------------------------------


def test_review_round3_web_a_in_chromium(live_server):
    """Review round 3, web part A: money words (−0, Mio./Mrd. axes, the Mac's today, „geplant"), transfer rows, budgets
    equal to their rows (D01, ST-21, D07), the Prognose (SW-10, ST-05, ST-10, QA-07, QA-09, D22), the Rückblick (SW-19,
    D10, ST-22, ST-08) and amounts that never end in „…" (QA-05), the Übersicht and Ausgaben (D08, D15, D18, D20, ST-04),
    the year overview and 12 periods per category (SW-05), the booking sheet (D02, D19, QA-01, QA-02, SW-09), the
    Buchungen list and its + sheet (D03, D22, SW-02, D06, D14, QA-14), error states (QA-03), self-healing notices and
    one spinner (QA-18), the sidebar foot (D21) and no sample data on the owner's Mac (OWN-01)."""
    report = _run_browser(ROUND3_A_TEST, live_server, timeout=400)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "eur_never_minus_zero", "axis_zero_mio_mrd", "today_from_the_mac", "future_booking_is_geplant", "transfer_titles_name_the_other_account",
        "budget_refund_from_refunded", "budget_total_equals_rows", "lowest_marker_on_the_drawn_line", "scoped_bilanz_subtracts_money_out",
        "review_one_plain_sentence", "income_moved_footnotes", "prognose_status_without_per_day", "prognose_reserve_built_up",
        "prognose_pace_leaves_out_one_offs", "prognose_no_minus_zero", "prognose_due_counts_payments", "prognose_lowest_and_below_zero",
        "review_sentence", "review_price_increase_in_words", "review_rate_names_the_joint_account", "review_moved_income_footnote",
        "amounts_never_cut_at_375", "budgets_hero_equals_the_rows", "budgets_same_total_on_the_uebersicht", "budget_carry_from_earlier_months",
        "budget_amount_centred_and_round", "section_titles_align_with_the_cards", "konten_rows_one_style", "bars_blur_stronger",
        "categories_table_inside_the_card", "budget_summary_one_row", "year_row_on_ausgaben", "scoped_view_own_accounts_tile",
        "year_overview_twelve_pairs", "year_axis_beside_the_scroller", "year_running_period_lighter", "year_table_adds_up",
        "category_twelve_periods", "transfer_legs_read_differently", "booking_sheet_category_on_one_line",
        "booking_sheet_actions_own_group", "failed_switch_goes_back", "failed_note_keeps_the_sheet", "note_saved_when_the_mac_is_back",
        "learn_all_one_message_with_undo", "learn_undo_restores_the_others", "buchungen_height_close_to_drawn", "search_alone_says_suche_loeschen",
        "add_sheet_title_and_verb", "add_sheet_no_bank_account_preselected", "add_sheet_date_limits", "add_sheet_cash_account_made_and_chosen",
        "add_sheet_bank_account_footnote", "contract_sheet_dimmed_and_hinzufuegen", "goal_sheet_dimmed_and_hinzufuegen",
        "goal_value_short_with_footer", "footers_left_version_centred", "manual_account_button_full_width", "offline_notice_heals_itself",
        "one_spinner_place", "error_states_keep_a_way_back", "sidebar_foot_trust_line_only", "no_demo_choice_on_the_mac", "welcome_glyphs_calm",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


def test_the_shell_checks_round3():
    """SW-08, RT3-03, OWN-08, OWN-18 are checked in browser_shell.cjs; the test there must list them."""
    shell = BROWSER_TEST.read_text(encoding="utf-8")
    for name in ("autofill_unlocks_without_a_tap", "autofill_waits_after_a_failure", "idle_wipe_resets_the_title",
                 "offline_names_the_macbook_lid", "blocked_tailnet_lock_wording"):
        assert f'check("{name}"' in shell, name


# -- review round 3, second fix round (F-2) --------------------------------------------------------------------


def test_review_round3_fix2_in_chromium(live_server):
    """Review round 3, second fix round: a withdrawal the cash book took over reads „Auf Bargeld“ like a transfer and
    sits under „Zwischen deinen Konten“ (SW-02), transfer metas never end in „…“ at 390 px and keep the bank word
    (SW-12), tips on Einstellungen › Sicherheit (OWN-14) and the ended Apple-Pay link (OWN-02)."""
    report = _run_browser(ROUND3_C_TEST, live_server, timeout=300)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "cash_book_row_reads_auf_bargeld", "cash_book_under_zwischen_deinen_konten", "cash_book_sheet_note",
        "cash_book_left_out_of_day_sum", "cash_book_without_field_unchanged", "transfer_meta_fits_390",
        "transfer_meta_names_the_bank", "tip_row_shows_info_tipp_fix_command", "tip_count_unchanged",
        "tip_without_field_keeps_the_row", "everywhere_switch_ends_the_link", "emergency_says_the_link_ended",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


def test_one_name_for_the_enable_banking_admin_page():
    """OWN-17: the app says „Control Panel von Enable Banking“, like the server texts, the guide and the Terminal."""
    found = [f"{path.relative_to(ROOT)}:{n}" for path in _web_sources()
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if "Kontrollzentrum" in line]
    assert found == []
    for name in ("app.js", "pages/mehr.js", "pages/verbindungen.js"):
        assert "Control Panel von Enable Banking" in (WEB / name).read_text(encoding="utf-8"), name


def test_the_app_says_the_wallet_link_ends():
    """OWN-02: the Notfall-Sperre result and „Überall abmelden“ say the Apple-Pay link ends; no new one is made."""
    shell = (WEB / "app.js").read_text(encoding="utf-8")
    settings = (WEB / "pages" / "mehr.js").read_text(encoding="utf-8")
    assert '["Apple-Pay-Link beendet (der alte funktioniert nicht mehr)", true]' in shell
    assert '["Apple-Pay-Link ließ sich nicht beenden", false]' in shell
    assert 'label: "Apple-Pay-Link beenden"' in settings and "Apple-Pay-Link erneuer" not in shell + settings


# -- review round 4, web part A ---------------------------------------------------------------------------------


def _css_rule_media(css: str, selector: str) -> list[str]:
    """The @media conditions around each rule whose selector list starts with `selector` (\"\" = top level)."""
    found = []
    depth_media: list[str] = []
    for line in css.splitlines():
        stripped = line.strip()
        if stripped.startswith("@media"):
            depth_media.append(stripped)
        if stripped.startswith(selector):
            found.append(" ".join(m for m in depth_media))
        if stripped == "}" and depth_media and not line.startswith("  "):
            depth_media.pop()
    return found


def test_one_error_card_for_every_page():
    """FR4-10: one errorCard(title, error) in lib/dom.js; no page keeps its own copy, its own retry selector or its CSS."""
    dom = (WEB / "lib" / "dom.js").read_text(encoding="utf-8")
    assert "export function errorCard(title, error)" in dom
    assert 'class="card load-error" role="alert"' in dom and "data-retry>" in dom and "Bitte versuch es gleich noch einmal." in dom
    sources = {rel(p): p.read_text(encoding="utf-8") for p in web_files(".js", ".css")}
    for name, text in sources.items():
        if name.endswith("lib/dom.js"):
            continue
        for gone in ("function errorCard", "function errorNotice", "function errorState", "data-bk-retry", "bu-retry", "vt-retry",
                     ".an-error", ".kt-error", ".bk-error", ".st-error", ".bu-page .bu-error"):
            assert gone not in text, (name, gone)
    for page in ("start", "prognose", "hinweise", "analyse", "jahr", "rueckblick", "vermoegen", "konto", "ziele", "buchungen", "budgets", "vertraege"):
        text = sources[f"kassensturz/web/pages/{page}.js"]
        assert re.search(r'import \{[^}]*\berrorCard\b[^}]*\} from "\.\./lib/dom\.js";', text), page
    assert 'errorCard("Die Buchungen konnten nicht geladen werden.", error)' in sources["kassensturz/web/pages/buchungen.js"]
    assert ".load-error-title svg" in sources["kassensturz/web/styles.css"]


def test_segment_labels_never_clip_the_hit_area():
    """PH-01/PH-12: the label is a span that ends in „…"; the button never clips, so ::after gives 44 px; the track grows."""
    dom = (WEB / "lib" / "dom.js").read_text(encoding="utf-8")
    assert dom.count('<span class="seg-label">${o.label}</span>') == 2
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    block = css[css.index(".segmented {"):css.index(".seg-thumb {")]
    assert "min-height: 36px" in block and "height: 36px" not in block.replace("min-height: 36px", "")
    button = block[block.index(".segmented button {"):]
    button = button[:button.index("}")]
    assert "overflow: visible" in button and "text-overflow" not in button and "min-height: 32px" in button
    assert ".segmented .seg-label { display: block; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }" in css
    assert ".segmented button::after { content: \"\"; position: absolute; inset: -6px 0; }" in css


def test_text_fields_ring_only_with_a_fine_pointer():
    """FR4-16: on touch a tapped text field shows the caret, no ring; mouse and keyboard keep it; buttons keep theirs."""
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    assert _css_rule_media(css, ".search-field input:focus-visible") == ["@media (hover: hover) and (pointer: fine) {"]
    assert _css_rule_media(css, ".bk-amount:has(.amount-input:focus-visible)") == ["@media (hover: hover) and (pointer: fine) {"]
    assert ".form-row.as-button:focus-visible {" in css
    assert ".segmented button:focus-visible { outline-offset: -2px; }" in css


def test_one_sentence_end_after_a_short_date():
    """PH-08: sentence() lives in lib/format.js; the generated sentences that end in a date use it (never „Dez..")."""
    fmt = (WEB / "lib" / "format.js").read_text(encoding="utf-8")
    assert "export function sentence(text)" in fmt
    charts = (WEB / "lib" / "charts.js").read_text(encoding="utf-8")
    assert "export { sentence };" in charts and "export function sentence" not in charts
    jahr = (WEB / "pages" / "jahr.js").read_text(encoding="utf-8")
    assert 'range.endsWith(".")' not in jahr and "${sentence(range)}" in jahr and "${sentence(`Rein und raus pro ${words.one}, ${range}`)}" in jahr
    for page in ("konto", "vermoegen"):
        text = (WEB / "pages" / f"{page}.js").read_text(encoding="utf-8")
        assert re.search(r"ariaLabel: sentence\(`", text), page
        assert ", ${compare}.`" not in text, page


def test_rein_und_raus_one_name_one_word_pair():
    """FR4-03: the Ausgaben row and the page it opens are both „Rein und raus"; Rein/Raus name the totals; Hilfe explains it."""
    analyse = (WEB / "pages" / "analyse.js").read_text(encoding="utf-8")
    row = analyse[analyse.index("function yearRow(c)"):]
    row = row[:row.index("\n}\n")]
    assert 'title: "Rein und raus"' in row and "meta: `Die letzten 12 ${c.words.many}`" in row
    assert 'tile("Rein", eurWhole(income), incomeDelta)' in analyse and "Eingenommen minus ausgegeben" not in analyse
    jahr = (WEB / "pages" / "jahr.js").read_text(encoding="utf-8")
    assert '{ text: scoped ? "Rein minus raus, mit eigenen Konten" : "Rein minus raus" }' in jahr and "Eingenommen" not in jahr
    found = [f"{rel(p)}:{n}" for p in web_files(".js") for n, line in code_lines(p) if "Eingenommen" in line]
    assert all(f.startswith("kassensturz/web/pages/analyse.js:") for f in found), found
    assert len(found) == 3, found  # the income categories: hero verb, table head, sentence
    mehr = (WEB / "pages" / "mehr.js").read_text(encoding="utf-8")
    bilanz = mehr.index('["Bilanz", ')
    assert mehr.index('["Rein und raus", "Was in einem Gehaltsmonat auf deine Konten kam und was rausging. Geld zwischen deinen eigenen Konten zählt nicht."]') > bilanz


def test_year_chart_axis_running_and_whole_bilanz():
    """PH-03/PH-04/FR4-04/PH-07/FR4-07 in the sources: the € axis beside the scroller, the edge fade and swipe hint, the
    40 % axis band, the lighter running period, Bilanz = whole Rein − whole Raus, and the area from the 0 € line."""
    charts = (WEB / "lib" / "charts.js").read_text(encoding="utf-8")
    for cap in ("Math.min(64,", "Math.min(70,", "Math.min(76,"):
        assert cap not in charts, cap
    assert charts.count("Math.min(Math.round(width * 0.4), ") == 3
    assert 'class="running" fill-opacity="0.45"' in charts and '${d.running ? ", läuft noch" : ""}' in charts
    assert 'if (d.running) rows.push({ name: "läuft noch", muted: true });' in charts
    assert "const areaY = lo < 0 && hi > 0 ? Math.min(baseY, Math.max(top, y(0))) : baseY;" in charts
    jahr = (WEB / "pages" / "jahr.js").read_text(encoding="utf-8")
    assert 'data-an-year-axis aria-hidden="true"' in jahr and 'axis: view.querySelector("[data-an-year-axis]")' in jahr
    assert "running: Boolean(t.running)" in jahr and '"wische für frühere, tippe einen\\u00a0an"' in jahr
    assert 'scroller.classList.toggle("has-more", scroller.scrollLeft > 1)' in jahr
    assert "wholeCents(income) - wholeCents(expenses) + wholeCents(left - income + expenses)" in (WEB / "pages" / "analyse.js").read_text(encoding="utf-8")
    assert "eurWhole(t.left)" not in jahr and "eurWhole(totals.left)" not in jahr
    css = (WEB / "pages" / "analyse.css").read_text(encoding="utf-8")
    assert ".an-page .chart-scroll.wide > .chart { min-width: calc(12 * 44px); }" in css
    assert "mask-image: linear-gradient(to right, transparent 0, #000 28px)" in css


# -- review round 4, web part B ------------------------------------------------------------------------------


def test_review_round4_web_b_in_chromium(live_server):
    """Review round 4, web part B: year ranges (FR4-02), „Letzte Buchungen" (FR4-05), long text values (FR4-06), a plain
    cash withdrawal (FR4-09), the Bargeld sheet (RN4-04), the scoped Bilanz (RN4-02), not found at one height (FR4-11),
    a past Rückblick (FR4-12), the Finanzguru way (FR4-13), „Details" (FR4-14), short sheet titles (FR4-15), Rhythmus
    with undo (FR4-17), depot positions (FR4-18), Apple-Pay metas (FR4-19), the desktop card (FR4-21), large text
    (PH-02, PH-10, PH-11), menus in the safe area (PH-05), the dimmed button (PH-09) and short pages (PH-13)."""
    report = _run_browser(ROUND4_B_TEST, live_server, timeout=420)
    failed = {name: value for name, value in report["checks"].items() if value is not True}
    assert report["errors"] == []
    assert failed == {}
    assert report["csp"] == []
    expected = {
        "period_label_names_both_years", "konto_says_letzte_buchungen", "form_text_value_ends_in_ellipsis",
        "withdrawal_sheet_names_the_cash_book", "cash_sheet_waits_for_the_bank", "finanzguru_button_leads_to_the_import",
        "scoped_bilanz_never_davon", "not_found_one_height", "review_past_month_has_none", "security_details_disclosure",
        "short_sheet_titles_centred_feet", "rhythm_undo_and_mismatch_line", "depot_reads_name_value_details",
        "wallet_meta_time_only_today", "dimmed_button_is_aria_disabled", "short_page_compact_title",
        "large_text_no_sideways_scroll", "setting_value_room_at_138", "stacked_head_keeps_a_gap", "menu_inside_the_safe_area",
        "desktop_card_left_aligned",
    }
    assert expected <= set(report["checks"]), expected - set(report["checks"])


def test_round4_web_b_texts():
    """Round 4, web part B in the sources: „Buchungen" on the account page, the cash-account words in the sheet and the
    glossary, the Finanzguru how-to, the depot's spoken order and the dimmed button's aria-disabled."""
    konto = (WEB / "pages" / "konto.js").read_text(encoding="utf-8")
    assert "Umsätze ansehen" not in konto and "Letzte Umsätze" not in konto and "Noch keine Umsätze" not in konto
    assert 'title: "Ältere Umsätze importieren"' in konto  # the bank's own word stays where it names the bank's file
    assert '<span class="sr-only">, Wert ${eur(p.value_cents)}</span>' in konto and '<span class="end" aria-hidden="true">' in konto
    middle = "Zähl darum Geld aus einer Abhebung, die noch nicht unter Buchungen steht,"
    assert middle in (WEB / "pages" / "verbindungen.js").read_text(encoding="utf-8")
    mehr = (WEB / "pages" / "mehr.js").read_text(encoding="utf-8")
    assert middle in mehr and '${head("Finanzguru")}' in mehr and ">Weiter zum Import</a>" in (WEB / "pages" / "verbindungen.js").read_text(encoding="utf-8")
    assert '.ms-details-btn::after' not in (WEB / "pages" / "mehr.css").read_text(encoding="utf-8")
    dom = (WEB / "lib" / "dom.js").read_text(encoding="utf-8")
    assert 'else button.setAttribute("aria-disabled", "true");' in dom and "safeAreaInsets()" in dom
    assert '.is-incomplete[aria-disabled="true"]:not(:disabled):not(.loading) { pointer-events: auto; }' in (WEB / "styles.css").read_text(encoding="utf-8")


def test_round4_fix2_web_sources():
    """F2-web: swipe, title room, axis width first, hyphenation at large text only, focus ring, bar buttons."""
    analyse_css = (WEB / "pages" / "analyse.css").read_text(encoding="utf-8")
    assert ".an-page .chart-scroll > .chart { touch-action: pan-x pan-y; }" in analyse_css
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "headerCheck" not in app and 'navbar.classList.toggle("is-stuck", !entry.isIntersecting && entry.boundingClientRect.top < height)' in app
    assert 'view.style.setProperty("--title-room", `${need - max}px`)' in app and "fitSettingRows(document.body)" in app
    styles = (WEB / "styles.css").read_text(encoding="utf-8")
    assert '#view::after { content: ""; display: block; height: var(--title-room, 0px); }' in styles
    assert ".sheet-head .sheet-lead .btn, .sheet-head .sheet-trail .btn { font-size: min(1rem, 22px); }" in styles
    assert ":root.large-text .ws-name { hyphens: auto; -webkit-hyphens: auto; }" in styles
    assert "\n.ws-name { hyphens: auto" not in styles and ".item.setting.stack-value > .value { order: 5;" in styles
    vertraege = (WEB / "pages" / "vertraege.css").read_text(encoding="utf-8")
    assert ".vt-price-text { overflow-wrap: break-word; }" in vertraege and ":root.large-text .vt-price-text { hyphens: auto;" in vertraege
    vermoegen = (WEB / "pages" / "vermoegen.css").read_text(encoding="utf-8")
    assert ":root.large-text .kt-page .kt-bucket-head > :first-child { hyphens: auto;" in vermoegen
    ring = vermoegen.index(".kt-sheet .kt-amount:has(.amount-input:focus-visible)")
    assert "@media (hover: hover) and (pointer: fine) {" in vermoegen[ring - 80:ring]
    charts = (WEB / "lib" / "charts.js").read_text(encoding="utf-8")
    first_axis = charts.index("if (outside) axis.style.width = ")
    assert first_axis < charts.index("const width = Math.max(240, element.clientWidth || 320);", first_axis)
    jahr = (WEB / "pages" / "jahr.js").read_text(encoding="utf-8")
    assert 'errorCard("„Rein und raus“ konnte nicht geladen werden.", error)' in jahr and "Der Überblick konnte" not in jahr
    assert 'tile("Eigene Konten", own(totals), { text: "an und von deinen anderen Konten" })' in jahr
    analyse = (WEB / "pages" / "analyse.js").read_text(encoding="utf-8")
    assert "const left = shownBilanz({ income, expenses: isCents(r.expenses) ? r.expenses : 0, left: bilanzOf(r, scoped) });" in analyse
    assert analyse.count("rangeEnds(") == 2 and "bis ${dateShortDE(" not in analyse
    mehr = (WEB / "pages" / "mehr.js").read_text(encoding="utf-8")
    assert 'ruleTab?.querySelector(".seg-label") || ruleTab' in mehr and "ruleTab.textContent =" not in mehr
