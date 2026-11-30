#!/usr/bin/env bash
# Kassensturz starten (Mac: im Terminal "bash " tippen, diese Datei hineinziehen, Enter. Linux: bash start.command)
set -e
cd "$(dirname "$0")"
DATA="${KASSENSTURZ_DATA:-$HOME/Kassensturz-Daten}"
mkdir -p "$DATA"

# uv kümmert sich um Python und alle Pakete (einmalige Installation, ca. 30 Sekunden).
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "== Einmalige Einrichtung: installiere uv (Python-Paketmanager von astral.sh) =="
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

EXTRAS=""
if [ -f "$DATA/.dkb-web" ]; then EXTRAS="--extra dkb-web"; fi
echo "== Prüfe Programmpakete =="
uv sync --quiet --python 3.12 $EXTRAS

# Vom Handy im WLAN erreichbar? Einmal fragen, Antwort merken.
if [ ! -f "$DATA/.netzwerk" ]; then
  echo
  read -r -p "Soll Kassensturz auch vom Handy im selben WLAN erreichbar sein? (j/n) " NET
  if [ "$NET" = "j" ]; then echo "0.0.0.0" > "$DATA/.netzwerk"; else echo "127.0.0.1" > "$DATA/.netzwerk"; fi
fi
HOST="$(cat "$DATA/.netzwerk")"
if [ "$HOST" = "0.0.0.0" ]; then
  IP="$( (ipconfig getifaddr en0 || ipconfig getifaddr en1 || hostname -I | awk '{print $1}') 2>/dev/null | head -1)"
  [ -n "$IP" ] && echo "Vom Handy aus: http://$IP:8484   (im selben WLAN)"
fi

echo "== Kassensturz läuft. Fenster offen lassen, Strg+C beendet. Deine Daten: $DATA =="
KASSENSTURZ_DATA="$DATA" exec uv run --python 3.12 kassensturz serve --host "$HOST" --open
