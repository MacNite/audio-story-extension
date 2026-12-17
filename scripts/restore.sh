#!/usr/bin/env bash
# Wiederherstellung einer Sicherung aus scripts/backup.sh.
#
#   scripts/restore.sh --ja hoerwerk-db-<ZEIT>.dump hoerwerk-medien-<ZEIT>.tar.gz
#   sudo HOERWERK_PROJECT=ix-hoerwerk scripts/restore.sh --ja <dump> <tar.gz>     # TrueNAS
#
# ACHTUNG: Ersetzt die aktuelle Datenbank und alle Mediendaten. Web und Worker werden dafür gestoppt
# und am Ende wieder gestartet. Unterbrochene Aufträge setzt der Watchdog danach fort oder markiert sie.
set -euo pipefail

PROJECT="${HOERWERK_PROJECT:-hoerwerk}"
DOCKER="${DOCKER:-docker}"

if [ "${1:-}" != "--ja" ] || [ $# -ne 3 ]; then
  echo "Aufruf: $0 --ja <datenbank.dump> <medien.tar.gz>   (--ja bestätigt das Überschreiben)" >&2
  exit 2
fi
DB="$2"
MEDIA="$3"
if [ ! -f "$DB" ] || [ ! -f "$MEDIA" ]; then echo "Sicherungsdateien nicht gefunden." >&2; exit 2; fi

cid() {
  $DOCKER ps -aq --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1" | head -n1
}
PG="$(cid postgres)"; API="$(cid api)"; REDIS="$(cid redis)"
if [ -z "$PG" ] || [ -z "$API" ] || [ -z "$REDIS" ]; then
  echo "Container von Projekt '$PROJECT' nicht gefunden. HOERWERK_PROJECT setzen (TrueNAS: ix-<App-Name>)." >&2
  exit 1
fi

SUMS="$(dirname "$DB")/$(basename "$DB" .dump | sed 's/^hoerwerk-db-/hoerwerk-/').sha256"
if [ -f "$SUMS" ]; then
  ( cd "$(dirname "$DB")" && sha256sum -c "$(basename "$SUMS")" )
fi

STOPPED=()
for svc in web worker worker-asr worker-tts; do
  c="$(cid "$svc")"
  if [ -n "$c" ]; then $DOCKER stop "$c" >/dev/null; STOPPED+=("$c"); fi
done
restart() { for c in "${STOPPED[@]}"; do $DOCKER start "$c" >/dev/null || true; done; }
trap restart EXIT

echo "Datenbank wiederherstellen …"
$DOCKER exec -i "$PG" pg_restore -U hoerwerk -d hoerwerk --clean --if-exists --no-owner --single-transaction < "$DB"

echo "Mediendaten wiederherstellen …"
$DOCKER exec -i "$API" sh -c 'find /data -mindepth 1 -maxdepth 1 ! -name tmp -exec rm -rf {} + && tar -C /data -xzf -' < "$MEDIA"

echo "Warteschlange leeren (Aufträge werden aus der Datenbank neu eingeplant) …"
$DOCKER exec "$REDIS" valkey-cli FLUSHDB >/dev/null

echo "API neu starten (Migrationen laufen automatisch) …"
$DOCKER restart "$API" >/dev/null
echo "Fertig. Web und Worker werden wieder gestartet."
