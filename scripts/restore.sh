#!/usr/bin/env bash
# Wiederherstellung einer Sicherung aus scripts/backup.sh.
#
#   scripts/restore.sh --ja hoerwerk-db-<ZEIT>.dump hoerwerk-medien-<ZEIT>.tar.gz
#   sudo HOERWERK_PROJECT=ix-hoerwerk scripts/restore.sh --ja <dump> <tar.gz>     # TrueNAS
#   scripts/restore.sh --ohne-pruefsumme --ja <dump> <tar.gz>   # ohne Prüfsummendatei (nicht empfohlen)
#
# ACHTUNG: Ersetzt die aktuelle Datenbank und alle Mediendaten. Ablauf (Einzelheiten: docs/backup.md):
#   1. Prüfen, bevor irgendetwas verändert wird: Die Prüfsummendatei neben dem Dump nennt genau diese
#      beiden Dateien und passt zu ihrem Inhalt, beide stammen aus derselben Sicherung, das Medienarchiv
#      ist vollständig lesbar und der Dump lässt sich vollständig lesen.
#   2. Web und Worker stoppen (die API ist nur über Web erreichbar – damit gibt es keine Schreiber mehr).
#   3. Neuen Stand getrennt vorbereiten: Datenbank „hoerwerk_restore“, Medien in /data/.restore-neu.
#   4. Erst danach umschalten: Datenbanken umbenennen, Medienordner tauschen. Scheitert das Umschalten,
#      wird automatisch auf den alten Stand zurückgeschaltet.
#   5. Warteschlange leeren, API neu starten (Migrationen laufen automatisch), Web und Worker starten.
# Der alte Stand bleibt als /data/.restore-alt-<ZEIT> und als Datenbank „hoerwerk_vor_restore_<ZEIT>“
# erhalten, bis er von Hand entfernt wird. Unterbrochene Aufträge setzt der Watchdog danach fort oder
# markiert sie als fehlgeschlagen.
set -euo pipefail

PROJECT="${HOERWERK_PROJECT:-hoerwerk}"
DOCKER="${DOCKER:-docker}"
START_TIMEOUT="${HOERWERK_START_TIMEOUT:-180}"

usage() {
  echo "Aufruf: $0 [--ohne-pruefsumme] --ja <datenbank.dump> <medien.tar.gz>"
  echo "  --ja               bestätigt das Ersetzen von Datenbank und Mediendaten"
  echo "  --ohne-pruefsumme  ohne Prüfsummendatei und ohne Zeitstempel-Abgleich einspielen (nicht empfohlen)"
}

CONFIRM=0
NOSUM=0
while [ $# -gt 0 ]; do
  case "$1" in
    --ja) CONFIRM=1; shift ;;
    --ohne-pruefsumme) NOSUM=1; shift ;;
    -h | --help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "Unbekannte Option: $1" >&2; usage >&2; exit 2 ;;
    *) break ;;
  esac
