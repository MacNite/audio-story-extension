#!/usr/bin/env bash
# Startet Hörwerk lokal OHNE Docker im TESTMODUS (deterministische Test-Engines + Test-Ollama).
# Voraussetzungen: laufendes PostgreSQL und Redis, backend/.venv (uv sync --extra asr), ffmpeg.
# Nutzung:  source .env.dev  &&  scripts/dev-local.sh      (Beenden mit Strg+C)
set -euo pipefail
cd "$(dirname "$0")/.."
: "${HOERWERK_DATABASE_URL:?HOERWERK_DATABASE_URL setzen}"
: "${HOERWERK_REDIS_URL:=redis://localhost:6379/0}"
: "${HOERWERK_SECRET_KEY:?HOERWERK_SECRET_KEY setzen (min. 32 Zeichen)}"
: "${HOERWERK_ADMIN_PASSWORD:?HOERWERK_ADMIN_PASSWORD setzen}"
export HOERWERK_REDIS_URL HOERWERK_TEST_MODE=true
export HOERWERK_DATA_DIR="${HOERWERK_DATA_DIR:-$PWD/.dev-data/data}"
export HOERWERK_MODELS_DIR="${HOERWERK_MODELS_DIR:-$PWD/.dev-data/models}"
export HOERWERK_OLLAMA_URL="${HOERWERK_OLLAMA_URL:-http://127.0.0.1:${FAKE_OLLAMA_PORT:-11435}}"
export HOERWERK_JOB_STALE_SECONDS="${HOERWERK_JOB_STALE_SECONDS:-60}"
# Text-KI-Anbieter im Testmodus: Cloud-Formate gehen an den Test-Server, Testschlüssel als Server-Slot
export HOERWERK_TEXTAI_TEST_CLOUD_BASE="${HOERWERK_TEXTAI_TEST_CLOUD_BASE-$HOERWERK_OLLAMA_URL}"
export HOERWERK_TEXTAI_SECRETS_DIR="${HOERWERK_TEXTAI_SECRETS_DIR:-$PWD/.dev-data/secrets}"
export HOERWERK_TEXTAI_MASTER_KEY_FILE="${HOERWERK_TEXTAI_MASTER_KEY_FILE:-$HOERWERK_TEXTAI_SECRETS_DIR/hoerwerk_textai_master_key}"
export HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS_FILE="${HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS_FILE:-$HOERWERK_TEXTAI_SECRETS_DIR/hoerwerk_textai_master_key_previous}"
export HOERWERK_TEXTAI_KEY_TESTCLOUD="${HOERWERK_E2E_CLOUD_KEY:-nur-testwert-fuer-den-fake-server}"
export FAKE_CLOUD_KEY="$HOERWERK_TEXTAI_KEY_TESTCLOUD"
# Soundstudio im Testmodus: Freesound/Openverse gehen an den lokalen Ersatzserver, Testschlüssel als Slot
export HOERWERK_SOUND_TEST_BASE="${HOERWERK_SOUND_TEST_BASE-http://127.0.0.1:${FAKE_SOUND_PORT:-8099}}"
export HOERWERK_SOUND_KEY_FREESOUND="${HOERWERK_SOUND_KEY_FREESOUND:-test-freesound-key}"
export FAKE_FREESOUND_KEY="$HOERWERK_SOUND_KEY_FREESOUND"
mkdir -p "$HOERWERK_DATA_DIR" "$HOERWERK_MODELS_DIR" "$HOERWERK_TEXTAI_SECRETS_DIR"
PY=backend/.venv/bin/python
pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM
FAKE_OLLAMA_PORT="${FAKE_OLLAMA_PORT:-11435}" python3 scripts/fake_ollama.py & pids+=($!)
FAKE_SOUND_PORT="${FAKE_SOUND_PORT:-8099}" python3 scripts/fake_sound_providers.py & pids+=($!)
(cd backend && HOERWERK_ROLE=api HOERWERK_PORT="${HOERWERK_PORT:-8000}" HOERWERK_BIND=127.0.0.1 ../$PY -m hoerwerk serve) & pids+=($!)
sleep 3
for role in worker worker-asr worker-tts; do
  (cd backend && HOERWERK_ROLE=$role ../$PY -m hoerwerk worker) & pids+=($!)
done
echo "Hörwerk (Testmodus) läuft: API http://127.0.0.1:${HOERWERK_PORT:-8000}/api/openapi.json"
wait
