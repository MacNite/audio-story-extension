#!/usr/bin/env bash
# Prüft alle Compose-Varianten mit `docker compose config` (ohne Container zu starten).
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/test.env" <<'ENV'
HOERWERK_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef
POSTGRES_PASSWORD=pruefung-passwort-123
HOERWERK_ADMIN_PASSWORD=pruefung-admin-123
ENV
echo "• lokal, interne Ollama"
COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --quiet
COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --services | grep -x ollama >/dev/null
echo "• lokal, externe Ollama"
COMPOSE_PROFILES='' HOERWERK_OLLAMA_URL=http://192.0.2.10:11434 docker compose --env-file "$tmp/test.env" -f compose.yaml config --quiet
if COMPOSE_PROFILES='' docker compose --env-file "$tmp/test.env" -f compose.yaml config --services | grep -x ollama >/dev/null; then
  echo "Fehler: Ollama startet trotz externer Variante" >&2; exit 1
fi
echo "• Test-Stack"
COMPOSE_PROFILES='' docker compose --env-file "$tmp/test.env" -f compose.yaml -f deploy/compose.test.yaml config --quiet
echo "• Nur die Weboberfläche veröffentlicht Ports"
ports=$(COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --format json \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(' '.join(s for s,v in d['services'].items() if v.get('ports')))")
[ "$ports" = "web" ] || { echo "Fehler: veröffentlichte Ports bei: $ports" >&2; exit 1; }
for f in deploy/truenas/*.yaml; do
  echo "• TrueNAS: $f"
  grep -q "build:" "$f" && { echo "Fehler: build in $f" >&2; exit 1; }
  grep -qE "\./|\.\./" "$f" && { echo "Fehler: relativer Pfad in $f" >&2; exit 1; }
  sed -e 's#LAN-IP-ERSETZEN#192.0.2.1#' -e 's#OLLAMA-HOST-ERSETZEN#192.0.2.2#' "$f" > "$tmp/nas.yaml"
  docker compose -f "$tmp/nas.yaml" config --quiet
  n=$(docker compose -f "$tmp/nas.yaml" config --format json \
      | python3 -c "import json,sys; d=json.load(sys.stdin); print(sum(1 for v in d['services'].values() if v.get('ports')))")
  [ "$n" = "1" ] || { echo "Fehler: mehr als ein Dienst mit Ports in $f" >&2; exit 1; }
  tags=$(grep -oE "ghcr.io/macnite/audio-story-extension-[a-z-]+:[A-Za-z0-9._-]+" "$f" | sed 's/.*://' | sort -u | wc -l)
  [ "$tags" = "1" ] || { echo "Fehler: uneinheitliche Image-Tags in $f" >&2; exit 1; }
done
echo "• TrueNAS-Dateien aktuell"
python3 scripts/gen_truenas.py --out "$tmp/gen" >/dev/null
for f in deploy/truenas/*.yaml; do diff -q "$f" "$tmp/gen/$(basename "$f")"; done
echo "• Fester Tag erreicht alle fünf Verweise auf die Anwendungsimages"
python3 scripts/gen_truenas.py --tag 9.9.9-pruefung --out "$tmp/tag" >/dev/null
for f in "$tmp"/tag/*.yaml; do
  n=$(grep -cE "image: ghcr.io/macnite/audio-story-extension-[a-z-]+:9\.9\.9-pruefung$" "$f" || true)
  [ "$n" = "5" ] || { echo "Fehler: $n statt 5 Anwendungsimages mit festem Tag in $(basename "$f")" >&2; exit 1; }
  if grep -qE "audio-story-extension-[a-z-]+:latest" "$f"; then
    echo "Fehler: latest trotz festem Tag in $(basename "$f")" >&2; exit 1
  fi
done
echo "• Interne Ollama ohne Cloud-Funktionen"
grep -q 'OLLAMA_NO_CLOUD: "1"' compose.yaml || { echo "Fehler: OLLAMA_NO_CLOUD fehlt in compose.yaml" >&2; exit 1; }
grep -q 'OLLAMA_NO_CLOUD: "1"' deploy/truenas/hoerwerk-intern-ollama.yaml \
  || { echo "Fehler: OLLAMA_NO_CLOUD fehlt in der TrueNAS-Vorlage" >&2; exit 1; }
echo "Alle Compose-Varianten gültig."