done
if [ "$CONFIRM" -ne 1 ] || [ $# -ne 2 ]; then
  usage >&2
  exit 2
fi
DB="$1"
MEDIA="$2"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
OLD_DB="hoerwerk_vor_restore_$RUN_TS"
FAILED_DB="hoerwerk_fehlgeschlagen_$RUN_TS"
NEW_DB="hoerwerk_restore"
ALT_DIR="/data/.restore-alt-$RUN_TS"
MARK="/data/.restore-umschaltung-$RUN_TS"

# Zustand für die Aufräumroutine:
#   pruefen      – noch nichts verändert, nichts gestoppt
#   vorbereiten  – Web/Worker gestoppt, neuer Stand wird getrennt vorbereitet (alter Stand unberührt)
#   umschalten   – Umschalten begonnen; bei Fehler wird zurückgeschaltet
#   umgeschaltet – neuer Stand vollständig aktiv, Abschlussschritte laufen
#   fertig       – alles erledigt
STATE=pruefen
STOPPED=()
STOPPED_WEB=()
WORK="$(mktemp -d)"

fail() {
  echo "Fehler: $1" >&2
  if [ -n "${2:-}" ]; then echo "Hinweis: $2" >&2; fi
  exit 1
}

running() {
  $DOCKER ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1"
}

cname() {
  local n
  n="$($DOCKER inspect -f '{{.Name}}' "$1" 2>/dev/null)" || n="$1"
  echo "${n#/}"
}

# SQL in der Wartungsdatenbank „postgres“ (nicht in hoerwerk, damit diese umbenannt werden kann)
psql_m() {
  $DOCKER exec "$PG" psql -U hoerwerk -d postgres -v ON_ERROR_STOP=1 -qAtX \
    -c "SET client_min_messages = warning" -c "$1"
}

# 0 = vorhanden, 1 = nicht vorhanden, 2 = Abfrage fehlgeschlagen
db_exists() {
  local n
  n="$(psql_m "SELECT count(*) FROM pg_database WHERE datname = '$1'")" || return 2
  case "$n" in 1) return 0 ;; 0) return 1 ;; *) return 2 ;; esac
}

# Trennt alle Verbindungen zu einer Datenbank und wartet, bis sie wirklich beendet sind
drop_connections() {
  local i n
  psql_m "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
          WHERE datname = '$1' AND pid <> pg_backend_pid()" >/dev/null || return 1
  for ((i = 0; i < 30; i++)); do
    n="$(psql_m "SELECT count(*) FROM pg_stat_activity WHERE datname = '$1' AND pid <> pg_backend_pid()")" \
      || return 1
    if [ "$n" = 0 ]; then return 0; fi
    sleep 1
  done
  return 1
}

# Medien umschalten (im API-Container, $1 = Zeitstempel). Auf oberster Ebene von /data werden nie
# getauscht: tmp (Zwischendateien), .restore-* (Altstände, Zwischenordner, Markierung) sowie die
# ZFS-/ext4-Verwaltungsordner .zfs und lost+found. Phase 1 verschiebt den alten Stand nach
# .restore-alt-<ZEIT>; danach zeigt die Markierung .restore-umschaltung-<ZEIT> an, dass Phase 2
# (neuer Stand aus .restore-neu nach /data) begonnen hat.
# shellcheck disable=SC2016  # wird im Container ausgewertet
SWITCH_MEDIA='set -eu
ts="$1"; cd /data
alt=".restore-alt-$ts"; mark=".restore-umschaltung-$ts"
if [ ! -d .restore-neu ] || [ -e "$alt" ] || [ -e "$mark" ]; then
  echo "Unerwarteter Zustand in /data – Umschalten abgebrochen." >&2; exit 1
fi
mkdir -m 700 "$alt"
for e in * .[!.]* ..?*; do
  if [ ! -e "$e" ] && [ ! -L "$e" ]; then continue; fi
  case "$e" in tmp|.restore-*|.zfs|lost+found) continue ;; esac
  mv "$e" "$alt/$e"
