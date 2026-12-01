"""Guard-rail scan of a new Kassensturz version, run by the INSTALLED version before any new code runs.

Security model §3.2 and §3.17, build plan §1.1. The scan only reads files: it never imports,
executes or adds anything from the scanned tree to ``sys.path``. It uses the standard library only,
so ``update-mac.command`` can run the installed copy with ``python -I`` from an empty folder.

Findings have three levels:
- ``verboten``: the update is refused (money-moving or prompt code, banking libraries, code that would
  run without being checked such as ``.pyc`` files, native modules, ``.pth`` files, foreign package
  sources, a version that is not newer, an unreadable file);
- ``achtung``: shown prominently; the owner decides with ``ja`` (changed setup scripts, sandbox profile,
  build system, new or changed packages, new internet addresses, new network or exec imports);
- ``info``: counts of changed files.

Command line: ``python -I update_scan.py --neu DIR [--installiert DIR] [--json] [--nur-verboten]``.
Exit code 0 = nothing to note, 1 = needs attention, 2 = refused.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import re
import stat
import sys
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Optional

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 is not supported by Kassensturz
    tomllib = None  # type: ignore[assignment]

VERBOTEN = "verboten"
ACHTUNG = "achtung"
INFO = "info"


def _j(*parts: str) -> str:
    """Join pieces. The rule tables below are written in pieces so that this file does not contain the
    tokens it forbids (it scans itself, and so does tests/test_security_model.py)."""
    return "".join(parts)


# Modules whose import means bank-write or mail access (security model §3.2).
FORBIDDEN_MODULES = frozenset({
    _j("fin", "ts"), _j("dkb", "_robo"), _j("sele", "nium"), _j("sele", "niumbase"), _j("web", "sockets"),
    _j("py", "tr"), _j("imap", "lib"), _j("smtp", "lib"), _j("pop", "lib"), _j("sepa", "xml"), _j("mt", "940"),
    _j("curl", "_cffi"),
})
# Tokens forbidden in kassensturz/**/*.py (security model §3.2, test_no_money_moving_code).
FORBIDDEN_TOKENS = (
    _j("/pay", "ments"), _j("simpleCreate", "Order"), _j("sepa_", "transfer"), _j("sepa_", "debit"),
    _j("createSavings", "Plan"), _j("pay", "out"), _j("cancel", "Order"), _j("def a", "sk"), _j(".wait", "ing("),
    _j("EPC", "069"), _j("Giro", "Code"),
)
EPC_QR = re.compile(_j(r"BC", r"D\\n|^\s*BC", r"D\s*$"), re.M)
# Tokens forbidden in kassensturz/web/** (security model §3.2, test_no_prompt_ui).
PROMPT_UI_PATTERNS = (
    (re.compile(re.escape(_j("one-time-", "code"))), "Eingabefeld für Einmal-Codes"),
    (re.compile(_j(r"\bT", r"AN\b")), "Abfrage eines Bank-Codes"),
    (re.compile(re.escape(_j("photo", "TAN"))), "Abfrage eines Bank-Codes"),
    (re.compile(re.escape(_j("/ans", "wer"))), "Antwort an eine Bank-Abfrage"),
    (re.compile(re.escape(_j("prompt", ".kind"))), "Bank-Abfrage-Dialog"),
    (re.compile(_j(r"(?i)\b(?:dkb[a-z]*|trade-?republic|tr-?app|paypal|n26|comdirect|sparkasse|ing|consors[a-z]*|",
                   r"bunq|revolut|scalable[a-z]*)://")), "Sprung in eine Bank-App"),
)
APP_OPEN = _j("-App ", "öffnen")
APP_OPEN_ALLOWED = "kassensturz/web/pages/verbindungen.js"
# Packages that must never be in uv.lock (security model §3.2, test_lockfile_has_no_banking_write_libs).
FORBIDDEN_PACKAGES = frozenset({
    _j("fin", "ts"), _j("sepa", "xml"), _j("mt-", "940"), _j("mt", "940"), _j("dkb-", "robo"),
    _j("sele", "niumbase"), _j("sele", "nium"), _j("curl-", "cffi"), _j("py", "tr"),
})
FORBIDDEN_DIRECT_DEPENDENCIES = frozenset({_j("web", "sockets")})
PYPI = "https://pypi.org/simple"
# Imports that give code new ways to reach the network or run other code. New ones need a look.
RISKY_MODULES = frozenset({
    "socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "telnetlib",
    "xmlrpc", "subprocess", "ctypes", "cffi", "marshal", "pickle", "importlib", "runpy", "code", "codeop",
    "zipimport", "webbrowser", "multiprocessing", "pty", "asyncio.subprocess",
})
RISKY_CALLS = frozenset({"exec", "eval", "compile", "__import__"})
# Files whose change the owner must see (setup scripts, sandbox, the scanner itself).
SETUP_FILES = {
    "install-mac.command": "das Installationsprogramm",
    "update-mac.command": "das Update-Programm",
    "uninstall-mac.command": "das Entfernen-Programm",
    "start.command": "das Start-Programm",
    "start.bat": "das Start-Programm für Windows",
    "kassensturz/setup_mac.py": "die Einrichtung am Mac",
    "kassensturz/macos.py": "die Aufrufe von macOS- und Tailscale-Werkzeugen",
    "kassensturz/update_scan.py": "diese Update-Prüfung selbst",
    "kassensturz/cli_setup.py": "die Einrichtungs-Befehle im Terminal",
}
SETUP_PREFIXES = {"macos/": "die Sandbox oder den Hintergrunddienst"}
NATIVE_SUFFIXES = (".so", ".dylib", ".pyd", ".dll", ".bundle", ".node")
BYTECODE_SUFFIXES = (".pyc", ".pyo")
TEXT_SUFFIXES = (".py", ".js", ".mjs", ".html", ".css", ".json", ".webmanifest", ".txt", ".md", ".svg", ".toml")
WEB_SUFFIXES = (".js", ".mjs", ".html", ".htm", ".json", ".webmanifest", ".svg", ".css")
# Bidi and direction marks (Trojan Source). Built from code points so this file stays free of them.
BIDI = re.compile("[" + "".join(map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C))) + "]")
URL_HOST = re.compile(r"(?i)\b(?:https?|wss?)://([a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+)")
SKIP_ALWAYS = {".git"}
SKIP_INSTALLED = {".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
MAX_TEXT = 5 * 1024 * 1024
VERSION_TAG = re.compile(r"^v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")


# ---------------------------------------------------------------------------------------------


@dataclass
class Finding:
    level: str
    code: str
    text: str
    path: str = ""


@dataclass
class ScanReport:
    findings: list = field(default_factory=list)
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    new_version: Optional[str] = None
    installed_version: Optional[str] = None

    def add(self, level: str, code: str, text: str, path: str = "") -> None:
        finding = Finding(level, code, text, path)
        if finding not in self.findings:
            self.findings.append(finding)

    def of(self, level: str) -> list:
        return [f for f in self.findings if f.level == level]

    @property
    def refused(self) -> bool:
        return bool(self.of(VERBOTEN))

    @property
    def needs_attention(self) -> bool:
        return bool(self.of(ACHTUNG))

    @property
    def exit_code(self) -> int:
        return 2 if self.refused else 1 if self.needs_attention else 0

    def to_json(self) -> str:
        return json.dumps({
            "refused": self.refused, "needs_attention": self.needs_attention,
            "new_version": self.new_version, "installed_version": self.installed_version,
            "findings": [asdict(f) for f in self.findings],
            "added": self.added, "removed": self.removed, "changed": self.changed,
        }, ensure_ascii=False, indent=2)

    def summary(self) -> str:
        """German summary for the owner."""
        lines = []
        title = "Prüfung der neuen Version"
        if self.new_version:
            title += f" {self.new_version}"
        if self.installed_version:
            title += f" (installiert: {self.installed_version})"
        lines += [title, "Geprüft hat deine installierte Version. Von der neuen Version lief dabei nichts.", ""]
        forbidden = self.of(VERBOTEN)
        attention = self.of(ACHTUNG)
        if forbidden:
            lines.append(f"ERGEBNIS: ABGELEHNT. Die neue Version enthält, was Kassensturz nie enthalten darf ({len(forbidden)}):")
            lines += [f"  - {_where(f)}{f.text}" for f in forbidden[:40]]
            if len(forbidden) > 40:
                lines.append(f"  … und {len(forbidden) - 40} weitere.")
            lines.append("")
        if attention:
            lines.append(f"BITTE GENAU ANSEHEN ({len(attention)}):")
            lines += [f"  - {_where(f)}{f.text}" for f in attention[:60]]
            if len(attention) > 60:
                lines.append(f"  … und {len(attention) - 60} weitere.")
            lines.append("")
        if not forbidden and not attention:
            lines += ["Die Prüfung hat nichts Auffälliges gefunden.", ""]
        if self.added or self.removed or self.changed:
            lines.append(
                f"Geänderte Dateien: {len(self.changed)}, neue: {len(self.added)}, entfernte: {len(self.removed)}."
            )
        return "\n".join(lines).rstrip() + "\n"


def _where(finding: Finding) -> str:
    return f"{finding.path}: " if finding.path else ""


# ---------------------------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------------------------


def parse_version(tag: Optional[str]) -> Optional[tuple]:
    """``v1.2.3`` → (1, 2, 3). Anything else (pre-releases, branch names) → None."""
    match = VERSION_TAG.fullmatch(tag) if isinstance(tag, str) else None
    return tuple(int(x) for x in match.groups()) if match else None


def is_newer(new_tag: Optional[str], installed_tag: Optional[str]) -> bool:
    new, old = parse_version(new_tag), parse_version(installed_tag)
    return new is not None and old is not None and new > old


def newest(tags: Iterable[str]) -> Optional[str]:
    valid = [t for t in tags if parse_version(t)]
    return max(valid, key=parse_version) if valid else None


def normalize_package(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# ---------------------------------------------------------------------------------------------
# Walking a tree
# ---------------------------------------------------------------------------------------------


@dataclass
class Entry:
    rel: str
    kind: str  # file | symlink | other
    path: Path
    digest: str = ""
    size: int = 0
    link: str = ""


def walk(root: Path, installed: bool, report: Optional[ScanReport] = None) -> dict:
    """All entries below ``root`` by relative POSIX path. Never follows symlinks."""
    entries: dict = {}
    skip = SKIP_ALWAYS | (SKIP_INSTALLED if installed else set())
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            full = base / name
            rel = full.relative_to(root).as_posix()
            if name in skip and (name != ".git" or base == root):
                continue
            if full.is_symlink():
                entries[rel] = Entry(rel, "symlink", full, link=os.readlink(full))
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = base / name
            rel = full.relative_to(root).as_posix()
            if installed and (name.endswith(BYTECODE_SUFFIXES) or "__pycache__" in rel.split("/")):
                continue
            try:
                info = full.lstat()
            except OSError:
                if report is not None:
                    report.add(VERBOTEN, "unreadable", "Datei lässt sich nicht lesen und damit nicht prüfen.", rel)
                continue
            if stat.S_ISLNK(info.st_mode):
                entries[rel] = Entry(rel, "symlink", full, link=os.readlink(full))
            elif stat.S_ISREG(info.st_mode):
                entries[rel] = Entry(rel, "file", full, digest=_sha256(full), size=info.st_size)
            else:
                entries[rel] = Entry(rel, "other", full)
    return entries


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _read_bytes(entry: Entry) -> Optional[bytes]:
    if entry.size > MAX_TEXT:
        return None
    try:
        with open(entry.path, "rb") as handle:
            return handle.read(MAX_TEXT + 1)
    except OSError:
        return None


# ---------------------------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------------------------


def _in_scope_code(rel: str) -> bool:
    """Python that can run on the Mac: the package, root scripts, macos/. Not tests/ or docs/."""
    parts = rel.split("/")
    return rel.endswith(".py") and (parts[0] in ("kassensturz", "macos") or len(parts) == 1)


def check_structure(entries: dict, report: ScanReport, root: Path) -> None:
    grouped = ScanReport()
    _check_entries(entries, grouped)
    by_code: dict = {}
    for finding in grouped.findings:
        by_code.setdefault((finding.level, finding.code), []).append(finding)
    for (level, code), items in by_code.items():
        if len(items) <= 3:
            for item in items:
                report.add(item.level, item.code, item.text, item.path)
        else:
            report.add(level, code, f"{items[0].text} ({len(items)} Dateien, z. B. {items[0].path})")
    if not (root / "pyproject.toml").is_file() or not (root / "kassensturz" / "__init__.py").is_file():
        report.add(VERBOTEN, "not_kassensturz", "Das sieht nicht nach Kassensturz aus (pyproject.toml oder kassensturz/ fehlt).")


def _check_entries(entries: dict, report: ScanReport) -> None:
    for rel, entry in entries.items():
        parts = rel.split("/")
        name = parts[-1]
        if entry.kind == "other":
            report.add(VERBOTEN, "special_file", "Spezialdatei (Gerät, Pipe oder Socket) im Programm.", rel)
            continue
        if entry.kind == "symlink":
            target = entry.link
            resolved = os.path.normpath(os.path.join(os.path.dirname(rel), target))
            if os.path.isabs(target) or resolved == ".." or resolved.startswith("../"):
                report.add(VERBOTEN, "symlink_outside", f"Verknüpfung zeigt aus dem Programmordner hinaus ({target}).", rel)
            else:
                report.add(ACHTUNG, "symlink", f"Verknüpfung auf {target}.", rel)
            continue
        if ".venv" in parts:
            report.add(VERBOTEN, "venv", "Die neue Version bringt eine fertige Python-Umgebung (.venv) mit.", rel)
        elif "__pycache__" in parts or name.endswith(BYTECODE_SUFFIXES):
            report.add(VERBOTEN, "bytecode", "Vorübersetzter Python-Code (.pyc) – er liefe ungeprüft.", rel)
        elif name.endswith(NATIVE_SUFFIXES):
            report.add(VERBOTEN, "native", "Vorübersetzter Maschinencode – er liefe ungeprüft.", rel)
        elif name.endswith(".pth"):
            report.add(VERBOTEN, "pth", "Eine .pth-Datei würde beim Start von Python Code ausführen.", rel)
        elif name in ("sitecustomize.py", "usercustomize.py"):
            report.add(VERBOTEN, "sitecustomize", "Diese Datei würde beim Start von Python Code ausführen.", rel)
        elif name == ".gitmodules":
            report.add(VERBOTEN, "submodule", "Die neue Version lädt fremde Git-Module nach.", rel)
        elif name == "uv.toml":
            report.add(VERBOTEN, "uv_toml", "Eine uv.toml würde ändern, woher Pakete geladen werden.", rel)
        elif name == ".gitattributes":
            data = _read_bytes(entry) or b""
            if b"filter=" in data:
                report.add(ACHTUNG, "git_filter", "Git-Filter in .gitattributes.", rel)
        elif entry.size > 20 * 1024 * 1024:
            report.add(ACHTUNG, "large", f"Sehr große Datei ({entry.size // (1024 * 1024)} MB).", rel)


def _python_source(entry: Entry, report: ScanReport) -> Optional[str]:
    raw = _read_bytes(entry)
    if raw is None:
        report.add(VERBOTEN, "py_unreadable", "Python-Datei zu groß oder nicht lesbar – nicht prüfbar.", entry.rel)
        return None
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    except SyntaxError:
        report.add(VERBOTEN, "py_encoding", "Unklare Zeichenkodierung – nicht prüfbar.", entry.rel)
        return None
    if encoding not in ("utf-8", "utf-8-sig"):
        report.add(VERBOTEN, "py_encoding", f"Ungewöhnliche Zeichenkodierung „{encoding}“ kann Code verstecken.", entry.rel)
        return None
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        report.add(VERBOTEN, "py_encoding", "Ungültige Zeichen – nicht prüfbar.", entry.rel)
        return None


def python_imports(tree: ast.AST) -> tuple:
    """(top-level modules imported, full dotted names, risky builtin calls) of a parsed file."""
    tops: set = set()
    full: set = set()
    calls: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                full.add(alias.name)
                tops.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            full.add(node.module)
            tops.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name in RISKY_CALLS:
                calls.add(name)
            if name in ("__import__", "import_module") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    full.add(arg.value)
                    tops.add(arg.value.split(".")[0])
    return tops, full, calls


def check_python(entries: dict, report: ScanReport, installed: Optional[dict]) -> None:
    old_imports = _imports_by_file(installed) if installed is not None else None
    for rel, entry in entries.items():
        if entry.kind != "file" or not _in_scope_code(rel):
            continue
        source = _python_source(entry, report)
        if source is None:
            continue
        if BIDI.search(source):
            report.add(VERBOTEN, "bidi", "Unsichtbare Steuerzeichen, die Code anders aussehen lassen, als er ist.", rel)
        try:
            tree = ast.parse(source, filename=rel)
        except (SyntaxError, ValueError):
            report.add(VERBOTEN, "py_syntax", "Python-Datei lässt sich nicht lesen und damit nicht prüfen.", rel)
            continue
        tops, full, calls = python_imports(tree)
        for module in sorted(tops & FORBIDDEN_MODULES):
            report.add(VERBOTEN, "forbidden_import", f"Lädt „{module}“ – eine Bibliothek für Bank- oder Mail-Zugänge.", rel)
        if rel.startswith("kassensturz/") and "tests" in tops:
            report.add(VERBOTEN, "imports_tests", "Programmcode lädt Testcode, der nicht geprüft wird.", rel)
        for token in FORBIDDEN_TOKENS:
            if token in source:
                report.add(VERBOTEN, "forbidden_token", f"Enthält „{token}“ (Zahlungs- oder Abfrage-Code).", rel)
        if EPC_QR.search(source):
            report.add(VERBOTEN, "forbidden_token", "Enthält einen Überweisungs-QR-Code.", rel)
        if old_imports is not None:
            before_tops, before_full, before_calls = old_imports.get(rel, (set(), set(), set()))
            risky_now = {m for m in full | tops if m in RISKY_MODULES or m.split(".")[0] in RISKY_MODULES}
            risky_before = {m for m in before_full | before_tops if m in RISKY_MODULES or m.split(".")[0] in RISKY_MODULES}
            for module in sorted({m.split(".")[0] for m in risky_now} - {m.split(".")[0] for m in risky_before}):
                report.add(ACHTUNG, "new_risky_import", f"Neu: nutzt „{module}“ (Netzwerk oder Ausführen von Code).", rel)
            for call in sorted(calls - before_calls):
                report.add(ACHTUNG, "new_risky_call", f"Neu: ruft „{call}()“ auf (führt Text als Code aus).", rel)


def _imports_by_file(entries: dict) -> dict:
    result = {}
    for rel, entry in entries.items():
        if entry.kind != "file" or not _in_scope_code(rel):
            continue
        raw = _read_bytes(entry)
        if raw is None:
            continue
        try:
            result[rel] = python_imports(ast.parse(raw, filename=rel))
        except (SyntaxError, ValueError):
            continue
    return result


def check_web(entries: dict, report: ScanReport) -> None:
    for rel, entry in entries.items():
        if entry.kind != "file" or not rel.startswith("kassensturz/web/") or not rel.endswith(WEB_SUFFIXES):
            continue
        raw = _read_bytes(entry)
        if raw is None:
            report.add(ACHTUNG, "web_unreadable", "Datei der App zu groß zum Prüfen.", rel)
            continue
        text = raw.decode("utf-8", errors="replace")
        if BIDI.search(text) and rel.endswith((".js", ".mjs", ".html", ".htm")):
            report.add(VERBOTEN, "bidi", "Unsichtbare Steuerzeichen, die Code anders aussehen lassen, als er ist.", rel)
        for pattern, meaning in PROMPT_UI_PATTERNS:
            if pattern.search(text):
                report.add(VERBOTEN, "prompt_ui", f"App enthält wieder Bank-Abfragen ({meaning}).", rel)
        if APP_OPEN in text and rel != APP_OPEN_ALLOWED:
            report.add(VERBOTEN, "prompt_ui", f"App fordert auf, eine Bank-App zu öffnen („{APP_OPEN}“).", rel)


def hosts_in(entries: dict) -> dict:
    """Internet host names mentioned in program files → first file that mentions them."""
    found: dict = {}
    for rel, entry in entries.items():
        if entry.kind != "file" or not rel.startswith("kassensturz/") or not rel.endswith(TEXT_SUFFIXES):
            continue
        raw = _read_bytes(entry)
        if raw is None:
            continue
        for match in URL_HOST.finditer(raw.decode("utf-8", errors="replace")):
            found.setdefault(match.group(1).lower(), rel)
    return found


def check_hosts(new: dict, installed: dict, report: ScanReport) -> None:
    before = hosts_in(installed)
    for host, rel in sorted(hosts_in(new).items()):
        if host not in before:
            report.add(ACHTUNG, "new_host", (
                f"Neue Internet-Adresse im Programm: {host}. Kassensturz spricht sonst nur mit Enable Banking "
                "und den Mitteilungs-Diensten. Hast du so etwas nicht erwartet: nicht installieren."
            ), rel)


def _load_toml(path: Path, report: ScanReport, label: str) -> Optional[dict]:
    if tomllib is None:
        report.add(VERBOTEN, "toml", "Diese Python-Version kann die Paketliste nicht lesen.")
        return None
    try:
        with open(path, "rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        report.add(VERBOTEN, "toml_missing", f"{label} fehlt.", path.name)
    except (OSError, ValueError) as exc:
        report.add(VERBOTEN, "toml_invalid", f"{label} lässt sich nicht lesen ({type(exc).__name__}).", path.name)
    return None


def _requirement_name(requirement: str) -> str:
    match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement or "")
    return normalize_package(match.group(1)) if match else ""


def check_pyproject(new_root: Path, installed_root: Optional[Path], report: ScanReport) -> None:
    data = _load_toml(new_root / "pyproject.toml", report, "pyproject.toml")
    if data is None:
        return
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    if project.get("name") != "kassensturz":
        report.add(VERBOTEN, "project_name", "pyproject.toml gehört nicht zu Kassensturz.", "pyproject.toml")
    dependencies = list(project.get("dependencies") or [])
    for name in sorted({_requirement_name(d) for d in dependencies if isinstance(d, str)}):
        if name in FORBIDDEN_PACKAGES or name in FORBIDDEN_DIRECT_DEPENDENCIES:
            report.add(VERBOTEN, "forbidden_dependency", f"Hängt direkt von „{name}“ ab.", "pyproject.toml")
    optional = project.get("optional-dependencies") or {}
    if isinstance(optional, dict):
        for extra, items in optional.items():
            for name in {_requirement_name(d) for d in (items or []) if isinstance(d, str)}:
                if name in FORBIDDEN_PACKAGES or name in FORBIDDEN_DIRECT_DEPENDENCIES:
                    report.add(VERBOTEN, "forbidden_dependency", f"Zusatz „{extra}“ bringt „{name}“ mit.", "pyproject.toml")
    tool_uv = (data.get("tool") or {}).get("uv") if isinstance(data.get("tool"), dict) else None
    if isinstance(tool_uv, dict):
        for key in ("index", "index-url", "extra-index-url", "find-links", "no-index", "index-strategy",
                    "no-build-isolation", "no-build-isolation-package", "config-settings"):
            if key in tool_uv:
                report.add(VERBOTEN, "uv_index", f"[tool.uv] {key}: ändert, woher oder wie Pakete geladen werden.", "pyproject.toml")
        sources = tool_uv.get("sources") or {}
        if isinstance(sources, dict):
            for name, source in sources.items():
                report.add(VERBOTEN, "uv_source", f"Paket „{name}“ käme nicht von PyPI ({source}).", "pyproject.toml")
    if installed_root is None:
        return
    old = _load_toml(installed_root / "pyproject.toml", ScanReport(), "pyproject.toml") or {}
    if data.get("build-system") != old.get("build-system"):
        report.add(ACHTUNG, "build_system", "Der Bau-Abschnitt [build-system] ist geändert (wird bei der Installation nicht ausgeführt).", "pyproject.toml")
    old_uv = (old.get("tool") or {}).get("uv") if isinstance(old.get("tool"), dict) else None
    if tool_uv != old_uv:
        report.add(ACHTUNG, "tool_uv", "Die Einstellungen für uv ([tool.uv]) sind geändert.", "pyproject.toml")


def _lock_packages(data: dict, report: ScanReport, label: str) -> dict:
    packages = {}
    items = data.get("package")
    if not isinstance(items, list):
        report.add(VERBOTEN, "lock_invalid", f"{label}: keine Paketliste.", "uv.lock")
        return packages
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            report.add(VERBOTEN, "lock_invalid", f"{label}: unlesbarer Eintrag.", "uv.lock")
            continue
        name = normalize_package(item["name"])
        hashes = set()
        sdist = item.get("sdist") if isinstance(item.get("sdist"), dict) else None
        wheels = item.get("wheels") if isinstance(item.get("wheels"), list) else []
        if sdist and isinstance(sdist.get("hash"), str):
            hashes.add(sdist["hash"])
        for wheel in wheels:
            if isinstance(wheel, dict) and isinstance(wheel.get("hash"), str):
                hashes.add(wheel["hash"])
        key = (name, str(item.get("version", "")))
        packages[key] = {"source": item.get("source"), "hashes": hashes, "sdist_only": bool(sdist) and not wheels}
    return packages


def check_lock(new_root: Path, installed_root: Optional[Path], report: ScanReport) -> None:
    data = _load_toml(new_root / "uv.lock", report, "uv.lock")
    if data is None:
        return
    new = _lock_packages(data, report, "uv.lock")
    for (name, version), info in sorted(new.items()):
        source = info["source"]
        if name in FORBIDDEN_PACKAGES:
            report.add(VERBOTEN, "forbidden_package", f"Paket „{name}“ ist für Kassensturz verboten.", "uv.lock")
        if name == "kassensturz":
            if not (isinstance(source, dict) and set(source) <= {"editable", "virtual"} and set(source.values()) == {"."}):
                report.add(VERBOTEN, "lock_source", "Kassensturz selbst käme aus einer fremden Quelle.", "uv.lock")
            continue
        if not (isinstance(source, dict) and source.get("registry") == PYPI and set(source) == {"registry"}):
            report.add(VERBOTEN, "lock_source", f"Paket „{name}“ käme nicht von PyPI ({source}).", "uv.lock")
        if not info["hashes"]:
            report.add(VERBOTEN, "lock_hash", f"Paket „{name}“ hat keine Prüfsumme.", "uv.lock")
    if installed_root is None:
        return
    old_data = _load_toml(installed_root / "uv.lock", ScanReport(), "uv.lock") or {}
    old = _lock_packages(old_data, ScanReport(), "uv.lock") if old_data else {}
    old_by_name: dict = {}
    for (name, version), info in old.items():
        old_by_name.setdefault(name, {})[version] = info
    new_by_name: dict = {}
    for (name, version), info in new.items():
        new_by_name.setdefault(name, {})[version] = info
    for name in sorted(new_by_name):
        if name == "kassensturz":
            continue
        for version, info in sorted(new_by_name[name].items()):
            before = old_by_name.get(name, {})
            if version in before:
                if info["hashes"] != before[version]["hashes"]:
                    report.add(VERBOTEN, "lock_hash_changed", (
                        f"Paket „{name} {version}“ hat andere Prüfsummen als bisher – dieselbe Version darf sich nie ändern."
                    ), "uv.lock")
                continue
            if before:
                text = f"Paket „{name}“: {', '.join(sorted(before))} → {version}."
            else:
                text = f"Neues Paket: „{name} {version}“."
            if info["sdist_only"]:
                text += " Es wird beim Installieren aus dem Quelltext gebaut (dabei läuft Code)."
            report.add(ACHTUNG, "package_changed", text, "uv.lock")
    for name in sorted(set(old_by_name) - set(new_by_name)):
        report.add(INFO, "package_removed", f"Paket „{name}“ fällt weg.", "uv.lock")


def compare_files(new: dict, installed: dict, report: ScanReport) -> None:
    for rel in sorted(set(new) | set(installed)):
        a, b = installed.get(rel), new.get(rel)
        if a is None:
            report.added.append(rel)
        elif b is None:
            report.removed.append(rel)
        elif (a.kind, a.digest, a.link) != (b.kind, b.digest, b.link):
            report.changed.append(rel)
        else:
            continue
        meaning = SETUP_FILES.get(rel) or next((v for k, v in SETUP_PREFIXES.items() if rel.startswith(k)), None)
        if meaning:
            verb = "neu" if a is None else "entfernt" if b is None else "geändert"
            report.add(ACHTUNG, "setup_file", f"Einrichtungs-Datei {verb}: betrifft {meaning}.", rel)
        elif rel == ".python-version":
            report.add(ACHTUNG, "python_version", "Die gewünschte Python-Version ist geändert.", rel)


# ---------------------------------------------------------------------------------------------


def scan(new_root: os.PathLike, installed_root: Optional[os.PathLike] = None,
         new_version: Optional[str] = None, installed_version: Optional[str] = None) -> ScanReport:
    """Scan the tree ``new_root`` (read only). With ``installed_root``, also compare against it."""
    report = ScanReport(new_version=new_version, installed_version=installed_version)
    new_path = Path(new_root)
    old_path = Path(installed_root) if installed_root is not None else None
    if not new_path.is_dir():
        report.add(VERBOTEN, "missing_tree", "Der Ordner der neuen Version fehlt.")
        return report
    if new_version is not None and installed_version is not None and not is_newer(new_version, installed_version):
        report.add(VERBOTEN, "not_newer", (
            f"Version {new_version} ist nicht neuer als deine installierte {installed_version}. "
            "Ältere Versionen werden nie installiert."
        ))
    new_entries = walk(new_path, installed=False, report=report)
    old_entries = walk(old_path, installed=True) if old_path is not None and old_path.is_dir() else None
    check_structure(new_entries, report, new_path)
    check_python(new_entries, report, old_entries)
    check_web(new_entries, report)
    check_pyproject(new_path, old_path, report)
    check_lock(new_path, old_path, report)
    if old_entries is not None:
        check_hosts(new_entries, old_entries, report)
        compare_files(new_entries, old_entries, report)
    return report


GUARD_RAILS = "tests/test_security_model.py"


class _PytestStandIn:
    """Enough of pytest for importing a test module that only decorates its tests: every attribute
    and call returns itself, and used as a decorator it returns the function unchanged."""

    def __call__(self, *args, **kwargs):
        if len(args) == 1 and not kwargs and callable(args[0]):
            return args[0]
        return self

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self


def installed_guard_rails(installed_root: os.PathLike, new_root: os.PathLike, *, force_stand_in: bool = False) -> Optional[list]:
    """Run ``violations(new_root)`` of the INSTALLED tests/test_security_model.py (security model §3.17).

    The installed copy is trusted code; it reads the new tree as text only. On the Mac pytest is not
    installed (``--no-dev``), so a stand-in replaces it while the module is imported. Returns the list
    of findings, or None when the installed copy has no such check.
    """
    import importlib.util

    path = Path(installed_root) / GUARD_RAILS
    if not path.is_file():
        return None
    stand_in = force_stand_in or importlib.util.find_spec("pytest") is None
    saved = sys.modules.get("pytest")
    if stand_in:
        sys.modules["pytest"] = _PytestStandIn()  # type: ignore[assignment]
    try:
        spec = importlib.util.spec_from_file_location("_kassensturz_installed_guard_rails", path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        func = getattr(module, "violations", None)
        if not callable(func):
            return None
        return [str(v) for v in func(Path(new_root))]
    finally:
        if stand_in:
            if saved is None:
                sys.modules.pop("pytest", None)
            else:
                sys.modules["pytest"] = saved


def add_installed_guard_rails(report: ScanReport, installed_root: os.PathLike, new_root: os.PathLike,
                              *, force_stand_in: bool = False) -> None:
    """Add the installed guard-rail tests' findings to ``report`` (each one refuses the update)."""
    try:
        found = installed_guard_rails(installed_root, new_root, force_stand_in=force_stand_in)
    except Exception as exc:  # noqa: BLE001 - a broken check must not look like a pass
        report.add(ACHTUNG, "guard_rails_failed", (
            f"Die zweite Prüfung ({GUARD_RAILS}) ließ sich nicht ausführen ({type(exc).__name__}). "
            "Die erste Prüfung oben gilt trotzdem."
        ))
        return
    if found is None:
        report.add(INFO, "guard_rails_missing", f"Die installierte Version hat keine zweite Prüfung ({GUARD_RAILS}).")
        return
    for item in found:
        report.add(VERBOTEN, "guard_rail", f"Leitplanken-Test: {item}")


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="update_scan", description="Prüft eine neue Kassensturz-Version, ohne sie auszuführen.")
    parser.add_argument("--neu", required=True, help="Ordner der neuen Version")
    parser.add_argument("--installiert", help="Ordner der installierten Version (zum Vergleich)")
    parser.add_argument("--version-neu")
    parser.add_argument("--version-installiert")
    parser.add_argument("--json", action="store_true", help="Ergebnis als JSON")
    parser.add_argument("--nur-verboten", action="store_true", help="Nur Verbotenes zählt (Erstinstallation)")
    args = parser.parse_args(argv)
    report = scan(args.neu, args.installiert, args.version_neu, args.version_installiert)
    if args.installiert:
        add_installed_guard_rails(report, args.installiert, args.neu)
    if args.nur_verboten:
        report.findings = report.of(VERBOTEN)
    print(report.to_json() if args.json else report.summary(), end="" if not args.json else "\n")
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
