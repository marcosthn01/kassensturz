#!/bin/bash
# Kassensturz starten.
#
# Mac: Doppelklick. Ist Kassensturz eingerichtet, startet es den Hintergrunddienst neu und zeigt
# dir die Adresse fürs iPhone. Sonst startet es die Einrichtung (install-mac.command).
# Kassensturz ist dann nur über Tailscale erreichbar, nie direkt im WLAN.
#
# Andere Rechner (Linux): nur zum Ausprobieren und Entwickeln, erreichbar nur auf diesem Rechner
# (127.0.0.1). Echte Bankdaten gehören auf den Mac.
#
# Der ganze Ablauf steht in Funktionen; erst die letzte Zeile startet ihn.

say() { printf '%s\n' "$*"; }

finish() {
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

start_mac() {
  local label="de.kassensturz.server"
  local plist="$HOME/Library/LaunchAgents/de.kassensturz.server.plist"
  local here url
  here="$(cd "$(dirname "$0")" && pwd)"
  if [ -f "$plist" ]; then
    /bin/launchctl kickstart -k "gui/$(id -u)/$label" >/dev/null 2>&1 \
      || /bin/launchctl bootstrap "gui/$(id -u)" "$plist" >/dev/null 2>&1 \
      || fail "Kassensturz ließ sich nicht starten. Im Terminal: kassensturz check"
    say "Kassensturz läuft (neu gestartet)."
    url="$(/usr/bin/plutil -extract url raw -o - "$HOME/.config/kassensturz/setup.json" 2>/dev/null || true)"
    if [ -n "$url" ]; then
      say "Auf dem iPhone: $url"
    else
      say "Die Adresse fürs iPhone zeigt dir: kassensturz setup"
    fi
    say "Prüfen: kassensturz check"
    finish
    return 0
  fi
  if [ -f "$here/install-mac.command" ]; then
    say "Kassensturz ist noch nicht eingerichtet. Ich starte die Einrichtung."
    exec /bin/bash "$here/install-mac.command"
  fi
  fail "Kassensturz ist noch nicht eingerichtet. Öffne install-mac.command."
}

start_dev() {
  cd "$(dirname "$0")"
  command -v uv >/dev/null 2>&1 \
    || fail "uv fehlt. Installiere es über deine Paketverwaltung oder nach https://docs.astral.sh/uv/ und starte dann neu."
  say "== Prüfe Programmpakete =="
  uv sync --locked --quiet --python 3.12 || fail "Die Pakete ließen sich nicht installieren."
  say "== Kassensturz läuft nur auf diesem Rechner: http://127.0.0.1:8484 – Fenster offen lassen, Strg+C beendet =="
  exec uv run --locked --python 3.12 kassensturz serve --open
}

main() {
  set -euo pipefail
  umask 077
  if [ "$(uname -s)" = "Darwin" ]; then
    start_mac
  else
    start_dev
  fi
}

main "$@"; exit