done
: > "$mark"
for p in .restore-neu/* .restore-neu/.[!.]* .restore-neu/..?*; do
  if [ ! -e "$p" ] && [ ! -L "$p" ]; then continue; fi
  e="${p#.restore-neu/}"
  if [ -e "$e" ] || [ -L "$e" ]; then echo "/data/$e ist unerwartet vorhanden." >&2; exit 1; fi
  mv "$p" "$e"
done
rmdir .restore-neu'

# Medien zurückschalten (im API-Container, $1 = Zeitstempel). Idempotent: Hat Phase 2 begonnen
# (Markierung vorhanden), wandert alles Neue aus /data zurück nach .restore-neu; danach kommt der alte
# Stand aus .restore-alt-<ZEIT> zurück. Ohne .restore-alt-<ZEIT> wurde nichts verschoben.
# shellcheck disable=SC2016  # wird im Container ausgewertet
ROLLBACK_MEDIA='set -u
ts="$1"; cd /data || exit 1
alt=".restore-alt-$ts"; mark=".restore-umschaltung-$ts"
[ -d "$alt" ] || exit 0
mkdir -p -m 700 .restore-neu || exit 1
rc=0
if [ -e "$mark" ]; then
  for e in * .[!.]* ..?*; do
    if [ ! -e "$e" ] && [ ! -L "$e" ]; then continue; fi
    case "$e" in tmp|.restore-*|.zfs|lost+found) continue ;; esac
    if [ -e ".restore-neu/$e" ] || [ -L ".restore-neu/$e" ]; then rc=1; continue; fi
    mv "$e" ".restore-neu/$e" || rc=1
  done
fi
[ "$rc" -eq 0 ] || exit 1
for p in "$alt"/* "$alt"/.[!.]* "$alt"/..?*; do
  if [ ! -e "$p" ] && [ ! -L "$p" ]; then continue; fi
  e="${p#"$alt"/}"
  if [ -e "$e" ] || [ -L "$e" ]; then rc=1; continue; fi
  mv "$p" "$e" || rc=1
done
[ "$rc" -eq 0 ] || exit 1
rmdir "$alt" && rm -f "$mark"'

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
  if [ "$failed" -eq 0 ] && [ "${#STOPPED_WEB[@]}" -gt 0 ]; then wait_ready "${STOPPED_WEB[@]}"; fi
}

stopped_names() {
  local c out=""
  for c in "${STOPPED[@]}"; do out="$out $(cname "$c")"; done
  echo "${out# }"
}

# Vorbereitete, noch nicht aktive Zwischenstände entfernen (alter Stand bleibt unberührt)
discard_prepared() {
  psql_m "DROP DATABASE IF EXISTS $NEW_DB" >/dev/null \
    || echo "Warnung: Datenbank $NEW_DB konnte nicht entfernt werden." >&2
  $DOCKER exec "$API" rm -rf /data/.restore-neu \
    || echo "Warnung: /data/.restore-neu konnte nicht entfernt werden." >&2
}

# Datenbank zurückschalten. Idempotent: richtet sich nach den tatsächlich vorhandenen Datenbanken.
db_rollback() {
  local old cur
  db_exists "$OLD_DB"; old=$?
  case "$old" in
    0)
      db_exists hoerwerk; cur=$?
      case "$cur" in
        0)
          psql_m "ALTER DATABASE hoerwerk ALLOW_CONNECTIONS false" >/dev/null || return 1
          drop_connections hoerwerk || return 1
          psql_m "BEGIN; ALTER DATABASE hoerwerk RENAME TO $FAILED_DB;
                  ALTER DATABASE $OLD_DB RENAME TO hoerwerk; COMMIT;" >/dev/null || return 1
          ;;
        1) psql_m "ALTER DATABASE $OLD_DB RENAME TO hoerwerk" >/dev/null || return 1 ;;
        *) return 1 ;;
      esac
      ;;
    1) ;; # nicht umbenannt – hoerwerk ist noch der alte Stand
    *) return 1 ;;
  esac
  psql_m "ALTER DATABASE hoerwerk ALLOW_CONNECTIONS true" >/dev/null || return 1
  psql_m "DROP DATABASE IF EXISTS $NEW_DB" >/dev/null || true
}

MEDIA_RB=offen
DB_RB=offen
rollback() {
  echo "Umschalten fehlgeschlagen – schalte auf den alten Stand zurück …" >&2
  if $DOCKER exec "$API" sh -c "$ROLLBACK_MEDIA" sh "$RUN_TS"; then MEDIA_RB=ok; else MEDIA_RB=fehler; fi
  if db_rollback; then DB_RB=ok; else DB_RB=fehler; fi
  [ "$MEDIA_RB" = ok ] && [ "$DB_RB" = ok ]
}

print_kept_state() {
  echo "Der alte Stand bleibt aufbewahrt:"
  echo "  Mediendaten: $ALT_DIR (im Container $(cname "$API"))"
  echo "  Datenbank:   $OLD_DB"
  echo "Wenn alles geprüft ist, entfernen mit:"
  echo "  $DOCKER exec $(cname "$API") rm -rf $ALT_DIR"
  echo "  $DOCKER exec $(cname "$PG") psql -U hoerwerk -d postgres -c 'DROP DATABASE $OLD_DB'"
  echo "Zurück zum alten Stand: docs/backup.md, Abschnitt »Zurück zum alten Stand«."
}

cleanup() {
  local rc=$?
  trap '' INT TERM
  set +e
  rm -rf "$WORK"
  case "$STATE" in
    pruefen)
      echo "Abgebrochen. Es wurde nichts verändert." >&2
      ;;
    vorbereiten)
      discard_prepared
      start_stopped
      echo "Abgebrochen, bevor umgeschaltet wurde. Der bisherige Stand ist unverändert und wieder aktiv." >&2
      ;;
    umschalten)
      if rollback; then
        $DOCKER exec "$API" rm -rf /data/.restore-neu \
          || echo "Warnung: /data/.restore-neu konnte nicht entfernt werden." >&2
        start_stopped
        echo "Auf den alten Stand zurückgeschaltet. Der bisherige Stand ist intakt und wieder aktiv." >&2
        if db_exists "$FAILED_DB"; then
          echo "Die eingespielte, verworfene Datenbank heißt $FAILED_DB. Entfernen mit:" >&2
          echo "  $DOCKER exec $(cname "$PG") psql -U hoerwerk -d postgres -c 'DROP DATABASE $FAILED_DB'" >&2
        fi
      else
        {
          echo
          echo "ACHTUNG: Das automatische Zurückschalten ist fehlgeschlagen."
          echo "Web und Worker bleiben gestoppt, damit nichts weiter verändert wird."
          if [ "$DB_RB" = ok ]; then
            echo "Datenbank: wieder auf dem alten Stand (hoerwerk); die eingespielte heißt $FAILED_DB."
          else
            echo "Datenbank: NICHT zurückgeschaltet. Alter Stand: $OLD_DB (falls vorhanden), sonst hoerwerk."
          fi
          if [ "$MEDIA_RB" = ok ]; then
            echo "Mediendaten: wieder auf dem alten Stand."
          else
            echo "Mediendaten: NICHT zurückgeschaltet. Alter Stand in $ALT_DIR, neuer Stand in"
            echo "  /data/.restore-neu bzw. – falls $MARK existiert – teilweise schon in /data."
          fi
          echo "Vorhandene Datenbanken:"
          psql_m "SELECT datname FROM pg_database WHERE datname LIKE 'hoerwerk%' ORDER BY 1" | sed 's/^/  /'
          echo "Oberste Ebene von /data (Container $(cname "$API")):"
          $DOCKER exec "$API" ls -A /data | sed 's/^/  /'
          echo "Bitte von Hand fortfahren: docs/backup.md, Abschnitt »Zurückschalten von Hand«."
          echo "Danach starten:  $DOCKER start $(stopped_names)"
        } >&2
      fi
      ;;
    umgeschaltet)
      {
        echo
        echo "Der neue Stand ist vollständig eingespielt, aber ein Abschlussschritt ist fehlgeschlagen."
        echo "Web und Worker bleiben gestoppt. Bitte von Hand abschließen:"
        echo "  $DOCKER exec $(cname "$API") rm -f $MARK"
        echo "  $DOCKER exec $(cname "$PG") psql -U hoerwerk -d postgres -c 'ALTER DATABASE hoerwerk ALLOW_CONNECTIONS true'"
        echo "  $DOCKER exec $(cname "$PG") psql -U hoerwerk -d postgres -c 'ALTER DATABASE $OLD_DB ALLOW_CONNECTIONS true'"
        echo "  $DOCKER exec $(cname "$REDIS") valkey-cli FLUSHDB"
        echo "  $DOCKER restart $(cname "$API")"
        echo "  $DOCKER start $(stopped_names)"
        print_kept_state
      } >&2
      ;;
    fertig)
      start_stopped
      echo "Fertig. Die Sicherung ist eingespielt."
      print_kept_state
      ;;
  esac
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------------------------------------------------------------------------------------------------
# 1. Prüfungen – vor jeder Änderung
# ---------------------------------------------------------------------------------------------------
for f in "$DB" "$MEDIA"; do
  if [ ! -f "$f" ] || [ ! -r "$f" ]; then fail "Sicherungsdatei nicht gefunden oder nicht lesbar: $f"; fi
done
DB_NAME="$(basename "$DB")"
MEDIA_NAME="$(basename "$MEDIA")"

# Prüfsumme genau eines Eintrags aus der Prüfsummendatei (Format von sha256sum)
manifest_sum() {
  awk -v n="$2" '
    { sub(/\r$/, ""); name = $2; sub(/^\*/, "", name) }
    name == n { c++; h = $1 }
    END { if (c != 1 || length(h) != 64 || h !~ /^[0-9a-f]+$/) exit 1; print h }' "$1"
}

