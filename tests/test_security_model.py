"""Guard rails of the read-only design (docs/security-model.md §3.2, §3.3, §3.16).

Kassensturz can move no money by construction: the code that could is absent, and these tests fail
as soon as someone adds it back. They are also the update gate: `update-mac.command` runs the
*installed* copy of this file against a new program tree before any of its code runs:

    KASSENSTURZ_SCAN_ROOT=/path/to/new/tree python -E -s -m pytest -q -p no:cacheprovider \\
        <installed program>/tests/test_security_model.py

With KASSENSTURZ_SCAN_ROOT set, the new tree is only read as text: nothing from it is imported or
run, and only the standard library is used. `violations(root)` returns every static finding as a
one-line description, for a scanner that wants them without pytest. The runtime checks
at the end run only against the tree this file belongs to.
"""

from __future__ import annotations

import ast
import os
import re
import tomllib
from pathlib import Path

import pytest

SCAN_ROOT = os.environ.get("KASSENSTURZ_SCAN_ROOT")
ROOT = Path(SCAN_ROOT).resolve() if SCAN_ROOT else Path(__file__).resolve().parents[1]
own_tree = pytest.mark.skipif(bool(SCAN_ROOT), reason="runtime checks run only against the installed tree")

READ_ONLY_CONNECTORS = {"enablebanking"}

# Libraries that log in to banks or brokers, send mail, open websockets or build payment files.
FORBIDDEN_MODULES = {
    "fints", "dkb_robo", "selenium", "seleniumbase", "websockets", "websocket", "pytr", "imaplib", "smtplib", "poplib",
    "sepaxml", "mt940", "curl_cffi", "playwright", "pyppeteer",
}
# Code that moves money or trades, or that asks the owner for an approval or a code.
FORBIDDEN_TOKENS = (
    "/payments", "simpleCreateOrder", "sepa_transfer", "sepa_debit", "createSavingsPlan", "payout", "cancelOrder",
    "def ask", ".waiting(", "EPC069", "GiroCode", "BCD\\n",
)
# Only kassensturz/net.py may talk HTTP (security-model §3.16).
HTTP_MODULES = {
    "requests", "urllib.request", "urllib3", "http.client", "httpx", "aiohttp", "pycurl", "curl_cffi", "ftplib",
    "telnetlib", "xmlrpc.client", "smtplib", "imaplib", "poplib", "websocket", "websockets",
}
NET_MODULE = "kassensturz/net.py"
# Terminal-only modules that may use http.client for one thing: asking the local server for
# /api/health (setup). Only HTTPConnection to a loopback literal, never HTTPS, never another host.
LOCAL_HTTP_ONLY = {"kassensturz/setup_mac.py": {"http.client"}}
# Narrow exceptions outside the server package: the read-only Yahoo fetcher talks IMAP (its own rules are in
# tests/test_mail_guard.py), and the Docker test copy's start script fetches the public program from GitHub (it never
# runs on the Mac, and its file name cannot be imported).
MODULE_EXCEPTIONS = {"kassensturz_mail/": {"imaplib"}, "docker-entrypoint.py": {"urllib.request"}}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Packages that must never be in the lockfile (security-model §3.2).
FORBIDDEN_PACKAGES = {"fints", "sepaxml", "mt-940", "dkb-robo", "seleniumbase", "selenium", "curl-cffi"}

PROMPT_TOKENS = ("one-time-code", "photoTAN", "/answer", "prompt.kind")
TAN = re.compile(r"\bTAN\b")  # case-sensitive: "Tankstelle" passes
BANK_APP_SCHEME = re.compile(r"(?<![A-Za-z0-9+.-])(dkb|dkbbanking|dkb-banking|traderepublic|trade-republic|tr|paypal|n26|"
                             r"sparkasse|comdirect|ing)://", re.I)
APP_OPEN = "-App öffnen"
APP_OPEN_ALLOWED = {"kassensturz/web/pages/verbindungen.js"}  # the consent sheet: "DKB-App öffnen" for the AIS consent
WEB_SUFFIXES = {".js", ".mjs", ".html", ".css", ".json", ".webmanifest", ".svg", ".txt"}
# Web files exempt from the prompt scan. Empty: the job prompt renderer in web/lib/jobs.js is gone
# (web item `remove-prompt-ui`), so every web file is scanned.
PENDING_WEB_CLEANUP: set[str] = set()

