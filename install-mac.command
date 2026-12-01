#!/bin/bash
# Kassensturz auf diesem Mac einrichten.
#
# Öffnen: Doppelklick (beim ersten Mal: Rechtsklick → Öffnen). Klappt das nicht: Terminal öffnen,
# „bash “ tippen (mit Leerzeichen), diese Datei ins Fenster ziehen, Enter.
#
# Was passiert (docs/security-model.md §4.5): Es prüft FileVault und Tailscale, installiert das
# Hilfsprogramm uv in einer festen Version mit Prüfsumme, holt Kassensturz von GitHub nach
# ~/Kassensturz-Programm, installiert die Pakete genau nach uv.lock und startet dann
# „kassensturz setup“, das dich durch den Rest führt. Nichts aus dem Internet wird direkt in eine
# Shell geleitet. Du kannst diese Datei jederzeit noch einmal öffnen; sie macht nichts doppelt.
#
# Der ganze Ablauf steht in Funktionen; erst die letzte Zeile startet ihn. Ist die Datei nur halb
# heruntergeladen, fehlt diese Zeile (oder eine Funktion ist unvollständig), und es passiert nichts.

say() { printf '%s\n' "$*"; }

step() { printf '\n== %s ==\n' "$*"; }

finish() {
  # Nach einem Doppelklick soll das Fenster lesbar bleiben.
  if [ -t 0 ] && [ -t 1 ]; then
    printf '\n'
    read -r -p "Enter drücken, um das Fenster zu schließen. " _ || true
  fi
}

fail() {
  printf '\nAbgebrochen: %s\n' "$*" >&2
  finish
  exit 1
}

confirm() {
  local answer=""
  read -r -p "$1 (ja/nein) " answer || return 1
  case "$answer" in
    ja|Ja|JA|j|J) return 0 ;;
    *) return 1 ;;
  esac
}

git_safe() {
  /usr/bin/git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c protocol.ext.allow=never \
    -c submodule.recurse=false -c advice.detachedHead=false "$@"
}

download() {
  # Nur HTTPS, auch bei Weiterleitungen; bricht bei HTTP-Fehlern ab.
  /usr/bin/curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL --retry 2 --max-time 600 -o "$1" "$2"
}

check_platform() {
  [ "$(uname -s)" = "Darwin" ] || fail "Dieses Programm ist nur für macOS. Auf anderen Rechnern gibt es nur die Testversion."
  [ "$(id -u)" != "0" ] || fail "Bitte nicht mit sudo starten, sondern einfach als du selbst."
  local version major
  version="$(/usr/bin/sw_vers -productVersion 2>/dev/null || true)"
  major="${version%%.*}"
  case "$major" in
    ''|*[!0-9]*) fail "Die macOS-Version ließ sich nicht lesen." ;;
  esac
  [ "$major" -ge 12 ] || fail "Kassensturz braucht macOS 12 oder neuer (du hast $version)."
  ARCH="$(uname -m)"
  if [ "$ARCH" = "x86_64" ] && [ "$(/usr/sbin/sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
    ARCH="arm64"  # Terminal läuft unter Rosetta auf einem Apple-Chip
  fi
  case "$ARCH" in
    arm64) UV_TARGET="aarch64-apple-darwin"; UV_SHA256="$UV_SHA256_ARM64" ;;
    x86_64) UV_TARGET="x86_64-apple-darwin"; UV_SHA256="$UV_SHA256_X86_64" ;;
    *) fail "Unbekannter Prozessor ($ARCH)." ;;
  esac
}

check_filevault() {
  local out
  out="$(/usr/bin/fdesetup status 2>/dev/null || true)"
  case "$out" in
    *"FileVault is On."*) say "FileVault ist an." ;;
    *) fail "FileVault ist aus. Ohne FileVault zeigt Kassensturz keine Daten. Schalte es ein: Systemeinstellungen → Datenschutz & Sicherheit → FileVault. Danach diese Datei erneut öffnen." ;;
  esac
}

check_tailscale() {
  if [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ] || command -v tailscale >/dev/null 2>&1; then
    say "Tailscale ist installiert."
    return 0
  fi
  fail "Tailscale fehlt. Lade die Standalone-Version von https://tailscale.com/download (nicht zusätzlich die App-Store-Version), melde dich mit deinem Konto an und öffne diese Datei erneut."
}