if [ "$NOSUM" -eq 1 ]; then
  echo "WARNUNG: --ohne-pruefsumme – Herkunft und Zusammengehörigkeit der Dateien werden nicht geprüft." >&2
else
  if [[ ! "$DB_NAME" =~ ^hoerwerk-db-([0-9]{8}-[0-9]{6})\.dump$ ]]; then
    fail "Unerwarteter Dateiname des Datenbank-Dumps: $DB_NAME" \
      "Erwartet wird hoerwerk-db-<ZEIT>.dump aus scripts/backup.sh (sonst --ohne-pruefsumme)."
  fi
  BACKUP_TS="${BASH_REMATCH[1]}"
  if [ "$MEDIA_NAME" != "hoerwerk-medien-$BACKUP_TS.tar.gz" ]; then
    fail "Datenbank-Dump und Medienarchiv stammen nicht aus derselben Sicherung ($DB_NAME / $MEDIA_NAME)." \
      "Beide Dateien müssen denselben Zeitstempel tragen: hoerwerk-medien-$BACKUP_TS.tar.gz"
  fi
  SUMS="$(dirname "$DB")/hoerwerk-$BACKUP_TS.sha256"
  if [ ! -f "$SUMS" ]; then
    fail "Prüfsummendatei fehlt: $SUMS" \
      "Sie liegt neben dem Dump. Ohne sie nur mit --ohne-pruefsumme (auf eigenes Risiko)."
  fi
  want_db="$(manifest_sum "$SUMS" "$DB_NAME")" \
    || fail "Die Prüfsummendatei enthält keinen (eindeutigen) Eintrag für $DB_NAME."
  want_media="$(manifest_sum "$SUMS" "$MEDIA_NAME")" \
    || fail "Die Prüfsummendatei enthält keinen (eindeutigen) Eintrag für $MEDIA_NAME."
  echo "Prüfsummen berechnen …"
  have_db="$(sha256sum < "$DB" | cut -d' ' -f1)"
  have_media="$(sha256sum < "$MEDIA" | cut -d' ' -f1)"
  if [ "$have_db" != "$want_db" ]; then
    fail "Die Prüfsumme des Datenbank-Dumps passt nicht ($DB)." "Die Datei ist beschädigt oder vertauscht."
  fi
  if [ "$have_media" != "$want_media" ]; then
    fail "Die Prüfsumme des Medienarchivs passt nicht ($MEDIA)." "Die Datei ist beschädigt oder vertauscht."
  fi
  echo "Prüfsummen stimmen."
