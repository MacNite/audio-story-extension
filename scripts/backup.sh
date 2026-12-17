#!/usr/bin/env bash
# Sicherung von Hörwerk Studio: Datenbank (pg_dump) + Mediendaten (/data) in einen Zielordner.
#
#   scripts/backup.sh [ZIELORDNER] [--online]       # lokal (Compose-Projekt „hoerwerk“)
#   sudo HOERWERK_PROJECT=ix-hoerwerk scripts/backup.sh /mnt/POOL/backup/hoerwerk   # TrueNAS-App „hoerwerk“
#
# Standard (konsistent): Web und alle Worker werden für die Dauer der Sicherung gestoppt. Damit gibt es
# keine Schreiber mehr (die API ist nur über Web erreichbar), und Datenbank und Mediendaten zeigen
# denselben Stand. Danach werden genau die vorher laufenden Container wieder gestartet – auch bei einem
# Fehler. Unterbrochene Aufträge setzt der Watchdog danach an ihren Checkpoints fort.
#
# --online: nichts wird gestoppt (frühere Arbeitsweise). Ändert sich während der Sicherung etwas, können
# Datenbank und Mediendaten verschiedene Stände zeigen (z. B. ein Clip, den die Datenbank kennt, fehlt).
#
# Nicht gesichert werden:
#   * Modelle (lassen sich über die Einrichtung neu laden),
#   * /data/tmp (Zwischendateien),
#   * /data/uploads (offene, noch nicht abgeschlossene Uploads; nach einer Wiederherstellung müssen sie
#     neu gestartet werden – die API ermittelt den empfangenen Stand aus der Dateigröße, also 0 Bytes),
#   * /data/.restore-* (von restore.sh aufbewahrte Altstände und Zwischenordner).
set -euo pipefail

PROJECT="${HOERWERK_PROJECT:-hoerwerk}"
DOCKER="${DOCKER:-docker}"
START_TIMEOUT="${HOERWERK_START_TIMEOUT:-180}"

usage() { echo "Aufruf: $0 [ZIELORDNER] [--online]"; }

DEST=""
ONLINE=0
for arg in "$@"; do
  case "$arg" in
    --online) ONLINE=1 ;;
    -h | --help) usage; exit 0 ;;
    -*) echo "Unbekannte Option: $arg" >&2; usage >&2; exit 2 ;;
    *)
      if [ -n "$DEST" ]; then usage >&2; exit 2; fi
      DEST="$arg"
      ;;
  esac
done
DEST="${DEST:-./backups}"

# Container eines Compose-Dienstes (nur laufende)
running() {
  $DOCKER ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1"
}

PG="$(running postgres | head -n1)"
API="$(running api | head -n1)"
if [ -z "$PG" ] || [ -z "$API" ]; then
  echo "Container von Projekt '$PROJECT' nicht gefunden (Postgres und API müssen laufen)." \
    "HOERWERK_PROJECT setzen (TrueNAS: ix-<App-Name>)." >&2
  exit 1
fi

umask 077
mkdir -p "$DEST"
TS="$(date +%Y%m%d-%H%M%S)"
DB="$DEST/hoerwerk-db-$TS.dump"
MEDIA="$DEST/hoerwerk-medien-$TS.tar.gz"
SUMS="$DEST/hoerwerk-$TS.sha256"

STOPPED=()     # von diesem Skript gestoppte Container (Web und Worker)
STOPPED_WEB=() # davon Web – auf dessen Bereitschaft wird nach dem Start gewartet

# Wartet, bis die Container gesund sind (ohne Healthcheck: laufen). Nur Warnung bei Zeitüberschreitung.
wait_ready() {
  local c st pending deadline=$((SECONDS + START_TIMEOUT))
  [ $# -gt 0 ] || return 0
  echo "Warte, bis die Weboberfläche wieder bereit ist …"
  while :; do
    pending=0
    for c in "$@"; do
      st="$($DOCKER inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
        "$c" 2>/dev/null || echo unbekannt)"
      case "$st" in healthy | running) ;; *) pending=1 ;; esac
    done
    if [ "$pending" -eq 0 ]; then return 0; fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "Warnung: Die Weboberfläche ist nach ${START_TIMEOUT}s noch nicht bereit (Status: $st)." \
        "Container-Logs prüfen." >&2
      return 0
    fi
    sleep 2
  done
}

