#!/bin/bash
# Kassensturz von diesem Mac entfernen.
#
# Öffnen: Doppelklick. Oder im Terminal: bash uninstall-mac.command
#
# Was passiert (docs/security-model.md §4.5): Der Hintergrunddienst wird angehalten und entfernt,
# die Freigabe in Tailscale gelöscht, der Tresor-Schlüssel aus dem Schlüsselbund und das Yahoo-App-Passwort
# (falls der Abholer für Yahoo-Belege eingerichtet war) aus seinem Ordner gelöscht und das
# Programm in den Papierkorb gelegt. Deine Daten und Sicherungen bleiben, außer du tippst „löschen“.
#
# Der ganze Ablauf steht in Funktionen; erst die letzte Zeile startet ihn. Ist die Datei nur halb
# heruntergeladen, passiert nichts.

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

typed() {
  # typed "Frage" "wort" → 0 nur, wenn genau dieses Wort getippt wird
  local answer=""
  read -r -p "$1 " answer || return 1
  [ "$answer" = "$2" ]
}

to_trash() {
  [ -e "$1" ] || return 0
  mkdir -p "$HOME/.Trash"
  mv "$1" "$HOME/.Trash/$(basename "$1") (Kassensturz alt $(date +%Y-%m-%d-%H%M%S))"
  say "In den Papierkorb gelegt: $1"
}

fallback_uninstall() {
  # Nur, wenn das installierte Programm nicht mehr startet: das Nötigste direkt.
  say "Das installierte Programm startet nicht; ich entferne das Wichtigste direkt."
  typed "Tippe ja, um Kassensturz zu entfernen:" "ja" || fail "Nichts verändert."
  /bin/launchctl bootout "gui/$(id -u)/de.kassensturz.server" >/dev/null 2>&1 || true
  rm -f "$HOME/Library/LaunchAgents/de.kassensturz.server.plist"
  say "Hintergrunddienst entfernt."
  local count=0
  while [ "$count" -lt 5 ] && /usr/bin/security delete-generic-password -s "Kassensturz Tresor" -a "$(id -un)" >/dev/null 2>&1; do
    count=$((count + 1))
  done
  say "Tresor-Schlüssel aus dem Schlüsselbund entfernt (falls vorhanden)."
  # Der Abholer für Yahoo-Belege (docs/build-plan.md §4): Hintergrunddienst, App-Passwort, wartende Belege.
  /bin/launchctl bootout "gui/$(id -u)/de.kassensturz.mail" >/dev/null 2>&1 || true
  rm -f "$HOME/Library/LaunchAgents/de.kassensturz.mail.plist"
  count=0
  while [ "$count" -lt 10 ] && /usr/bin/security delete-generic-password -s "kassensturz-yahoo" >/dev/null 2>&1; do
    count=$((count + 1))
  done
  rm -rf "$HOME/Kassensturz-Daten/mail-spool"
  rm -rf "$HOME/Library/Application Support/Kassensturz-Abholer"
  say "Abholer für Yahoo-Belege entfernt (falls eingerichtet). Widerrufe sein App-Passwort auch bei Yahoo."
  if [ -f "$HOME/.local/bin/kassensturz" ] && grep -q "kassensturz-wrapper" "$HOME/.local/bin/kassensturz"; then
    rm -f "$HOME/.local/bin/kassensturz"
  fi
  rm -f "$HOME/.kassensturz-canary"
  to_trash "$PROGRAM"
  to_trash "$HOME/.Kassensturz-Programm-vorher"
  to_trash "$HOME/.Kassensturz-Programm-neu"
  rm -rf "$HOME/.config/kassensturz"
  say "Die Freigabe in Tailscale entfernst du im Terminal mit: tailscale serve --https=443 off"
  say "Deine Daten bleiben in ~/Kassensturz-Daten, die Sicherungen in ~/Kassensturz-Sicherungen."
  if [ -d "$HOME/Kassensturz-Daten" ] && typed "Tippe löschen, wenn auch deine Kassensturz-Daten endgültig gelöscht werden sollen (sonst Enter):" "löschen"; then
    rm -rf "$HOME/Kassensturz-Daten"
    say "Daten gelöscht."
  fi
  if [ -d "$HOME/Kassensturz-Sicherungen" ] && typed "Tippe löschen, wenn auch die verschlüsselten Sicherungen gelöscht werden sollen (sonst Enter):" "löschen"; then
    rm -rf "$HOME/Kassensturz-Sicherungen"
    say "Sicherungen gelöscht."
  fi
}

main() {
  set -euo pipefail
  umask 077
  PROGRAM="$HOME/Kassensturz-Programm"

  [ "$(uname -s)" = "Darwin" ] || fail "Dieses Programm ist nur für macOS."
  [ "$(id -u)" != "0" ] || fail "Bitte nicht mit sudo starten, sondern einfach als du selbst."

  local rc=0
  if [ -x "$PROGRAM/.venv/bin/python" ] \
    && (cd "$PROGRAM" && "$PROGRAM/.venv/bin/python" -E -s -c 'import kassensturz.cli_setup') >/dev/null 2>&1; then
    (cd "$PROGRAM" && "$PROGRAM/.venv/bin/python" -E -s -m kassensturz.cli_setup deinstallieren) || rc=$?
  else
    fallback_uninstall || rc=$?
  fi
  finish
  exit "$rc"
}

main "$@"; exit