fi

echo "Medienarchiv prüfen (wird vollständig gelesen) …"
if ! gzip -t "$MEDIA"; then
  fail "Das Medienarchiv ist beschädigt oder unvollständig (gzip)."
fi
if ! tar -tzf "$MEDIA" > "$WORK/liste"; then
  fail "Das Medienarchiv lässt sich nicht vollständig lesen (tar)."
fi
if grep -qE '^/|(^|/)\.\.(/|$)' "$WORK/liste"; then
  fail "Das Medienarchiv enthält unzulässige Pfade (absolut oder mit »..«)."
fi
# Erwartete Einträge nach dem Entpacken (ohne die Ordner, die nie getauscht werden)
EXPECTED="$(sed -e 's#^\./##' -e 's#/$##' "$WORK/liste" \
  | { grep -vE '^\.?$|^(tmp|\.restore-[^/]*|\.zfs|lost\+found)(/.*)?$' || true; } | sort -u | wc -l)"
EXPECTED="${EXPECTED//[[:space:]]/}"

PG="$(running postgres | head -n1)"
API="$(running api | head -n1)"
REDIS="$(running redis | head -n1)"
if [ -z "$PG" ] || [ -z "$API" ] || [ -z "$REDIS" ]; then
  fail "Container von Projekt '$PROJECT' nicht gefunden (Postgres, Redis/Valkey und API müssen laufen)." \
    "HOERWERK_PROJECT setzen (TrueNAS: ix-<App-Name>)."
