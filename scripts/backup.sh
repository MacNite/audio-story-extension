#!/usr/bin/env bash
# Sicherung von Hörwerk Studio: Datenbank (pg_dump) + Mediendaten (/data) in einen Zielordner.
#
#   scripts/backup.sh [ZIELORDNER]                  # lokal (Compose-Projekt „hoerwerk“)
#   sudo HOERWERK_PROJECT=ix-hoerwerk scripts/backup.sh /mnt/POOL/backup/hoerwerk   # TrueNAS-App „hoerwerk“
#
# Modelle werden nicht gesichert (lassen sich über die Einrichtung neu laden).
# Für eine konsistente Sicherung vorher laufende Aufträge abwarten oder pausieren.
set -euo pipefail

PROJECT="${HOERWERK_PROJECT:-hoerwerk}"
DEST="${1:-./backups}"
DOCKER="${DOCKER:-docker}"

cid() {
  $DOCKER ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1" | head -n1
}

PG="$(cid postgres)"
API="$(cid api)"
if [ -z "$PG" ] || [ -z "$API" ]; then
  echo "Container von Projekt '$PROJECT' nicht gefunden. HOERWERK_PROJECT setzen (TrueNAS: ix-<App-Name>)." >&2
  exit 1
fi

umask 077
mkdir -p "$DEST"
TS="$(date +%Y%m%d-%H%M%S)"
DB="$DEST/hoerwerk-db-$TS.dump"
MEDIA="$DEST/hoerwerk-medien-$TS.tar.gz"

echo "Datenbank sichern …"
$DOCKER exec "$PG" pg_dump -U hoerwerk -d hoerwerk -Fc > "$DB.part"
mv "$DB.part" "$DB"

echo "Mediendaten sichern (ohne Zwischendateien) …"
$DOCKER exec "$API" tar -C /data --exclude=./tmp --exclude=./uploads -cf - . | gzip -6 > "$MEDIA.part"
mv "$MEDIA.part" "$MEDIA"

( cd "$DEST" && sha256sum "$(basename "$DB")" "$(basename "$MEDIA")" > "hoerwerk-$TS.sha256" )
echo "Fertig:"
ls -lh "$DB" "$MEDIA"
echo "Hinweis: Die Sicherung enthält Hörbücher, Transkripte und Stimmdaten. Nur an sicheren Orten ablegen."
