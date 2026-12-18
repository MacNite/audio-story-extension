#!/usr/bin/env python3
"""Erzeugt die TrueNAS-SCALE-YAML-Dateien (Apps → Discover Apps → ⋮ → Install via YAML).

Alle Varianten verwenden ausschließlich fertige Images aus der GitHub Container Registry –
kein Git-Checkout, keine lokalen Dockerfiles, keine relativen Pfade.

  python3 scripts/gen_truenas.py                 # Tag "latest"
  python3 scripts/gen_truenas.py --tag sha-abc1234   # auf einen bestimmten Build festlegen

Die CI prüft, dass die eingecheckten Dateien zum Generator passen.
"""

from __future__ import annotations

import argparse
from pathlib import Path

REGISTRY = "ghcr.io/macnite/audio-story-extension"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "deploy" / "truenas"

HEADER = """\
# Hörwerk Studio – TrueNAS SCALE ({variant})
# Erzeugt von scripts/gen_truenas.py – Änderungen bitte dort vornehmen.
# Anleitung: docs/truenas.md
#
# VOR DER INSTALLATION ERSETZEN (Suchen nach „ERSETZEN“ bzw. „BITTE_AENDERN“):
#   /mnt/DEIN_POOL/hoerwerk   Pfad des Datasets (Pool-Name)            – mehrfach
#   LAN-IP-ERSETZEN           LAN-Adresse des NAS, z. B. 192.168.1.10   – 1×
#   BITTE_AENDERN_…           Geheimnisse (openssl rand -hex 32)        – 3×
{extra_header}#
# Text-KI: Standard nach Installation/Update ist „Nur lokal“. Externe Anbieter (OpenAI, Anthropic,
# Gemini, OpenAI-kompatibel) werden erst in der Weboberfläche aktiviert (Einrichtung → KI-Anbieter).
# Optionale API-Schlüssel als Dateien in /mnt/DEIN_POOL/hoerwerk/secrets (Eigentümer 568, Rechte 0400);
# das Verzeichnis wird schreibgeschützt NUR in api und worker eingebunden. Nie Schlüssel in diese YAML.
# Anleitung: docs/text-ki.md
#
# Soundstudio (Hörspiele): Standard ist „Nur lokal“ (eigene Geräuschbibliothek, keine Online-Suche).
# Freesound/Openverse erst in der Einrichtung freischalten; Schlüssel dort verschlüsselt speichern oder
# als Datei hoerwerk_sound_key_freesound im selben secrets-Ordner. Anleitung: docs/soundstudio.md
#
# Nur die Weboberfläche ist erreichbar (Port 8080 auf der LAN-Adresse, mit Anmeldung).
# Datenbank, Valkey/Redis, API und Ollama haben keine veröffentlichten Ports.
# Ohne Internetzugang für api/worker (Netzwerkregel) bleibt die Text-KI sicher lokal: docs/text-ki.md.
# Alle Container laufen als Benutzer „apps“ (568:568); die Datasets müssen diesem Benutzer gehören.
# Image-Tag aller Dienste: {tag}
"""

