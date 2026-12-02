"""Guard rails and behaviour of the Yahoo receipts fetcher (docs/build-plan.md §4, security-model §3.24).

The fetcher (`kassensturz_mail/`) can only read: no write command, no mail-sending library, `imaplib` nowhere
else in the program, and the server (`kassensturz/`) never imports the fetcher. `violations(root)` returns
the static findings for a program tree; `kassensturz/update_scan.py` runs the INSTALLED copy of this file
against a new version before any of its code runs (with a stand-in for pytest), so the top of this file
uses only the standard library and pytest, and reads the scanned tree as text.

The behaviour tests below drive the fetcher with a fake `IMAP4_SSL` (EXAMINE only, BODY.PEEK only, the
allowlist and SINCE in every search, the caps, 0600 spool files, the status codes), parse realistic
German and English receipts, and check the server's side: spool import, status, self-check, the
Terminal commands and the LaunchAgent.
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import stat
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAIL = "kassensturz_mail"
SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", ".pytest_cache"}

# IMAP commands that change a mailbox or open it for writing; whole words, case-sensitive.
WRITE_WORDS = re.compile(r"\b(?:STORE|APPEND|COPY|MOVE|EXPUNGE|DELETE|SELECT)\b")
WRITE_TEXT = (".select(", "uid('store'", 'uid("store"', "smtplib")
WRITE_METHODS = {
    "select", "store", "append", "copy", "move", "expunge", "delete", "rename", "create", "subscribe", "unsubscribe",
    "setacl", "deleteacl", "setquota", "setannotation", "xatom", "proxyauth", "enable", "authenticate", "starttls",
    "sendmail", "send_message",
}
NET_MODULES = {"http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "telnetlib", "xmlrpc", "smtplib",
               "poplib", "websocket", "websockets", "nntplib"}
MAIL_MODULES = {"imaplib", "smtplib", "poplib"}
KASSENSTURZ_ALLOWED = {"kassensturz", "kassensturz.engine", "kassensturz.engine.receipts", "kassensturz.engine.text"}


# -- reading a tree (text only) ---------------------------------------------------------------------------


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _python_files(root: Path, top: str | None = None) -> list:
    base = root / top if top else root
    if not base.is_dir():
        return []
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        out += [Path(dirpath) / name for name in sorted(filenames) if name.endswith(".py")]
    return out


def _parse(path: Path):
    source = path.read_text(encoding="utf-8")
    return source, ast.parse(source, filename=str(path))


def _imports(tree: ast.AST) -> set:
    found: set = set()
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


def _top(module: str) -> str:
    return module.split(".")[0]


def _helper_import(module: str) -> bool:
    """From Kassensturz the fetcher may load only the pure text helpers (and the packages around them)."""
    return module in ("kassensturz", "kassensturz.engine") or any(
        module == helper or module.startswith(helper + ".") for helper in ("kassensturz.engine.receipts", "kassensturz.engine.text"))


# -- the static checks (usable without pytest) ------------------------------------------------------------


def fetcher_violations(root: Path = ROOT) -> list:
    """Inside kassensturz_mail/: no write command, no mail-sending or other network library, from
    Kassensturz only the pure text helpers, no computed commands."""
    out = []
    for path in _python_files(root, MAIL):
        rel = _rel(path, root)
        try:
            source, tree = _parse(path)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            out.append(f"{rel}: unreadable")
            continue
        for word in sorted(set(WRITE_WORDS.findall(source))):
            out.append(f"{rel}: contains the IMAP write word {word}")
        squeezed = re.sub(r"\s+", "", source).lower()
        for token in WRITE_TEXT:
            if token in squeezed:
                out.append(f"{rel}: contains {token!r}")
        for module in sorted(_imports(tree)):
            if _top(module) in NET_MODULES:
                out.append(f"{rel}: imports {module}")
            if _top(module) == "kassensturz" and not _helper_import(module):
                out.append(f"{rel}: imports {module} (the fetcher may use only pure text helpers)")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            first = node.args[0] if node.args else None
            literal = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None
            if isinstance(func, ast.Attribute) and name.lower() in WRITE_METHODS:
                out.append(f"{rel}: calls .{name}()")
            if isinstance(func, ast.Attribute) and name == "uid" and literal not in ("SEARCH", "FETCH"):
                out.append(f"{rel}: UID command other than SEARCH or FETCH")
            if name in ("_simple_command", "_command") and literal != "EXAMINE":
                out.append(f"{rel}: raw IMAP command other than EXAMINE")
            if (isinstance(func, ast.Name) and name in ("exec", "eval", "compile", "__import__")) or name == "import_module":
                out.append(f"{rel}: calls {name}()")
            if name in ("getattr", "setattr") and len(node.args) >= 2 and not (
                    isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)
                    and node.args[1].value.lower() not in WRITE_METHODS):
                out.append(f"{rel}: {name}() with a computed or write name")
        # The parsed-code rules shared with the update check (B10): joined literals, FETCH items, raw socket access,
        # escapes inside literals.
        from kassensturz.update_scan import mail_structure_findings

        out.extend(f"{rel}: {text}" for text in mail_structure_findings(source, tree, rel))
    return out


def imaplib_violations(root: Path = ROOT) -> list:
    """`imaplib` only inside kassensturz_mail/; `smtplib` and `poplib` nowhere."""
    out = []
    for path in _python_files(root):
        rel = _rel(path, root)
        try:
            _source, tree = _parse(path)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            continue
        inside = rel.startswith(MAIL + "/")
        for module in sorted(_imports(tree)):
            top = _top(module)
            if top in MAIL_MODULES and not (inside and top == "imaplib"):
                out.append(f"{rel}: imports {module}")
    return out


def server_violations(root: Path = ROOT) -> list:
    """The server package never imports the fetcher (it runs as its own, sandboxed process)."""
    out = []
    for path in _python_files(root, "kassensturz"):
        rel = _rel(path, root)
        try:
            _source, tree = _parse(path)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            continue
        if any(_top(m) == MAIL for m in _imports(tree)):
            out.append(f"{rel}: imports {MAIL}")
    return out


def violations(root: Path = ROOT) -> list:
    """All static findings for a program tree (empty = nothing forbidden found)."""
    root = Path(root)
    return fetcher_violations(root) + imaplib_violations(root) + server_violations(root)


# =========================================================================================================
# The guard rails on this repository
# =========================================================================================================


def test_the_fetcher_is_there():
    assert (ROOT / MAIL / "imap.py").is_file() and (ROOT / MAIL / "senders.txt").is_file()
    assert len(_python_files(ROOT, MAIL)) >= 6


def test_this_tree_has_no_mail_violation():
    assert violations(ROOT) == []


@pytest.mark.parametrize("snippet, expected", [
    ("conn.select('INBOX')\n", "calls .select()"),
    ("conn.select ('INBOX', readonly=True)\n", "'.select('"),
    ("conn.uid('store', '1', '+FLAGS', '(\\\\Seen)')\n", "uid('store'"),
    ("conn.uid(\"STORE\", '1', '+FLAGS', 'x')\n", "write word STORE"),
    ("conn.store('1', '+FLAGS', '(\\\\Deleted)')\n", "calls .store()"),
    ("conn.expunge()\n", "calls .expunge()"),
    ("conn.append('INBOX', None, None, b'x')\n", "calls .append()"),
    ("conn.copy('1', 'Archiv')\n", "calls .copy()"),
    ("conn.move('1', 'Archiv')\n", "calls .move()"),
    ("conn.delete('Archiv')\n", "calls .delete()"),
    ("conn.xatom('X')\n", "calls .xatom()"),
    ("conn._simple_command('SEL' + 'ECT', 'INBOX')\n", "raw IMAP command other than EXAMINE"),
    ("name = 'FETCH'\nconn.uid(name, '1', '(BODY[])')\n", "UID command other than SEARCH or FETCH"),
    ("COMMAND = 'EXPUNGE'\n", "write word EXPUNGE"),
    ("COMMAND = 'APPEND'\n", "write word APPEND"),
    ("COMMAND = 'DELETE'\n", "write word DELETE"),
    ("COMMAND = 'MOVE'\n", "write word MOVE"),
    ("COMMAND = 'COPY'\n", "write word COPY"),
    ("import smtplib\n", "imports smtplib"),
    ("# sends with smtplib later\n", "'smtplib'"),
    ("from urllib.request import urlopen\n", "imports urllib.request"),
    ("import http.client\n", "imports http.client"),
    ("from kassensturz.db import Database\n", "imports kassensturz.db"),
    ("from kassensturz import security\n", "imports kassensturz.security"),
    ("getattr(conn, 'sel' + 'ect')('INBOX')\n", "getattr() with a computed or write name"),
    ("getattr(conn, 'store')('1')\n", "getattr() with a computed or write name"),
    ("exec('x = 1')\n", "calls exec()"),
])
def test_the_fetcher_rules_find_write_code(tmp_path, snippet, expected):
    (tmp_path / MAIL).mkdir()
    (tmp_path / MAIL / "evil.py").write_text(snippet, encoding="utf-8")
    found = violations(tmp_path)
    assert found and any(expected in item for item in found), found


@pytest.mark.parametrize("rel, source, expected", [
    ("kassensturz/connectors/mail.py", "import imaplib\n", "imports imaplib"),
    ("kassensturz/api/x.py", "from imaplib import IMAP4_SSL\n", "imports imaplib"),
    ("docker-entrypoint.py", "import imaplib\n", "imports imaplib"),
    ("tests/test_x.py", "import imaplib\n", "imports imaplib"),
    ("kassensturz_mail/x.py", "import poplib\n", "imports poplib"),
    ("kassensturz/sync.py", "import kassensturz_mail.fetch\n", "imports kassensturz_mail"),
    ("kassensturz/x.py", "from kassensturz_mail import imap\n", "imports kassensturz_mail"),
    ("kassensturz/y.py", "import importlib\nimportlib.import_module('kassensturz_mail')\n", "imports kassensturz_mail"),
])
def test_imaplib_only_in_the_fetcher_and_the_server_never_imports_it(tmp_path, rel, source, expected):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    found = violations(tmp_path)
    assert any(expected in item for item in found), found


# B10: the reviewer's probes (scratchpad r3/probe_scan.py) — each one passed both checkers before.
PROBES = [
    ('conn.uid("FETCH", "1", "(UID BODY[])")\n', "BODY[…] statt BODY.PEEK[…]"),
    ('conn.uid("FETCH", "1", "(RFC822)")\n', "RFC822 außer RFC822.SIZE"),
    ('conn.uid("FETCH", "1", "(RFC822.TEXT)")\n', "RFC822 außer RFC822.SIZE"),
    ('conn.uid("FETCH", "1", "(UID BINARY[1])")\n', "BODY[…] statt BODY.PEEK[…]"),
    ('conn.send(b"A9 UID \\x53TORE 1 +FLAGS (\\\\Deleted)\\r\\n")\n', "„.send“"),
    ('conn.sslobj.write(b"A9 UID \\x53TORE 1 +FLAGS.SILENT (\\\\Seen)\\r\\n")\n', "„.sslobj“"),
    ('conn.sslobj.write(b"A9 UID \\x53TORE 1 +FLAGS.SILENT (\\\\Seen)\\r\\n")\n', "„.write“"),
    ('conn.send(b"A9 UID \\x53TORE 1")\n', "Escape-Folge"),
    ('conn.send(b"A9 UID \\123TORE 1")\n', "Escape-Folge"),
    ('WORD = "STO" "RE"\n', "IMAP-Befehl, der das Postfach ändert: STORE"),
    ('WORD = ("SEL"\n        "ECT")\n', "IMAP-Befehl, der das Postfach ändert: SELECT"),
    ("conn.sock.sendall(b'x')\n", "„.sock“"),
    ("conn.readline()\n", "„.readline“"),
    ("conn.file.write(b'x')\n", "„.file“"),
    ("tag = conn._new_tag()\n", "„._new_tag“"),
]


@pytest.mark.parametrize("snippet, expected", PROBES)
def test_the_fetcher_rules_find_raw_access_hidden_words_and_marking_fetches(tmp_path, snippet, expected):
    """Both checkers (this test's own and the update check's) refuse each probe (security-model §1.1)."""
    import ast

    from kassensturz import update_scan

    (tmp_path / MAIL).mkdir()
    (tmp_path / MAIL / "evil.py").write_text(snippet, encoding="utf-8")
    found = violations(tmp_path)
    assert found and any(expected in item for item in found), found
    scan = update_scan.mail_rule_findings(snippet, ast.parse(snippet), f"{MAIL}/evil.py")
    assert any(expected in item for item in scan), scan


def test_the_explicit_exceptions_stay_narrow(tmp_path):
    """imap.py's own `_send` and the spool's `os.write` are the only allowed uses of those names."""
    import ast

    from kassensturz import update_scan

    allowed = {"imap.py": "def _send(self):\n    return self._conn.readline\n",
               "spool.py": "import os\n\ndef put(fd, data):\n    return os.write(fd, data)\n"}
    for name, source in allowed.items():
        assert update_scan.mail_structure_findings(source, ast.parse(source), f"{MAIL}/{name}") == []
    refused = {"imap.py": "def other(self):\n    return self._conn.readline\n",
               "spool.py": "def put(handle, data):\n    return handle.write(data)\n",
               "fetch.py": "import os\n\ndef put(fd, data):\n    return os.write(fd, data)\n"}
    for name, source in refused.items():
        assert update_scan.mail_structure_findings(source, ast.parse(source), f"{MAIL}/{name}"), name


def test_imaplib_inside_the_fetcher_is_allowed(tmp_path):
    (tmp_path / MAIL).mkdir()
    (tmp_path / MAIL / "imap.py").write_text("import imaplib\nimport ssl\n", encoding="utf-8")
    assert violations(tmp_path) == []


def _run_isolated(code: str) -> dict:
    """Run Python isolated (-I) with only the program folder on the import path; return its JSON output."""
    done = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + code],
                          capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_fetcher_loads_no_database_vault_or_web_code():
    modules = _run_isolated("import json, kassensturz_mail.__main__, kassensturz_mail.fetch\n"
                            "print(json.dumps(sorted(sys.modules)))")
    ours = {m for m in modules if _top(m) == "kassensturz"}
    assert ours <= KASSENSTURZ_ALLOWED, ours - KASSENSTURZ_ALLOWED
    for forbidden in ("sqlite3", "cryptography", "fastapi", "starlette", "requests", "uvicorn", "smtplib", "http.client"):
        assert forbidden not in modules, forbidden


def test_the_server_and_its_terminal_never_load_imaplib_or_the_fetcher():
    modules = _run_isolated(
        "import json, kassensturz.api.app, kassensturz.sync, kassensturz.mail_import, kassensturz.cli_yahoo, "
        "kassensturz.__main__, kassensturz.setup_mac, kassensturz.selfcheck\n"
        "print(json.dumps(sorted(sys.modules)))")
    assert "imaplib" not in modules and "smtplib" not in modules and "poplib" not in modules
    assert not any(_top(m) == MAIL for m in modules)


# =========================================================================================================
# Behaviour: the fetcher against a fake Yahoo
# =========================================================================================================


def _auth(domain: str, result: str = "pass", server: str = "atlas-production.v2.mail.ir2.yahoo.com") -> str:
    return (f"{server}; dkim={result} header.i=@{domain} header.s=s2048; spf=pass smtp.mailfrom={domain}; "
            f"dmarc={result}(p=REJECT) header.from={domain};")


def make_mail(sender: str, subject: str, text: str = "", html: str = "", *, domain: str | None = None,
              auth: str | None = "pass", date_header: str = "Mon, 30 Nov 2026 10:15:00 +0100",
              message_id: str | None = None, extra: tuple = ()) -> bytes:
    """A mail as Yahoo delivers it: Yahoo's Authentication-Results header on top."""
    from email.message import EmailMessage

    msg = EmailMessage()
    domain = domain or sender.rsplit("@", 1)[1].strip(">")
    if auth is not None:
        msg["Authentication-Results"] = _auth(domain, auth)
    for name, value in extra:
        msg[name] = value
    msg["From"] = sender
    msg["To"] = "max.muster@yahoo.de"
    msg["Subject"] = subject
    if date_header:
        msg["Date"] = date_header
    if message_id != "-":  # "-": a mail without a Message-ID
        msg["Message-ID"] = message_id or f"<{abs(hash((sender, subject, text, html)))}@mail.example>"
    msg.set_content(text or "Hallo Max,")
    if html:
        msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


