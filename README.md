# Hörwerk Studio

Hörwerk Studio ist eine deutschsprachige Webanwendung, die aus einem oder mehreren eigenen Hörbüchern
oder Hörspielen eine neue, mehrstimmige **Fortsetzung** entwickelt, vertont und exportiert.
Sie läuft auf dem eigenen Server, nur auf der CPU und ohne Telemetrie, zum Beispiel auf einem NAS mit
TrueNAS SCALE. Nach der Installation arbeitet sie **nur lokal** – ohne Cloud-Konto. Für die Textaufgaben
(Rollennamen, Kapitelnotizen, Serienbibel, Handlungsplan, Szenen) kann sie optional **hybrid** oder
**extern** einen Text-KI-Anbieter nutzen (OpenAI, Anthropic, Google Gemini oder einen
OpenAI-kompatiblen Server) – erst nach ausdrücklicher Einrichtung und Freigabe vor der ersten
Übertragung. Audio (Transkription, Sprecher, Stimmen, Synthese, Export) bleibt immer lokal.
Siehe [docs/text-ki.md](docs/text-ki.md).

Projekte sind **Hörbücher** (wie bisher) oder **Hörspiele**: Für Hörspiele plant ein optionales
**Soundstudio** Geräusche, Atmosphäre und Musik, sucht passende Dateien in der eigenen Bibliothek und –
nur nach Einrichtung und Freigabe – bei Freesound und Openverse, prüft Lizenzen und mischt alles in die
Produktion. Übertragen werden dabei nur Geräuschsuchbegriffe. Siehe [docs/soundstudio.md](docs/soundstudio.md).

> **Rechte und Einwilligung:** Verwenden Sie nur Aufnahmen, an denen Sie die Rechte haben, und bilden Sie
> reale Stimmen nur mit Einwilligung der betroffenen Personen nach. Die Anwendung fragt beides
> ausdrücklich ab, protokolliert es und kennzeichnet alle Exporte als synthetische Sprache.

## Die sieben Schritte

1. **Quellen** – Hörbücher hochladen (fortsetzbar, auch sehr große Dateien), Analyse mit
   FFmpeg, Kapitel, Wellenform, Duplikaterkennung, Speicherplatzanzeige, Rechtebestätigung
   (M4B, M4A, MP3, WAV, FLAC, OGG; kopiergeschützte Dateien werden erkannt und abgelehnt).
   Auswahl, ob die Dateien eigene Hörbücher oder Kapitel desselben Hörbuchs sind.
   Im zweiten Reiter optional fertige **Audioressourcen** (Intro, Titelmusik, Trenner, Outro), die unverändert
   ins Hörbuch eingefügt werden – ohne Auswertung und unabhängig vom Soundstudio
   ([docs/audioressourcen.md](docs/audioressourcen.md)).
2. **Transkript** – Transkription (faster-whisper, Deutsch, Wortzeitstempel), Wort-für-Wort-Mitlesen,
   unsichere Wörter markiert, Korrigieren, Teilen, Zusammenführen, Rückgängig, Suche, Export als TXT/SRT/JSON,
   Freigabe.
3. **Sprecher & Hörproben** – von Hand auf einer Zeitleiste zuordnen, wer wann in welcher Rolle spricht
   ([Anleitung](docs/manuelle-sprecherzuordnung.md)), oder automatische Sprechertrennung (sherpa-onnx) in drei Genauigkeitsstufen, Prüfliste
   mit den wirksamsten Entscheidungen zuerst, A/B-Vergleich, Aufteilen, Zeitleiste, Personen über alle Folgen,
   Rückgängig; Rollennamen mit geprüften Belegstellen (Text-KI), ausgewählte Hörproben
   ([Details und Messwerte](docs/speaker-recognition-v2.md)).
4. **Stimmstudio** – Stimmen aus Hörproben (nur mit Einwilligung, Widerruf jederzeit; verbindlich für Rollen mit
   Hörprobe, [docs/quellen-stimmen-rollen.md](docs/quellen-stimmen-rollen.md)), sonst neue Stimmen aus
   einer Beschreibung (Qwen3-TTS VoiceDesign) oder leichte Standardstimmen (Piper); Testsätze, Versionen,
   Vergleich. Die verwendete Engine ist immer sichtbar; es wird nie still ersetzt. Der
   **Besetzungsabgleich** findet Figuren aus Serienbibel und Handlungsplan ohne Rolle oder Stimme, erzeugt
   aus ihren Beschreibungen Stimmvorgaben und entwirft daraus Stimmvarianten
   ([docs/besetzung.md](docs/besetzung.md)).
5. **Skript** – Serienbibel, Handlungsplan und Szenen mit der Text-KI (lokal mit Ollama oder je Aufgabe
   über einen externen Anbieter; JSON-Schemata, Validierung) oder per manuellem Skriptimport,
   blockweiser Editor mit Rollen, Regie, Pausen, Musik und Geräuschen, Versionen, Vergleich,
   Laufzeitschätzung und **Freigabe** als Voraussetzung für die Produktion. Auf Wunsch „Nur vorhandene Rollen
   verwenden“: Die Text-KI erfindet dann keine zusätzlichen Figuren.
