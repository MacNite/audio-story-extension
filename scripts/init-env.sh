#!/usr/bin/env sh
# Ersetzt alle BITTE_AENDERN-Platzhalter in .env durch zufällige Werte (einmalig ausführen).
# Das erzeugte Admin-Passwort wird nur hier auf der Konsole angezeigt.
#
# Optional:  scripts/init-env.sh --textai-master-key
#   erzeugt zusätzlich den Master-Schlüssel für die verschlüsselte Ablage von Text-KI-Schlüsseln
#   (secrets/textai/hoerwerk_textai_master_key). Nur nötig, wenn API-Schlüssel im Web-UI eingegeben
#   werden sollen. Getrennt von der Datenbank sichern (docs/backup.md)!
set -eu
cd "$(dirname "$0")/.."
master=0
for arg in "$@"; do
  case "$arg" in
    --textai-master-key) master=1 ;;
    *) echo "Unbekannte Option: $arg" >&2; exit 2 ;;
  esac
done
[ -f .env ] || cp .env.example .env
command -v openssl >/dev/null || { echo "openssl fehlt" >&2; exit 1; }
umask 077
tmp=$(mktemp)
pw=""
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    HOERWERK_SECRET_KEY=BITTE_AENDERN) echo "HOERWERK_SECRET_KEY=$(openssl rand -hex 32)" ;;
    POSTGRES_PASSWORD=BITTE_AENDERN) echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" ;;
    HOERWERK_ADMIN_PASSWORD=BITTE_AENDERN) pw=$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20); echo "HOERWERK_ADMIN_PASSWORD=$pw" ;;
    *) echo "$line" ;;
  esac
done < .env > "$tmp"
mv "$tmp" .env
chmod 600 .env
if [ -n "$pw" ]; then
  echo "Admin-Passwort (bitte notieren, später im Browser änderbar): $pw"
fi

# Verzeichnis für optionale Text-KI-Schlüsseldateien (wird nur in api und worker eingebunden).
# Leer ist es harmlos: der Standard „Nur lokal“ braucht keine Schlüssel.
if [ ! -d secrets/textai ]; then
  mkdir -p secrets/textai
  chmod 755 secrets secrets/textai
fi
if [ "$master" = 1 ]; then
  mk=secrets/textai/hoerwerk_textai_master_key
  if [ -e "$mk" ]; then
    echo "$mk existiert bereits – unverändert gelassen (Rotation: docs/text-ki.md)."
  else
    openssl rand -base64 48 > "$mk"
    chmod 400 "$mk"
    uid=$(grep -E '^HOERWERK_UID=' .env | cut -d= -f2 || true)
    uid=${uid:-568}
    if [ "$(id -u)" = 0 ]; then
      chown "$uid:$uid" "$mk"
    else
      echo "Hinweis: Der Container läuft als UID $uid. Bitte einmalig ausführen:"
      echo "  sudo chown $uid:$uid $mk"
    fi
    echo "Master-Schlüssel erzeugt: $mk – getrennt von Datenbank-Backups sichern!"
  fi
fi
echo ".env ist bereit."