install_uv() {
  step "Hilfsprogramm uv $UV_VERSION"
  local actual dir
  mkdir -p "$BIN_DIR" "$CONFIG_DIR"
  chmod 700 "$CONFIG_DIR"
  if [ -x "$UV" ] && [ -f "$CONFIG_DIR/uv.sha256" ]; then
    actual="$(/usr/bin/shasum -a 256 "$UV" | /usr/bin/awk '{print $1}')"
    if [ "$actual" = "$(cat "$CONFIG_DIR/uv.sha256")" ] && "$UV" --version 2>/dev/null | grep -q "^uv $UV_VERSION"; then
      say "uv $UV_VERSION ist schon installiert."
      return 0
    fi
  fi
  say "Lade uv $UV_VERSION (Python-Paketmanager von astral.sh) ..."
  download "$TMP_WORK/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$UV_TARGET.tar.gz" \
    || fail "uv ließ sich nicht herunterladen. Bist du mit dem Internet verbunden?"
  actual="$(/usr/bin/shasum -a 256 "$TMP_WORK/uv.tar.gz" | /usr/bin/awk '{print $1}')"
  [ "$actual" = "$UV_SHA256" ] || fail "Die Prüfsumme von uv stimmt nicht. Ich installiere nichts davon."
  mkdir "$TMP_WORK/uv"
  /usr/bin/tar -xzf "$TMP_WORK/uv.tar.gz" -C "$TMP_WORK/uv" || fail "uv ließ sich nicht auspacken."
  dir="$TMP_WORK/uv/uv-$UV_TARGET"
  [ -f "$dir/uv" ] && [ -f "$dir/uvx" ] || fail "Das uv-Archiv sieht anders aus als erwartet."
  /usr/bin/install -m 0755 "$dir/uv" "$BIN_DIR/.uv.neu"
  /usr/bin/install -m 0755 "$dir/uvx" "$BIN_DIR/.uvx.neu"
  mv -f "$BIN_DIR/.uv.neu" "$UV"
  mv -f "$BIN_DIR/.uvx.neu" "$BIN_DIR/uvx"
  /usr/bin/shasum -a 256 "$UV" | /usr/bin/awk '{print $1}' > "$CONFIG_DIR/uv.sha256"
  say "uv $UV_VERSION installiert."
}

boot_python() {
  # Ein Python 3.12 von uv (mit uv's eigener Prüfsumme geladen) für die Prüfung vor der Installation.
  say "Lade Python 3.12 (einmalig, kann eine Minute dauern) ..."
  UV_PYTHON_PREFERENCE=only-managed "$UV" python install 3.12 >/dev/null 2>&1 \
    || fail "Python ließ sich nicht installieren. Bist du mit dem Internet verbunden?"
  PY_BOOT="$(UV_PYTHON_PREFERENCE=only-managed "$UV" python find 3.12 2>/dev/null || true)"
  [ -n "$PY_BOOT" ] && [ -x "$PY_BOOT" ] || fail "Python wurde nicht gefunden."
}

scan_stage() {
  # Erstinstallation: die Leitplanken-Prüfung der geladenen Version, aus einem leeren Ordner, isoliert.
  local rc=0
  (cd "$TMP_WORK" && "$PY_BOOT" -I "$1/kassensturz/update_scan.py" --neu "$1" --nur-verboten) || rc=$?
  if [ "$rc" -ne 0 ]; then
    rm -rf "$1"
    fail "Die Prüfung hat in dieser Version Verbotenes gefunden (siehe oben). Ich installiere sie nicht."
  fi
}

