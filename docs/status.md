# Stand und offene Punkte

Stand: 17.12.2026 · Zweig `claude/quirky-fermat-jql6g1` · Version 0.1.0 · Umsetzung der
[Codeprüfung Dezember 2026](audit-2026-12.md)

Diese Datei trennt strikt zwischen **geprüft** (mit Ort und Art der Prüfung) und **offen**. Was hier nicht
als geprüft steht, gilt als nicht geprüft.

## Umgesetzt

| Bereich | Inhalt |
| --- | --- |
| Schritt 1 – Quellen | Fortsetzbare Uploads in Teilen (bis 20 GiB), Formatprüfung per ffprobe, Abweisung von DRM-Codecs, Duplikaterkennung, Kapitel aus M4B, Wellenform, Reihenfolge, Verwendung (Text/Stimme/beides), Rechtebestätigung je Datei (serverseitig erzwungen) |
| Schritt 2 – Transkript | faster-whisper (small, INT8), Wortzeiten, unsichere Stellen, Bearbeiten mit Autospeichern, Teilen/Zusammenfügen, Rückgängig, Suche über alle Transkripte, Nahtstellenprüfung, Export TXT/SRT/JSON, Freigabe |
| Schritt 3 – Sprecher | sherpa-onnx (Segmentierung + Sprecher-Embeddings), Hörproben mit Eignungsbewertung, Zusammenführen über Bücher (nur nach Bestätigung), Abschnitte umhängen/abtrennen, Rollenvorschläge mit Belegen über Ollama |
| Schritt 4 – Stimmen | Qwen3-TTS VoiceDesign (Varianten), Qwen3-TTS Base (Referenzstimme nur mit gespeicherter Einwilligung, Widerruf sperrt sofort, Löschen der Referenzdaten), Piper-Standardstimmen, unveränderliche Versionen, Testsätze |
| Schritt 5 – Skript | Serienbibel, Handlungsplan, Szenen, Manuskript-Import, Fassung aus Transkripten, Blockeditor mit getrenntem Regiefeld, Versionen mit Vergleich, Freigabesperre (fehlende Besetzung, Regie in Klammern, leere Blöcke) |
| Schritt 6 – Produktion | Messung des Echtzeitfaktors auf dem Server, Schätzung nur aus Messwerten, Vorschau, Satz-Cache, QC je Satz, Varianten, Teil-Neuberechnung, Export M4B (Kapitelmarken), MP3 gesamt/je Kapitel, WAV-Master, Kennzeichnung „synthetische Sprache“ in den Metadaten |
| Betrieb | Aufträge mit Fortschritt, Checkpoints, Wiederaufnahme nach Worker-Neustart, ein Schwerlast-Auftrag gleichzeitig, Live-Fortschritt per SSE mit Rückfall auf Abfragen, Einrichtung der Modelle über Aufträge, Projektlöschung inkl. abgeleiteter Stimmdateien, Sicherung/Wiederherstellung |
| Sicherheit | Anmeldung (Argon2), Sitzungscookie HttpOnly/SameSite=strict, CSRF-Token + Origin-Prüfung, Anmeldebremse (auch ohne Valkey, nicht per `X-Forwarded-For` umgehbar), Passwortwechsel beendet andere Sitzungen, Pfadauflösung gegen Ausbrüche, keine Inhalte in Logs, Testmodus überall sichtbar |
| Bereitstellung | Vier Images (web, api, worker-asr, worker-tts), Compose für lokalen Build, TrueNAS-YAML mit Registry-Images (intern/extern Ollama), nur `web` veröffentlicht, UID 568, `read_only`, `cap_drop: ALL` |

## Geprüft

### Nach Umsetzung der Codeprüfung (dieser Zweig, ohne Docker-Stack)

Bewertung und Stand je Befund: [audit-2026-12.md](audit-2026-12.md).

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis, inkl. API-Gesamtablauf im Prozess) | 48 bestanden |
| `alembic check` auf frisch migrierter Datenbank | keine Änderungen (keine Schemaänderung nötig) |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (70 Unit-Tests) |
| `scripts/validate_compose.sh` inkl. fester Tag für alle fünf Image-Verweise und `OLLAMA_NO_CLOUD` | bestanden |
| nginx-Vorlage: `nginx -t` und Upload von 50 MB über den Asset-Pfad (ungepuffert) | bestanden |
| shellcheck `scripts/backup.sh`, `scripts/restore.sh`, `scripts/validate_compose.sh` | bestanden |
| Docker-Test-Stack, Playwright, Sicherung/Wiederherstellung im Stack | **nicht** lokal ausgeführt – läuft in CI |

