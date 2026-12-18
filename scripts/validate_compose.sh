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
echo "• lokal, ganz ohne Ollama (Text-KI nur extern oder manueller Skriptimport)"
COMPOSE_PROFILES='' HOERWERK_OLLAMA_URL='' docker compose --env-file "$tmp/test.env" -f compose.yaml config --format json \
  | python3 -c "import json,sys; d=json.load(sys.stdin); s=d['services']; \
assert 'ollama' not in s, 'Ollama-Dienst trotz Variante ohne Ollama'; \
assert s['api']['environment']['HOERWERK_OLLAMA_URL'] == '', 'HOERWERK_OLLAMA_URL nicht leer'"
echo "• Test-Stack"
COMPOSE_PROFILES='' docker compose --env-file "$tmp/test.env" -f compose.yaml -f deploy/compose.test.yaml config --quiet
echo "• Netzwerk-Absicherung Nur-lokal (compose.offline.yaml): kein ausgehendes Netz für Anwendung und Ollama"
COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml -f deploy/compose.offline.yaml \
  config --format json | python3 -c "import json,sys; d=json.load(sys.stdin); \
bad=[n for n,v in d['services'].items() if n!='web' and 'egress' in (v.get('networks') or {})]; \
assert not bad, f'egress trotz Absicherung bei: {bad}'"
echo "• Nur die Weboberfläche veröffentlicht Ports"
ports=$(COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --format json \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(' '.join(s for s,v in d['services'].items() if v.get('ports')))")
[ "$ports" = "web" ] || { echo "Fehler: veröffentlichte Ports bei: $ports" >&2; exit 1; }
# Text-KI-Einstellungen und Schlüsseldateien nur für api und worker, nie Schlüssel als Umgebungsvariable
check_textai() {
  python3 -c '
import json, sys
d = json.load(sys.stdin)
allowed = {"api", "worker"}
for name, svc in d["services"].items():
    env = svc.get("environment") or {}
    keys = [k for k in env if k.startswith("HOERWERK_TEXTAI_")]
    mounts = [v for v in svc.get("volumes") or [] if str(v.get("target", "")).startswith("/run/secrets")]
    if name not in allowed and (keys or mounts):
        sys.exit(f"Fehler: Text-KI-Einstellungen/Schlüssel bei {name}: {keys or mounts}")
    leaked = [k for k in env if k.startswith("HOERWERK_TEXTAI_KEY_") or k == "HOERWERK_TEXTAI_MASTER_KEY"]
    if leaked and sys.argv[1] != "test":
        sys.exit(f"Fehler: Schlüssel als Umgebungsvariable bei {name}: {leaked}")
    for m in mounts:
        if not m.get("read_only"):
            sys.exit(f"Fehler: Schlüsselverzeichnis bei {name} nicht schreibgeschützt")
for name in allowed:
    svc = d["services"][name]
    if not any(str(v.get("target", "")) == "/run/secrets/hoerwerk" for v in svc.get("volumes") or []):
        sys.exit(f"Fehler: Schlüsselverzeichnis fehlt bei {name}")
' "$1"
}
echo "• Text-KI-Schlüssel nur in api und worker (schreibgeschützt, nicht als Umgebungsvariable)"
# Einstellungen, die api (Einrichtung/Statusprüfung) und Worker gleich sehen müssen
check_shared_env() {
  python3 -c '
import json, sys
s = json.load(sys.stdin)["services"]
for key in ("HOERWERK_ASR_MODEL", "HOERWERK_LLM_MODEL", "HOERWERK_CPU_THREADS"):
    vals = {n: (v.get("environment") or {}).get(key) for n, v in s.items() if n in ("api", "worker", "worker-asr", "worker-tts")}
    if len(set(vals.values())) != 1 or None in vals.values():
        sys.exit(f"Fehler: {key} unterscheidet sich zwischen Diensten: {vals}")
'
}
COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --format json | check_textai prod
COMPOSE_PROFILES=ollama-intern docker compose --env-file "$tmp/test.env" -f compose.yaml config --format json | check_shared_env
COMPOSE_PROFILES='' docker compose --env-file "$tmp/test.env" -f compose.yaml -f deploy/compose.test.yaml config --format json \
  | check_textai test
for f in deploy/truenas/*.yaml; do
  echo "• TrueNAS: $f"
  grep -q "build:" "$f" && { echo "Fehler: build in $f" >&2; exit 1; }
  grep -qE "\./|\.\./" "$f" && { echo "Fehler: relativer Pfad in $f" >&2; exit 1; }
  sed -e 's#LAN-IP-ERSETZEN#192.0.2.1#' -e 's#OLLAMA-HOST-ERSETZEN#192.0.2.2#' "$f" > "$tmp/nas.yaml"
  docker compose -f "$tmp/nas.yaml" config --quiet
  n=$(docker compose -f "$tmp/nas.yaml" config --format json \
      | python3 -c "import json,sys; d=json.load(sys.stdin); print(sum(1 for v in d['services'].values() if v.get('ports')))")
  [ "$n" = "1" ] || { echo "Fehler: mehr als ein Dienst mit Ports in $f" >&2; exit 1; }
  docker compose -f "$tmp/nas.yaml" config --format json | check_textai prod
  docker compose -f "$tmp/nas.yaml" config --format json | check_shared_env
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
echo "• Varianten mit und ohne Ollama vorhanden"
for v in intern-ollama extern-ollama ohne-ollama; do
  [ -f "deploy/truenas/hoerwerk-$v.yaml" ] || { echo "Fehler: deploy/truenas/hoerwerk-$v.yaml fehlt" >&2; exit 1; }
done
grep -q 'HOERWERK_OLLAMA_URL: ""' deploy/truenas/hoerwerk-ohne-ollama.yaml \
  || { echo "Fehler: Variante ohne Ollama setzt eine Ollama-Adresse" >&2; exit 1; }
if grep -q "image: ollama/" deploy/truenas/hoerwerk-ohne-ollama.yaml; then
  echo "Fehler: Variante ohne Ollama enthält einen Ollama-Dienst" >&2; exit 1
fi
echo "• Interne Ollama ohne Cloud-Funktionen"
grep -q 'OLLAMA_NO_CLOUD: "1"' compose.yaml || { echo "Fehler: OLLAMA_NO_CLOUD fehlt in compose.yaml" >&2; exit 1; }
grep -q 'OLLAMA_NO_CLOUD: "1"' deploy/truenas/hoerwerk-intern-ollama.yaml \
  || { echo "Fehler: OLLAMA_NO_CLOUD fehlt in der TrueNAS-Vorlage" >&2; exit 1; }
echo "Alle Compose-Varianten gültig."