EB_ROUTES = {
    ("GET", "/aspsps"), ("POST", "/auth"), ("POST", "/sessions"), ("GET", "/sessions/{id}"), ("DELETE", "/sessions/{id}"),
    ("GET", "/accounts/{id}/balances"), ("GET", "/accounts/{id}/transactions"), ("GET", "/accounts/{id}/details"),
    ("GET", "/application"),
}
OUTBOUND = {
    "EB_HOST": "api.enablebanking.com",
    "EB_BASE": "https://api.enablebanking.com",
    "PUSH_HOSTS": ("web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com"),
    "PUSH_HOST_SUFFIXES": (".notify.windows.com",),
}
FORBIDDEN_ROUTE_WORDS = ("/answer", "authorize/complete", "payment", "sepa", "ueberweis", "überweis")


# -- reading the tree ---------------------------------------------------------------------------


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def python_files(root: Path = ROOT) -> list[Path]:
    """Every Python file of the tree except the tests. The server runs with the program folder on its import path,
    so code in any folder (also a new one next to kassensturz/) or a new top-level file is importable."""
    out = []
    for path in root.rglob("*.py"):
        parts = path.relative_to(root).parts
        if parts[0] == "tests" or any(part in ("__pycache__", ".venv", ".git") for part in parts):
            continue
        out.append(path)
    return sorted(out)


def web_files(root: Path = ROOT) -> list[Path]:
    web = root / "kassensturz" / "web"
    return sorted(p for p in web.rglob("*") if p.is_file() and p.suffix.lower() in WEB_SUFFIXES)


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _tree(path: Path) -> ast.AST:
    return ast.parse(_source(path), filename=str(path))