AMAZON = make_mail('"Amazon.de" <bestellbestaetigung@amazon.de>',
                   "Deine Amazon.de-Bestellung von „Anker USB-C Ladekabel“ und 1 weiteren Artikel", "Siehe HTML.",
                   "<p>Hallo Max,</p><p>danke für deine Bestellung. GEHEIMER-TEXT-IM-KÖRPER</p><table>"
                   "<tr><td>Bestellnummer</td><td>302-1234567-1234567</td></tr>"
                   "<tr><td>Gesamtbetrag:</td><td>23,98 €</td></tr></table>",
                   message_id="<amazon-1@amazon.de>")
PAYPAL = make_mail("service@paypal.de", "Sie haben eine Zahlung an Spotify AB gesendet",
                   "Hallo Max Muster,\nSie haben eine Zahlung über 10,99 € EUR an Spotify AB gesendet.\n"
                   "Transaktionscode: 3AB12345CD678901E\nGesamt 10,99 € EUR", message_id="<paypal-1@paypal.de>")
APPLE = make_mail("Apple <no_reply@email.apple.com>", "Deine Rechnung von Apple", "Siehe HTML.",
                  "<table><tr><td>BESTELLNUMMER</td><td>MQ2X7Y8Z9</td></tr><tr><td>iCloud+ mit 50 GB (monatlich)</td>"
                  "<td>0,99 €</td></tr><tr><td>GESAMT</td><td>0,99 €</td></tr></table>", message_id="<apple-1@apple.com>")
UBER = make_mail("Uber Receipts <noreply@uber.com>", "Your Thursday evening trip with Uber",
                 "Thanks for riding, Max\nTotal €14.20\nTrip fare €12.50\nBooking fee €1.70", message_id="<uber-1@uber.com>")
BAHN = make_mail("buchungsbestaetigung@bahn.de", "Ihre Buchungsbestätigung (Auftrag Q7XK2L)",
                 "Auftragsnummer: Q7XK2L\nFahrkarte ICE München – Berlin\nGesamtpreis 59,90 €", message_id="<db-1@bahn.de>")
LIEFERANDO = make_mail("Lieferando.de <info@lieferando.de>", "Deine Bestellung bei Pizzeria Da Mario wurde bestätigt",
                       "Bestellnummer: LD-8F3K2Q\nGesamt 24,50 €", message_id="<ld-1@lieferando.de>")
ZALANDO_ORDER = make_mail("Zalando <info@service-mail.zalando.de>", "Danke für deine Bestellung",
                          "Bestellnummer 10101234567890\nGesamtsumme 89,95 €", message_id="<z-1@zalando.de>")
SPOTIFY = make_mail("Spotify <no-reply@spotify.com>", "Deine Spotify Premium-Quittung",
                    "Gesamt 10,99 €\nBestellnummer 1234567890", message_id="<s-1@spotify.com>")
NETFLIX_PRICE = make_mail("Netflix <info@account.netflix.com>", "Wichtig: Preisanpassung für dein Netflix-Abo",
                          "Ab Januar kostet dein Abo 13,99 € im Monat.", message_id="<n-1@netflix.com>")
EBAY = make_mail("eBay <ebay@ebay.de>", "Bestellbestätigung: Lego Technic 42115",
                 "Sie haben bezahlt: 349,99 EUR\nBestellnummer: 12-34567-89012", message_id="<e-1@ebay.de>")
AMAZON_COM = make_mail("Amazon.com <auto-confirm@amazon.com>", "Your Amazon.com order #112-1234567-1234567",
                       "Order Total: €25.99\nThanks for shopping with us.", message_id="<a-2@amazon.com>")
ZALANDO_AD = make_mail("Zalando <info@service-mail.zalando.de>", "Bis zu 50 % Rabatt – nur heute",
                       "Sneaker jetzt 59,95 €", message_id="<z-ad@zalando.de>")
SPOOFED = make_mail('"Amazon.de" <bestellbestaetigung@amazon.de>', "Deine Bestellung", "Gesamtbetrag: 23,98 €",
                    auth=None, message_id="<spoof-1@evil.example>")
LOOKALIKE = make_mail("rechnung@amazon.de.evil.com", "Deine Bestellung", "Gesamtbetrag: 23,98 €",
                      message_id="<spoof-2@evil.example>")
NEWSLETTER = make_mail("news@example.com", "Deine Bestellung", "Gesamtbetrag: 23,98 €", message_id="<n@example.com>")
TODAY = date(2026, 12, 1)


def _senders():
    from kassensturz_mail import senders

    return senders.load()


class FakeYahoo:
    """imaplib.IMAP4_SSL with the same API the fetcher uses, and a recording of every command."""

    def __init__(self, mailbox=None, *, readonly=True, login_ok=True, uidvalidity=7, sizes=None):
        self.mailbox = dict(mailbox or {})  # uid -> raw bytes
        self.readonly = readonly
        self.login_ok = login_ok
        self.uidvalidity = uidvalidity
        self.sizes = dict(sizes or {})
        self.connections: list = []
        self.commands: list = []

    def __call__(self, host, port, *, ssl_context=None, timeout=None):
        self.connections.append({"host": host, "port": port, "context": ssl_context, "timeout": timeout})
        return _FakeConnection(self)


class _FakeConnection:
    def __init__(self, server: FakeYahoo):
        from kassensturz_mail import imap

        self.server = server
        self.error = imap.imaplib.IMAP4.error
        self.state = "NONAUTH"
        self.is_readonly = False
        self.untagged_responses: dict = {}

    def _log(self, *command):
        self.server.commands.append(tuple(command))

    def login(self, user, password):
        self._log("LOGIN", user)
        if not self.server.login_ok:
            raise self.error(b"[AUTHENTICATIONFAILED] LOGIN Invalid credentials")
        self.state = "AUTH"
        return "OK", [b"LOGIN completed"]

    def _simple_command(self, name, *args):
        self._log(name, *args)
        assert name == "EXAMINE" and self.state == "AUTH" and self.is_readonly
        self.untagged_responses = {"EXISTS": [str(len(self.server.mailbox)).encode()],
                                   "UIDVALIDITY": [str(self.server.uidvalidity).encode()]}
        if self.server.readonly:
            self.untagged_responses["READ-ONLY"] = [b""]
        return "OK", [b"EXAMINE completed"]

    def uid(self, command, *args):
        self._log("UID", command, *args)
        assert self.state == "SELECTED"
        if command == "SEARCH":
            criteria = list(args)
            since = criteria[criteria.index("SINCE") + 1]
            sender = criteria[criteria.index("FROM") + 1].strip('"')
            hits = [str(uid).encode() for uid, raw in sorted(self.server.mailbox.items())
                    if sender in _from_header(raw).lower()]
            assert since
            return "OK", [b" ".join(hits)]
        if command == "FETCH":
            message_set, items = args
            uids = [int(u) for u in message_set.split(",")]
            if "RFC822.SIZE" in items:
                return "OK", [f"{n} (UID {u} RFC822.SIZE {self.server.sizes.get(u, len(self.server.mailbox[u]))})".encode()
                              for n, u in enumerate(uids, 1) if u in self.server.mailbox]
            out = []
            for n, u in enumerate(uids, 1):
                raw = self.server.mailbox.get(u)
                if raw is not None:
                    out += [(f"{n} (UID {u} BODY[]<0> {{{len(raw)}}}".encode(), raw), b")"]
            return "OK", out
        raise AssertionError(command)

    def logout(self):
        self._log("LOGOUT")
        return "BYE", [b"bye"]


def _from_header(raw: bytes) -> str:
    match = re.search(rb"^From: (.*)$", raw, re.M)
    return match.group(1).decode("utf-8", "replace") if match else ""


class Clock:
    def __init__(self, step: float = 0.0):
        self.now = 1000.0
        self.step = step

    def __call__(self):
        self.now += self.step
        return self.now


def _run(spool, yahoo, *, password="abcdefghijklmnop", clock=None, today=TODAY):
    from kassensturz_mail import fetch

    return fetch.run_once(spool, "max.muster@yahoo.de", password_reader=lambda _a: password, factory=yahoo,
                          clock=clock or Clock(), today=today, senders=_senders())


@pytest.fixture
def spool(tmp_path):
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    return data / "mail-spool"


def _files(spool):
    return sorted(p.name for p in spool.iterdir() if p.name.startswith("beleg-"))