BODY = """\
name: hoerwerk

x-db-password: &db-password "BITTE_AENDERN_DATENBANKPASSWORT"

x-env: &env
  HOERWERK_SECRET_KEY: "BITTE_AENDERN_SCHLUESSEL_MIN_32_ZEICHEN"
  HOERWERK_DATABASE_URL: "postgresql+psycopg://hoerwerk@postgres:5432/hoerwerk"
  HOERWERK_DATABASE_PASSWORD: *db-password
  HOERWERK_REDIS_URL: "redis://redis:6379/0"
  HOERWERK_OLLAMA_URL: "{ollama_url}"
  HOERWERK_LLM_MODEL: "qwen3:4b"
  HOERWERK_CPU_THREADS: "4"
  # Whisper-Größe: gilt für api (Einrichtung) und worker-asr gemeinsam
  HOERWERK_ASR_MODEL: "small"
  HOERWERK_MAX_HEAVY_JOBS: "1"
  # Haltezeiten (wenig RAM: "0" bzw. "60", siehe docs/truenas.md)
  HOERWERK_LLM_KEEP_ALIVE: "10m"
  HOERWERK_MODEL_IDLE_UNLOAD_SECONDS: "600"
  HOERWERK_TEST_MODE: "false"
  HOERWERK_LOG_LEVEL: "INFO"
  HOME: /tmp
  NUMBA_CACHE_DIR: /tmp/numba
  MPLCONFIGDIR: /tmp/matplotlib

# Nur api und worker: Text-KI-Freigabeliste und Schlüsseldateien (nie an ASR, TTS, Datenbank, Web)
x-textai-env: &textai-env
  # Eigene Server als genaue host:port=lokal|extern, kommagetrennt, z. B. "192.168.1.30:8000=lokal"
  HOERWERK_TEXTAI_ALLOWED_TARGETS: ""
  HOERWERK_TEXTAI_SECRETS_DIR: /run/secrets/hoerwerk
  HOERWERK_TEXTAI_MASTER_KEY_FILE: /run/secrets/hoerwerk/hoerwerk_textai_master_key
  HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS_FILE: /run/secrets/hoerwerk/hoerwerk_textai_master_key_previous

# Nur api und worker: Soundstudio (Freesound, Openverse). "true" sperrt jede Online-Geräuschsuche.
x-sound-env: &sound-env
  HOERWERK_SOUND_OFFLINE: "false"
  # Zusätzliche Download-Hosts für Audiodateien, kommagetrennt (".beispiel.org" = mit Subdomains)
  HOERWERK_SOUND_DOWNLOAD_HOSTS: ""
  # Grenze der Geräuschbibliothek in Bytes (Standard 20 GiB)
  HOERWERK_SOUND_LIBRARY_MAX_BYTES: "21474836480"

x-hardening: &hardening
  user: "568:568"
  read_only: true
  cap_drop: [ALL]
  security_opt: ["no-new-privileges:true"]
  init: true
  restart: unless-stopped
  tmpfs:
    - /tmp:size=2g,mode=1777

x-volumes: &volumes
  - type: bind
    source: /mnt/DEIN_POOL/hoerwerk/media
    target: /data
  - type: bind
    source: /mnt/DEIN_POOL/hoerwerk/models
    target: /models

x-textai-volumes: &textai-volumes
  - type: bind
    source: /mnt/DEIN_POOL/hoerwerk/media
    target: /data
  - type: bind
    source: /mnt/DEIN_POOL/hoerwerk/models
    target: /models
  # Optionale Text-KI-Schlüsseldateien, schreibgeschützt (leer = nur lokal, harmlos)
  - type: bind
    source: /mnt/DEIN_POOL/hoerwerk/secrets
    target: /run/secrets/hoerwerk
    read_only: true
    bind:
      create_host_path: true

x-depends: &depends
  postgres:
    condition: service_healthy
  redis:
    condition: service_healthy

services:
  web:
    image: {registry}-web:{tag}
    <<: *hardening
    tmpfs:
      - /tmp:size=64m,mode=1777
    ports:
      - "LAN-IP-ERSETZEN:8080:8080"
    depends_on:
      api:
        condition: service_healthy
    networks: [internal, edge]

  api:
    image: {registry}-api:{tag}
    <<: *hardening
    environment:
      <<: [*env, *textai-env, *sound-env]
      HOERWERK_ROLE: api
      HOERWERK_ADMIN_USER: admin
      HOERWERK_ADMIN_PASSWORD: "BITTE_AENDERN_ADMINPASSWORT"
      HOERWERK_COOKIE_SECURE: "false"
      # Nur bei Reverse-Proxy, der den Host umschreibt: z. B. "https://hoerwerk.example.org"
      HOERWERK_TRUSTED_ORIGINS: ""
    volumes: *textai-volumes
    depends_on: *depends
    networks: [internal, egress]
    deploy:
      resources:
        limits: {{cpus: "2", memory: 1g}}

  worker:
    image: {registry}-api:{tag}
    <<: *hardening
    command: ["python", "-m", "hoerwerk", "worker"]
    environment:
      <<: [*env, *textai-env, *sound-env]
      HOERWERK_ROLE: worker
    volumes: *textai-volumes
    depends_on:
      <<: *depends
      api:
        condition: service_healthy
    networks: [internal, egress]
    deploy:
      resources:
        limits: {{cpus: "4", memory: 2g}}

  worker-asr:
    image: {registry}-worker-asr:{tag}
    <<: *hardening
    environment:
      <<: *env
      HOERWERK_ROLE: worker-asr
    volumes: *volumes
    depends_on:
      <<: *depends
      api:
        condition: service_healthy
    networks: [internal, egress]
    deploy:
      resources:
        limits: {{cpus: "4", memory: 6g}}

  worker-tts:
    image: {registry}-worker-tts:{tag}
    <<: *hardening
    environment:
      <<: *env
      HOERWERK_ROLE: worker-tts
    volumes: *volumes
    depends_on:
      <<: *depends
      api:
        condition: service_healthy
    networks: [internal, egress]
    deploy:
      resources:
        limits: {{cpus: "4", memory: 12g}}

  postgres:
    image: postgres:17-bookworm
    <<: *hardening
    tmpfs:
      - /tmp:size=256m,mode=1777
      - /var/run/postgresql:size=16m,mode=1777
    environment:
      POSTGRES_USER: hoerwerk
      POSTGRES_DB: hoerwerk
      POSTGRES_PASSWORD: *db-password
      PGDATA: /var/lib/postgresql/data/pgdata
    volumes:
      - type: bind
        source: /mnt/DEIN_POOL/hoerwerk/postgres
        target: /var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U hoerwerk -d hoerwerk"]
      interval: 10s
      timeout: 5s
      retries: 10
    networks: [internal]
    deploy:
      resources:
        limits: {{cpus: "1", memory: 1g}}

  redis:
    image: valkey/valkey:9.2-alpine
    <<: *hardening
    command: ["valkey-server", "--appendonly", "yes", "--dir", "/data", "--save", "", "--maxmemory", "256mb", "--maxmemory-policy", "noeviction"]
    volumes:
      - type: bind
        source: /mnt/DEIN_POOL/hoerwerk/redis
        target: /data
    healthcheck:
      test: ["CMD", "valkey-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 10
    networks: [internal]
    deploy:
      resources:
        limits: {{cpus: "1", memory: 384m}}
{ollama_service}
networks:
  internal:
    internal: true
  edge: {{}}
  egress: {{}}
"""

