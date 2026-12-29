# CLAUDE.md – Hinweise für Coding-Agenten

Hörwerk Studio: deutschsprachige Web-App (React + FastAPI), die aus eigenen Hörbüchern eine mehrstimmige
Fortsetzung entwickelt, vertont und exportiert – als Hörbuch oder als Hörspiel mit optionalem Soundstudio
(Geräusche, Atmosphäre, Musik; Schritt 6 von 7). Ziel: Docker Compose auf linux/amd64, TrueNAS SCALE,
nur CPU. Benutzeroberfläche, Fehlermeldungen und Dokumentation sind **Deutsch**.

## Harte Regeln

* **Öffentliches Repository.** Nur Code, Konfiguration mit Platzhaltern, Doku und selbst erzeugte,
  unbedenkliche Testdaten committen. Niemals: Hörbücher, Transkripte echter Nutzer, Stimmprofile,
  Modellgewichte, Zugangsdaten, `.env`, Datenbankdateien (`*.dump`, `dump.rdb`), Produktionslogs,
  Screenshots mit Nutzerdaten. `testdata/generated/`, `.dev-data*/` sind ignoriert – so lassen.
* Keine Telemetrie, keine externen Ressourcen im Frontend (Schriften lokal, kein CDN), keine Inhalte in
  Logs (nur Auftragsart, IDs, Fehlertyp).
* Keine veröffentlichten Ports außer `web`. Keine Host-Privilegien, Container als UID 568, `read_only`,
  `cap_drop: ALL`. Kein Docker-Socket, keine Agenten mit Shell-Zugriff im Produktionsstack.
* Die produktive Anwendung darf nie unbemerkt Testantworten liefern: Test-Engines nur bei
  `HOERWERK_TEST_MODE=true`, dann sichtbar in UI, Header und Export-Metadaten.
* Keine stille Engine-Ersetzung: Fehlt eine Engine/ein Modell, klar melden statt Ersatz zu nutzen.
* Einwilligung (Stimmen) und Rechtebestätigung (Quellen) sind serverseitig erzwungen – nicht aufweichen.
* Modelle werden nie beim Build oder Sitzungsstart geladen, nur über die Einrichtung (Aufträge).
* Soundstudio: Online-Geräuschsuche (Freesound, Openverse) nur nach Einrichtung und Freigabe, nur
  Suchbegriffe übertragen, Downloads nur über `sound/net.py` (SSRF-/Rebinding-/Größenschutz). NC-Lizenzen
  nie automatisch in kommerziellen Projekten, unbekannte Lizenzen nie ungeprüft. Tests nur gegen
  `scripts/fake_sound_providers.py` (`HOERWERK_SOUND_TEST_BASE`, nur im Testmodus).
* Zusätzliche Audioressourcen sind keine Quellen: nie an ASR, Sprecheranalyse, Text-KI, TTS oder Online-Dienste.
  Originale unverändert lassen, Einspielungen ohne Klangbearbeitung und nur sequenziell, unabhängig vom
  Soundstudio. Platzierungen nur über `inserts/placement.py`; veraltete Ziele melden, nie verschieben.
* Sprecher: nie automatisch zusammenführen, nie eine Höchstzahl erzwingen. Änderungen an Zuordnungen nur über
  `services/identities.py` (hält Entscheidungen, Stimmproben und Rückgängig zusammen). Schwellen in `PROFILES`
  nur nach Messung ändern (`docs/speaker-recognition-v2.md`).
* Rollen mit Hörprobe bekommen neue Stimmen nur daraus (`services/voice_basis.py`); „Nur vorhandene Rollen
  verwenden“ gilt auf jedem Textweg über `services/role_policy.py` (`docs/quellen-stimmen-rollen.md`).
* Text-KI: Standard bleibt „Nur lokal“. Externe Übertragung nur nach serverseitiger Prüfung von
  Betriebsart, Datenumfang und Freigabe (an den Plan gebunden). API-Schlüssel nie an den Browser, in
  Logs, SSE, Auftragsparameter, Celery-Nachrichten oder Fehlertexte; Secrets nur in `api`/`worker`.
  Tests nie gegen echte Anbieter (Test-Transporte bzw. `HOERWERK_TEXTAI_TEST_CLOUD_BASE` im Testmodus).

## Struktur