def test_a_run_opens_the_box_read_only_and_only_peeks(spool):
    from kassensturz_mail import imap

    yahoo = FakeYahoo({11: AMAZON, 12: PAYPAL, 13: ZALANDO_AD, 14: NEWSLETTER, 15: APPLE})
    status = _run(spool, yahoo)
    assert status["result"] == "ok" and status["found"] == 3 and status["read"] == 4, status
    connection = yahoo.connections[0]
    assert (connection["host"], connection["port"]) == ("imap.mail.yahoo.com", 993)
    context = connection["context"]
    assert context.check_hostname is True and context.verify_mode.name == "CERT_REQUIRED"
    names = [c[0] for c in yahoo.commands]
    assert names[0] == "LOGIN" and names[1] == "EXAMINE" and names[-1] == "LOGOUT"
    assert ("EXAMINE", "INBOX") in yahoo.commands
    allowed = {s.domain for s in _senders()}
    for command in yahoo.commands:
        if command[0] == "UID":
            assert command[1] in ("SEARCH", "FETCH")
        if command[:2] == ("UID", "SEARCH"):
            assert command[2] == "SINCE" and command[4] == "FROM" and len(command) == 6
            assert command[5].strip('"') in allowed
        if command[:2] == ("UID", "FETCH"):
            assert command[3] in (imap.SIZE_ITEMS, imap.BODY_ITEMS)
            assert "BODY[" not in command[3].replace("BODY.PEEK[", "")
    assert not any(c[0] in ("SELECT", "STORE", "EXPUNGE", "APPEND", "COPY", "MOVE") for c in yahoo.commands)
    # Every allowlisted sender searched, and nothing else.
    assert {c[5].strip('"') for c in yahoo.commands if c[:2] == ("UID", "SEARCH")} == allowed


def test_spool_files_are_private_small_and_hold_no_mail_text(spool):
    yahoo = FakeYahoo({1: AMAZON, 2: PAYPAL})
    _run(spool, yahoo)
    assert stat.S_IMODE(os.stat(spool).st_mode) == 0o700
    files = list(spool.iterdir())
    assert {p.name for p in files} >= {"status.json", "state.json"} and len(_files(spool)) == 2
    for path in files:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, path
        text = path.read_text(encoding="utf-8")
        for secret in ("GEHEIMER-TEXT", "abcdefghijklmnop", "max.muster", "bestellbestaetigung@", "Hallo Max"):
            assert secret not in text, (path.name, secret)
    receipt = json.loads((spool / _files(spool)[0]).read_text())
    assert set(receipt) == {"format", "version", "id", "date", "sender_domain", "merchant", "merchant_hint", "kind",
                            "amounts", "total_cents", "order_number", "subject", "fetched_at"}
    assert not any(p.name.startswith(".tmp-") for p in files)


def test_the_next_run_searches_since_the_last_run_and_reads_only_new_mail(spool):
    yahoo = FakeYahoo({1: AMAZON, 2: PAYPAL})
    _run(spool, yahoo, today=date(2026, 11, 30))
    first_since = {c[3] for c in yahoo.commands if c[:2] == ("UID", "SEARCH")}
    assert first_since == {"01-Oct-2026"}  # 60 days back on the very first run
    state = json.loads((spool / "state.json").read_text())
    assert state == {"uidvalidity": 7, "last_uid": 2, "since": "2026-11-30"}
    yahoo.commands.clear()
    yahoo.mailbox[3] = APPLE
    status = _run(spool, yahoo, today=TODAY)
    assert {c[3] for c in yahoo.commands if c[:2] == ("UID", "SEARCH")} == {"29-Nov-2026"}
    bodies = [c for c in yahoo.commands if c[:2] == ("UID", "FETCH") and "PEEK" in c[3]]
    assert [c[2] for c in bodies] == ["3"] and status["found"] == 1
    yahoo.uidvalidity = 8  # the box was rebuilt: UIDs start again, nothing is skipped by mistake
    yahoo.commands.clear()
    _run(spool, yahoo, today=TODAY)
    assert {c[2] for c in yahoo.commands if c[:2] == ("UID", "FETCH") and "PEEK" in c[3]} == {"1", "2", "3"}


def test_at_most_200_mails_per_run_then_the_next_run_continues(spool):
    from kassensturz_mail import fetch

    many = {uid: make_mail("service@paypal.de", "Sie haben eine Zahlung an Laden gesendet", "Gesamt 1,00 €",
                           message_id=f"<p{uid}@paypal.de>") for uid in range(1, 251)}
    yahoo = FakeYahoo(many)
    status = _run(spool, yahoo)
    bodies = [c for c in yahoo.commands if c[:2] == ("UID", "FETCH") and "PEEK" in c[3]]
    assert len(bodies) == fetch.MAX_MAILS == 200
    assert status["result"] == "partial" and status["more"] is True and status["found"] == 200
    state = json.loads((spool / "state.json").read_text())
    assert state["last_uid"] == 200 and state["since"] == "2026-10-02"  # not moved on: more is waiting
    yahoo.commands.clear()
    status = _run(spool, yahoo)
    bodies = [c for c in yahoo.commands if c[:2] == ("UID", "FETCH") and "PEEK" in c[3]]
    assert len(bodies) == 50 and status["result"] == "ok"


def test_mails_over_2_mb_are_never_fetched(spool):
    yahoo = FakeYahoo({1: AMAZON, 2: PAYPAL}, sizes={1: 3 * 1024 * 1024})
    status = _run(spool, yahoo)
    bodies = [c[2] for c in yahoo.commands if c[:2] == ("UID", "FETCH") and "PEEK" in c[3]]
    assert bodies == ["2"] and status["too_large"] == 1 and status["found"] == 1


def test_a_run_stops_after_60_seconds(spool, monkeypatch):
    from kassensturz_mail import fetch

    yahoo = FakeYahoo({uid: make_mail("service@paypal.de", "Sie haben eine Zahlung an Laden gesendet", "Gesamt 1,00 €",
                                      message_id=f"<q{uid}@paypal.de>") for uid in range(1, 6)})
    status = _run(spool, yahoo, clock=Clock(step=3.0))  # three seconds per step: the searches use up the minute
    assert status["result"] == "partial" and status["more"] is True and status["read"] == 0
    searches = [c for c in yahoo.commands if c[:2] == ("UID", "SEARCH")]
    assert 0 < len(searches) < len(_senders()) and yahoo.commands[-1] == ("LOGOUT",)
    # Time runs out between mails: what was read is kept, the rest waits for the next run.
    yahoo.commands.clear()
    clock = Clock()
    real_uid = _FakeConnection.uid

    def uid(self, command, *args):
        result = real_uid(self, command, *args)
        if command == "FETCH" and args[0] == "3" and "PEEK" in args[1]:
            clock.now += fetch.MAX_SECONDS  # reading mail 3 took a minute
        return result

    monkeypatch.setattr(_FakeConnection, "uid", uid)
    status = _run(spool, yahoo, clock=clock)
    assert status["result"] == "partial" and status["read"] == 3
    assert json.loads((spool / "state.json").read_text())["last_uid"] == 3


def test_the_hard_time_limit_keeps_what_was_written(spool, monkeypatch):
    from kassensturz_mail import fetch, parse

    yahoo = FakeYahoo({1: AMAZON, 2: PAYPAL, 3: APPLE})
    real = parse.parse_message
    calls = {"n": 0}

    def slow(raw, senders, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise fetch.TimeLimit()  # what the alarm of kassensturz_mail.__main__ raises
        return real(raw, senders, **kwargs)

    monkeypatch.setattr(parse, "parse_message", slow)
    status = _run(spool, yahoo)
    assert status["result"] == "partial" and status["found"] == 1
    assert json.loads((spool / "state.json").read_text())["last_uid"] == 1


def test_a_full_spool_pauses_the_fetcher_before_it_logs_in(spool):
    from kassensturz_mail import spool as spool_module

    spool.mkdir(mode=0o700)
    for n in range(spool_module.MAX_PENDING):
        (spool / f"beleg-{n:032x}.json").write_text("{}")
    yahoo = FakeYahoo({1: AMAZON})
    status = _run(spool, yahoo)
    assert status["result"] == "spool_full" and yahoo.commands == []


def test_no_read_only_confirmation_means_nothing_is_read(spool):
    yahoo = FakeYahoo({1: AMAZON}, readonly=False)
    status = _run(spool, yahoo)
    assert status["result"] == "not_read_only"
    assert not any(c[0] == "UID" for c in yahoo.commands) and _files(spool) == []


def test_a_refused_login_is_a_code_without_yahoos_text(spool):
    yahoo = FakeYahoo({1: AMAZON}, login_ok=False)
    status = _run(spool, yahoo)
    assert status["result"] == "login_failed"
    text = (spool / "status.json").read_text()
    assert "AUTHENTICATIONFAILED" not in text and "Invalid" not in text and "max.muster" not in text


@pytest.mark.parametrize("error, code", [
    ("cert", "tls"), ("ssl", "tls"), ("refused", "network"), ("dns", "network"), ("timeout", "timeout"),
])
def test_connection_problems_map_to_fixed_codes(spool, error, code):
    import socket
    import ssl

    exc = {"cert": ssl.SSLCertVerificationError(1, "certificate verify failed: Hostname mismatch"),
           "ssl": ssl.SSLError("handshake"), "refused": ConnectionRefusedError(61, "refused"),
           "dns": socket.gaierror(8, "nodename nor servname"), "timeout": socket.timeout("timed out")}[error]

    def factory(*_args, **_kwargs):
        raise exc

    assert _run(spool, factory)["result"] == code
    assert json.loads((spool / "status.json").read_text())["result"] == code


def test_a_missing_password_and_a_broken_keychain(spool):
    from kassensturz_mail import fetch
    from kassensturz_mail.imap import MailError

    def missing(_address):
        raise MailError("not_configured")

    status = fetch.run_once(spool, "max.muster@yahoo.de", password_reader=missing, factory=FakeYahoo(),
                            senders=_senders(), today=TODAY)
    assert status["result"] == "not_configured"


def test_an_unsafe_spool_folder_is_never_written(tmp_path):
    target = tmp_path / "anderswo"
    target.mkdir()
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir()
    (data / "mail-spool").symlink_to(target)
    status = _run(data / "mail-spool", FakeYahoo({1: AMAZON}))
    assert status["result"] == "spool_unsafe" and list(target.iterdir()) == []


def test_a_broken_sender_list_reads_nothing(spool, tmp_path):
    from kassensturz_mail import fetch, senders

    bad = tmp_path / "senders.txt"
    bad.write_text("amazon.de Amazon\nnicht eine domain\n", encoding="utf-8")
    with pytest.raises(senders.SendersError):
        senders.load(bad)
    yahoo = FakeYahoo({1: AMAZON})
    original = senders.SENDERS_FILE
    try:
        senders.SENDERS_FILE = bad
        status = fetch.run_once(spool, "max.muster@yahoo.de", password_reader=lambda _a: "abcdefghijklmnop",
                                factory=yahoo, today=TODAY, clock=Clock())
    finally:
        senders.SENDERS_FILE = original
    assert status["result"] == "senders" and yahoo.commands == []


def test_every_status_code_has_a_fixed_german_text():
    from kassensturz import mail_import
    from kassensturz_mail import fetch

    assert set(fetch.CODES) == set(mail_import.TEXTS)
    for text in mail_import.TEXTS.values():
        assert text and text[0].isupper() and text.endswith((".", "?"))


def test_the_login_test_only_logs_in_and_examines():
    from kassensturz_mail import fetch

    yahoo = FakeYahoo({1: AMAZON})
    assert fetch.check_login("max.muster@yahoo.de", "abcdefghijklmnop", factory=yahoo) == "ok"
    assert [c[0] for c in yahoo.commands] == ["LOGIN", "EXAMINE", "LOGOUT"]
    assert fetch.check_login("max.muster@yahoo.de", "abcdefghijklmnop", factory=FakeYahoo(login_ok=False)) == "login_failed"
    assert fetch.check_login("max.muster@yahoo.de", "kurz", factory=FakeYahoo()) == "not_configured"
    assert fetch.check_login("max.muster@yahoo.de", "abcdefghijklmnop", factory=FakeYahoo(readonly=False)) == "not_read_only"


def test_pruefen_reads_the_password_from_stdin_only(monkeypatch, capsys):
    from kassensturz_mail import __main__ as entry, fetch

    seen = {}

    def check(address, password, **_kwargs):
        seen.update(address=address, password=password)
        return "ok"

    monkeypatch.setattr(fetch, "check_login", check)
    stdin = io.StringIO(json.dumps({"address": "max.muster@yahoo.de", "password": "abcdefghijklmnop"}))
    assert entry.run_check(stdin) == 0
    assert seen == {"address": "max.muster@yahoo.de", "password": "abcdefghijklmnop"}
    out = capsys.readouterr().out
    assert json.loads(out) == {"result": "ok"} and "abcdefghijklmnop" not in out
    assert entry.run_check(io.StringIO("kein json")) == 1
    assert entry.main(["pruefen", "abcdefghijklmnop"]) == 2  # never from the command line


def test_abholen_prints_only_the_code(monkeypatch, capsys, spool):
    from kassensturz_mail import __main__ as entry, fetch

    monkeypatch.setenv("KASSENSTURZ_YAHOO_ADDRESS", "max.muster@yahoo.de")
    monkeypatch.setenv("KASSENSTURZ_MAIL_SPOOL", str(spool))
    monkeypatch.setattr(fetch, "run_once", lambda folder, address: {"result": "ok", "found": 2})
    assert entry.main(["abholen"]) == 0
    assert capsys.readouterr().out.strip() == "Yahoo-Abholer: ok (2 neue Belege)"


def _secret_folder(tmp_path, password="abcdefghijklmnop", file_mode=0o600, dir_mode=0o700):
    folder = tmp_path / "Kassensturz-Abholer"
    folder.mkdir(mode=0o700)
    (folder / "app-passwort").write_text(password + "\n")
    os.chmod(folder / "app-passwort", file_mode)
    os.chmod(folder, dir_mode)
    return folder


def test_the_app_password_is_read_from_its_private_file_only(tmp_path, monkeypatch):
    """security-model §3.24: the fetcher reads one 0600 file in its 0700 folder; no keychain, no command."""
    import subprocess as sp

    from kassensturz_mail import secret

    monkeypatch.setattr(sp, "run", lambda *a, **k: pytest.fail("the fetcher must not start a program"))
    folder = _secret_folder(tmp_path)
    assert secret.read_password("max.muster@yahoo.de", folder) == "abcdefghijklmnop"
    monkeypatch.setenv("KASSENSTURZ_MAIL_SECRET_DIR", str(folder))
    assert secret.read_password("max.muster@yahoo.de") == "abcdefghijklmnop"  # the LaunchAgent's folder
    code = "\n".join(line for line in (ROOT / "kassensturz_mail" / "secret.py").read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))
    code = code.split('"""', 2)[2]  # without the module docstring
    assert "security" not in code and "subprocess" not in code and "O_NOFOLLOW" in code


