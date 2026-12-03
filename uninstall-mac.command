#!/bin/bash
# shellcheck disable=SC1111,SC2317
# (SC1111: „…“ sind deutsche Anführungszeichen im Text. SC2317: das „exit“ nach main ist Absicht, siehe unten.)
# Kassensturz von diesem Mac entfernen.
#
# Öffnen: im Finder ⌘ + ⇧ + G → ~/Kassensturz-Programm → Doppelklick auf diese Datei. Klappt das nicht:
# Terminal öffnen, „bash “ tippen (mit einem Leerzeichen dahinter), diese Datei ins Fenster ziehen, Enter.
#
# Was passiert (docs/security-model.md §4.5): Der Hintergrunddienst wird angehalten und entfernt,
# die Freigabe in Tailscale gelöscht, der Tresor-Schlüssel aus dem Schlüsselbund und das Yahoo-App-Passwort
# (falls die E-Mail-Belege eingerichtet waren) aus seinem Ordner gelöscht und das
# Programm in den Papierkorb gelegt. Deine Daten und Sicherungen bleiben, außer du tippst „löschen“.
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

typed() {
  # typed "Frage" "wort" → 0 nur, wenn genau dieses Wort getippt wird
  local answer=""
  read -r -p "$1 " answer || return 1
  [ "$answer" = "$2" ]
}

confirm_yes() {
  # Enter = ja; bei einer unklaren Antwort noch einmal fragen.
  local answer="" tries=0
  while [ "$tries" -lt 5 ]; do
    read -r -p "$1 (ja/nein, Enter = ja) " answer || return 1
    case "$answer" in
      ''|ja|Ja|JA|j|J) return 0 ;;
      nein|Nein|NEIN|n|N) return 1 ;;
    esac
    say "Bitte „ja“ oder „nein“ eingeben."
    tries=$((tries + 1))
  done
  return 1
}

to_trash() {
  # In den Papierkorb, unter einem sichtbaren Namen (ohne Punkt am Anfang).
  [ -e "$1" ] || return 0
  local name
  name="$(basename "$1")"
  name="${name#.}"
  mkdir -p "$HOME/.Trash"
  if mv "$1" "$HOME/.Trash/$name (Kassensturz alt $(date +%Y-%m-%d-%H%M%S))"; then
    say "In den Papierkorb gelegt: $1"
  else
    say "Ließ sich nicht in den Papierkorb legen: $1. Bitte selbst in den Papierkorb ziehen."
  fi
}

