# Architektur

```
 Browser ──HTTP──▶ web (nginx, statisches React-Build, Reverse-Proxy, einziger veröffentlichter Port)
                     │  /api/*  (Uploads und Medien ungepuffert, SSE ungepuffert, Range-Anfragen)
                     ▼
                   api (FastAPI) ──────────────┐
                     │  Aufträge anlegen        │ Status/Ereignisse
                     ▼                          ▼
             valkey (Redis-Protokoll)     postgres (Zustand, Auftragsstatus, Checkpoints)
               │ Celery-Queues  │ Ereignis-Stream │ Schwerlast-Semaphor
     ┌─────────┼────────────────┼──────────────┐
     ▼         ▼                ▼              ▼
  worker    worker-asr      worker-tts      ollama (intern, optional) oder externe Instanz
  default,  asr             tts
  llm
```

| Dienst | Image | Aufgabe |
|---|---|---|
| `web` | `audio-story-extension-web` | nginx (unprivilegiert), Sicherheits-Header, CSP, SPA-Fallback |
| `api` | `audio-story-extension-api` | REST-API (OpenAPI-Schema `/api/openapi.json`), Anmeldung, Uploads, Medien, SSE; führt beim Start Migrationen aus |
| `worker` | `audio-story-extension-api` | Analyse (FFmpeg/ffprobe), Ollama-Aufrufe (Rollen, Bibel, Skript) |
| `worker-asr` | `audio-story-extension-worker-asr` | Transkription (faster-whisper), Sprecheranalyse (sherpa-onnx), ASR-Modell-Downloads |
| `worker-tts` | `audio-story-extension-worker-tts` | Qwen3-TTS, Piper, Mischung, Mastering, Export, TTS-Modell-Downloads |
| `postgres` | `postgres:17-bookworm` | Datenbank, nur internes Netz |
| `redis` | `valkey/valkey:9.2-alpine` | Broker, Ereignis-Stream, Sperren; nur internes Netz |
| `ollama` | `ollama/ollama` | optional (Profil `ollama-intern`), kein veröffentlichter Port |

Die Abhängigkeiten für ASR/Diarisierung und TTS liegen in getrennten Images (`uv`-Extras `asr` und `tts`),
damit z. B. ein PyTorch-Update die Transkription nicht berührt. Alle Images basieren auf Ubuntu 24.04,
laufen als UID 568 mit schreibgeschütztem Root-Dateisystem, ohne Capabilities und ohne Telemetrie.

## Aufträge

* Jeder lange Vorgang ist ein **Auftrag** (`jobs`-Tabelle) mit ID, Art, Parametern, Status
  (`queued`, `waiting`, `running`, `paused`, `succeeded`, `failed`, `cancelled`), Fortschritt
  (Schritt, Kapitel, Einheiten, ETA nur wenn verlässlich), Versuchen und Heartbeat.
* **Doppelstart-Schutz:** eindeutiger Teilindex über (Art, Ziel) für aktive Aufträge.
* **Nur ein rechenintensiver Auftrag gleichzeitig** über alle Worker hinweg – inklusive Ollama-Aufrufen –
  über einen Redis-Semaphor mit Lease (`HOERWERK_MAX_HEAVY_JOBS=1`). Andere warten mit Status „wartet“.
* **Checkpoints:** Transkription je Abschnitt, Synthese je Satz (Cache-Schlüssel aus Text, Stimme,
  Engine, Parametern), Mischung je Kapitel. Nach Neustart oder Absturz setzt der Watchdog Aufträge mit
  veraltetem Heartbeat erneut in die Warteschlange (höchstens drei Versuche) und sie überspringen
  Fertiges.
* **Atomare Schreibvorgänge:** Dateien entstehen als Temporärdatei im Zielordner und werden erst bei
  Erfolg umbenannt; Pfade in der Datenbank sind relativ zum Datenverzeichnis.
* **Modelle entladen:** Nach Leerlaufzeit werden Whisper- und Qwen3-Modelle aus dem Speicher entfernt;
  Ollama mit `OLLAMA_KEEP_ALIVE`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`.
* **Live-Status:** Worker schreiben Ereignisse in einen Redis-Stream; die API liefert sie per SSE
  (`/api/events`, `Last-Event-ID`, Wiederverbindung). Die Oberfläche fällt bei Störungen auf Abfragen
  per Intervall zurück.

## Datenhaltung

```
/data/
  uploads/                            fortsetzbare Uploads (Offset-basiert), danach verschoben
  projects/<projekt-id>/
    sources/<quelle>/original.*       Original (unverändert) und Analyse-Audio, Wellenform-Daten
    clips/                            Hörproben je Sprecher
    voices/<stimme>/v<n>/             Referenz-Audio der Stimmversion (+ exakter Text in der DB)
    voices/<stimme>/design|tests/     Designvarianten, Testsätze
    renders/<xx>/<schlüssel>-<var>.wav  Satz-Cache (Schlüssel aus Text, Stimme, Engine, Parametern)
    previews/                         Vorhören einzelner Blöcke
    assets/                           Musik und Geräusche (mit Lizenzhinweis)
    exports/<produktion>/             Kapitelmischungen, Master, M4B, MP3, WAV
  tmp/                                Arbeitsdateien
/models/                              Whisper, sherpa-onnx, Qwen3-TTS, Piper (Hugging-Face-Cache)
```

Beim Löschen eines Projekts werden zuerst laufende Aufträge abgebrochen, dann Datenbankeinträge und das
gesamte Projektverzeichnis entfernt, inklusive abgeleiteter Stimmdateien.

## Sicherheit

* Anmeldung mit Argon2-Passworthash, Sitzungs-Cookie `HttpOnly`/`SameSite=Strict`, CSRF-Token für alle
  schreibenden Anfragen plus Origin-Prüfung (Herkunft muss zum Host samt Port passen, den nginx
  weiterreicht; weitere Adressen nur über `HOERWERK_TRUSTED_ORIGINS`), Login-Bremse.
* Pfade werden ausschließlich serverseitig aus IDs gebildet und gegen das Datenverzeichnis geprüft.
* Uploads: Größenlimit, Endungs-Whitelist, Inhaltsprüfung mit ffprobe, Prüfsumme gegen Duplikate.
* Logs enthalten keine Inhalte (keine Transkripte oder Skripttexte), nur Auftragsarten, IDs und
  Fehlertypen.
* Testmodus (`HOERWERK_TEST_MODE=true`) ist in Oberfläche (dauerhaftes Banner), API-Header
  (`X-Hoerwerk-Test-Mode`) und Export-Metadaten („TESTMODUS“) sichtbar – die produktive Anwendung gibt
  nie unbemerkt Testantworten aus.
* Exporte tragen in den Metadaten den Hinweis auf synthetische (KI-generierte) Sprache.

## Einwilligung und Rechte

* Vor Transkription: Bestätigung der Rechte an jeder Quelle (gespeicherter Wortlaut + Zeitpunkt).
* Vor dem Nachbilden einer realen Stimme: Einwilligungserklärung mit exaktem Wortlaut, Umfang und
  Bezug zum Sprecher. Widerruf sperrt sofort alle Synthesen mit Versionen dieser Einwilligung; eine neue
  Einwilligung erzeugt eine neue Version.
* Skript-Freigabe ist Voraussetzung für die Produktion; spätere Änderungen markieren abhängige
  Ergebnisse als veraltet.