### Lokal in der Entwicklungsumgebung (ohne Docker-Stack, Stand vor der Codeprüfung)

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | 33 bestanden |
| Alembic: Migration auf leerer DB, `alembic check`, Downgrade/Upgrade | bestanden |
| API-Gesamtablauf `tests/e2e/api_flow.py` gegen `scripts/dev-local.sh` (Testmodus) | 69 Prüfungen bestanden, u. a. Einwilligung abgelehnt/widerrufen/erneuert, Sprecherkorrektur, fehlendes Ollama, Satzkorrektur, Cache-Wiederverwendung, Kapitelmarken |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (29 Unit-Tests) |
| Playwright gegen `dev-local.sh` + Vite-Vorschau | 17 bestanden: alle sechs Schritte über die Oberfläche (Desktop 1440×900), Navigation, Werkzeuge, Player, Suche, heller/dunkler Modus und Projektlöschung auf Pixel 7 |
| Abnahmetest im Trockenlauf (`python -m hoerwerk acceptance --trockenlauf`) | bestanden (Ablauf und Bericht, keine echten Modelle) |
| Qwen3-TTS/Piper: Installation des Extras `tts` (CPU-PyTorch 2.9.1) und API-Abgleich mit dem Engine-Code | bestanden (Import und Signaturen; ohne Modellgewichte, keine Synthese) |
| `scripts/validate_compose.sh`, actionlint, shellcheck | bestanden |

### Lokal mit dem vollständigen Docker-Test-Stack (wie in CI, Stand vor der Codeprüfung)

Alle vier Images lokal gebaut (`web`, `api`, `worker-asr`, `worker-tts` mit CPU-PyTorch) und mit
`compose.yaml` + `deploy/compose.test.yaml` gestartet (Testmodus, Test-Ollama; Container schreibgeschützt,
UID 568, `cap_drop: ALL`).

| Prüfung | Ergebnis |
| --- | --- |
| Alle Dienste `healthy`; nur `web` hat einen veröffentlichten Port; `/api/projects` ohne Anmeldung 401 | bestanden |
| Images schreibgeschützt (`--read-only --tmpfs /tmp`): Importe von faster-whisper, sherpa-onnx, torch, qwen_tts, piper_tts | bestanden |
| API-Gesamtablauf über nginx (Port 8080) inkl. Worker-Absturz (`SIGKILL worker-tts`) und SSE ungepuffert | 72 Prüfungen bestanden |
| Abnahme-Werkzeug im API-Container (Trockenlauf) | bestanden (Bericht als JSON) |
| Interne Ollama-Variante (`ollama/ollama:0.40.23`): Verbindung aus der Anwendung, ohne Modell | bestanden (Modell fehlt erwartungsgemäß, Hinweis wird angezeigt) |
| Playwright über nginx (Desktop + Pixel 7) | 17 bestanden |
| Sicherung → Projekt löschen → Wiederherstellung (`scripts/backup.sh`, `scripts/restore.sh`) | bestanden (Projekt und Mediendatei byte-gleich zurück) |

Dabei gefundene und behobene Fehler, die nur im Container-Betrieb auftraten:

* nginx konnte im schreibgeschützten Container seine Konfiguration nicht erzeugen (`/tmp/nginx-conf`
  fehlte) → Web-Container blieb `unhealthy`.
* numba (über librosa) wollte in `site-packages` cachen → Absturz beim Import; jetzt
  `NUMBA_CACHE_DIR`/`MPLCONFIGDIR` im tmpfs.
* nginx reichte den Host ohne Port weiter → jede schreibende Browser-Anfrage auf einem Port ungleich 80
  (z. B. TrueNAS 30080 oder 8080) wurde als „fremde Herkunft“ abgelehnt. Jetzt wird der Host samt Port
  weitergereicht; der API-Gesamtablauf sendet dazu wie ein Browser einen Origin-Header.
* `HOERWERK_TRUSTED_ORIGINS` als kommagetrennte Liste brachte den Start zum Absturz → korrigiert und
  getestet.

### In GitHub Actions

