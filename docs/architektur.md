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
  llm ──────────────────────────────────────▶ optional: externer Text-KI-Anbieter (HTTPS)
   └────────────────────────────────────────▶ optional: Freesound / Openverse (HTTPS, nur Suchbegriffe)
```

| Dienst | Image | Aufgabe |
|---|---|---|
| `web` | `audio-story-extension-web` | nginx (unprivilegiert), Sicherheits-Header, CSP, SPA-Fallback |
| `api` | `audio-story-extension-api` | REST-API (OpenAPI-Schema `/api/openapi.json`), Anmeldung, Uploads, Medien, SSE; führt beim Start Migrationen aus |
| `worker` | `audio-story-extension-api` | Analyse (FFmpeg/ffprobe), Text-KI-Aufrufe (Rollen, Kapitelnotizen, Bibel, Handlungsplan, Szenen, Vertonungsplanung) über Ollama oder einen externen Anbieter; Geräuschsuche und -import (Soundstudio) |
| `worker-asr` | `audio-story-extension-worker-asr` | Transkription (faster-whisper), Sprecheranalyse (sherpa-onnx), ASR-Modell-Downloads |
| `worker-tts` | `audio-story-extension-worker-tts` | Qwen3-TTS, Piper, Mischung (mit Geräusch-, Atmosphären- und Musikspuren), Szenenvorschau, Mastering, Export, TTS-Modell-Downloads |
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
* **Änderungen anderer Ansichten:** Sprecher-, Editor- und Ressourcen-Routen melden sie mit
  `events.project_changed` erst nach dem Datenbank-Commit. Das Ereignis trägt die Kennung des auslösenden
  Browser-Tabs (`X-Client-Id`), der selbst nicht neu lädt. Ohne SSE fragt die Oberfläche
  `GET /api/projects/{id}/changes` ab und lädt nur bei neuem Wert neu.

## Text-KI (lokal, hybrid, extern)

Paket `backend/hoerwerk/textai/`, Anleitung für Betreiber in [text-ki.md](text-ki.md).

* **Fünf Adapter** mit gemeinsamer Schnittstelle (`adapters/base.py`): Ollama (`engines/llm_ollama.py`),
  OpenAI Responses API (`store: false`, strikte JSON-Schemata), Anthropic Messages API, Google Gemini
  API und OpenAI-kompatible Server (Chat Completions). Alle Ergebnisse laufen durch dieselben
  Pydantic-Schemata (`structured.py`, `schema.py`) mit begrenzten Wiederholungen.
* **Auflösung** (`store.py`): Projekt → Aufgabenzuordnung → globaler Standard, je Aufgabe
  (`suggest_roles`, `voice_briefs`, `chapter_notes`, `series_bible`, `outline`, `scenes`, `rewrite_scene`,
  `sound_design`), mit Herkunft
  für Verbindung und Modell. Die globale Betriebsart (`local`/`hybrid`/`external`) sperrt externe Ziele
  serverseitig; ein Projekt kann sie nicht aufheben. Standard nach Installation/Update: `local`; die
  frühere Ollama-Einstellung wird beim Start übernommen (`bootstrap.py`).
* **Plan und Freigabe** (`plan.py`, `privacy.py`, `inputs.py`): Vor jedem KI-Auftrag erzeugt der Server
  einen Plan (Ziel, Modell, Datenarten, Quellen, Umfang, Kostenschätzung) mit Hash. Eine Freigabe
  („Nur diesen Auftrag“ oder „Für diese Aufgabe im Projekt merken“) gilt nur für genau diesen
  serverseitig berechneten Plan bzw. Datenumfang. Datenumfang je Projekt: nur lokal, geprüfte
  Zusammenfassungen und Schreibvorgaben, zusätzlich genehmigte Transkriptausschnitte. Ein Wächter prüft
  jeden ausgehenden Body: nie Audio, Stimmprofile, Pfade oder Zugangsdaten.
* **Ausführung** (`runtime.py`): Die Auswahl ist je Auftrag fest. Vor **jeder** Einzelanfrage werden
  Pause/Abbruch, Verbindung (aktiv, gleiche Revision), Betriebsart, Datenumfang, Freigabe (Widerruf),
  Quellenstand und Budget erneut geprüft. Fehlerklassen (`errors.py`) mit Abhilfe; lokaler Ersatz nur auf
  ein ausdrücklich gewähltes lokales Modell (Standard aus). Späte Ergebnisse überschreiben keine
  manuellen Änderungen.
* **Netzschutz** (`netguard.py`): Cloud-Anbieter nur über feste HTTPS-Adressen mit Zertifikatsprüfung;
  eigene Server nur aus `HOERWERK_TEXTAI_ALLOWED_TARGETS` (genauer Host und Port, HTTP nur für dort
  freigegebene lokale Ziele). Normalisierte Ziele, Prüfung der tatsächlich aufgelösten Adresse bei jeder
  Verbindung (DNS-Wechsel), keine Weiterleitungen, keine Proxy-Umgebung, keine Ollama-Cloud-Modelle.
* **Schlüssel** (`secrets.py`): Secret-Dateien bzw. `HOERWERK_TEXTAI_KEY_<NAME>` (fester Präfix, nie
  aus dem Browser wählbar) oder Webeingabe, verschlüsselt mit Fernet (AES-128-CBC + HMAC-SHA256) und
  einem per HKDF abgeleiteten Schlüssel aus dem Master-Schlüssel, mit Schlüssel-ID und gebunden an
  Profil und Zielfingerabdruck. Nur `api` und `worker` erhalten das Secrets-Verzeichnis (schreibgeschützt).
  Schlüssel erscheinen nie in Antworten, Logs, SSE, Auftragsparametern, Celery-Nachrichten oder Fehlern
  (fremde Fehlertexte werden bereinigt).
* **Kosten** (`costs.py`): Schätzung, gemeldeter Verbrauch und „nicht verfügbar“ getrennt; versionierte
  Preistabelle; optionales hartes Projektlimit mit atomarer Reservierung der Obergrenze.
* Tabellen: `textai_profiles`, `textai_secrets`, `textai_task_settings`, `textai_project_policies`,
  `textai_plans`, `textai_consents`, `textai_release_texts`, `textai_usage`, `textai_prices`.

## Besetzungsabgleich

`services/casting.py`, Router `api/routes_casting.py`, Oberfläche `features/steps/voices/CastingPanel.tsx`;
Anleitung in [besetzung.md](besetzung.md).

* **Abgleich** ohne Schemaänderung an Bibel oder Skript: Rollen ↔ Figuren der Serienbibel (Verknüpfung
  `roles.bible_name`, gleicher Name, eindeutiger Teilname) ↔ Rollennamen der Szenen im Handlungsplan der
  aktuellen Fassung; Status je Person aus der Stimme (`role_status`).
* **Stimmvorgabe** je Rolle (`voice_instruct`, `voice_sample`, Herkunft `voice_brief_origin`): Regeln
  (`rule_brief`) oder Text-KI-Aufgabe `voice_briefs` (Plan/Freigabe wie alle Text-KI-Aufgaben,
  Quellenstand `brief_fingerprint`, extern nur Freigabefassung der Bibel bzw. eigene Rollenangaben).
* **Stimmen entwerfen** erzeugt je Rolle einen gewöhnlichen `voice_design`-Auftrag (Schwerlast-Semaphor,
  Deduplizierung je Stimme); Auswahl und Bestätigung bleiben manuell.
* **Rückkopplung:** `Outline.new_characters` → `ensure_outline_roles` (+ Regelvorgabe) im Auftrag
  `outline`; Live-Ereignis `roles` lädt Abgleich und Hinweise in Schritt 4 und 5 neu.

## Quellenart, Stimmgrundlage und Rollenvorgabe

Anleitung und Regeln in [quellen-stimmen-rollen.md](quellen-stimmen-rollen.md).

* `services/source_context.py`: Quellenart als Kontext und Prüfsumme der Serienbibel (Reihenfolge, Modus).
* `services/voice_basis.py`: Hörproben je Rolle, Vorauswahl, Pflicht zur Referenzstimme, Abgleich der Herkunft.
* `services/role_policy.py`: erlaubte Rollen für alle Textwege; Rollenstand als Prüfsumme an Auftrag und Ergebnis.

## Hörspiel-Soundstudio

Paket `backend/hoerwerk/sound/`, Anleitung in [soundstudio.md](soundstudio.md).

* **Projekttyp** `audiobook`/`radio_play` und Soundstudio-Einstellungen je Projekt; der Schritt
  „Soundstudio“ (6) ist optional und liegt vor der Produktion (7).
* **Planung:** Text-KI-Aufgabe `sound_design` (gleiche Freigabe-, Datenschutz- und Kostenprüfung wie die
  übrigen Text-KI-Aufgaben) oder regelbasiert aus Regieanweisungen. Die KI liefert nur Ereignisse mit
  Anker, Art, Priorität und Suchbegriffen – nie Dateien oder URLs.
* **Suche:** `providers/` (lokale Bibliothek, Freesound, Openverse) hinter einer gemeinsamen
  Schnittstelle; Bewertung und Ausweichen in `search.py`, Lizenzrichtlinie in `licenses.py`,
  abgesicherte Downloads (SSRF, Weiterleitungen, Rebinding, Größe, Typ) in `net.py`, Schlüssel in
  `secrets.py` (wie bei der Text-KI nur in `api`/`worker`).
* **Pläne:** versioniert je Skriptfassung, Ereignisse an stabilen Block-IDs; Freigabe friert den Stand
  ein, die Produktion mischt nur freigegebene Pläne (`mix.py`, FFmpeg-Filtergraph mit Ducking).
* **Credits** (`credits.py`) nur für tatsächlich gemischte Dateien.

## Zusätzliche Audioressourcen

Paket `backend/hoerwerk/inserts/`, Anleitung in [audioressourcen.md](audioressourcen.md). Bewusst getrennt von
Quellen (keine `Source`-Zeilen, keine Analyse) und vom Soundstudio (keine Geräusch-/Musikspuren).

* **Bibliothek** (`library.py`): gleiche fortsetzbare Uploads wie Quellen (`Upload.purpose = resource`), beim
  Abschluss entsteht eine `AudioResource`; der Auftrag `prepare_resource` prüft Lesbarkeit, Dauer und Pegel.
* **Platzierung** (`placement.py`): ein deterministischer Auflöser für alle Ansichten und den Start.
  `AudioCuePlan` je Fassung und Ebene (`script`, `production`) mit Revision, `AudioCue` je Einzelplatzierung
  an stabilen Kapitel-, Szenen- oder Blockkennungen. Vorrang: Projektvorgabe → Skript → Produktion.
* **Eingefrorener Stand:** `Production.plan["inserts"]` enthält Kennungen, Prüfsummen, Anker und Reihenfolge.
  Wiederaufnahme und Aktualisierung lesen nur diesen Stand; Export-Fingerabdrücke schließen ihn ein.
* **Montage** (`assembly.py`): Sprachmischung (samt Soundstudio) wird wie bisher erzeugt und danach an
  Satzpausen blockweise mit verlustfreien Arbeitskopien verkettet – ohne Mischbus, Blenden oder
  Lautheitsanpassung der Einfügungen. Soundstudio-Klänge pausieren während einer Einspielung. Aus dem
  Ergebnis entstehen WAV-Master, M4B, MP3 und Kapitelmarken.
* **Zuordnung:** Buchanfang/-ende gehören zum ersten/letzten Kapitel, „zwischen den Kapiteln“ zum vorherigen.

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
    previews/sound/<plan>/<schlüssel>/  Szenenvorschauen des Soundstudios (Mischung und Stems)
    resources/<ressource>/original.*  zusätzliche Audioressourcen (unverändert, nur lesbar)
    assets/                           Musik und Geräusche (mit Lizenzhinweis)
    exports/<produktion>/             Kapitelmischungen, Master, M4B, MP3, WAV
  sound-library/<xx>/<sha256>.<ext>   Geräuschbibliothek (inhaltsadressiert, projektübergreifend)
  tmp/                                Arbeitsdateien
/models/                              Whisper, sherpa-onnx, Qwen3-TTS, Piper (Hugging-Face-Cache)
```