tailscale_cli() {
  if [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
    printf '%s\n' /Applications/Tailscale.app/Contents/MacOS/Tailscale
  elif command -v tailscale >/dev/null 2>&1; then
    command -v tailscale
  fi
}

remove_serve() {
  # Nur die eigene Freigabe (auf Kassensturz' Datei-Verbindung oder den Anschluss 48484) wird ausgeschaltet.
  local ts status
  ts="$(tailscale_cli)"
  if [ -z "$ts" ]; then
    say "Tailscale ist nicht installiert; eine Freigabe gibt es damit auch nicht mehr."
    return 0
  fi
  status="$("$ts" serve status --json 2>/dev/null || true)"
  if ! printf '%s' "$status" | grep -Eq 'Kassensturz-Daten/run/ks\.sock|127\.0\.0\.1:48484'; then
    return 0
  fi
  if "$ts" serve --https=443 off >/dev/null 2>&1; then
    say "Freigabe in Tailscale entfernt."
  else
    say "Die Freigabe in Tailscale ließ sich nicht entfernen. Öffne die App Tailscale und öffne danach diese Datei noch einmal."
  fi
}

remove_zprofile_block() {
  # Den Block zwischen den kassensturz-Markierungen aus ~/.zprofile entfernen – nur, wenn beide Markierungen da sind
  # und das Ende nach dem Anfang kommt (wie setup_mac.remove_zprofile_block). Fehlt das Ende, bleibt die Datei, wie
  # sie ist: Sonst ginge alles nach dem Anfang verloren. Eine Datei, die die Einrichtung angelegt hat und die jetzt
  # leer ist, kommt ganz weg.
  local file="$HOME/.zprofile" tmp begin end other
  [ -f "$file" ] || return 0
  begin="$(awk '$0 == "# >>> kassensturz >>>" { print NR; exit }' "$file")"
  [ -n "$begin" ] || return 0
  end="$(awk -v b="$begin" 'NR > b && $0 == "# <<< kassensturz <<<" { print NR; exit }' "$file")"
  other=""
  if [ -n "$end" ]; then
    other="$(awk -v b="$begin" -v e="$end" 'NR > b && NR < e && $0 == "# >>> kassensturz >>>" { print NR; exit }' "$file")"
  fi
  if [ -z "$end" ] || [ -n "$other" ]; then
    say "Entferne den Kassensturz-Block in ~/.zprofile selbst."
    return 0
  fi
  tmp="$(mktemp)"
  if awk -v b="$begin" -v e="$end" 'NR < b || NR > e' "$file" > "$tmp"; then
    cat "$tmp" > "$file"
  fi
  rm -f "$tmp"
  if [ "$1" = "1" ] && ! grep -q '[^[:space:]]' "$file"; then
    rm -f "$file"
  fi
}

fallback_uninstall() {
  # Nur, wenn das installierte Programm nicht mehr startet: das Nötigste direkt.
  say "Das installierte Programm startet nicht; ich entferne das Wichtigste direkt."
  typed "Tippe ja, um Kassensturz zu entfernen:" "ja" || fail "Nichts verändert."
  local config="$HOME/.config/kassensturz" uv_ours="" zprofile_ours="" count=0
  # Vor dem Löschen von ~/.config/kassensturz lesen: Hat dieses Installationsprogramm uv und ~/.zprofile angelegt?
  if [ -x "$HOME/.local/bin/uv" ] && [ -f "$config/uv.sha256" ] \
    && [ "$(/usr/bin/shasum -a 256 "$HOME/.local/bin/uv" | /usr/bin/awk '{print $1}')" = "$(cat "$config/uv.sha256")" ]; then
    uv_ours="1"
  fi
  if grep -q '"zprofile_created": true' "$config/setup.json" 2>/dev/null; then
    zprofile_ours="1"
  fi
  /bin/launchctl bootout "gui/$(id -u)/de.kassensturz.server" >/dev/null 2>&1 || true
  rm -f "$HOME/Library/LaunchAgents/de.kassensturz.server.plist"
  say "Hintergrunddienst entfernt."
  remove_serve
  while [ "$count" -lt 5 ] && /usr/bin/security delete-generic-password -s "Kassensturz Tresor" -a "$(id -un)" >/dev/null 2>&1; do
    count=$((count + 1))
  done
  say "Tresor-Schlüssel aus dem Schlüsselbund entfernt (falls vorhanden)."
  # Das Belege-Programm für Yahoo (docs/build-plan.md §4): Hintergrunddienst, App-Passwort, wartende Belege.
  /bin/launchctl bootout "gui/$(id -u)/de.kassensturz.mail" >/dev/null 2>&1 || true
  rm -f "$HOME/Library/LaunchAgents/de.kassensturz.mail.plist"
  count=0
  while [ "$count" -lt 10 ] && /usr/bin/security delete-generic-password -s "kassensturz-yahoo" >/dev/null 2>&1; do
    count=$((count + 1))
  done
  rm -rf "$HOME/Kassensturz-Daten/mail-spool"
  rm -rf "$HOME/Library/Application Support/Kassensturz-Abholer"
  say "Belege-Programm für Yahoo entfernt (falls eingerichtet). Widerrufe sein App-Passwort auch bei Yahoo."
  if [ -f "$HOME/.local/bin/kassensturz" ] && grep -q "kassensturz-wrapper" "$HOME/.local/bin/kassensturz"; then
    rm -f "$HOME/.local/bin/kassensturz"
  fi
  remove_zprofile_block "$zprofile_ours"
  rm -f "$HOME/.kassensturz-canary"
  to_trash "$PROGRAM"
  to_trash "$HOME/.Kassensturz-Programm-vorher"
  to_trash "$HOME/.Kassensturz-Programm-vorher-alt"
  to_trash "$HOME/.Kassensturz-Programm-neu"
  rm -rf "$config"
  say "Deine Daten bleiben in ~/Kassensturz-Daten, die Sicherungen in ~/Kassensturz-Sicherungen."
  if [ -d "$HOME/Kassensturz-Daten" ] && typed "Tippe löschen, wenn auch deine Kassensturz-Daten endgültig gelöscht werden sollen (sonst Enter):" "löschen"; then
    rm -rf "$HOME/Kassensturz-Daten"
    say "Daten gelöscht."
  fi
  if [ -d "$HOME/Kassensturz-Sicherungen" ] && typed "Tippe löschen, wenn auch die verschlüsselten Sicherungen gelöscht werden sollen (sonst Enter):" "löschen"; then
    rm -rf "$HOME/Kassensturz-Sicherungen"
    say "Sicherungen gelöscht."
  fi
  if [ -n "$uv_ours" ] && confirm_yes "Auch das Hilfsprogramm uv und seinen Zwischenspeicher entfernen?"; then
    rm -f "$HOME/.local/bin/uv" "$HOME/.local/bin/uvx"
    rm -rf "$HOME/.local/share/uv" "$HOME/.cache/uv"
    say "uv und sein Zwischenspeicher sind entfernt."
  fi
  say "Fertig."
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
