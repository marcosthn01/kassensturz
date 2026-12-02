#!/bin/bash
# shellcheck disable=SC1111,SC2317
# (SC1111: „…“ sind deutsche Anführungszeichen im Text. SC2317: das „exit“ nach main ist Absicht, siehe unten.)
# Kassensturz aktualisieren.
#
# Öffnen: im Finder ⌘ + ⇧ + G → ~/Kassensturz-Programm → Doppelklick auf diese Datei. Klappt das nicht:
# Terminal öffnen, „bash “ tippen (mit einem Leerzeichen dahinter), diese Datei ins Fenster ziehen, Enter.
# Oder im Terminal: kassensturz update
#
# Was passiert (docs/build-plan.md §1.1, docs/security-model.md §3.17): Die neueste Version wird
# über HTTPS von github.com/marcosthn01/kassensturz geholt. Deine INSTALLIERTE Version prüft sie,
# bevor irgendetwas von ihr läuft, und zeigt dir das Ergebnis. Erst wenn du „ja“ tippst, wird sie
# installiert, Kassensturz neu gestartet und die Selbstprüfung gemacht. Die bisherige Version bleibt
# aufbewahrt; zurück geht es mit „kassensturz update --zurueck“. Ältere Versionen werden nie
# installiert, ein veränderter Programmordner wird nie überschrieben.
#
# Der ganze Ablauf steht in Funktionen; erst die letzte Zeile startet ihn. Ist die Datei nur halb
# heruntergeladen, passiert nichts.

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

installed_ok() {
  # Läuft die installierte Version überhaupt? (Nur ihre eigenen Dateien, aus ihrem eigenen Ordner.)
  [ -x "$1/.venv/bin/python" ] || return 1
  (cd "$1" && "$1/.venv/bin/python" -E -s -c 'import kassensturz.setup_mac, kassensturz.cli_setup') >/dev/null 2>&1
}

rollback_with_previous() {
  # Die installierte Version startet nicht mehr: die aufbewahrte vorherige Version übernimmt den
  # Rückweg selbst (ihr eigener, früher geprüfter Code). Sie fragt selbst, einmal („Tippe ja …“).
  if ! installed_ok "$PREVIOUS"; then
    fail "Es gibt keine aufbewahrte Version, die startet. Öffne uninstall-mac.command (deine Daten bleiben, wenn du nicht „löschen“ tippst) und danach install-mac.command."
  fi
  say "Die aufbewahrte vorherige Version kann übernehmen."
  local rc=0
  (cd "$PREVIOUS" && "$PREVIOUS/.venv/bin/python" -E -s -m kassensturz.cli_setup update --zurueck) || rc=$?
  finish
  exit "$rc"
}

main() {
  set -euo pipefail
  umask 077
  PROGRAM="$HOME/Kassensturz-Programm"
  PREVIOUS="$HOME/.Kassensturz-Programm-vorher"

  [ "$(uname -s)" = "Darwin" ] || fail "Dieses Programm ist nur für macOS."
  [ "$(id -u)" != "0" ] || fail "Bitte nicht mit sudo starten, sondern einfach als du selbst."
  [ -d "$PROGRAM" ] || fail "Kassensturz ist nicht installiert. Öffne install-mac.command."
  if [ ! -d "$PROGRAM/.git" ] && ! grep -q '"source": "archiv"' "$HOME/.config/kassensturz/setup.json" 2>/dev/null; then
    fail "Der Programmordner wurde nicht vom Installationsprogramm angelegt. Ein Update entpacke ich nie über einen Ordner. Öffne install-mac.command."
  fi
  if ! installed_ok "$PROGRAM"; then
    say "Die installierte Kassensturz-Version lässt sich nicht starten."
    rollback_with_previous
  fi

  local rc=0
  (cd "$PROGRAM" && "$PROGRAM/.venv/bin/python" -E -s -m kassensturz.cli_setup update) || rc=$?
  finish
  exit "$rc"
}

main "$@"; exit