OLLAMA_SERVICE = """
  ollama:
    image: ollama/ollama:0.40.23
    <<: *hardening
    environment:
      HOME: /ollama
      OLLAMA_MODELS: /ollama/models
      OLLAMA_HOST: 0.0.0.0:11434
      OLLAMA_NUM_PARALLEL: "1"
      OLLAMA_MAX_LOADED_MODELS: "1"
      OLLAMA_KEEP_ALIVE: 10m
      # Keine Ollama-Cloud-Modelle/-Funktionen: diese Instanz verarbeitet nur lokal
      OLLAMA_NO_CLOUD: "1"
    volumes:
      - type: bind
        source: /mnt/DEIN_POOL/hoerwerk/ollama
        target: /ollama
    healthcheck:
      test: ["CMD", "ollama", "list"]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 20s
    networks: [internal, egress]
    deploy:
      resources:
        limits: {cpus: "4", memory: 10g}
"""

VARIANTS = {
    "hoerwerk-intern-ollama.yaml": {
        "variant": "mit interner Ollama-Instanz",
        "ollama_url": "http://ollama:11434",
        "ollama_service": OLLAMA_SERVICE,
        "extra_header": "#   Zusätzliches Dataset: /mnt/DEIN_POOL/hoerwerk/ollama (Sprachmodell-Cache)\n",
    },
    "hoerwerk-extern-ollama.yaml": {
        "variant": "mit externer Ollama-Instanz im LAN",
        "ollama_url": "http://OLLAMA-HOST-ERSETZEN:11434",
        "ollama_service": "",
        "extra_header": "#   OLLAMA-HOST-ERSETZEN      Adresse der vorhandenen Ollama-Instanz    – 1×\n",
    },
    "hoerwerk-ohne-ollama.yaml": {
        "variant": "ohne Ollama – Text-KI nur extern oder manueller Skriptimport",
        "ollama_url": "",
        "ollama_service": "",
        "extra_header": "#   Kein Ollama-Dienst: Text-KI-Aufgaben laufen nur über externe Anbieter (Einrichtung → KI-Anbieter)\n"
        "#   oder entfallen (Skript manuell importieren). Audio bleibt immer auf dem NAS.\n",
    },
}


def render(name: str, tag: str) -> str:
    v = VARIANTS[name]
    head = HEADER.format(variant=v["variant"], extra_header=v["extra_header"], tag=tag)
    body = BODY.format(
        registry=REGISTRY, tag=tag, ollama_url=v["ollama_url"], ollama_service=v["ollama_service"]
    )
    return head + "\n" + body


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="latest")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name in VARIANTS:
        (args.out / name).write_text(render(name, args.tag), encoding="utf-8")
        print(args.out / name)


if __name__ == "__main__":
    main()
