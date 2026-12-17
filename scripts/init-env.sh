#!/usr/bin/env sh
# Ersetzt alle BITTE_AENDERN-Platzhalter in .env durch zufällige Werte (einmalig ausführen).
# Das erzeugte Admin-Passwort wird nur hier auf der Konsole angezeigt.
set -eu
cd "$(dirname "$0")/.."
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
echo ".env ist bereit."