write_archive_tool() {
  mkdir -p "$TMP_WORK/tools"
  cat > "$TMP_WORK/tools/archive_tool.py" <<'PYEOF'
# >>> archive-tool
"""Helper of install-mac.command for installs without git (standard library only, run with python -I).

newest <tags.json> [tag]           print "<tag> <commit>" of the newest version tag (or of [tag])
extract <archive> <dest> <commit>  unpack a GitHub tag archive safely, print its sha256
"""
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile

VERSION = re.compile(r"^v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")


def newest(path, wanted):
    with open(path, encoding="utf-8") as handle:
        items = json.load(handle)
    tags = {}
    for item in items if isinstance(items, list) else []:
        name = item.get("name") if isinstance(item, dict) else None
        sha = (item.get("commit") or {}).get("sha") if isinstance(item, dict) else None
        if isinstance(name, str) and VERSION.fullmatch(name) and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
            tags[name] = sha
    if wanted:
        if wanted not in tags:
            return 1
        name = wanted
    elif tags:
        name = max(tags, key=lambda t: tuple(int(x) for x in VERSION.fullmatch(t).groups()))
    else:
        return 1
    print(name, tags[name])
    return 0


def extract(archive, dest, commit):
    if not hasattr(tarfile, "data_filter") or os.path.lexists(dest):
        return 1
    with open(archive, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    with tarfile.open(archive, "r:gz") as tar:
        if (tar.pax_headers or {}).get("comment", "") != commit:
            print("Das Archiv gehört nicht zur erwarteten Version.", file=sys.stderr)
            return 1
        members = tar.getmembers()
        tops = {m.name.split("/")[0] for m in members}
        if len(tops) != 1:
            return 1
        for member in members:
            parts = member.name.split("/")
            if member.name.startswith("/") or ".." in parts or not (member.isfile() or member.isdir() or member.issym()):
                print("Das Archiv enthält gefährliche Einträge.", file=sys.stderr)
                return 1
        work = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(dest)), prefix=".kassensturz-auspacken-")
        try:
            tar.extractall(work, filter="data")
            os.rename(os.path.join(work, tops.pop()), dest)
        except (tarfile.TarError, OSError) as exc:
            print("Das Archiv ließ sich nicht sicher auspacken (%s)." % type(exc).__name__, file=sys.stderr)
            return 1
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print(digest)
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "newest" and len(sys.argv) in (3, 4):
        sys.exit(newest(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else ""))
    if command == "extract" and len(sys.argv) == 5:
        sys.exit(extract(sys.argv[2], sys.argv[3], sys.argv[4]))
    sys.exit(2)
# <<< archive-tool
PYEOF
}

fetch_git() {
  step "Kassensturz von GitHub laden"
  rm -rf "$STAGE"
  git_safe clone --quiet --no-checkout "$REPO_URL" "$STAGE" \
    || fail "Kassensturz ließ sich nicht von GitHub laden. Bist du mit dem Internet verbunden? (Ist das Repository privat, fragt Git nach deinem GitHub-Namen und einem Zugangs-Token.)"
  TAG="${KASSENSTURZ_VERSION:-}"
  if [ -z "$TAG" ]; then
    TAG="$(git_safe -C "$STAGE" tag -l --sort=-v:refname 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true)"
  fi
  printf '%s' "$TAG" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' \
    || fail "Es gibt noch keine freigegebene Version von Kassensturz (eine Versionsmarke wie v1.0.0)."
  git_safe -C "$STAGE" checkout --quiet --detach "refs/tags/$TAG" || fail "Die Version $TAG gibt es nicht."
  COMMIT="$(git_safe -C "$STAGE" rev-parse HEAD)"
  scan_stage "$STAGE"
  mv "$STAGE" "$PROGRAM"
  SOURCE="git"
  say "Kassensturz $TAG geladen."
}

fetch_archive() {
  step "Kassensturz als geprüftes Archiv laden"
  local line
  write_archive_tool
  download "$TMP_WORK/tags.json" "https://api.github.com/repos/marcosthn01/kassensturz/tags?per_page=100" \
    || fail "Die Versionsliste ließ sich nicht laden. (Ist das Repository privat, geht es nur mit Git: Option 1.)"
  line="$("$PY_BOOT" -I "$TMP_WORK/tools/archive_tool.py" newest "$TMP_WORK/tags.json" "${KASSENSTURZ_VERSION:-}")" \
    || fail "Es gibt noch keine freigegebene Version von Kassensturz (eine Versionsmarke wie v1.0.0)."
  TAG="${line%% *}"
  COMMIT="${line##* }"
  download "$TMP_WORK/kassensturz.tar.gz" "https://codeload.github.com/marcosthn01/kassensturz/tar.gz/refs/tags/$TAG" \
    || fail "Kassensturz ließ sich nicht herunterladen."
  rm -rf "$STAGE"
  ARCHIVE_SHA256="$("$PY_BOOT" -I "$TMP_WORK/tools/archive_tool.py" extract "$TMP_WORK/kassensturz.tar.gz" "$STAGE" "$COMMIT")" \
    || fail "Das Archiv ist nicht in Ordnung. Ich installiere nichts davon."
  scan_stage "$STAGE"
  mv "$STAGE" "$PROGRAM"
  SOURCE="archiv"
  say "Kassensturz $TAG geladen (Prüfsumme $ARCHIVE_SHA256)."
}

