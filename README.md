# Hörwerk Studio

Hörwerk Studio ist eine deutschsprachige Webanwendung, die aus einem oder mehreren eigenen Hörbüchern
oder Hörspielen eine neue, mehrstimmige **Fortsetzung** entwickelt, vertont und exportiert.
Sie läuft vollständig auf dem eigenen Server, nur auf der CPU, ohne Cloud-Dienste und ohne Telemetrie,
zum Beispiel auf einem NAS mit TrueNAS SCALE.

> **Rechte und Einwilligung:** Verwenden Sie nur Aufnahmen, an denen Sie die Rechte haben, und bilden Sie
> reale Stimmen nur mit Einwilligung der betroffenen Personen nach. Die Anwendung fragt beides
> ausdrücklich ab, protokolliert es und kennzeichnet alle Exporte als synthetische Sprache.

## Die sechs Schritte

1. **Quellen** – Hörbücher hochladen (fortsetzbar, auch sehr große Dateien), Analyse mit
   FFmpeg, Kapitel, Wellenform, Duplikaterkennung, Speicherplatzanzeige, Rechtebestätigung
   (M4B, M4A, MP3, WAV, FLAC, OGG; kopiergeschützte Dateien werden erkannt und abgelehnt).
2. **Transkript** – Transkription (faster-whisper, Deutsch, Wortzeitstempel), Wort-für-Wort-Mitlesen,
   unsichere Wörter markiert, Korrigieren, Teilen, Zusammenführen, Rückgängig, Suche, Export als TXT/SRT/JSON,
   Freigabe.
3. **Sprecher & Hörproben** – automatische Sprechertrennung (sherpa-onnx), buchübergreifender
   Stimmabgleich, Zusammenführen/Aufteilen, Rollennamen mit Belegstellen (Ollama), ausgewählte Hörproben.
4. **Stimmstudio** – Stimmen aus Hörproben (nur mit Einwilligung, Widerruf jederzeit), neue Stimmen aus
   einer Beschreibung (Qwen3-TTS VoiceDesign) oder leichte Standardstimmen (Piper); Testsätze, Versionen,
   Vergleich. Die verwendete Engine ist immer sichtbar; es wird nie still ersetzt.
5. **Skript** – Serienbibel, Handlungsplan und Szenen mit Ollama (JSON-Schemata, Validierung),
   blockweiser Editor mit Rollen, Regie, Pausen, Musik und Geräuschen, Versionen, Vergleich,
   Laufzeitschätzung und **Freigabe** als Voraussetzung für die Produktion.
6. **Produktion** – Probesynthese mit gemessener Laufzeitschätzung, Vorschau, Synthese mit Satz-Cache,
   Qualitätsprüfung (Pegel, Übersteuerung, Stille, Länge), Satzkorrektur mit Varianten, Mischung,
   Mastering und Export als **M4B mit Kapitelmarken, MP3 (gesamt und je Kapitel) und WAV-Master** mit
   Metadaten-Hinweis auf synthetische Sprache.

Aufträge laufen im Hintergrund mit Fortschritt (Schritt, Kapitel, Einheiten), lassen sich pausieren und
abbrechen, setzen nach einem Neustart an Checkpoints fort und sind gegen Doppelstart geschützt. Es läuft
immer nur ein rechenintensiver Auftrag gleichzeitig.

## Schnellstart

### TrueNAS SCALE (fertige Images)

Siehe **[docs/truenas.md](docs/truenas.md)** – Datasets anlegen, eine der YAML-Dateien aus
[`deploy/truenas/`](deploy/truenas/) anpassen und per *Install via YAML* installieren.

### Lokal mit Docker Compose

Voraussetzungen: Docker mit Compose v2, linux/amd64, ca. 16 GB RAM für den vollen Funktionsumfang.

```sh
cp .env.example .env
scripts/init-env.sh             # erzeugt sichere Zufallswerte und zeigt das Admin-Passwort einmal an
docker compose up -d --build    # baut die vier Images lokal und startet
```

Danach `http://127.0.0.1:8080` öffnen, mit `admin` anmelden und in der **Einrichtung** die Modelle laden.
Standardmäßig ist die Oberfläche nur über Loopback erreichbar (`HOERWERK_HTTP_BIND`).

* **Ollama intern** (Standard): `COMPOSE_PROFILES=ollama-intern`, `HOERWERK_OLLAMA_URL=http://ollama:11434`.
* **Ollama extern**: `COMPOSE_PROFILES=` (leer) und `HOERWERK_OLLAMA_URL=http://<host>:11434`.
* Fertige Images statt lokalem Build: `HOERWERK_REGISTRY=ghcr.io/macnite`, `HOERWERK_TAG=latest`,
  dann `docker compose pull && docker compose up -d`.

## Dokumentation

