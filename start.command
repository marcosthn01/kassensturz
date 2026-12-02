#!/bin/bash
# shellcheck disable=SC1111,SC2317
# (SC1111: „…“ sind deutsche Anführungszeichen im Text. SC2317: das „exit“ nach main ist Absicht, siehe unten.)
# Kassensturz starten.
#
# Mac: im Finder ⌘ + ⇧ + G → ~/Kassensturz-Programm → Doppelklick auf diese Datei. Klappt das nicht:
# Terminal öffnen, „bash “ tippen (mit einem Leerzeichen dahinter), diese Datei ins Fenster ziehen, Enter.
# Ist Kassensturz eingerichtet, startet es den Hintergrunddienst neu, wartet, bis er antwortet, und zeigt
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
    read -r -p "Enter drücken zum Beenden. " _ || true
  fi
}

fail() {
  printf '\nAbgebrochen: %s\n' "$*" >&2
  finish
  exit 1
}

answers_mac() {
  # Antwortet der neu gestartete Dienst? Höchstens 30 Sekunden lang, direkt über seine Datei-Verbindung
  # (oder, bei der Einrichtung mit --tcp, über den Anschluss nur auf diesem Mac).
  local tries=0 url="http://localhost/api/health" args
  args=(--unix-socket "$HOME/Kassensturz-Daten/run/ks.sock")
  if grep -q '"transport": "tcp"' "$HOME/.config/kassensturz/setup.json" 2>/dev/null; then
    args=()
    url="http://127.0.0.1:48484/api/health"
  fi
  while [ "$tries" -lt 30 ]; do
    if /usr/bin/curl -fs --max-time 2 ${args[@]+"${args[@]}"} "$url" 2>/dev/null | grep -Eq '"ok": *true'; then
      return 0
    fi
    sleep 1
    tries=$((tries + 1))
  done
  return 1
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
    say "Kassensturz startet neu …"
    if answers_mac; then
      say "Kassensturz läuft (neu gestartet)."
    else
      say "Kassensturz antwortet noch nicht. Prüfe es mit kassensturz check."
    fi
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