6. **Soundstudio** (optional, für Hörspiele) – „Hörspiel automatisch vertonen“: KI-Planung von Geräuschen,
   Atmosphäre und Musik an Skriptblöcken, Suche (lokal → Freesound → Openverse), Lizenzprüfung,
   Geräuschregie, Mehrspur-Zeitleiste mit Szenenvorschau und Freigabe; Credits nur für verwendete Dateien.
7. **Produktion** – Probesynthese mit gemessener Laufzeitschätzung, Vorschau, Synthese mit Satz-Cache,
   Qualitätsprüfung (Pegel, Übersteuerung, Stille, Länge), Satzkorrektur mit Varianten, Mischung,
   Mastering und Export als **M4B mit Kapitelmarken, MP3 (gesamt und je Kapitel) und WAV-Master** mit
   Metadaten-Hinweis auf synthetische Sprache.

Jede erzeugte Hörprobe (Sprecherauszug, Stimmvariante, Testsatz, Blockvorschau, Satzaufnahme, Vorschau,
Export) lässt sich über den Player am unteren Rand auch **herunterladen**.

Aufträge laufen im Hintergrund mit Fortschritt (Schritt, Kapitel, Einheiten), lassen sich pausieren und
abbrechen, setzen nach einem Neustart an Checkpoints fort und sind gegen Doppelstart geschützt. Es läuft
immer nur ein rechenintensiver Auftrag gleichzeitig.

## Schnellstart

### TrueNAS SCALE (fertige Images)

Siehe **[docs/truenas.md](docs/truenas.md)** – Datasets anlegen, eine der YAML-Dateien aus
[`deploy/truenas/`](deploy/truenas/) anpassen (Ollama intern, Ollama extern oder ganz ohne Ollama) und per
*Install via YAML* installieren.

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
* **Ganz ohne Ollama**: `COMPOSE_PROFILES=` (leer) und `HOERWERK_OLLAMA_URL=` (leer) – Text-KI dann nur
  über einen externen Anbieter (Einrichtung → KI-Anbieter) oder Skript manuell importieren.
* **Externe Text-KI (optional)**: API-Schlüssel als Datei in `secrets/textai/` (nie in `.env`), siehe
  [docs/text-ki.md](docs/text-ki.md). „Nur lokal“ zusätzlich per Netzwerk absichern:
  `docker compose -f compose.yaml -f deploy/compose.offline.yaml up -d`.
* Fertige Images statt lokalem Build: `HOERWERK_REGISTRY=ghcr.io/macnite`, `HOERWERK_TAG=latest`,
  dann `docker compose pull && docker compose up -d`.

## Dokumentation

| Thema | Datei |
|---|---|
| Installation auf TrueNAS SCALE, Updates, Rollback, Diagnose | [docs/truenas.md](docs/truenas.md) |
| Text-KI lokal, hybrid oder extern: Anbieter, Schlüssel, Freigaben, Kosten | [docs/text-ki.md](docs/text-ki.md) |
| Hörspiel-Soundstudio: Geräusche, Freesound, Openverse, Lizenzen, Mischung | [docs/soundstudio.md](docs/soundstudio.md) |
| Intro, Titelmusik, Trenner, Outro: fertige Audiodateien unverändert einfügen | [docs/audioressourcen.md](docs/audioressourcen.md) |
| Benutzer, Rollen, private und geteilte Projekte | [docs/benutzer.md](docs/benutzer.md) |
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
Test-Adapter. Zusätzlich darf dann `HOERWERK_TEXTAI_TEST_CLOUD_BASE` Cloud-Anbieter auf einen lokalen
Test-Server umleiten (die Oberfläche zeigt das Umleitungsziel an); im Produktivbetrieb wirkt die
Variable nicht. Er ist nur für Tests gedacht und überall sichtbar: Banner in der Oberfläche, Header
`X-Hoerwerk-Test-Mode`, Hinweis „TESTMODUS“ in allen Export-Metadaten.

## CI und Images

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) prüft jeden Push:

1. **Prüfen** – Ruff, Mypy, Pytest (Unit, Integration, Gesamtablauf), Migrationen auf frischer DB,
   ESLint, TypeScript, Vitest, Produktions-Build, Compose-Varianten, shellcheck.
2. **Bauen + Testen** – alle vier Images (linux/amd64, Buildx mit Cache), isolierter Test-Stack aus genau
   diesen Images, Healthchecks, Upload, Range, SSE, Export mit echtem FFmpeg, Worker-Neustart,
   Playwright-Tests aller sechs Schritte und der Text-KI-Anbieter (gegen einen lokalen Test-Server, nie
   gegen echte Anbieter) auf Desktop und Mobil.
3. **Veröffentlichen** – nur auf dem Standardzweig und für Tags `v*`, nach grünen Prüfungen, nach
   `ghcr.io/macnite/audio-story-extension-{web,api,worker-asr,worker-tts}` mit den Tags `sha-<commit>`,
   `latest` (Standardzweig) und der Versionsnummer (Release).

## Lizenz

Noch keine Lizenz festgelegt (siehe [docs/modelle-und-lizenzen.md](docs/modelle-und-lizenzen.md) zu den
Lizenzen der verwendeten Modelle und Pakete).