start_stopped() {
  local c failed=0
  [ "${#STOPPED[@]}" -gt 0 ] || return 0
  echo "Web und Worker wieder starten …"
  for c in "${STOPPED[@]}"; do
    if ! $DOCKER start "$c" >/dev/null; then
      echo "Container $c ließ sich nicht starten – bitte von Hand starten (docker start $c)." >&2
      failed=1
    fi
  done
  STOPPED=()
  if [ "$failed" -eq 0 ] && [ "${#STOPPED_WEB[@]}" -gt 0 ]; then wait_ready "${STOPPED_WEB[@]}"; fi
}

cleanup() {
  local rc=$?
  trap '' INT TERM
  set +e
  # Abgebrochene Teildateien entfernen; ohne Prüfsummendatei ist die Sicherung unvollständig
  rm -f "$DB.part" "$MEDIA.part" "$SUMS.part"
  if [ "$rc" -ne 0 ] && [ ! -f "$SUMS" ]; then rm -f "$DB" "$MEDIA"; fi
  start_stopped
  if [ "$rc" -ne 0 ]; then
    echo "Sicherung fehlgeschlagen. An den Daten wurde nichts verändert." >&2
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Nicht sichern: Zwischendateien, offene Uploads, Altstände von restore.sh, ZFS-/ext4-Verwaltungsordner
TAR_EXCLUDES=(--anchored --exclude=./tmp --exclude=./uploads --exclude='./.restore-*'
  --exclude=./.zfs --exclude=./lost+found)

if [ "$ONLINE" -eq 1 ]; then
  echo "WARNUNG: --online stoppt weder Web noch Worker. Ändert sich während der Sicherung etwas," \
    "können Datenbank und Mediendaten verschiedene Stände zeigen (z. B. fehlende Clips nach einer" \
    "Wiederherstellung). Für eine verlässliche Sicherung ohne --online aufrufen." >&2
else
  echo "Web und Worker für eine konsistente Sicherung stoppen …"
  # Web zuerst: danach erreicht keine Anfrage mehr die API. Dann alle Worker gemeinsam.
  mapfile -t STOPPED_WEB < <(running web)
  workers=()
  for svc in worker worker-asr worker-tts; do
    mapfile -t ids < <(running "$svc")
    workers+=("${ids[@]}")
  done
  STOPPED=("${STOPPED_WEB[@]}" "${workers[@]}")
  if [ "${#STOPPED_WEB[@]}" -gt 0 ]; then $DOCKER stop "${STOPPED_WEB[@]}" >/dev/null; fi
  if [ "${#workers[@]}" -gt 0 ]; then $DOCKER stop "${workers[@]}" >/dev/null; fi
fi

echo "Datenbank sichern …"
$DOCKER exec "$PG" pg_dump -U hoerwerk -d hoerwerk -Fc > "$DB.part"
mv "$DB.part" "$DB"

echo "Mediendaten sichern (ohne Zwischendateien und offene Uploads) …"
if [ "$ONLINE" -eq 1 ]; then
  # GNU tar meldet währenddessen geänderte Dateien mit Exit-Code 1 – im Online-Modus nur eine Warnung
  # shellcheck disable=SC2016  # $@ und $? werden erst im Container ausgewertet
  $DOCKER exec "$API" sh -c 'tar -C /data "$@" -cf - . && exit 0; rc=$?; [ "$rc" -eq 1 ] || exit "$rc"
    echo "Warnung: Dateien haben sich während der Sicherung geändert (--online)." >&2' \
    sh "${TAR_EXCLUDES[@]}" | gzip -6 > "$MEDIA.part"
else
  $DOCKER exec "$API" tar -C /data "${TAR_EXCLUDES[@]}" -cf - . | gzip -6 > "$MEDIA.part"
fi
mv "$MEDIA.part" "$MEDIA"

# Prüfsummendatei: genau diese beiden Dateien (restore.sh prüft beide vor jeder Änderung)
(cd "$DEST" && sha256sum "$(basename "$DB")" "$(basename "$MEDIA")" > "$(basename "$SUMS").part" \
  && mv "$(basename "$SUMS").part" "$(basename "$SUMS")")

start_stopped
echo "Fertig:"
ls -lh "$DB" "$MEDIA" "$SUMS"
if [ "$ONLINE" -eq 1 ]; then
  echo "Hinweis: Online-Sicherung – Datenbank und Mediendaten können verschiedene Stände zeigen."
fi
echo "Hinweis: Die Sicherung enthält Hörbücher, Transkripte und Stimmdaten. Nur an sicheren Orten ablegen."