fetch_program() {
  if [ -d "$PROGRAM/.git" ] && [ -f "$PROGRAM/kassensturz/cli_setup.py" ]; then
    say "Kassensturz ist schon installiert ($PROGRAM). Neue Versionen holt update-mac.command."
    return 0
  fi
  if [ -f "$PROGRAM/pyproject.toml" ] && grep -q '"source": "archiv"' "$CONFIG_DIR/setup.json" 2>/dev/null; then
    say "Kassensturz ist schon installiert ($PROGRAM). Neue Versionen holt update-mac.command."
    return 0
  fi
  if [ -e "$PROGRAM" ]; then
    say "In $PROGRAM liegt etwas, das nicht von diesem Installationsprogramm stammt (vielleicht eine alte Kopie)."
    confirm "In den Papierkorb legen und Kassensturz neu installieren?" || fail "Nichts verändert."
    mkdir -p "$HOME/.Trash"
    mv "$PROGRAM" "$HOME/.Trash/Kassensturz-Programm (Kassensturz alt $(date +%Y-%m-%d-%H%M%S))"
  fi
  boot_python
  if /usr/bin/xcode-select -p >/dev/null 2>&1; then
    fetch_git
    return 0
  fi
  say "Zum Laden von Kassensturz fehlen Apples Entwicklerwerkzeuge (Git)."
  say "  1) Entwicklerwerkzeuge jetzt installieren (empfohlen). Danach diese Datei erneut öffnen."
  say "  2) Ohne Git weitermachen: Kassensturz als geprüftes Archiv laden."
  local choice=""
  read -r -p "Deine Wahl (1 oder 2): " choice || choice=""
  case "$choice" in
    1)
      /usr/bin/xcode-select --install >/dev/null 2>&1 || true
      say "Ein Fenster von Apple erscheint. Klicke „Installieren“ und öffne danach diese Datei erneut."
      finish
      exit 0
      ;;
    2) fetch_archive ;;
    *) fail "Nichts verändert." ;;
  esac
}

sync_packages() {
  step "Pakete installieren (genau nach uv.lock, ohne Bau-Schritt)"
  (cd "$PROGRAM" && UV_PYTHON_PREFERENCE=only-managed "$UV" sync --locked --no-dev --no-install-project --python 3.12) \
    || fail "Die Pakete ließen sich nicht installieren. Bist du mit dem Internet verbunden? Öffne diese Datei danach erneut."
}

run_setup() {
  step "Einrichtung"
  local args
  args=()
  if [ -n "${SOURCE:-}" ]; then
    args=(--quelle "$SOURCE" --version "$TAG" --commit "$COMMIT")
    if [ -n "${ARCHIVE_SHA256:-}" ]; then
      args=(--quelle "$SOURCE" --version "$TAG" --commit "$COMMIT" --archiv-sha256 "$ARCHIVE_SHA256")
    fi
  fi
  local rc=0
  (cd "$PROGRAM" && "$PROGRAM/.venv/bin/python" -E -s -m kassensturz.cli_setup setup ${args[@]+"${args[@]}"}) || rc=$?
  return "$rc"
}

main() {
  set -euo pipefail
  umask 077

  REPO_URL="https://github.com/marcosthn01/kassensturz.git"
  UV_VERSION="0.11.32"
  UV_SHA256_ARM64="ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829"
  UV_SHA256_X86_64="77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb"
  PROGRAM="$HOME/Kassensturz-Programm"
  STAGE="$HOME/.Kassensturz-Programm-laden"
  CONFIG_DIR="$HOME/.config/kassensturz"
  BIN_DIR="$HOME/.local/bin"
  UV="$BIN_DIR/uv"
  SOURCE=""
  TAG=""
  COMMIT=""
  ARCHIVE_SHA256=""
  PY_BOOT=""

  say "Kassensturz einrichten"
  check_platform
  TMP_WORK="$(mktemp -d)"
  trap 'rm -rf "$TMP_WORK" "$STAGE"' EXIT

  step "Voraussetzungen"
  check_filevault
  check_tailscale
  install_uv
  fetch_program
  sync_packages

  local rc=0
  run_setup || rc=$?
  if [ "$rc" -eq 0 ]; then
    say ""
    say "Fertig. Kassensturz läuft im Hintergrund, auch nach einem Neustart."
  else
    say ""
    say "Die Einrichtung ist noch nicht fertig (siehe oben). Du kannst diese Datei einfach noch einmal öffnen."
  fi
  finish
  exit "$rc"
}

main "$@"; exit