@pytest.mark.parametrize("case, code", [
    ("missing_folder", "not_configured"), ("missing_file", "not_configured"), ("file_open", "secret"),
    ("folder_open", "secret"), ("file_link", "secret"), ("folder_link", "secret"), ("too_long", "secret"),
    ("not_an_app_password", "secret"), ("no_address", "not_configured"),
])
def test_the_app_password_file_is_refused_unless_private(tmp_path, case, code):
    from kassensturz_mail import secret
    from kassensturz_mail.imap import MailError

    address = "max.muster@yahoo.de"
    folder = tmp_path / "Kassensturz-Abholer"
    if case == "missing_file":
        folder.mkdir(mode=0o700)
    elif case == "file_open":
        _secret_folder(tmp_path, file_mode=0o644)
    elif case == "folder_open":
        _secret_folder(tmp_path, dir_mode=0o755)
    elif case == "file_link":
        elsewhere = tmp_path / "anderswo"
        elsewhere.write_text("abcdefghijklmnop\n")
        os.chmod(elsewhere, 0o600)
        folder.mkdir(mode=0o700)
        os.symlink(elsewhere, folder / "app-passwort")
    elif case == "folder_link":
        (tmp_path / "echt").mkdir()
        os.symlink(_secret_folder(tmp_path / "echt"), folder)
    elif case == "too_long":
        _secret_folder(tmp_path, password="a" * 300)
    elif case == "not_an_app_password":
        _secret_folder(tmp_path, password="mein normales Passwort!")
    elif case == "no_address":
        _secret_folder(tmp_path)
        address = "keine adresse"
    with pytest.raises(MailError) as caught:
        secret.read_password(address, folder)
    assert caught.value.code == code


# =========================================================================================================
# Parsing realistic receipts (German and English)
# =========================================================================================================


@pytest.mark.parametrize("raw, expected", [
    (AMAZON, {"kind": "receipt", "merchant": "Amazon", "sender_domain": "amazon.de", "amounts": (2398,),
              "order_number": "302-1234567-1234567"}),
    (PAYPAL, {"kind": "paypal", "merchant": "PayPal", "merchant_hint": "Spotify AB", "amounts": (1099,),
              "order_number": "3AB12345CD678901E"}),
    (APPLE, {"kind": "invoice", "merchant": "Apple", "sender_domain": "email.apple.com", "amounts": (99,),
             "order_number": "MQ2X7Y8Z9"}),
    (UBER, {"kind": "receipt", "merchant": "Uber", "amounts": (1420,)}),
    (BAHN, {"kind": "receipt", "merchant": "Deutsche Bahn", "amounts": (5990,), "order_number": "Q7XK2L"}),
    (LIEFERANDO, {"kind": "receipt", "merchant": "Lieferando", "amounts": (2450,), "order_number": "LD-8F3K2Q"}),
    (ZALANDO_ORDER, {"kind": "receipt", "merchant": "Zalando", "amounts": (8995,), "order_number": "10101234567890"}),
    (SPOTIFY, {"kind": "receipt", "merchant": "Spotify", "amounts": (1099,), "order_number": "1234567890"}),
    (EBAY, {"kind": "receipt", "merchant": "eBay", "amounts": (34999,), "order_number": "12-34567-89012"}),
    (AMAZON_COM, {"kind": "receipt", "merchant": "Amazon", "amounts": (2599,), "order_number": "112-1234567-1234567"}),
    (NETFLIX_PRICE, {"kind": "price_change", "merchant": "Netflix", "amounts": (), "order_number": None}),
])
def test_receipts_are_understood(raw, expected):
    from kassensturz_mail import parse

    receipt = parse.parse_message(raw, _senders(), today=TODAY)
    assert isinstance(receipt, parse.Receipt), receipt
    for key, value in expected.items():
        assert getattr(receipt, key) == value, (key, getattr(receipt, key))
    assert receipt.date == "2026-11-30" and re.fullmatch(r"[0-9a-f]{32}", receipt.id)
    assert receipt.total_cents == (expected["amounts"][0] if expected["amounts"] else None)


@pytest.mark.parametrize("raw, reason", [
    (ZALANDO_AD, "not_receipt"),
    (SPOOFED, "unverified"),
    (LOOKALIKE, "other_sender"),
    (NEWSLETTER, "other_sender"),
    (make_mail("bestellbestaetigung@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €", auth="fail"), "unverified"),
    (make_mail("bestellbestaetigung@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €", domain="evil.example"),
     "unverified"),
    (make_mail("a@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €", auth=None,
               extra=(("Authentication-Results", "mx.evil.example; dkim=pass header.d=amazon.de"),)), "unverified"),
    (make_mail("Kündigung <kundenservice@otto.de>", "Kündigungsbestätigung", "Deine Kündigung ist eingegangen."),
     "not_receipt"),
    (make_mail("bestellbestaetigung@amazon.de", "Deine Bestellung", "Ohne Betrag."), "not_receipt"),
    (make_mail("a@amazon.de, b@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €", domain="amazon.de"), "sender"),
])
def test_non_receipts_and_spoofed_mail_are_skipped(raw, reason):
    from kassensturz_mail import parse

    result = parse.parse_message(raw, _senders(), today=TODAY)
    assert result == parse.Skipped(reason)


def test_only_yahoos_own_topmost_header_counts():
    """A sender can add its own Authentication-Results; Yahoo's (on top) says fail, so the mail is skipped."""
    from kassensturz_mail import parse

    raw = make_mail("bestellbestaetigung@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €", auth="fail",
                    extra=(("Authentication-Results", _auth("amazon.de", "pass")),))
    assert parse.parse_message(raw, _senders(), today=TODAY) == parse.Skipped("unverified")


def test_the_subject_is_one_clean_line_of_at_most_120_characters():
    from kassensturz_mail import parse

    import base64

    hostile = "Deine Bestellung \u202eTXT.exe\u202c\u200b ruf 0800 123 an\u2028\r\n" + "x" * 200
    encoded = b"=?UTF-8?B?" + base64.b64encode(hostile.encode("utf-8")) + b"?="
    raw = make_mail("bestellbestaetigung@amazon.de", "PLATZHALTER", "Gesamtbetrag: 23,98 €")
    raw = raw.replace(b"Subject: PLATZHALTER", b"Subject: " + encoded)
    receipt = parse.parse_message(raw, _senders(), today=TODAY)
    assert len(receipt.subject) <= 120 and receipt.subject.endswith("…")
    assert "\u202e" not in receipt.subject and "\u200b" not in receipt.subject and "\n" not in receipt.subject


def test_the_mail_date_is_local_and_never_in_the_future():
    from kassensturz_mail import parse

    future = make_mail("service@paypal.de", "Sie haben eine Zahlung an X gesendet", "Gesamt 5,00 €",
                       date_header="Mon, 30 Nov 2099 10:00:00 +0000")
    missing = make_mail("service@paypal.de", "Sie haben eine Zahlung an X gesendet", "Gesamt 5,00 €", date_header="")
    assert parse.parse_message(future, _senders(), today=TODAY).date == "2026-12-01"
    assert parse.parse_message(missing, _senders(), today=TODAY).date == "2026-12-01"


def test_the_id_is_a_hash_of_the_message_id():
    from kassensturz_mail import parse

    one = parse.parse_message(AMAZON, _senders(), today=TODAY)
    again = parse.parse_message(AMAZON, _senders(), today=TODAY)
    assert one.id == again.id and "amazon-1" not in one.id
    without = make_mail("service@paypal.de", "Sie haben eine Zahlung an X gesendet", "Gesamt 5,00 €", message_id="-")
    assert parse.parse_message(without, _senders(), today=TODAY, fallback_id="7:12").id != \
        parse.parse_message(without, _senders(), today=TODAY, fallback_id="7:13").id


def test_the_sender_list_is_valid_and_matches_sub_domains_only():
    from kassensturz_mail import senders

    listed = _senders()
    assert {"amazon.de", "paypal.de", "apple.com", "lieferando.de", "zalando.de", "bahn.de", "uber.com", "spotify.com",
            "netflix.com", "otto.de", "ebay.de"} <= {s.domain for s in listed}
    assert senders.match("email.apple.com", listed).label == "Apple"
    assert senders.match("amazon.de.evil.com", listed) is None
    assert senders.match("notamazon.de", listed) is None
    assert senders.match("AMAZON.DE", listed).label == "Amazon"
    text = (ROOT / MAIL / "senders.txt").read_text(encoding="utf-8")
    assert not WRITE_WORDS.search(text)


# =========================================================================================================
# The spool writer
# =========================================================================================================


def test_the_spool_writer_is_atomic_private_and_never_follows_links(tmp_path):
    from kassensturz_mail import spool as spool_module

    folder = tmp_path / "mail-spool"
    spool_module.prepare(folder)
    record = {"id": "a" * 32, "x": 1}
    assert spool_module.write_receipt(folder, record) is True
    assert spool_module.write_receipt(folder, record) is False  # still waiting: not written again
    path = folder / f"beleg-{'a' * 32}.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    os.symlink(outside, folder / "status.json")
    spool_module.write_json(folder, "status.json", {"ok": True})
    assert outside.read_text() == "{}" and not (folder / "status.json").is_symlink()
    os.symlink(outside, folder / "state.json")
    assert spool_module.read_json(folder, "state.json") is None
    with pytest.raises(spool_module.SpoolError):
        spool_module.write_json(folder, "../x.json", {})
    with pytest.raises(spool_module.SpoolError):
        spool_module.write_json(folder, "big.json", {"x": "y" * 20000})
    os.chmod(folder, 0o755)
    spool_module.prepare(folder)
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700


# =========================================================================================================
# The server: spool import, matching, status
# =========================================================================================================


def _record(**changes):
    from kassensturz_mail import parse

    receipt = parse.parse_message(AMAZON, _senders(), today=TODAY)
    data = parse.record(receipt, "2026-12-01T09:00:00+00:00")
    data.update(changes)
    return data


def _drop(spool, data, name=None):
    spool.mkdir(mode=0o700, exist_ok=True)
    path = spool / (name or f"beleg-{data['id']}.json")
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _booking(db, amount=-2398, day="2026-12-01", counterparty="AMAZON EU S.A R.L."):
    from kassensturz.engine.importer import ensure_account, upsert_transactions

    account = ensure_account(db, connection_id=None, external_id="giro", name="Giro", institution="Testbank", type="giro")
    upsert_transactions(db, account, [{"booking_date": day, "amount_cents": amount, "counterparty": counterparty,
                                       "purpose": "Bestellung"}], "csv")
    return db.scalar("SELECT id FROM transactions ORDER BY id DESC LIMIT 1")


def test_spool_files_are_imported_matched_and_deleted(db, spool):
    from kassensturz import mail_import
    from kassensturz.engine.matching import match_emails

    tx = _booking(db)
    path = _drop(spool, _record())
    stats = mail_import.import_spool(db, spool.parent, today=TODAY)
    assert stats == {"imported": 1, "duplicates": 0, "refused": 0} and not path.exists()
    row = db.one("SELECT * FROM emails")
    assert row["message_id"] == "yahoo:" + _record()["id"] and row["sender_addr"] == "@amazon.de"
    assert row["sender_name"] == "Amazon" and row["snippet"] == "302-1234567-1234567" and row["connection_id"] is None
    assert json.loads(row["amounts"]) == [2398] and row["kind"] == "receipt"
    assert match_emails(db, TODAY) == 1
    assert db.scalar("SELECT tx_id FROM emails") == tx
    # The same file again (the fetcher saw the mail once more): no second row.
    _drop(spool, _record())
    assert mail_import.import_spool(db, spool.parent, today=TODAY)["duplicates"] == 1
    assert mail_import.imported_count(db) == 1