| Thema | Datei |
|---|---|
| Installation auf TrueNAS SCALE, Updates, Rollback, Diagnose | [docs/truenas.md](docs/truenas.md) |
| Architektur, Aufträge, Datenhaltung, Sicherheit | [docs/architektur.md](docs/architektur.md) |
| Modelle, Quellen, Lizenzen | [docs/modelle-und-lizenzen.md](docs/modelle-und-lizenzen.md) |
| Abnahmetest mit echten Modellen (Laufzeit, Echtzeitfaktor, RAM) | [docs/abnahme.md](docs/abnahme.md) |
| Sicherung und Wiederherstellung | [docs/backup.md](docs/backup.md) |
| Optional: Codex CLI mit lokalem Ollama (Entwicklung) | [docs/codex-ollama.md](docs/codex-ollama.md) |
| Aktueller Stand, Testergebnisse, offene Punkte | [docs/status.md](docs/status.md) |
| Hinweise für Coding-Agenten | [CLAUDE.md](CLAUDE.md) |

Die API ist als OpenAPI-Schema unter `/api/openapi.json` dokumentiert (z. B. mit einem lokalen
OpenAPI-Viewer öffnen). Eine Swagger-Oberfläche ist bewusst nicht eingebaut, weil sie Skripte von einem
CDN nachladen würde.

## Entwicklung

```
backend/    FastAPI, SQLAlchemy, Alembic, Celery, Engines (Python 3.12, uv)
frontend/   React, TypeScript, Vite, Tailwind CSS (Node 22)
deploy/     Web-Dockerfile, nginx, Test-Compose, TrueNAS-YAML
scripts/    Hilfsskripte (Testaudio, Test-Ollama, Compose-Prüfung, Sicherung)
docs/       Dokumentation
```

Backend (PostgreSQL und Redis/Valkey lokal erforderlich):

```sh
cd backend
uv sync --extra asr
uv run ruff check . ../scripts && uv run ruff format --check . ../scripts && uv run mypy hoerwerk
HOERWERK_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/hoerwerk_test uv run pytest
```

Frontend:

```sh
cd frontend
npm ci
npm run lint && npm run typecheck && npm test && npm run build
```

Gesamter Stack im Testmodus ohne Docker: [`scripts/dev-local.sh`](scripts/dev-local.sh) (deterministische
Test-Engines, Test-Ollama). Synthetisches Testaudio: `python3 scripts/make_test_audio.py testdata/generated`
(benötigt `espeak-ng` und `ffmpeg`; erzeugt eigene Texte mit synthetischen Stimmen).

Oberflächentests (Playwright, Desktop + Pixel 7) gegen den laufenden Teststack – lokal mit
`scripts/dev-local.sh` und der Vorschau des Frontends (`npm run build && npx vite preview`, Port 4173):

```sh
cd frontend
npx playwright install chromium        # einmalig
E2E_PASSWORD=… E2E_AUDIO_DIR=../testdata/generated npx playwright test --trace off
```

`E2E_BASE_URL` (Standard `http://127.0.0.1:4173`) zeigt auf eine andere Adresse, z. B. den Compose-Teststack.
Bildschirmfotos landen in `frontend/test-results/screens/` (nur synthetische Testdaten, nicht committen).

### Testmodus

`HOERWERK_TEST_MODE=true` ersetzt Transkription, Sprechertrennung und Synthese durch deterministische
Test-Adapter. Er ist nur für Tests gedacht und überall sichtbar: Banner in der Oberfläche, Header
`X-Hoerwerk-Test-Mode`, Hinweis „TESTMODUS“ in allen Export-Metadaten.

## CI und Images

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) prüft jeden Push:

1. **Prüfen** – Ruff, Mypy, Pytest (Unit, Integration, Gesamtablauf), Migrationen auf frischer DB,
   ESLint, TypeScript, Vitest, Produktions-Build, Compose-Varianten, shellcheck.
2. **Bauen + Testen** – alle vier Images (linux/amd64, Buildx mit Cache), isolierter Test-Stack aus genau
   diesen Images, Healthchecks, Upload, Range, SSE, Export mit echtem FFmpeg, Worker-Neustart,
   Playwright-Tests aller sechs Schritte auf Desktop und Mobil.
3. **Veröffentlichen** – nur auf dem Standardzweig und für Tags `v*`, nach grünen Prüfungen, nach
   `ghcr.io/macnite/audio-story-extension-{web,api,worker-asr,worker-tts}` mit den Tags `sha-<commit>`,
   `latest` (Standardzweig) und der Versionsnummer (Release).

## Lizenz

Noch keine Lizenz festgelegt (siehe [docs/modelle-und-lizenzen.md](docs/modelle-und-lizenzen.md) zu den
Lizenzen der verwendeten Modelle und Pakete).