Beim Löschen eines Projekts werden zuerst laufende Aufträge abgebrochen, dann Datenbankeinträge und das
gesamte Projektverzeichnis entfernt, inklusive abgeleiteter Stimmdateien.

## Sicherheit

* Anmeldung mit Argon2-Passworthash, Sitzungs-Cookie `HttpOnly`/`SameSite=Strict`, CSRF-Token für alle
  schreibenden Anfragen plus Origin-Prüfung (Herkunft muss zum Host samt Port passen, den nginx
  weiterreicht; weitere Adressen nur über `HOERWERK_TRUSTED_ORIGINS`), Login-Bremse.
* Mehrere Konten mit den Rollen Administration und Bearbeitung; Projekte sind privat oder geteilt
  ([benutzer.md](benutzer.md)). Jede API-Anfrage bindet das Konto an ihre Datenbanksitzung, ein
  Sitzungs-Ereignis weist jede geladene Zeile eines nicht sichtbaren Projekts mit 404 ab – auch über
  Elternzeilen (`hoerwerk/access.py`). Listen und Live-Ereignisse filtern auf sichtbare Projekte;
  Einrichtung, KI-Anbieter und Benutzer verlangen Administrationsrechte.
* Pfade werden ausschließlich serverseitig aus IDs gebildet und gegen das Datenverzeichnis geprüft.
* Medien (`/api/media/…`, Szenenvorschauen, Bibliothek) werden mit HTTP-Range ausgeliefert; mit
  `?download=1` als Anhang mit serverseitig gebildetem Dateinamen. Inhalte stehen nie in der URL.
* Uploads: Größenlimit, Endungs-Whitelist, Inhaltsprüfung mit ffprobe, Prüfsumme gegen Duplikate.
* Logs enthalten keine Inhalte (keine Transkripte oder Skripttexte), nur Auftragsarten, IDs und
  Fehlertypen. Das gilt auch für Text-KI-Anfragen und -Antworten sowie API-Schlüssel.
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