def test_the_scheduler_imports_and_matches_but_not_in_blocked_mode(db, spool):
    from kassensturz.jobs import JobManager
    from kassensturz.security import Security
    from kassensturz.sync import SyncService

    tx = _booking(db, day=date.today().isoformat())
    path = _drop(spool, _record(date=date.today().isoformat()))
    blocked = {"reason": "filevault"}
    service = SyncService(db, Security(db), JobManager(), spool.parent, blocked=lambda: blocked["reason"])
    service.tick()
    assert path.exists() and db.scalar("SELECT COUNT(*) FROM emails") == 0  # blocked mode: nothing happens
    blocked["reason"] = None
    assert service.import_mail_receipts()["imported"] == 1
    assert not path.exists() and db.scalar("SELECT tx_id FROM emails") == tx
    service.mail_receipts = False  # a test copy never takes receipts
    _drop(spool, _record(id="b" * 32))
    assert service.import_mail_receipts()["imported"] == 0


@pytest.mark.parametrize("change", [
    {"extra": 1},
    {"format": "anders"},
    {"version": 2},
    {"kind": "cancellation"},
    {"amounts": [True]},
    {"amounts": [0]},
    {"amounts": [1, 2, 3, 4, 5, 6, 7]},
    {"amounts": []},
    {"total_cents": 5},
    {"sender_domain": "amazon.de/../x"},
    {"subject": "Zeile 1\nZeile 2"},
    {"subject": "Bestellung \u202eexe"},
    {"subject": "x" * 121},
    {"merchant": ""},
    {"merchant_hint": "x" * 61},
    {"order_number": "12 34"},
    {"date": "2030-01-01"},
    {"date": "gestern"},
])
def test_invalid_spool_files_are_refused_and_removed(db, spool, change):
    from kassensturz import mail_import

    data = _record()
    if "extra" in change:
        data["extra"] = 1
    else:
        data.update(change)
    path = _drop(spool, data)
    stats = mail_import.import_spool(db, spool.parent, today=TODAY)
    assert stats["refused"] == 1 and stats["imported"] == 0 and not path.exists()
    assert db.scalar("SELECT COUNT(*) FROM emails") == 0


def test_links_and_odd_entries_in_the_spool_are_refused(db, spool, tmp_path):
    from kassensturz import mail_import

    outside = tmp_path / "geheim.json"
    outside.write_text(json.dumps(_record()))
    spool.mkdir(mode=0o700)
    link = spool / f"beleg-{'c' * 32}.json"
    link.symlink_to(outside)
    (spool / f"beleg-{'d' * 32}.json").write_text(json.dumps(_record()))  # id does not match the name
    (spool / f"beleg-{'e' * 32}.json").write_bytes(b"x" * (mail_import.MAX_FILE + 1))
    (spool / "notiz.txt").write_text("bleibt")
    stats = mail_import.import_spool(db, spool.parent, today=TODAY)
    assert stats == {"imported": 0, "duplicates": 0, "refused": 3}
    assert outside.exists() and not os.path.lexists(link) and (spool / "notiz.txt").exists()
    # A spool folder that is a link is not read at all.
    other = tmp_path / "anders"
    other.mkdir()
    _drop(other, _record())
    data = tmp_path / "daten2"
    data.mkdir()
    (data / "mail-spool").symlink_to(other)
    assert mail_import.import_spool(db, data, today=TODAY) == {"imported": 0, "duplicates": 0, "refused": 0}
    assert len(list(other.iterdir())) == 1


def test_the_same_order_twice_is_kept_once(db, spool):
    from kassensturz import mail_import

    _drop(spool, _record())
    _drop(spool, _record(id="f" * 32, subject="Versandbestätigung"))
    stats = mail_import.import_spool(db, spool.parent, today=TODAY)
    assert stats["imported"] == 1 and stats["duplicates"] == 1


def _configure(home, *, at=None, sandbox=True):
    folder = home / ".config" / "kassensturz"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "yahoo.json").write_text(json.dumps({
        "format": "kassensturz-yahoo", "version": 1, "address_masked": "m…@yahoo.de",
        "configured_at": (at or datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(), "sandbox": sandbox}))


def _report(spool, *, result="ok", found=3, at=None, **extra):
    spool.mkdir(mode=0o700, exist_ok=True)
    data = {"format": "kassensturz-abholer", "version": 1, "last_run": (at or datetime.now(timezone.utc)).isoformat(),
            "finished": None, "last_success": None, "result": result, "read": 4, "found": found, "skipped": 0,
            "unverified": 0, "too_large": 0, "more": False}
    data.update(extra)
    (spool / "status.json").write_text(json.dumps(data))


def test_status_states_and_texts(tmp_path):
    from kassensturz import mail_import

    home, data = tmp_path / "home", tmp_path / "Kassensturz-Daten"
    data.mkdir()
    info = mail_import.status(data, home=home)
    assert info["configured"] is False and info["state"] == "off" and info["command"] == "kassensturz yahoo einrichten"
    assert info["text"] == "Nicht eingerichtet (freiwillig)."  # plain; the command is only in `command`
    _configure(home, at=datetime.now(timezone.utc) - timedelta(minutes=5))
    assert mail_import.status(data, home=home)["state"] == "waiting"
    _configure(home, at=datetime.now(timezone.utc) - timedelta(hours=3))
    assert mail_import.status(data, home=home)["state"] == "warn"
    _report(data / "mail-spool", found=3)
    info = mail_import.status(data, home=home)
    assert info["state"] == "ok" and info["count"] == 3 and "3 neue Belege" in info["text"]
    assert info["address"] == "m…@yahoo.de" and info["error"] is None
    _report(data / "mail-spool", result="login_failed", subject="Geheimer Betreff", sender="x@amazon.de")
    info = mail_import.status(data, home=home)
    assert info["state"] == "warn" and info["error"] == mail_import.TEXTS["login_failed"]
    assert info["command"] == "kassensturz yahoo einrichten" and "Geheim" not in json.dumps(info, default=str)
    _report(data / "mail-spool", result="Bitte ruf 0800 an")
    assert mail_import.status(data, home=home)["error"] == mail_import.UNKNOWN_TEXT
    _report(data / "mail-spool", at=datetime.now(timezone.utc) - timedelta(hours=3))
    info = mail_import.status(data, home=home)
    assert info["state"] == "warn" and info["stale"] is True
    assert mail_import.status(data, home=home, mac=False)["available"] is False


def test_api_mail_status_is_status_only_and_needs_a_login(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from kassensturz.api.app import create_app
    from kassensturz.config import Config
    from kassensturz.db import Database

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    database = Database(":memory:")
    app = create_app(Config(data_dir=tmp_path / "daten"), db=database, scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/mail/status").status_code == 401
        client.post("/api/auth/setup", json={"password": "lang-genug-1"}, headers={"X-Kassensturz": "1"})
        body = client.get("/api/mail/status").json()
        assert set(body) == {"available", "configured", "address", "state", "last_run", "count", "imported", "error",
                             "stale", "text", "command"}
        assert body["available"] is False and body["configured"] is False  # only the Mac installation has it
        assert client.post("/api/mail/status", headers={"X-Kassensturz": "1"}).status_code in (404, 405)
    database.close()


def test_api_mail_status_on_the_mac(tmp_path, monkeypatch):
    from kassensturz.api.app import create_app
    from kassensturz.config import Config
    from kassensturz.db import Database
    from tests.auth_helpers import fast_scrypt
    from tests.gate_helpers import AllClear, gate_client, pins

    fast_scrypt(monkeypatch)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir()
    _configure(home)
    _report(data / "mail-spool", found=2)
    from kassensturz import security_migration

    database = Database(":memory:")
    database.set_setting("tailnet", pins())
    app = create_app(Config(data_dir=data, mode="mac", port=48484), db=database, scheduler=False, checks=AllClear())
    security_migration.prepare(database, data, tempdir=tmp_path / "tmp-none")
    security_migration.finish(database, "ein-langes-passwort-1", old_vault_key=None)
    with gate_client(app) as client:
        login = client.post("/api/auth/login", json={"password": "ein-langes-passwort-1"}, headers={"X-Kassensturz": "1"})
        assert login.status_code == 200, login.text
        body = client.get("/api/mail/status").json()
    assert body["available"] is True and body["configured"] is True and body["state"] == "ok"
    assert body["address"] == "m…@yahoo.de" and body["count"] == 2 and "@yahoo.de" in body["address"]
    assert "max" not in json.dumps(body)
    database.close()


def test_the_self_check_row(tmp_path):
    from kassensturz import macos, selfcheck
    from kassensturz.config import Config
    from kassensturz.db import Database

    home, data = tmp_path, tmp_path / "Kassensturz-Daten"
    data.mkdir()
    database = Database(":memory:")
    env = selfcheck.Env(config=Config(data_dir=data, mode="mac"), db=database, tools=macos.Tools(macos.ScriptedRunner()),
                        home=home)
    result = selfcheck.check_mail(env)
    assert result.status == "ok" and result.neutral and result.detail == "Nicht eingerichtet (freiwillig)."
    assert result.command == "kassensturz yahoo einrichten"
    _configure(home)
    _report(data / "mail-spool", found=1)
    result = selfcheck.check_mail(env)
    assert result.status == "ok" and not result.neutral and "1 neuer Beleg" in result.detail
    _report(data / "mail-spool", result="tls")
    result = selfcheck.check_mail(env)
    assert result.status == "warn" and "Zertifikat" in result.detail and result.fix
    _report(data / "mail-spool", at=datetime.now(timezone.utc) - timedelta(hours=3))
    assert selfcheck.check_mail(env).status == "warn"
    _report(data / "mail-spool")
    _configure(home, sandbox=False)
    assert selfcheck.check_mail(env).status == "warn"
    assert selfcheck.SPEC["mail"].effect == "warn" and selfcheck.NEUTRAL_SYMBOL == "–"
    _configure(home)
    terminal_env = selfcheck.Env(config=Config(data_dir=data, mode="mac"), db=database,
                                 tools=macos.Tools(macos.ScriptedRunner()), home=home, terminal=True)
    result = selfcheck.check_mail(terminal_env)
    assert result.status == "warn" and "Hintergrunddienst" in result.detail  # Terminal: the LaunchAgent is missing
    assert result.command == "kassensturz yahoo einrichten"
    database.close()


def _mail_plist(home, args):
    import plistlib

    folder = home / "Library" / "LaunchAgents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "de.kassensturz.mail.plist").write_bytes(plistlib.dumps({"Label": "de.kassensturz.mail",
                                                                         "ProgramArguments": args}))


def _sandboxed_args(home, profile=None, params=None):
    from kassensturz import setup_mac

    paths = setup_mac.Paths(home)
    head = ["/usr/bin/sandbox-exec"]
    for key in params if params is not None else setup_mac.MAIL_PARAMS:
        head += ["-D", f"{key}=/x/{key.lower()}"]
    return head + ["-f", str(profile or paths.mail_profile), str(paths.venv_python), "-I", "-B", "-c", "…",
                   str(paths.program), "abholen"]


def _secret(home):
    from kassensturz import setup_mac

    assert setup_mac.write_mail_secret(setup_mac.Paths(home), "abcdefghijklmnop")


@pytest.mark.parametrize("case", ["ok", "no_sandbox_exec", "other_profile", "old_parameters", "declined",
                                  "no_secret_file", "missing_sandbox_key"])