Lauf [50142996846](https://github.com/MacNite/audio-story-extension/actions/runs/50142996846) für
`7150106`: alle Jobs bestanden.

* **Prüfen:** Ruff, Mypy, Pytest mit PostgreSQL/Redis, Alembic, Frontend (ESLint, TypeScript, Vitest,
  Build), Compose-Varianten und TrueNAS-YAML, shellcheck.
* **Bauen + Testen:** vier Images gebaut, Importprüfung schreibgeschützt, Test-Stack gestartet, API-
  Gesamtablauf inkl. Worker-Neustart, Abnahme-Trockenlauf, interne Ollama-Variante, Playwright (Desktop +
  Mobil), Sicherung/Wiederherstellung.
* **Veröffentlichen:** `ghcr.io/macnite/audio-story-extension-{web,api,worker-asr,worker-tts}` mit den
  Tags `latest` und `sha-7150106`.

Weitere Läufe stehen im Abschnitt „CI-Läufe“ unten; spätere reine Doku-Commits erscheinen nur unter
*Actions*.

## Offen

### Hardware- und Echtmodelltests (nicht durchgeführt)

* **Abnahmetest mit echten Modellen** auf dem Zielserver (CPU-only, TrueNAS SCALE): Laufzeit,
  Echtzeitfaktor und Spitzen-RAM von Transkription, Sprecheranalyse, Ollama-Rollen, Stimmdesign,
  Referenzstimme, Piper und einer kurzen Produktion. Anleitung: [abnahme.md](abnahme.md). Ohne diesen Lauf
  gibt es **keine** belastbaren Zahlen zu Dauer und Speicherbedarf; die Oberfläche schätzt Rechenzeiten
  erst nach einer Messung auf dem jeweiligen Server.
* Qualität der deutschen Synthese von Qwen3-TTS (Design und Nachbildung) und der Piper-Stimmen.
* Qualität der Sprechertrennung bei echten Hörbüchern (Musik, Geräusche, Überlappungen).
* Ollama mit einem echten Qwen3-Modell (Rollen, Serienbibel, Szenen); in CI läuft nur eine Test-Ollama
  bzw. der Start des internen Ollama-Containers.
* Wiedergabe der M4B-Exporte (Kapitelmarken, Metadaten) in verbreiteten Hörbuch-Apps.
* Installation über die TrueNAS-Oberfläche (Apps → Discover → Install via YAML) auf echter Hardware.

### Aus der Codeprüfung offen

* **C03:** Veröffentlichte Images entstehen in einem zweiten Build. Ziel: einmal bauen, per Digest testen,
  als zusammengehörigen Satz freigeben.
* **M03:** Manifest mit Revision, Dateigrößen und Prüfsummen je Modell; bisher wird nur die Revision
  gegen die bestätigte Stimmversion geprüft.
* **M06:** Eigener Offline-Modus mit geprüften Zieladressen; bisher `OLLAMA_NO_CLOUD=1` für die interne
  Ollama und die Empfehlung, den Internetzugang nach den Modell-Downloads zu sperren.
* **S10:** Die Regie-Notiz beeinflusst die Sprechweise nicht (so beschriftet); eine Steuerung über
  Qwen-Instruktionen ist nicht umgesetzt.
* **C01:** Vollabnahme mit zwei Kapiteln und zwei Qwen-Stimmen ist beschrieben, aber nicht automatisiert.
* Messungen auf dem Zielserver für M01 (Modellwechsel), M05 (RAM-Profil) und A06 (WAV-Master über 4 GiB).

### Entscheidungen für den Repository-Eigentümer

* **Standardzweig:** Vorgesehen ist `main`, der existiert aber nicht. GitHub hat den ersten gepushten
  Zweig `claude/sleepy-franklin-s6t0y6` automatisch zum Standardzweig gemacht; deshalb läuft der
  Veröffentlichungs-Job (nur Standardzweig und Tags `v*`) auf diesem Zweig. Empfehlung: auf GitHub
  unter *Branches* aus diesem Zweig `main` anlegen und unter *Settings → General → Default branch* als
  Standard setzen. Danach veröffentlicht nur noch `main` (und Tags `v*`).
* **Versions-Tags** (`0.1.0`, `0.1`) entstehen erst mit einem Git-Tag `v0.1.0`; bisher gibt es nur
  `latest` und `sha-<commit>`.
* **Sichtbarkeit der GHCR-Pakete:** Die vier Pakete sind ohne Anmeldung abrufbar (geprüft: Manifest-Abruf
  ohne Zugangsdaten → HTTP 200); die Sichtbarkeit wurde nicht verändert, sie stammt aus den
  GitHub-Voreinstellungen für das öffentliche Repository. Wer die Pakete privat stellt, braucht auf dem
  NAS eine Anmeldung mit einem Token `read:packages` (siehe [truenas.md](truenas.md)).
* **Lizenz** des Projekts ist noch nicht festgelegt.

### Bekannte Einschränkungen

* Nur CPU, nur linux/amd64. Lange Produktionen brauchen je nach Server Stunden; die Aufträge sind
  fortsetzbar.
* Ein Schwerlast-Auftrag gleichzeitig (bewusst, wegen RAM).
* Die Oberfläche ist auf Deutsch; Transkription und Synthese sind für Deutsch konfiguriert.

## CI-Läufe

| Commit | Lauf | Ergebnis |
| --- | --- | --- |
| `8043dcf` | [50112360341](https://github.com/MacNite/audio-story-extension/actions/runs/50112360341) | fehlgeschlagen – Frontend noch nicht eingecheckt, Ruff-Format in `gen_truenas.py` |
| `9f75bfc` | [50117251590](https://github.com/MacNite/audio-story-extension/actions/runs/50117251590) | fehlgeschlagen – shellcheck SC2015 in `restore.sh`, Extra `tts` fehlte für das TTS-Image |
| `ddcf01b` | [50137073466](https://github.com/MacNite/audio-story-extension/actions/runs/50137073466) | „Prüfen“ bestanden; „Bauen + Testen“: alle vier Images gebaut, Importprüfung scheiterte an numba im schreibgeschützten Container |
| `7150106` | [50142996846](https://github.com/MacNite/audio-story-extension/actions/runs/50142996846) | **bestanden** – Prüfen, Bauen + Testen, Veröffentlichen (GHCR: `latest`, `sha-7150106`) |