def _imported_modules(tree: ast.AST) -> set[str]:
    """Every module an import statement, importlib.import_module() or __import__() names."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            if name in ("import_module", "__import__", "find_spec") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value)
    return found


def _matches(module: str, names: set[str]) -> bool:
    return any(module == n or module.startswith(n + ".") for n in names)


def _non_local_http(tree: ast.AST) -> list[str]:
    """In a LOCAL_HTTP_ONLY module: HTTPS or a connection to anything but a loopback literal."""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
        if name == "HTTPSConnection":
            out.append("opens an HTTPS connection")
        elif name == "HTTPConnection":
            host = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "host"), None)
            if not (isinstance(host, ast.Constant) and host.value in LOOPBACK):
                out.append("opens an HTTP connection to a non-loopback host")
    return out


# -- the static checks (usable without pytest) --------------------------------------------------


def connector_violations(root: Path = ROOT) -> list[str]:
    out = []
    classes: dict[str, str] = {}
    for path in python_files(root):
        for node in ast.walk(_tree(path)):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {b.id if isinstance(b, ast.Name) else b.attr if isinstance(b, ast.Attribute) else "" for b in node.bases}
            type_value = None
            for stmt in node.body:
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
                if any(isinstance(t, ast.Name) and t.id == "type" for t in targets) and isinstance(stmt.value, ast.Constant):
                    type_value = stmt.value.value
            if "Connector" in bases:
                classes[node.name] = type_value
                if type_value not in READ_ONLY_CONNECTORS:
                    out.append(f"{_rel(path, root)}: connector {node.name} has type {type_value!r}")
    sync = root / "kassensturz" / "sync.py"
    mapping = None
    if sync.is_file():
        for node in ast.walk(_tree(sync)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            if any(isinstance(t, ast.Name) and t.id == "CONNECTORS" for t in targets):
                mapping = node.value
    if not isinstance(mapping, ast.Dict):
        return out + ["kassensturz/sync.py: CONNECTORS must be a literal dict"]
    keys = []
    for key, value in zip(mapping.keys, mapping.values, strict=True):
        if not (isinstance(key, ast.Constant) and isinstance(value, ast.Name)):
            out.append("kassensturz/sync.py: CONNECTORS entries must be \"type\": ClassName")
            continue
        keys.append(key.value)
        if classes.get(value.id) != key.value:
            out.append(f"kassensturz/sync.py: CONNECTORS[{key.value!r}] is {value.id}, a connector of type {classes.get(value.id)!r}")
    if set(keys) != READ_ONLY_CONNECTORS:
        out.append(f"kassensturz/sync.py: CONNECTORS has {sorted(keys)}")
    return out


def money_violations(root: Path = ROOT) -> list[str]:
    out = []
    for path in python_files(root):
        rel, text = _rel(path, root), _source(path)
        tree = _tree(path)
        local_only = LOCAL_HTTP_ONLY.get(rel, set())
        allowed = set().union(*(names for prefix, names in MODULE_EXCEPTIONS.items()
                                if rel == prefix or (prefix.endswith("/") and rel.startswith(prefix))))
        for module in sorted(_imported_modules(tree)):
            if _matches(module, allowed):
                continue
            if _matches(module, FORBIDDEN_MODULES):
                out.append(f"{rel}: imports {module}")
            if _matches(module, HTTP_MODULES) and rel != NET_MODULE and not _matches(module, local_only):
                out.append(f"{rel}: imports {module} (only {NET_MODULE} may talk HTTP)")
        if local_only:
            out.extend(f"{rel}: {problem}" for problem in _non_local_http(tree))
        for token in FORBIDDEN_TOKENS:
            if token in text:
                out.append(f"{rel}: contains {token!r}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "BCD\n" in node.value:
                out.append(f"{rel}: contains an EPC QR payload (BCD + newline)")
        for token in ("secret=True", "verify=False"):
            if token in text.replace(" ", ""):
                out.append(f"{rel}: contains {token!r}")
    return out


def prompt_violations_backend(root: Path = ROOT) -> list[str]:
    out = []
    for path in python_files(root):
        rel, text = _rel(path, root), _source(path)
        # (The word TAN alone is not checked here: protective texts such as owner rule 2,
        # "Kassensturz fragt nie nach PIN, TAN …", may say it. The prompt machinery itself is.)
        for token in PROMPT_TOKENS + (APP_OPEN,):
            if token in text:
                out.append(f"{rel}: contains {token!r}")
        if BANK_APP_SCHEME.search(text):
            out.append(f"{rel}: contains a bank-app URL scheme")
        for node in ast.walk(_tree(path)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("ask", "waiting", "done_waiting"):
                out.append(f"{rel}: defines {node.name}()")
    jobs = root / "kassensturz" / "jobs.py"
    if jobs.is_file():
        for node in ast.walk(_tree(jobs)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "answer":
                out.append("kassensturz/jobs.py: defines answer()")
            if isinstance(node, ast.Constant) and node.value == "prompt":
                out.append("kassensturz/jobs.py: has a 'prompt' field")
            if isinstance(node, ast.Attribute) and node.attr == "prompt":
                out.append("kassensturz/jobs.py: has a prompt attribute")
    return out


def prompt_violations_web(root: Path = ROOT, *, skip: set[str] = PENDING_WEB_CLEANUP) -> list[str]:
    out = []
    for path in web_files(root):
        rel = _rel(path, root)
        if rel in skip:
            continue
        text = _source(path)
        for token in PROMPT_TOKENS:
            if token in text:
                out.append(f"{rel}: contains {token!r}")
        if TAN.search(text):
            out.append(f"{rel}: contains the word TAN")
        if BANK_APP_SCHEME.search(text):
            out.append(f"{rel}: contains a bank-app URL scheme")
        if APP_OPEN in text and rel not in APP_OPEN_ALLOWED:
            out.append(f"{rel}: contains {APP_OPEN!r} outside the consent sheet")
    return out


def route_violations(root: Path = ROOT) -> list[str]:
    out = []
    app = root / "kassensturz" / "api" / "app.py"
    if not app.is_file():
        return ["kassensturz/api/app.py is missing"]
    for node in ast.walk(_tree(app)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) and decorator.args):
                continue
            method, path = decorator.func.attr.lower(), decorator.args[0]
            if not (isinstance(path, ast.Constant) and isinstance(path.value, str)):
                continue
            if method == "post" and path.value.rstrip("/") == "/api/connections":
                out.append("api: POST /api/connections exists (connections are made only in the Terminal)")
            if any(word in path.value.lower() for word in FORBIDDEN_ROUTE_WORDS):
                out.append(f"api: route {method.upper()} {path.value}")
    return out


def outbound_violations(root: Path = ROOT) -> list[str]:
    out = []
    net = root / NET_MODULE
    if not net.is_file():
        return [f"{NET_MODULE} is missing"]
    values = {}
    for node in _tree(net).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                continue
    for name, expected in OUTBOUND.items():
        if values.get(name) != expected:
            out.append(f"{NET_MODULE}: {name} changed")
    if set(values.get("EB_ROUTES") or ()) != EB_ROUTES or len(values.get("EB_ROUTES") or ()) != len(EB_ROUTES):
        out.append(f"{NET_MODULE}: EB_ROUTES changed")
    if values.get("ID_PATTERN") != r"[A-Za-z0-9-]{1,64}":
        out.append(f"{NET_MODULE}: ID_PATTERN changed")
    return out


def dependency_violations(root: Path = ROOT) -> list[str]:
    out = []
    lock = root / "uv.lock"
    if not lock.is_file():
        return ["uv.lock is missing"]
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    packages = data.get("package") or []
    for package in packages:
        if package.get("name") in FORBIDDEN_PACKAGES:
            out.append(f"uv.lock: contains {package['name']}")
    own = next((p for p in packages if p.get("name") == "kassensturz"), None)
    if own is None:
        out.append("uv.lock: no kassensturz package")
    else:
        direct = {d.get("name") for d in own.get("dependencies") or []}
        for extra in (own.get("optional-dependencies") or {}).values():
            direct.update(d.get("name") for d in extra)
        if "websockets" in direct:
            out.append("uv.lock: websockets is a direct dependency")
        if direct & FORBIDDEN_PACKAGES:
            out.append(f"uv.lock: direct dependency on {sorted(direct & FORBIDDEN_PACKAGES)}")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
    declared = list(project.get("dependencies") or [])
    for extra, items in (project.get("optional-dependencies") or {}).items():
        declared += items
        if extra == "dkb-web":
            out.append("pyproject.toml: the dkb-web extra is back")
    for requirement in declared:
        name = re.split(r"[<>=!~;\[ ]", requirement, maxsplit=1)[0].strip().lower().replace("_", "-")
        if name in FORBIDDEN_PACKAGES or name == "websockets":
            out.append(f"pyproject.toml: depends on {name}")
    return out


def violations(root: Path = ROOT, *, web_skip: set[str] = PENDING_WEB_CLEANUP) -> list[str]:
    """All static findings for a program tree (empty = nothing forbidden found)."""
    return (connector_violations(root) + money_violations(root) + prompt_violations_backend(root)
            + prompt_violations_web(root, skip=web_skip) + route_violations(root) + outbound_violations(root)
            + dependency_violations(root))


# -- the tests ---------------------------------------------------------------------------------


def test_the_tree_is_there():
    # A scan of an empty or misplaced tree would find nothing and pass; it must not.
    assert (ROOT / "kassensturz" / "__init__.py").is_file(), ROOT
    assert len(python_files()) >= 10 and (ROOT / "kassensturz" / "sync.py").is_file()


def test_only_read_only_connectors():
    assert connector_violations() == []


def test_no_money_moving_code():
    assert money_violations() == []


def test_no_prompt_ui_in_the_backend():
    assert prompt_violations_backend() == []


def test_no_prompt_ui():
    assert prompt_violations_web() == []


def test_no_payment_or_prompt_routes():
    assert route_violations() == []


def test_outbound_allowlist_is_unchanged():
    assert outbound_violations() == []


def test_lockfile_has_no_banking_write_libs():
    assert dependency_violations() == []


def test_the_scanner_finds_what_it_must(tmp_path):
    """The checks themselves work: a tree with each forbidden thing is caught."""
    package = tmp_path / "kassensturz"
    (package / "api").mkdir(parents=True)
    (package / "web" / "lib").mkdir(parents=True)
    (package / "sync.py").write_text("from .connectors.fints import FinTS\nCONNECTORS = {c.type: c for c in (FinTS,)}\n")
    (package / "fints_dkb.py").write_text(
        "import fints\nfrom urllib import request\nimport importlib\nimportlib.import_module('websockets')\n"
        "class FinTS(Connector):\n    type = 'fints'\n    def ask(self):\n        return '/payments'\n"
        "QR = 'BCD\\n001\\n1\\nSCT'\nF = Field('pin', secret=True)\n")
    (package / "api" / "app.py").write_text("@app.post('/api/connections')\ndef c(): pass\n"
                                            "@app.post('/api/jobs/{i}/answer')\ndef a(): pass\n")
    (package / "net.py").write_text("EB_HOST = 'api.enablebanking.com'\nEB_ROUTES = (('POST', '/payments'),)\n")
    (package / "setup_mac.py").write_text("import http.client\nhttp.client.HTTPConnection('127.0.0.1', 48484)\n"
                                          "http.client.HTTPSConnection('evil.example')\nhttp.client.HTTPConnection(host)\n")
    (package / "web" / "lib" / "x.js").write_text('input.autocomplete = "one-time-code"; // TAN eingeben, dkb://open\n')
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["fints>=4", "websockets"]\n'
                                             '[project.optional-dependencies]\ndkb-web = ["dkb-robo"]\n')
    (tmp_path / "uv.lock").write_text('[[package]]\nname = "kassensturz"\ndependencies = [{ name = "websockets" }]\n'
                                      '[[package]]\nname = "fints"\n')
    found = "\n".join(violations(tmp_path))
    for expected in ("CONNECTORS must be a literal dict", "connector FinTS has type 'fints'", "imports fints",
                     "imports urllib.request", "imports websockets", "'/payments'", "'def ask'", "EPC QR payload",
                     "'secret=True'", "POST /api/connections exists", "/answer", "EB_ROUTES changed", "PUSH_HOSTS changed",
                     "one-time-code", "the word TAN", "bank-app URL scheme", "uv.lock: contains fints",
                     "websockets is a direct dependency", "dkb-web extra", "pyproject.toml: depends on fints",
                     "setup_mac.py: opens an HTTPS connection", "setup_mac.py: opens an HTTP connection to a non-loopback"):
        assert expected in found, expected
    assert "Tankstelle" not in found
    assert "setup_mac.py: imports http.client" not in found  # the loopback probe itself is fine
    (package / "web" / "lib" / "ok.js").write_text("// Tankstelle, Tanken\n")
    assert not any("ok.js" in v for v in violations(tmp_path))


# -- runtime checks (the installed tree only) --------------------------------------------------


@own_tree
def test_runtime_connectors_and_jobs():
    from kassensturz.jobs import Job
    from kassensturz.sync import CONNECTORS

    assert set(CONNECTORS) == READ_ONLY_CONNECTORS
    for cls in CONNECTORS.values():
        assert all(not getattr(f, "secret", False) for f in cls.fields)
    job = Job("x", interactive=True)
    assert "prompt" not in job.as_dict()
    assert not any(hasattr(job, name) for name in ("ask", "waiting", "done_waiting", "answer", "prompt"))


@own_tree
def test_runtime_routes(tmp_path):
    from kassensturz.api.app import create_app
    from kassensturz.config import Config
    from kassensturz.db import Database

    db = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path), db=db, scheduler=False)
    routes = {(method, route.path) for route in app.routes for method in getattr(route, "methods", None) or ()}
    assert ("POST", "/api/connections") not in routes
    assert not any(any(w in path for w in FORBIDDEN_ROUTE_WORDS) for _m, path in routes)
    assert ("PATCH", "/api/connections/{connection_id}") in routes
    db.close()


@own_tree
def test_runtime_no_payment_call_gets_out():
    from kassensturz import net
    from kassensturz.connectors.enablebanking import EBClient, EBError

    class NoNetwork:
        def request(self, *args, **kwargs):
            raise AssertionError("network I/O")

    client = EBClient("app-1", "-----BEGIN PRIVATE KEY-----", http=NoNetwork())
    for method, path in (("POST", "/payments"), ("POST", "/payments/x/submit"),
                         ("GET", "/accounts/x%2F..%2F..%2Fpayments/balances")):
        with pytest.raises(EBError):
            client.call(method, path)
        with pytest.raises(net.BlockedRequest):
            net.check(method, "https://api.enablebanking.com" + path)
    assert set(net.EB_ROUTES) == EB_ROUTES