```
backend/hoerwerk/
  api/          FastAPI-Router (routes_*.py), deps.py (Auth, CSRF, DB), app.py (create_app)
  engines/      asr_whisper, diarize_sherpa, llm_ollama, tts_qwen, tts_piper, testing (Test-Adapter), catalog
  textai/       Text-KI: adapters/ (OpenAI, Anthropic, Gemini, kompatibel), netguard, secrets, store
                (Auflösung), plan/privacy (Freigabe), runtime, costs, livecheck (manuelle Live-Prüfung)
  services/     Fachlogik je Schritt (transcript, speakers, voices, script, writing, production); Sprecher:
                acoustics (Gruppieren, Schwellen je Modell), identities (Personen, Entscheidungen, Rückgängig),
                source_context (Quellenart), voice_basis (Hörprobe → Stimme), role_policy (erlaubte Rollen);
                review (Prüfliste), role_evidence/roles (Rollenvorschläge), isolation (Dialogspur);
                manueller Editor: speaker_editor (atomare Zuordnung/Teilung), assignments (Modus, Revision,
                Abschlussprüfung), editor_history (Rückgängig)
  evaluation/   Messwerkzeug der Sprechererkennung (speaker-eval, speaker-export), DER/RTTM, früheres Verfahren
  sound/        Soundstudio: providers/ (lokal, Freesound, Openverse), net (sichere Downloads), licenses,
                search (Bewertung/Ausweichen), design (KI-Aufgabe sound_design), plans, mix, credits, secrets
  inserts/      Zusätzliche Audioressourcen (Intro, Trenner, Outro …): library (Dateien, Rechte), placement
                (Auflöser Projekt → Skript → Produktion, eingefrorener Stand), assembly (samplegenaue Montage)
  worker/       celery_app.py (Queues, Heartbeat), tasks.py, sound_tasks.py, insert_tasks.py (Auftrags-Handler)
  jobs.py       Auftragsmodell, Dispatch, Schwerlast-Semaphor, Watchdog
  migrations/   Alembic (eine Revision je Schemaänderung; `alembic check` muss leer sein)
  acceptance.py Echtmodell-Abnahmetest (`python -m hoerwerk acceptance`)
backend/tests/  unit/, integration/ (braucht PostgreSQL + Redis), e2e/api_flow.py (gegen laufenden Stack)
frontend/src/   api/ (Client, Typen; sound.ts), features/ (Schritte; steps/sound = Soundstudio,
                steps/resources = Platzierung der Audioressourcen,
                steps/speakers/editor = manueller Sprecher-Editor), components/,
                hooks/ (SSE, Uploads)
frontend/e2e/   Playwright (Desktop + Mobil, workflow.soundstudio.desktop, workflow.zressourcen.desktop, editor.*), gegen laufenden Stack im Testmodus
deploy/         web.Dockerfile, nginx-Template, compose.test.yaml, compose.offline.yaml, truenas/*.yaml (generiert!)
scripts/        make_test_audio.py, fake_ollama.py, fake_sound_providers.py, dev-local.sh, validate_compose.sh,
                gen_truenas.py, init-env.sh, backup.sh, restore.sh
```

## Befehle

```sh
# Backend
cd backend && uv sync --extra asr            # tts-Extra braucht den PyTorch-CPU-Index
uv run ruff check . ../scripts && uv run ruff format --check . ../scripts
uv run mypy hoerwerk
HOERWERK_TEST_DATABASE_URL=postgresql+psycopg://…/hoerwerk_test uv run pytest -q
uv run alembic revision --autogenerate -m "…"   # nach Modelländerungen, dann prüfen

# Frontend
cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build

# Stack ohne Docker im Testmodus (fake Ollama, Test-Engines)
scripts/dev-local.sh
# Testaudio (espeak-ng + ffmpeg)
python3 scripts/make_test_audio.py testdata/generated
# API-Gesamtablauf gegen laufenden Stack
cd backend && E2E_BASE_URL=http://127.0.0.1:8000 E2E_PASSWORD=… E2E_AUDIO_DIR=../testdata/generated \
  uv run python tests/e2e/api_flow.py

# Oberflächentests gegen laufenden Stack (lokal: dev-local.sh + `npx vite preview`)
cd frontend && E2E_PASSWORD=… E2E_AUDIO_DIR=../testdata/generated npx playwright test --trace off

# Compose / TrueNAS
scripts/validate_compose.sh                    # alle Varianten + TrueNAS-YAML
python3 scripts/gen_truenas.py                 # TrueNAS-YAML neu erzeugen (nie von Hand ändern)
```

## Konventionen

* Python 3.12, Ruff (Zeilenlänge 110), Mypy (`check_untyped_defs`) für `hoerwerk`. Fehler für Nutzer als
  `UserFacingError(message, hint)` → JSON `{message, hint}`.
* Abhängigkeiten nur über `uv add` / `npm install` mit Lockfile; Versionen fest.
* Lange Arbeit immer als Auftrag (`jobs.create_job`) mit Fortschritt, Checkpoints und idempotenter
  Wiederaufnahme; schwere Aufträge über den Semaphor (nur einer gleichzeitig).
* Dateien nur über `storage` (IDs → Pfade, `atomic_path`, `resolve` gegen Ausbrüche).
* Neue Endpunkte: Auth über `AuthDep`, schreibende Methoden prüfen CSRF automatisch.
* Medienrouten: Wiedergabe mit HTTP-Range; `?download=1` liefert einen Anhang mit serverseitig gebildetem
  Dateinamen. Nie Inhalte (Skript- oder Transkripttext) in URLs – sie landeten sonst in Zugriffslogs.
* UI: zugängliche Komponenten (Radix), Tastaturbedienung, sichtbarer Fokus, deutsche Texte,
  verständliche Fehler mit nächstem Schritt.

## CI

`.github/workflows/ci.yml`: check → build-test (Images, Test-Stack, API-Ablauf, Playwright) → publish
(nur Standardzweig/Tags `v*`, GHCR). `acceptance-realmodels.yml` nur manuell. Stand und offene Punkte:
`docs/status.md` aktuell halten.