def test_the_terminal_self_check_reads_the_real_mail_agent(tmp_path, case):
    """B03: the Terminal run trusts the installed LaunchAgent, not what yahoo.json declares: sandbox-exec first, the
    installed profile, every parameter it needs; unless the owner declined the sandbox (a dated decision)."""
    from kassensturz import macos, selfcheck, setup_mac
    from kassensturz.config import Config
    from kassensturz.db import Database

    home, data = tmp_path, tmp_path / "Kassensturz-Daten"
    data.mkdir()
    database = Database(":memory:")
    env = selfcheck.Env(config=Config(data_dir=data, mode="mac"), db=database, tools=macos.Tools(macos.ScriptedRunner()),
                        home=home, terminal=True)
    _configure(home)
    _report(data / "mail-spool", found=1)
    _secret(home)
    paths = setup_mac.Paths(home)
    args = _sandboxed_args(home)
    if case == "no_sandbox_exec":
        args = args[args.index(str(paths.venv_python)):]
    elif case == "other_profile":
        args = _sandboxed_args(home, profile=home / "anderes.sb")
    elif case == "old_parameters":
        args = _sandboxed_args(home, params=("PROGRAM", "SPOOL", "KEYCHAINS", "PYTHON", "PYTHON_PREFIX", "VENV_PYTHON"))
    elif case == "declined":
        args = args[args.index(str(paths.venv_python)):]
        folder = home / ".config" / "kassensturz"
        settings = json.loads((folder / "yahoo.json").read_text())
        settings.update(sandbox=False, sandbox_declined_at="2026-12-01T10:00:00+00:00", sandbox_reason="fehlt")
        (folder / "yahoo.json").write_text(json.dumps(settings))
    elif case == "no_secret_file":
        setup_mac.remove_mail_secret_file(paths)
    elif case == "missing_sandbox_key":
        folder = home / ".config" / "kassensturz"
        settings = json.loads((folder / "yahoo.json").read_text())
        del settings["sandbox"]
        (folder / "yahoo.json").write_text(json.dumps(settings))
    _mail_plist(home, args)
    result = selfcheck.check_mail(env)
    if case == "ok":
        assert result.status == "ok" and "1 neuer Beleg" in result.detail and result.command is None
    else:
        assert result.status == "warn", (case, result)
        assert result.fix and result.command in ("kassensturz yahoo einrichten", "kassensturz yahoo status")
    if case in ("no_sandbox_exec", "other_profile"):
        assert "obwohl du das nicht so entschieden hast" in result.detail
    if case == "old_parameters":
        assert "ältere Version" in result.detail and result.command == "kassensturz yahoo einrichten"
    if case == "declined":
        assert "deine Entscheidung" in result.detail and "obwohl" not in result.detail
    if case == "no_secret_file":
        assert "App-Passwort fehlt" in result.detail and result.command == "kassensturz yahoo einrichten"
    if case == "missing_sandbox_key":
        assert "ohne Sandbox" in result.detail  # a missing key never reads as protected
    database.close()


def test_a_missing_sandbox_key_means_not_sandboxed(tmp_path):
    from kassensturz import mail_import

    _configure(tmp_path)
    path = tmp_path / ".config" / "kassensturz" / "yahoo.json"
    settings = json.loads(path.read_text())
    del settings["sandbox"]
    path.write_text(json.dumps(settings))
    assert mail_import.read_config(tmp_path)["sandbox"] is False
    settings["sandbox"] = "ja"
    path.write_text(json.dumps(settings))
    assert mail_import.read_config(tmp_path)["sandbox"] is False
    settings["sandbox"] = True
    path.write_text(json.dumps(settings))
    assert mail_import.read_config(tmp_path)["sandbox"] is True


@pytest.mark.parametrize("stored, sent", [("m…@yahoo.de", "m…@yahoo.de"), ("max.muster@yahoo.de", "m…@yahoo.de"),
                                          ("kaputt", None), ("nur…text", None)])
def test_the_mail_status_masks_the_address_again(tmp_path, stored, sent):
    """B03: even if yahoo.json held a full address, the app only ever gets a masked one (or null)."""
    from kassensturz import mail_import

    data = tmp_path / "Kassensturz-Daten"
    data.mkdir()
    _configure(tmp_path)
    path = tmp_path / ".config" / "kassensturz" / "yahoo.json"
    settings = json.loads(path.read_text())
    settings["address_masked"] = stored
    path.write_text(json.dumps(settings))
    info = mail_import.status(data, home=tmp_path)
    assert info["configured"] is True and info["address"] == sent


# =========================================================================================================
# The Terminal: kassensturz yahoo …, the LaunchAgent and the sandbox profile
# =========================================================================================================


class UI:
    def __init__(self, answers=None, secrets=()):
        self.answers = dict(answers or {})
        self.secrets = list(secrets)
        self.lines: list = []
        self.asked: list = []

    def say(self, text=""):
        self.lines.append(str(text))

    def heading(self, text):
        self.lines.append(f"== {text} ==")

    def question(self, prompt, default=""):
        self.asked.append(prompt)
        for fragment, value in self.answers.items():
            if fragment in prompt:
                return value
        raise AssertionError(f"unerwartete Frage: {prompt}")

    def confirm(self, prompt, default=False):
        return self.question(prompt).strip().lower() in ("ja", "j")

    def typed(self, prompt, word):
        return self.question(prompt).strip().lower() == word

    def secret(self, prompt):
        self.asked.append(prompt)
        return self.secrets.pop(0)

    @property
    def text(self):
        return "\n".join(self.lines)


@pytest.fixture
def mac(tmp_path):
    """A fake Mac with Kassensturz installed: program with the real profiles and templates, a .venv python
    outside home, the data folder; macOS tools answer from recordings."""
    import shutil

    from kassensturz import macos, setup_mac

    home = tmp_path / "home"
    paths = setup_mac.Paths(home)
    (paths.program / "macos").mkdir(parents=True)
    for name in ("kassensturz.sb", "kassensturz-mail.sb"):
        shutil.copy(ROOT / "macos" / name, paths.program / "macos" / name)
    runtime = tmp_path / "uv-python" / "cpython-3.12.12-macos-aarch64-none" / "bin"
    runtime.mkdir(parents=True)
    (runtime / "python3.12").write_text("#!/bin/sh\n")
    paths.venv_python.parent.mkdir(parents=True)
    os.symlink(runtime / "python3.12", paths.venv_python)
    paths.data.mkdir(mode=0o700)
    (paths.data / "logs").mkdir(mode=0o700)

    class Fake:
        pass

    fake = Fake()
    fake.paths, fake.home, fake.probe_result, fake.first_run = paths, home, "ok", "ok"
    fake.stored = []

    def probe(argv):
        fake.probe_argv = argv
        return macos.reply(json.dumps({"result": fake.probe_result}) + "\n")

    def bootstrap(argv):
        if fake.first_run:
            _report(paths.spool, result=fake.first_run, found=2, at=datetime.now(timezone.utc) + timedelta(seconds=5))
        return macos.reply()

    def security_i(argv):
        return macos.reply()

    responses = {
        (macos.SANDBOX_EXEC,): probe,
        (str(paths.venv_python),): probe,
        (macos.SECURITY, "-i"): security_i,
        (macos.SECURITY, "delete-generic-password"): macos.reply(returncode=44, stderr="could not be found"),
        (macos.SECURITY, "find-generic-password"): macos.reply("keychain: x\n"),
        (macos.LAUNCHCTL, "bootout"): macos.reply(returncode=3, stderr="No such process"),
        (macos.LAUNCHCTL, "bootstrap"): bootstrap,
        (macos.LAUNCHCTL, "print"): macos.reply("gui/501/de.kassensturz.mail = {\n\tstate = waiting\n}"),
        (macos.LAUNCHCTL, "kickstart"): bootstrap,
    }
    fake.responses = responses

    def build(ui, *, sandbox_exec=True):
        runner = macos.ScriptedRunner(responses)
        exists = (lambda p: p == macos.SANDBOX_EXEC) if sandbox_exec else (lambda p: False)
        tools = macos.Tools(runner, exists=exists, which=lambda name: None)
        return setup_mac.Context(paths=paths, tools=tools, ui=ui, user="owner", sleep=lambda s: None,
                                 platform="darwin", clock=Clock(step=1.0))

    fake.build = build
    return fake


def _args(action):
    import argparse

    return argparse.Namespace(command="yahoo", aktion=action)


def _config(paths, mode="mac"):
    from kassensturz.config import Config

    return Config(data_dir=paths.data, mode=mode)


PASSWORD = "qwertzuiopasdfgh"


def test_einrichten_tests_read_only_stores_in_the_keychain_and_starts_the_agent(mac):
    import plistlib

    from kassensturz import cli_yahoo, macos

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=["qwer tzui opas dfgh"])
    ctx = mac.build(ui)
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), ctx) == 0, ui.text
    runner = ctx.tools.runner
    # The password never appears in a command line.
    assert not any(PASSWORD in " ".join(call) for call in runner.calls)
    # The login test ran inside the fetcher's sandbox and got the password on stdin only.
    probe_index = next(i for i, c in enumerate(runner.calls) if c[0] == macos.SANDBOX_EXEC)
    probe = runner.calls[probe_index]
    assert probe[-1] == "pruefen" and "-f" in probe and probe[probe.index("-f") + 1].endswith("kassensturz-mail.sb")
    assert json.loads(runner.call_options[probe_index]["input_text"]) == {"address": "max.muster@yahoo.de",
                                                                         "password": PASSWORD}
    # The app password: one 0600 file in the fetcher's own 0700 folder, never in the keychain (security-model §3.24).
    assert (macos.SECURITY, "-i") not in runner.calls
    assert not any(c[:2] == (macos.SECURITY, "add-generic-password") for c in runner.calls)
    secret_file = mac.paths.mail_secret
    assert secret_file.read_text() == PASSWORD + "\n"
    assert stat.S_IMODE(os.stat(secret_file).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(mac.paths.mail_secret_dir).st_mode) == 0o700
    assert mac.paths.mail_secret_dir.parent.name == "Application Support"
    for folder in (mac.paths.data, mac.paths.backups, mac.paths.config, mac.paths.keychains, mac.paths.program):
        assert folder not in secret_file.parents  # outside everything the server's sandbox may read
    # An app password of an older installation is deleted from the keychain, never read.
    assert runner.called(macos.SECURITY, "delete-generic-password", "-s", "kassensturz-yahoo")
    assert not any(c[:2] == (macos.SECURITY, "find-generic-password") for c in runner.calls)
    assert plist_secret_dir(mac) == os.path.realpath(mac.paths.mail_secret_dir)
    # The LaunchAgent: sandbox-exec first, every 30 minutes, the address, no password.
    plist = plistlib.loads(mac.paths.mail_plist.read_bytes())
    args = plist["ProgramArguments"]
    assert args[0] == macos.SANDBOX_EXEC and args[-1] == "abholen" and "-I" in args
    assert plist["StartInterval"] == 1800 and plist["Label"] == "de.kassensturz.mail"
    assert plist["EnvironmentVariables"]["KASSENSTURZ_YAHOO_ADDRESS"] == "max.muster@yahoo.de"
    assert PASSWORD not in mac.paths.mail_plist.read_text(errors="replace")
    settings = json.loads(mac.paths.mail_config.read_text())
    assert settings["address_masked"] == "m…@yahoo.de" and settings["sandbox"] is True
    assert stat.S_IMODE(os.stat(mac.paths.mail_config).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(mac.paths.spool).st_mode) == 0o700
    assert "2 neue Belege" in ui.text and PASSWORD not in ui.text


def plist_secret_dir(mac) -> str:
    import plistlib

    plist = plistlib.loads(mac.paths.mail_plist.read_bytes())
    args = plist["ProgramArguments"]
    assert f"MAIL_SECRET={os.path.realpath(mac.paths.mail_secret_dir)}" in args
    return plist["EnvironmentVariables"]["KASSENSTURZ_MAIL_SECRET_DIR"]


def test_einrichten_refuses_a_link_in_place_of_the_secret_folder(mac, tmp_path):
    from kassensturz import cli_yahoo

    elsewhere = tmp_path / "fremd"
    elsewhere.mkdir()
    mac.paths.mail_secret_dir.parent.mkdir(parents=True)
    os.symlink(elsewhere, mac.paths.mail_secret_dir)
    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 1
    assert list(elsewhere.iterdir()) == [] and not mac.paths.mail_plist.exists()
    assert "ließ sich nicht speichern" in ui.text


def test_the_secret_file_is_written_atomically_and_never_through_a_link(mac, tmp_path):
    from kassensturz import setup_mac

    paths = mac.paths
    assert setup_mac.write_mail_secret(paths, "abcdefghijklmnop") is True
    assert setup_mac.mail_secret_present(paths)
    assert [p.name for p in paths.mail_secret_dir.iterdir()] == ["app-passwort"]  # no temporary file left
    assert setup_mac.write_mail_secret(paths, "zyxwvutsrqponmlk") is True  # replaced
    assert paths.mail_secret.read_text() == "zyxwvutsrqponmlk\n"
    assert setup_mac.write_mail_secret(paths, "kein App-Passwort!") is False
    paths.mail_secret.unlink()
    target = tmp_path / "ziel"
    os.symlink(target, paths.mail_secret)
    assert setup_mac.write_mail_secret(paths, "abcdefghijklmnop") is False
    assert not target.exists()
    assert setup_mac.remove_mail_secret_file(paths) == "deleted"
    assert not os.path.lexists(paths.mail_secret_dir)
    assert setup_mac.remove_mail_secret_file(paths) == "absent"