fi

echo "Datenbank-Dump prüfen (wird vollständig gelesen) …"
if ! $DOCKER exec -i "$PG" pg_restore --list < "$DB" > /dev/null; then
  fail "Der Datenbank-Dump ist nicht lesbar (pg_restore --list)."
fi
if ! $DOCKER exec -i "$PG" pg_restore -f /dev/null < "$DB"; then
  fail "Der Datenbank-Dump ist beschädigt oder unvollständig (pg_restore)."
fi

db_exists hoerwerk || fail "Datenbank hoerwerk nicht gefunden oder nicht abfragbar."
for d in "$OLD_DB" "$FAILED_DB"; do
  st=0
  db_exists "$d" || st=$?
  case "$st" in
    0) fail "Datenbank $d existiert bereits." "In einer Sekunde erneut versuchen." ;;
    1) ;;
    *) fail "Datenbankabfrage fehlgeschlagen." ;;
  esac
done
leftover="$($DOCKER exec "$API" sh -c 'ls -d /data/.restore-umschaltung-* 2>/dev/null || true')"
if [ -n "$leftover" ]; then
  fail "Eine frühere Wiederherstellung wurde nicht abgeschlossen ($leftover)." \
    "Erst den Zustand prüfen und bereinigen: docs/backup.md, Abschnitt »Zurückschalten von Hand«."
fi
if $DOCKER exec "$API" sh -c "[ -e '$ALT_DIR' ] || [ -e '$MARK' ]"; then
  fail "$ALT_DIR existiert bereits." "In einer Sekunde erneut versuchen."
fi

# ---------------------------------------------------------------------------------------------------
# 2. Schreiber stoppen
# ---------------------------------------------------------------------------------------------------
STATE=vorbereiten
echo "Web und Worker stoppen …"
mapfile -t STOPPED_WEB < <(running web)
workers=()
for svc in worker worker-asr worker-tts; do
  mapfile -t ids < <(running "$svc")
  workers+=("${ids[@]}")
done
STOPPED=("${STOPPED_WEB[@]}" "${workers[@]}")
if [ "${#STOPPED_WEB[@]}" -gt 0 ]; then $DOCKER stop "${STOPPED_WEB[@]}" >/dev/null; fi
if [ "${#workers[@]}" -gt 0 ]; then $DOCKER stop "${workers[@]}" >/dev/null; fi

# ---------------------------------------------------------------------------------------------------
# 3. Neuen Stand getrennt vorbereiten (der alte Stand bleibt unberührt)
# ---------------------------------------------------------------------------------------------------
echo "Datenbank in $NEW_DB einspielen …"
psql_m "DROP DATABASE IF EXISTS $NEW_DB" >/dev/null
psql_m "CREATE DATABASE $NEW_DB TEMPLATE template0 OWNER hoerwerk" >/dev/null
if ! $DOCKER exec -i "$PG" pg_restore -U hoerwerk -d "$NEW_DB" --no-owner --single-transaction --exit-on-error \
  < "$DB"; then
  fail "Die Datenbank ließ sich nicht einspielen. Der bisherige Stand bleibt aktiv."
fi

echo "Mediendaten nach /data/.restore-neu entpacken …"
$DOCKER exec "$API" sh -c 'rm -rf /data/.restore-neu && mkdir -m 700 /data/.restore-neu'
if ! $DOCKER exec -i "$API" tar -C /data/.restore-neu --anchored \
  --exclude=./tmp --exclude=tmp --exclude='./.restore-*' --exclude='.restore-*' \
  --exclude=./.zfs --exclude=.zfs --exclude=./lost+found --exclude=lost+found \
  -xzf - < "$MEDIA"; then
  fail "Die Mediendaten ließen sich nicht entpacken (Speicherplatz?). Der bisherige Stand bleibt aktiv."
fi
got="$($DOCKER exec "$API" sh -c 'find /data/.restore-neu -mindepth 1 | wc -l')"
got="${got//[[:space:]]/}"
if [ "$got" != "$EXPECTED" ]; then
  fail "Entpackte Mediendaten unvollständig ($got von $EXPECTED Einträgen). Der bisherige Stand bleibt aktiv."
fi

# ---------------------------------------------------------------------------------------------------
# 4. Umschalten (bei Fehler zurück auf den alten Stand)
# ---------------------------------------------------------------------------------------------------
# Das Umschalten dauert nur Sekunden und wird nicht durch Strg+C unterbrochen (auch nicht der
# docker-Client, der die Einstellung erbt) – es endet entweder vollständig oder mit Zurückschalten.
trap '' INT TERM
STATE=umschalten
echo "Auf den neuen Stand umschalten …"
# Keine neuen Verbindungen zu alter oder neuer Datenbank, bis die API neu gestartet wird
psql_m "ALTER DATABASE $NEW_DB ALLOW_CONNECTIONS false" >/dev/null
psql_m "ALTER DATABASE hoerwerk ALLOW_CONNECTIONS false" >/dev/null
drop_connections hoerwerk || fail "Verbindungen zur Datenbank hoerwerk ließen sich nicht trennen."
psql_m "BEGIN; ALTER DATABASE hoerwerk RENAME TO $OLD_DB; ALTER DATABASE $NEW_DB RENAME TO hoerwerk; COMMIT;" \
  >/dev/null
$DOCKER exec "$API" sh -c "$SWITCH_MEDIA" sh "$RUN_TS"
STATE=umgeschaltet
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------------------------------------------------------------------------------------------------
# 5. Abschluss
# ---------------------------------------------------------------------------------------------------
$DOCKER exec "$API" rm -f "$MARK"
psql_m "ALTER DATABASE $OLD_DB ALLOW_CONNECTIONS true" >/dev/null
echo "Warteschlange leeren (Aufträge werden aus der Datenbank neu eingeplant) …"
$DOCKER exec "$REDIS" valkey-cli FLUSHDB >/dev/null
psql_m "ALTER DATABASE hoerwerk ALLOW_CONNECTIONS true" >/dev/null
echo "API neu starten (Migrationen laufen automatisch) …"
$DOCKER restart "$API" >/dev/null
STATE=fertig