def test_setup_asks_once_for_the_app_password_when_it_still_lives_in_the_keychain(mac):
    """An installation from before the move: the fetcher is set up but has no secret file. The owner enters the
    app password once more; the old keychain item is never read from inside the fetcher."""
    from kassensturz import cli_yahoo, setup_mac

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 0
    setup_mac.remove_mail_secret_file(mac.paths)
    ui = UI()
    setup_mac.refresh_mail_agent(mac.build(ui))
    assert "kassensturz yahoo einrichten" in ui.text and "neu ein" in ui.text
    assert setup_mac.mail_secret_missing(mac.paths)


def test_einrichten_stores_nothing_when_yahoo_refuses(mac):
    from kassensturz import cli_yahoo, macos

    mac.probe_result = "login_failed"
    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    ctx = mac.build(ui)
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), ctx) == 1
    assert (macos.SECURITY, "-i") not in ctx.tools.runner.calls
    assert not os.path.lexists(mac.paths.mail_secret)
    assert not mac.paths.mail_plist.exists() and not mac.paths.mail_config.exists()
    assert "abgelehnt" in ui.text and "nichts gespeichert" in ui.text


def test_einrichten_refuses_a_normal_password_and_a_wrong_address(mac):
    from kassensturz import cli_yahoo

    ui = UI({"Yahoo-Adresse": "keine adresse"})
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 1
    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=["Mein Passwort!", "kurz", "€€€€€€€€€€€€€€€€"])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 1
    assert not mac.paths.mail_plist.exists()


def test_einrichten_without_sandbox_only_after_a_yes(mac):
    from kassensturz import cli_yahoo, macos

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de", "ohne Sandbox": "nein"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui, sandbox_exec=False)) == 1
    assert not mac.paths.mail_plist.exists()
    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de", "ohne Sandbox": "ja"}, secrets=[PASSWORD])
    ctx = mac.build(ui, sandbox_exec=False)
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), ctx) == 0, ui.text
    import plistlib

    args = plistlib.loads(mac.paths.mail_plist.read_bytes())["ProgramArguments"]
    assert args[0] == str(mac.paths.venv_python) and macos.SANDBOX_EXEC not in args
    assert json.loads(mac.paths.mail_config.read_text())["sandbox"] is False


def test_yahoo_commands_only_on_the_mac(mac):
    from kassensturz import cli_yahoo

    ui = UI()
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths, mode="dev"), mac.build(ui)) == 2
    assert "nur in der Installation auf deinem Mac" in ui.text


def test_entfernen_removes_agent_password_and_spool(mac):
    from kassensturz import cli_yahoo, macos

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 0
    _drop(mac.paths.spool, _record())
    mac.responses[(macos.SECURITY, "delete-generic-password")] = [macos.reply(), macos.reply(returncode=44)]
    ui = UI({"entfernen": "ja"})
    ctx = mac.build(ui)
    assert cli_yahoo.run(_args("entfernen"), _config(mac.paths), ctx) == 0
    runner = ctx.tools.runner
    assert runner.called(macos.LAUNCHCTL, "bootout")
    assert runner.called(macos.SECURITY, "delete-generic-password", "-s", "kassensturz-yahoo", "-a", "max.muster@yahoo.de")
    assert not mac.paths.mail_plist.exists() and not mac.paths.spool.exists() and not mac.paths.mail_config.exists()
    assert not os.path.lexists(mac.paths.mail_secret_dir)  # the app password file is gone
    assert "Kontosicherheit" in ui.text and "bleiben" in ui.text


def test_status_and_jetzt(mac):
    from kassensturz import cli_yahoo, macos

    ui = UI()
    assert cli_yahoo.run(_args("status"), _config(mac.paths), mac.build(ui)) == 1
    assert "Nicht eingerichtet" in ui.text
    assert cli_yahoo.run(_args("jetzt"), _config(mac.paths), mac.build(UI())) == 2
    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 0
    mac.responses[(macos.LAUNCHCTL, "print")] = macos.reply("gui/501/de.kassensturz.mail = {\n\tpid = 42\n}")
    ui = UI()
    code = cli_yahoo.run(_args("status"), _config(mac.paths), mac.build(ui))
    assert "Postfach: m…@yahoo.de" in ui.text and "liegt im geschützten Ordner" in ui.text, ui.text
    assert code in (0, 1)
    ui = UI()
    ctx = mac.build(ui)
    assert cli_yahoo.run(_args("jetzt"), _config(mac.paths), ctx) == 0, ui.text
    assert ctx.tools.runner.called(macos.LAUNCHCTL, "kickstart", "-k")


def test_the_mail_plist_and_profile_fit_together(mac):
    from kassensturz import macos, setup_mac

    paths = mac.paths
    params = setup_mac.mail_sandbox_params(paths)
    wanted = setup_mac.profile_params((ROOT / "macos" / "kassensturz-mail.sb").read_text(encoding="utf-8"))
    assert wanted == set(params) == set(setup_mac.MAIL_PARAMS)
    plist = setup_mac.build_mail_plist(paths, params, "max.muster@yahoo.de", True)
    args = plist["ProgramArguments"]
    assert args[0] == macos.SANDBOX_EXEC and args[args.index("-f") + 1] == str(paths.mail_profile)
    for key in setup_mac.MAIL_PARAMS:
        assert f"{key}={params[key]}" in args
    assert plist["RunAtLoad"] is True and plist["Umask"] == 63 and plist["ProcessType"] == "Background"
    assert plist["StandardOutPath"].endswith("/logs/yahoo.log")
    assert "KeepAlive" not in plist and "Sockets" not in plist
    with pytest.raises(setup_mac.SetupError):
        setup_mac.build_mail_plist(paths, params, 'x"; rm -rf ~', True)
    unsandboxed = setup_mac.build_mail_plist(paths, params, "max.muster@yahoo.de", False)["ProgramArguments"]
    assert unsandboxed[0] == str(paths.venv_python)


def _blocks(rules: str, head: str) -> list:
    """Every s-expression of the profile that starts with ``head``, with balanced parentheses."""
    out = []
    start = rules.find(head)
    while start != -1:
        depth = 0
        for index in range(start, len(rules)):
            depth += {"(": 1, ")": -1}.get(rules[index], 0)
            if depth == 0:
                out.append(rules[start:index + 1])
                break
        start = rules.find(head, start + 1)
    return out


def test_the_fetcher_profile_allows_only_reading_mail():
    text = (ROOT / "macos" / "kassensturz-mail.sb").read_text(encoding="utf-8")
    rules = "\n".join(line.split(";;")[0] for line in text.splitlines())
    assert "(deny default)" in rules
    assert "network-bind" not in rules and "network-inbound" not in rules
    outbound = _blocks(rules, "(allow network-outbound")
    assert len(outbound) == 1
    assert re.findall(r"\(remote ([a-z-]+) ", outbound[0]) == ["tcp", "unix-socket"]
    assert '(remote tcp "*:993")' in outbound[0] and "mDNSResponder" in outbound[0]
    writes = _blocks(rules, "(allow file-read* file-write*")
    assert [w.split() for w in writes] == [["(allow", "file-read*", "file-write*", "(subpath", "(param", '"SPOOL")))']]
    assert [" ".join(b.split()) for b in _blocks(rules, "(allow file-write")] == [
        '(allow file-write-data (literal "/dev/null"))']
    for forbidden in ('"BACKUPS"', '"CONFIG"', '"SOCKET"', '"KEYCHAINS"', "Kassensturz-Daten", "kassensturz.sqlite"):
        assert forbidden not in rules
    # The server's data folder and the login keychains appear only in a deny (security-model §3.24), and the deny
    # comes before the spool's allow (the last matching rule wins: only the spool inside DATA is open again).
    denies = _blocks(rules, "(deny file-read* file-write*")
    assert len(denies) == 1
    assert set(re.findall(r'\(param "([A-Z_]+)"\)', denies[0])) == {"DATA", "KEYCHAIN_FOLDER"}
    assert '(subpath "/Library/Keychains")' in denies[0]
    assert rules.index(denies[0]) < rules.index(writes[0])
    outside = rules.replace(denies[0], "")
    assert '"DATA"' not in outside and '"KEYCHAIN_FOLDER"' not in outside and "/Library/Keychains" not in outside
    # Reading: the secret folder, once, read only.
    reads = _blocks(rules, "(allow file-read*\n")
    assert sum('(param "MAIL_SECRET")' in r for r in reads) == 1
    assert rules.count('(param "MAIL_SECRET")') == 1
    # Programs: Python only; /usr/bin/security never (and denied explicitly), no keychain service.
    execs = _blocks(rules, "(allow process-exec")
    assert len(execs) == 1 and set(re.findall(r'"([^"]+)"', execs[0])) == {"PYTHON", "VENV_PYTHON"}
    assert [" ".join(b.split()) for b in _blocks(rules, "(deny process-exec")] == [
        '(deny process-exec (literal "/usr/bin/security"))']
    assert "/usr/bin/security" not in rules.replace('(deny process-exec\n    (literal "/usr/bin/security"))', "")
    lookups = _blocks(rules, "(allow mach-lookup")
    assert "SecurityServer" not in lookups[0] and "securityd" not in lookups[0]
    assert "com.apple.SecurityServer" in _blocks(rules, "(deny mach-lookup")[0]


def test_the_server_profile_denies_the_app_password_folder():
    """security-model §3.24, V23: the server cannot read the fetcher's app password, even if a folder it may read
    were ever widened: an explicit deny after its read/write allow."""
    from kassensturz import setup_mac

    text = (ROOT / "macos" / "kassensturz.sb").read_text(encoding="utf-8")
    rules = "\n".join(line.split(";;")[0] for line in text.splitlines())
    allow = _blocks(rules, "(allow file-read* file-write*")
    deny = _blocks(rules, "(deny file-read* file-write*")
    assert len(allow) == 1 and len(deny) == 1 and rules.index(allow[0]) < rules.index(deny[0])
    pattern = re.search(r'\(regex #"([^"]+)"\)', deny[0]).group(1)
    folder = setup_mac.Paths(Path("/Users/max")).mail_secret_dir
    assert re.search(pattern, str(folder)) and re.search(pattern, str(folder / setup_mac.MAIL_SECRET_NAME))
    assert re.search(pattern, "/System/Volumes/Data" + str(folder / "app-passwort"))
    assert not re.search(pattern, "/Users/max/Library/Application Support/Kassensturz-Abholer-alt/x")
    assert not re.search(pattern, "/Users/max/Kassensturz-Daten/kassensturz.sqlite")


def test_removal_of_kassensturz_removes_the_fetcher_too(mac):
    from kassensturz import cli_yahoo, macos, setup_mac

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 0
    ctx = mac.build(UI())
    lines = setup_mac.remove_mail(ctx, quiet=True)
    assert not mac.paths.mail_plist.exists() and not mac.paths.spool.exists()
    assert any("Hintergrunddienst" in line for line in lines)
    assert ctx.tools.runner.called(macos.LAUNCHCTL, "bootout")
    script = (ROOT / "uninstall-mac.command").read_text(encoding="utf-8")
    assert "de.kassensturz.mail" in script and '-s "kassensturz-yahoo"' in script


def test_setup_refreshes_an_installed_fetcher_agent(mac):
    import plistlib

    from kassensturz import cli_yahoo, setup_mac

    ui = UI({"Yahoo-Adresse": "max.muster@yahoo.de"}, secrets=[PASSWORD])
    assert cli_yahoo.run(_args("einrichten"), _config(mac.paths), mac.build(ui)) == 0
    mac.paths.mail_plist.write_bytes(plistlib.dumps({"Label": "de.kassensturz.mail", "EnvironmentVariables": {
        "KASSENSTURZ_YAHOO_ADDRESS": "max.muster@yahoo.de"}, "ProgramArguments": ["/alt/python"]}))
    ui = UI()
    setup_mac.refresh_mail_agent(mac.build(ui))
    args = plistlib.loads(mac.paths.mail_plist.read_bytes())["ProgramArguments"]
    assert args[-1] == "abholen" and "/alt/python" not in args and "aktualisiert" in ui.text


def test_the_update_scan_applies_the_mail_rules(tmp_path):
    from kassensturz import update_scan
    from tests.test_update_scan import make_tree

    def codes(report, level=None):
        return {f.code for f in report.findings if level is None or f.level == level}

    good = make_tree(tmp_path / "gut", {"kassensturz_mail/imap.py": "import imaplib\nimport ssl\n"})
    report = update_scan.scan(good)
    assert "forbidden_import" not in codes(report) and "mail_write" not in codes(report)
    bad = make_tree(tmp_path / "schlecht", {"kassensturz_mail/imap.py": "import imaplib\nconn.select('INBOX')\n"})
    assert "mail_write" in codes(update_scan.scan(bad), update_scan.VERBOTEN)
    bad = make_tree(tmp_path / "senden", {"kassensturz_mail/x.py": "import smtplib\n"})
    assert "forbidden_import" in codes(update_scan.scan(bad), update_scan.VERBOTEN)
    bad = make_tree(tmp_path / "server", {"kassensturz/x.py": "import imaplib\n"})
    assert "forbidden_import" in codes(update_scan.scan(bad), update_scan.VERBOTEN)
    bad = make_tree(tmp_path / "laden", {"kassensturz/x.py": "from kassensturz_mail import fetch\n"})
    assert "imports_mail_fetcher" in codes(update_scan.scan(bad), update_scan.VERBOTEN)
    bad = make_tree(tmp_path / "wort", {"kassensturz_mail/x.py": "C = 'EXPUNGE'\n"})
    assert "mail_write" in codes(update_scan.scan(bad), update_scan.VERBOTEN)
    changed = make_tree(tmp_path / "neu", {"kassensturz_mail/imap.py": "import imaplib\nHOST = 'x'\n"})
    report = update_scan.scan(changed, good)
    assert any(f.code == "setup_file" and f.path == "kassensturz_mail/imap.py" for f in report.findings)


def test_the_installed_copy_of_this_file_guards_updates(tmp_path):
    import shutil

    from kassensturz import update_scan
    from tests.test_update_scan import make_tree

    installed = make_tree(tmp_path / "installiert")
    (installed / "tests").mkdir(exist_ok=True)
    shutil.copy(Path(__file__), installed / "tests" / "test_mail_guard.py")
    new = make_tree(tmp_path / "neu", {"kassensturz_mail/imap.py": "def f(conn):\n    return conn.expunge()\n"})
    for stand_in in (True, False):
        report = update_scan.scan(new, installed)
        update_scan.add_installed_guard_rails(report, installed, new, force_stand_in=stand_in)
        found = [f for f in report.findings if f.code == "guard_rail" and "Belege-Programm" in f.text]
        assert found and all(f.level == update_scan.VERBOTEN for f in found)
    assert update_scan.installed_guard_rails(installed, ROOT, force_stand_in=True, rails=update_scan.MAIL_GUARD_RAILS,
                                             module_name="_mail_guard_probe") == []


# =========================================================================================================
# Owner docs
# =========================================================================================================


def test_the_owner_docs_explain_the_app_password_and_the_terminal_command():
    guide = (ROOT / "docs" / "mac-einrichtung.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    model = (ROOT / "docs" / "security-model.md").read_text(encoding="utf-8")
    for text in (guide, readme):
        assert "kassensturz yahoo einrichten" in text and "App-Passwort" in text
    assert "login.yahoo.com" in guide and "kassensturz yahoo entfernen" in guide
    assert "### 3.24" in model and "kassensturz_mail" in model
    contract = (ROOT / "docs" / "api-contract.md").read_text(encoding="utf-8")
    assert "GET /api/mail/status" in contract


# =========================================================================================================
# B09: one hostile mail never ends a run or stalls the receipts
# =========================================================================================================


def _nested(depth: int) -> bytes:
    head = b'From: "amazon.de" <x@evil.example>\r\nSubject: hi\r\nMIME-Version: 1.0\r\n'
    body = b"".join(b'Content-Type: multipart/mixed; boundary="b%d"\r\n\r\n--b%d\r\n' % (i, i) for i in range(depth))
    return head + body + b"Content-Type: text/plain\r\n\r\nx\r\n"


def test_a_deeply_nested_poison_mail_is_skipped_and_the_receipt_after_it_arrives(spool):
    """The reviewer's probe (r3/probe_poison.py): before, the parser's RecursionError ended every run on that mail."""
    yahoo = FakeYahoo({1: _nested(3000), 2: AMAZON})
    status = _run(spool, yahoo)
    assert status["result"] == "ok" and status["found"] == 1 and status["skipped"] == 1, status
    assert len(_files(spool)) == 1
    state = json.loads((spool / "state.json").read_text())
    assert state["last_uid"] == 2


def test_any_parser_failure_skips_only_that_mail(spool, monkeypatch):
    from kassensturz_mail import parse

    real = parse.parse_message

    def flaky(raw, *args, **kwargs):
        if b"GEHEIMER-TEXT" not in raw:
            raise UnicodeError("kaputt")
        return real(raw, *args, **kwargs)

    monkeypatch.setattr(parse, "parse_message", flaky)
    status = _run(spool, FakeYahoo({1: PAYPAL, 2: AMAZON, 3: APPLE}))
    assert status["result"] == "ok" and status["found"] == 1 and status["skipped"] == 2, status
    assert json.loads((spool / "state.json").read_text())["last_uid"] == 3


def test_an_idna_charset_is_skipped_not_fatal():
    from kassensturz_mail import parse

    raw = (_auth_header("amazon.de") + b"From: Amazon <bestellung@amazon.de>\r\nSubject: Ihre Bestellung\r\n"
           b"MIME-Version: 1.0\r\nContent-Type: text/plain; charset=idna\r\n\r\nGesamtbetrag: 12,34 EUR\r\n")
    result = parse.parse_message(raw, _senders(), today=TODAY)
    assert isinstance(result, (parse.Skipped, parse.Receipt))  # no UnicodeError


def test_a_script_flood_parses_in_well_under_a_second():
    import time

    from kassensturz.engine import receipts
    from kassensturz_mail import parse

    started = time.perf_counter()
    receipts.html_to_text("<script>" * 20_000)
    raw = (_auth_header("amazon.de") + b"From: Amazon <bestellung@amazon.de>\r\nSubject: Ihre Bestellung\r\n"
           b"MIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n" + b"<script>" * 250_000)
    parse.parse_message(raw, _senders(), today=TODAY)
    receipts.extract_amounts("1" + ".000" * 50_000)
    assert time.perf_counter() - started < 1.0
    assert receipts.html_to_text("<head><title>x</title></head>A<script>b()</script>B<style>c</style>C") == "A B C"


def test_a_mail_that_hits_the_time_limit_twice_is_skipped_and_reported(spool, monkeypatch):
    """When the hard time limit stops a run inside the same mail twice in a row, that mail is skipped and the run
    reports `stuck` (a warning in the self-check), so the receipts never stall unseen."""
    from kassensturz import mail_import
    from kassensturz_mail import fetch, parse

    real = parse.parse_message

    def hang(raw, *args, **kwargs):
        if b"paypal" in raw:
            raise fetch.TimeLimit()
        return real(raw, *args, **kwargs)

    monkeypatch.setattr(parse, "parse_message", hang)
    yahoo = FakeYahoo({1: AMAZON, 2: PAYPAL, 3: APPLE})
    first = _run(spool, yahoo)
    assert first["result"] == "partial" and first["found"] == 1, first
    state = json.loads((spool / "state.json").read_text())
    assert state["last_uid"] == 1 and state["stuck_uid"] == 2
    second = _run(spool, yahoo)
    assert second["result"] == "stuck" and second["skipped"] == 1, second
    assert json.loads((spool / "state.json").read_text())["last_uid"] == 2
    assert "stuck" in fetch.CODES and mail_import.TEXTS["stuck"]
    third = _run(spool, yahoo)
    assert third["result"] == "ok" and third["found"] == 1, third  # Apple: the receipts flow again
    assert "stuck_uid" not in json.loads((spool / "state.json").read_text())


def _auth_header(domain: str) -> bytes:
    return (f"Authentication-Results: atlas1.mail.yahoo.com; dkim=pass header.i=@{domain} header.s=x; "
            f"dmarc=pass(p=QUARANTINE) header.from={domain};\r\n").encode()


# =========================================================================================================
# B11: a stranger's PayPal money request is no receipt; member messages neither
# =========================================================================================================


@pytest.mark.parametrize("subject", [
    "Zahlungsaufforderung von Kundendienst - Rückruf 0800 123456",
    "Rechnung von Fremde GmbH",
    "Kundendienst hat Ihnen eine Zahlungsaufforderung gesendet",
    "Max hat Ihnen 49,99 EUR gesendet",
    "You have a money request",
    "Invoice from Strange Corp",
    "Geld angefordert",
    "Neue Nachricht von PayPal",
])
def test_paypal_mails_that_are_not_the_payers_receipt_are_skipped(subject):
    from kassensturz_mail import parse

    raw = make_mail("PayPal <service@paypal.de>", subject, "Betrag: 49,99 EUR\nBitte rufen Sie 0800 123456 an.\n")
    assert parse.parse_message(raw, _senders(), today=TODAY) == parse.Skipped("not_receipt")


def test_the_reviewers_paypal_probe_is_skipped():
    from kassensturz_mail import parse

    raw = (b"Authentication-Results: atlas-production.v2-mail-prod1-gq1.omega.yahoo.com; dkim=pass header.i=@paypal.de "
           b"header.s=pp-dkim1; spf=pass smtp.mailfrom=paypal.de; dmarc=pass(p=REJECT) header.from=paypal.de;\r\n"
           b"From: PayPal <service@paypal.de>\r\nSubject: =?utf-8?q?Zahlungsaufforderung_von_Kundendienst_-_R=C3=BCckruf_0800_123456?=\r\n"
           b"Message-ID: <x1@paypal.de>\r\nDate: Tue, 1 Dec 2026 10:00:00 +0100\r\nMIME-Version: 1.0\r\n"
           b"Content-Type: text/plain; charset=utf-8\r\n\r\nKundendienst hat Ihnen eine Zahlungsaufforderung gesendet.\r\n"
           b"Betrag: 49,99 EUR\r\nHinweis: Bitte rufen Sie 0800 123456 an.\r\n")
    assert parse.parse_message(raw, _senders(), today=TODAY) == parse.Skipped("not_receipt")


@pytest.mark.parametrize("subject", [
    "Sie haben eine Zahlung an Spotify AB gesendet",
    "Zahlungsbeleg für Ihre Zahlung an Fahrradladen Huber",
    "Receipt for your payment to Spotify AB",
    "Ihre Zahlung an Spotify AB",
])
def test_the_payers_own_paypal_confirmations_stay_receipts(subject):
    from kassensturz_mail import parse

    raw = make_mail("PayPal <service@paypal.de>", subject, "Sie haben 10,99 € EUR an Spotify AB gesendet.\nGesamt 10,99 €")
    result = parse.parse_message(raw, _senders(), today=TODAY)
    assert isinstance(result, parse.Receipt) and result.kind == "paypal" and result.amounts[0] == 1099


@pytest.mark.parametrize("sender, subject", [
    ("eBay-Mitglied <abc123@members.ebay.de>", "Bestellbestätigung: Frage zu Ihrem Artikel"),
    ("Verkäufer <xyz@marketplace.amazon.de>", "Bestellung 302-1234567-1234567: Nachricht vom Verkäufer"),
    ("Gastgeber <h1@mchat.booking.com>", "Buchung 4711: Bestätigung"),
    ("Airbnb <automated@airbnb.com>", "Buchung bestätigt: Nachricht von Anna"),
    ("eBay <ebay@ebay.de>", "Neue Nachricht von einem Mitglied zu Ihrer Bestellung"),
])
def test_member_messages_of_listed_platforms_are_not_receipts(sender, subject):
    from kassensturz_mail import parse

    raw = make_mail(sender, subject, "Gesamt 49,99 €\nBestellnummer 12-34567-89012")
    assert parse.parse_message(raw, _senders(), today=TODAY) == parse.Skipped("not_receipt")


@pytest.mark.parametrize("header", ["From", "Subject"])
def test_huge_or_heavily_encoded_headers_are_skipped_fast(header):
    """A From or Subject header over 2 KB or with more than 20 encoded words is never MIME-decoded."""
    import time

    from kassensturz_mail import parse

    plain = make_mail("bestellbestaetigung@amazon.de", "Deine Bestellung", "Gesamtbetrag: 23,98 €")
    assert isinstance(parse.parse_message(plain, _senders(), today=TODAY), parse.Receipt)

    def with_header(value: bytes) -> bytes:  # the raw bytes, never through a MIME encoder
        lines = plain.split(b"\n")
        at = next(i for i, line in enumerate(lines) if line.startswith(header.encode() + b":"))
        return b"\n".join(lines[:at] + [header.encode() + b": " + value] + lines[at + 1:])

    words = b" ".join(b"=?utf-8?q?a?=" for _ in range(80000))
    value = words + b" <bestellbestaetigung@amazon.de>" if header == "From" else words
    raw = with_header(value)
    start = time.perf_counter()
    assert parse.parse_message(raw, _senders(), today=TODAY) == parse.Skipped("sender")
    assert time.perf_counter() - start < 0.1
    few = b" ".join(b"=?utf-8?q?a?=" for _ in range(21))
    value = few + b" <bestellbestaetigung@amazon.de>" if header == "From" else few
    assert parse.parse_message(with_header(value), _senders(), today=TODAY) == parse.Skipped("sender")
