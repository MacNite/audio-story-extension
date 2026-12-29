# Stand und offene Punkte

Stand: 29.12.2026 · Zweig `claude/confident-lovelace-5jumo4` · Version 0.1.0 · Quellenart,
Stimmgrundlage aus Hörproben und Rollenvorgabe ([quellen-stimmen-rollen.md](quellen-stimmen-rollen.md)); davor Korrekturen
aus dem Code-Audit der PRs 9 bis 11 (AUD-001 bis AUD-010); davor Zusätzliche Audioressourcen
([audioressourcen.md](audioressourcen.md)); davor Manueller Sprecher- und Rollen-Editor
([manuelle-sprecherzuordnung.md](manuelle-sprecherzuordnung.md)); davor Sprechererkennung 2.0
([speaker-recognition-v2.md](speaker-recognition-v2.md)); davor „Externer Chat“: Schreibaufgaben
ohne API über ein Markdown-Paket und geprüften JSON-Import ([text-ki.md](text-ki.md#ohne-api-externer-chat-kopieren-und-einfügen)); davor Besetzungsabgleich mit
Stimmvorgaben und Rückkopplung aus Serienbibel und Handlungsplan ([besetzung.md](besetzung.md)); davor
optionales Hörspiel-Soundstudio mit Freesound und Openverse ([soundstudio.md](soundstudio.md)), Download aller Hörproben, einstellbare
Höchstzahl erkannter Sprecher; davor Benutzerverwaltung mit privaten
und geteilten Projekten ([benutzer.md](benutzer.md)); davor Text-KI lokal, hybrid oder extern ([text-ki.md](text-ki.md)); davor Umsetzung der [Codeprüfung Dezember 2026](audit-2026-12.md)

Diese Datei trennt strikt zwischen **geprüft** (mit Ort und Art der Prüfung) und **offen**. Was hier nicht
als geprüft steht, gilt als nicht geprüft.

## Umgesetzt

| Bereich | Inhalt |
| --- | --- |
| Schritt 1 – Quellen | Fortsetzbare Uploads in Teilen (bis 20 GiB), Formatprüfung per ffprobe, Abweisung von DRM-Codecs, Duplikaterkennung, Kapitel aus M4B, Wellenform, Reihenfolge, Verwendung (Text/Stimme/beides), Rechtebestätigung je Datei (serverseitig erzwungen); Umschalter „Mehrere Hörbücher“ / „Kapitel desselben Hörbuchs“ als Kontext für die Text-KI, Migration `0011` |
| Audioressourcen (Schritte 1, 5, 7) | Fertige Dateien (Intro, Titelmusik, Trenner, Outro …) unverändert einfügen, unabhängig vom Soundstudio und ohne jede Auswertung: eigener Reiter mit fortsetzbaren Uploads, Typ, Standardplatzierung, Rechten und Lizenz; Platzierung an Buch, Kapiteln, Szenen und Blöcken mit Vorrang Projekt → Skript → Produktion, Herkunft, Reihenfolge, Ausschluss, veralteten Zielen; Abspielfolge mit geschätzten Zeiten, Übergangs-Hörprobe, eingefrorener Stand mit Prüfsummen, samplegenaue Montage in WAV, M4B und MP3; Migration `0009` |
| Schritt 2 – Transkript | faster-whisper (small, INT8), Wortzeiten, unsichere Stellen, Bearbeiten mit Autospeichern, Teilen/Zusammenfügen, Rückgängig, Suche über alle Transkripte, Nahtstellenprüfung, Export TXT/SRT/JSON, Freigabe |
| Schritt 3 – Sprecher | sherpa-onnx (Segmentierung + Sprecher-Embeddings), Stufen Schnell/Ausgewogen/Maximale Genauigkeit, erwartete Stimmenzahl nur als Richtwert, mehrere Stimmproben je Person, dauerhafte Entscheidungen „gleich/verschieden/geprüft“, Prüfliste, A/B-Vergleich, Vorschlag zum Aufteilen, Zeitleiste mit Mehrfachauswahl, Besetzung der Serie, Vorschau vor Neuanalyse, Rückgängig, experimentelle Dialogspur, Hörproben mit Eignungsbewertung, Rollenvorschläge mit geprüften Belegen (mehrere Rollen je Sprecher, bestätigte Rollen bleiben unberührt); eingeklappte Mehrfachauswahl der Sprecher je Rolle mit Suche; Migration `0007` |
| Schritt 3 – Manueller Editor | Zuordnen ganz ohne Erkennung: drei zeitgleiche Spuren (Audio, Transkript, Zuordnung), Bereichs- und Mehrfachauswahl, Teilen an Wortgrenzen bzw. mit bestätigter Zeit, „Auswahl hören“ mit Wiederholung, Schnellwahl 1–9, Fortschritt, Filter, Suche; Modi 1:1 und getrennt mit serverseitiger Prüfung; jede Aktion atomar mit Revision und als ein Schritt rücknehmbar; Handarbeit bleibt bei Erkennung und neuer Transkription; Abschluss mit bewusst offenen Stellen; Skriptimport rät keine Rolle; Migration `0008` |
| Schritt 4 – Stimmen | Qwen3-TTS VoiceDesign (Varianten), Qwen3-TTS Base (Referenzstimme nur mit gespeicherter Einwilligung, Widerruf sperrt sofort, Löschen der Referenzdaten), Piper-Standardstimmen, unveränderliche Versionen, Testsätze; Besetzungsabgleich Rollen ↔ Serienbibel ↔ Handlungsplan (Verknüpfung, gleicher Name, eindeutiger Teilname), Rollen aus Bibel-Figuren, Ausblenden stummer Figuren, Stimmvorgaben je Rolle aus Regeln oder über die KI-Aufgabe „Stimmen beschreiben“ (`voice_briefs`, gleiche Freigaben wie die übrige Text-KI, extern nur Freigabefassung der Bibel), „Stimmen entwerfen“ für mehrere Rollen in einem Durchgang (Auswahl und Bestätigung bleiben manuell), Vorgabe als Startwert im Stimmdesign; Migration `0006`; Rollen mit Hörprobe bekommen neue Stimmen nur daraus (serverseitig), Herkunft je Version sichtbar |
| Schritt 5 – Skript | Serienbibel, Handlungsplan, Szenen, Manuskript-Import, Fassung aus Transkripten, Blockeditor mit getrenntem Regiefeld, Versionen mit Vergleich, Freigabesperre (fehlende Besetzung, Regie in Klammern, leere Blöcke); Handlungsplan darf neue Figuren anlegen (werden Rollen mit Stimmvorgabe), „Rollen, die vorkommen sollen“ wirkt auf die Planung, Besetzungshinweis in Fassung und Serienbibel mit Weg zu Schritt 4; Projektschalter „Nur vorhandene Rollen verwenden“ auf allen Textwegen, bei Freigabe und Produktion |
| Schritt 6 – Soundstudio (optional) | Projekttyp Hörbuch/Hörspiel (bestehende Projekte → Hörbuch, Migration `0004`), KI-Aufgabe „Vertonung planen“ (`sound_design`, gleiche Freigaben wie die übrige Text-KI) bzw. regelbasiert aus Regie, Ereignisse mit neun Ankerarten, Suche lokal → Freesound → Openverse mit Bewertung, Ausweichen und sichtbarem Grund, Automatisierungsstufen, „Hörspiel automatisch vertonen“, Geräuschregie, Mehrspur-Zeitleiste (Zoom, Verschieben/Trimmen per Maus, Touch und Tastatur, Mute/Solo, Szenenvorschau mit tatsächlichen Zeiten und Stems), Bibliothek mit Upload und Rechtebestätigung, Lizenzrichtlinie (NC nie automatisch, ND gesperrt, unbekannt nie ungeprüft), Bestätigung automatischer Übernahmen, Freigabe mit eingefrorenem Stand, Credits/Lizenzdateien nur für verwendete Dateien, abgesicherte Downloads (SSRF, Weiterleitungen, Rebinding, Typ, Größe), Online-Zugriff nur nach Einrichtung, Admin-Freigabe und Projektfreigabe, globale Offline-Sperre |
| Schritt 7 – Produktion | Mischung mit Geräusch-, Atmosphären- und Musikspuren (Ducking, Schleifen, Blenden, Hall, Begrenzer) nach freigegebenem Vertonungsplan oder ausdrücklich ohne; Messung des Echtzeitfaktors auf dem Server, Schätzung nur aus Messwerten, Vorschau, Satz-Cache, QC je Satz, Varianten, Teil-Neuberechnung, Export M4B (Kapitelmarken), MP3 gesamt/je Kapitel, WAV-Master, Kennzeichnung „synthetische Sprache“ in den Metadaten |
| Hörproben herunterladen | Jede Hörprobe im Player (Sprecherauszug, Stimmvariante, Referenz, Testsatz, Blockvorschau, Satzaufnahme, Vorschau, Export) und die Szenenmischung des Soundstudios lassen sich herunterladen (`?download=1`, Dateiname vom Server, keine Inhalte in URLs) |
| Betrieb | Aufträge mit Fortschritt, Checkpoints, Wiederaufnahme nach Worker-Neustart, ein Schwerlast-Auftrag gleichzeitig, Live-Fortschritt per SSE mit Rückfall auf Abfragen, Einrichtung der Modelle über Aufträge, Projektlöschung inkl. abgeleiteter Stimmdateien, Sicherung/Wiederherstellung |
| Sicherheit | Anmeldung (Argon2), Sitzungscookie HttpOnly/SameSite=strict, CSRF-Token + Origin-Prüfung, Anmeldebremse (auch ohne Valkey, nicht per `X-Forwarded-For` umgehbar), Passwortwechsel beendet andere Sitzungen, Pfadauflösung gegen Ausbrüche, keine Inhalte in Logs, Testmodus überall sichtbar |
| Bereitstellung | Vier Images (web, api, worker-asr, worker-tts), Compose für lokalen Build, TrueNAS-YAML mit Registry-Images (intern/extern/ohne Ollama), nur `web` veröffentlicht, UID 568, `read_only`, `cap_drop: ALL`; Secrets-Verzeichnis schreibgeschützt nur in `api`/`worker`; `deploy/compose.offline.yaml` sperrt per Netzwerkregel jeden Internetzugang außer `web` |
| Text-KI-Anbieter | Betriebsarten „Nur lokal“ (Standard nach Installation/Update), „Hybrid“, „Text-KI extern“; fünf Adapter: Ollama, OpenAI (Responses API, `store: false`, strikte Schemata), Anthropic (Messages API), Google Gemini, OpenAI-kompatibel. Einrichtung → KI-Anbieter (Verbindungen, Verbindungstest, Modelle abrufen/suchen/manuell, Ollama-Download nur lokal, Schematest mit Kostenvorschau nach Bestätigung, Bearbeiten/Deaktivieren/Löschen mit Liste der Betroffenen, Schlüssel ersetzen/entfernen) · Aufgabenzuordnung für sechs Aufgaben (Standard, „Für alle übernehmen“ mit Vorschau, Vorlagen erst nach Vorschau und Speichern, nie mit Freigabe) · Projekt → KI-Einstellungen (Erben/Überschreiben/Zurücksetzen, Herkunft, Datenumfang, Projektlimit) · Zielzeile mit Kosten vor jedem KI-Knopf · Übertragungsvorschau mit „Abbrechen“, „Nur diesen Auftrag freigeben“, „Für diese Aufgabe im Projekt merken“ · Widerruf · Abhilfen („Schlüssel ersetzen“, „Modell wechseln“, „Lokal fortsetzen“ u. a.) · Verbrauch und Preise mit getrennter Schätzung/Meldung/„nicht verfügbar“ und versionierter Preistabelle · Übernahme der bisherigen Ollama-Einstellung · Betrieb ohne Ollama |
| Externer Chat (ohne API) | Auftragspaket (Markdown) für Handlungsplan, Szenen eines Kapitels, einzelne Szene und Serienbibel mit denselben Anweisungen und Schemas wie die eingebaute Text-KI (Bibel ungekürzt), Ausgabe nur nach Bestätigung der Datenarten und mit Berechtigung „Externe Text-KI“, Prüfung des Pakets mit dem Ausgangswächter (Datenumfang „Zusammenfassungen“); JSON-Import mit denselben Fachregeln, Teilergebnissen, Korrektur-Prompt bei Fehlern; Herkunft `external` je Block bzw. `external_chat` bei Plan und Bibel; Übernahmelogik für Plan/Szenen gemeinsam mit den KI-Aufträgen (`services/script.py`) |
| Text-KI-Sicherheit | Serverseitig erzwungene Betriebsart, Datenumfang und Freigabe (an den serverseitig berechneten Plan gebunden, Prüfung vor jeder Einzelanfrage), Ausgangswächter (kein Audio, keine Stimmprofile, Pfade oder Zugangsdaten, keine „nur Stimme“-Quellen), Zielschutz (feste HTTPS-Cloud-Ziele, Freigabeliste für eigene Server mit Host und Port, Prüfung der tatsächlich aufgelösten Adresse, keine Weiterleitungen, keine Proxy-Umgebung), Schlüssel als Secret-Datei/Umgebungsvariable mit festem Präfix oder verschlüsselte Webeingabe (Fernet + HKDF, Schlüssel-ID, gebunden an Profil und Ziel; Eingabe nur mit Master-Schlüssel und HTTPS bzw. Loopback), Bereinigung fremder Fehlertexte, Rotation `python -m hoerwerk textai-rotate-key` |
| Benutzerverwaltung | Rollen Administration/Bearbeitung, Berechtigung „Externe Text-KI“ je Konto, eigenes Passwort beim ersten Anmelden, Sperren (beendet Sitzungen und Live-Verbindungen), Passwort zurücksetzen, Löschen mit Übertragung der Projekte, immer mindestens ein aktives Admin-Konto; Projekte privat (Standard für neue) oder geteilt, Verwalten durch Eigentum oder Administration; zentrale Sichtbarkeitsprüfung je geladener Zeile (`access.py`), Einrichtung/KI-Anbieter/Benutzer nur für Administration; Migration `0003` (bestehende Konten → Administration, bestehende Projekte → geteilt); `reset-password --admin` |

## Geprüft

### Quellenart, Stimmgrundlage und Rollenvorgabe (dieser Zweig, ohne Docker-Stack)

| Prüfung (29.12.2026, Entwicklungscontainer) | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | 436 bestanden, in fünf parallelen Gruppen mit eigener Datenbank |
| Migration `0010` → `0011`, zurück und erneut; `alembic check` | bestanden, keine Abweichung |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (218 Unit-Tests) |
| API-Gesamtablauf gegen `scripts/dev-local.sh` (Test-Engines) | 165 Prüfungen bestanden |
| Playwright Desktop + Pixel 7 gegen `dev-local.sh` + Vite-Vorschau | 63 bestanden, in Teilläufen; neu: 360 px mit 20 Sprechern, Quellenart, Stimmgrundlage, Rollenvorgabe |
| `scripts/validate_compose.sh` | bestanden |

Nicht geprüft: echte Modelle (Qwen3-TTS, Ollama, externe Anbieter) mit den neuen Vorgaben, Migration `0011` mit einer
echten Bestandsdatenbank, Firefox und Safari, Screenreader. Bekannte Grenze: Neue Namen in frei formuliertem Erzähltext
verhindert nur die Anweisung an das Modell, keine Prüfung.

### Korrekturen aus dem Code-Audit AUD-001 bis AUD-010 (früherer Zweig, ohne Docker-Stack)

Behoben: Freigabe geleerter Abschnitte nur für die angezeigte Vorschau; Bestätigungen aus der Zeit vor `0008`
erhalten einen Vergleichsstand (Migration `0010`; der Stand beim Update gilt als bestätigt, frühere Änderungen
sind nicht nachträglich erkennbar); Umschalten auf „ohne Audioressourcen“ und geänderte Lizenznachweise machen
Produktionen veraltet; Platzierungen einzeln gespeichert mit „Erneut versuchen“/„Verwerfen“, Hörproben warten
darauf; Sortieren nacheinander mit Prüfung des Ausgangsstands; Live-Abgleich von Sprechern und Audioressourcen
zwischen Tabs; ohne Auswahl bleibt das auf dem Server eingestellte Sprechermodell.

| Prüfung (29.12.2026, Entwicklungscontainer) | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | in Teilläufen bestanden |
| Migration `0009` → `0010` mit Altdaten; `alembic check` | bestanden, keine Abweichung |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (191 Unit-Tests) |
| API-Gesamtablauf gegen `scripts/dev-local.sh` (Test-Engines) | 162 Prüfungen bestanden |
| Playwright Desktop + Pixel 7 gegen `dev-local.sh` + Vite-Vorschau | 60 bestanden, in Teilläufen; neu: Umschalten auf „ohne“ in zwei Tabs |
| `scripts/validate_compose.sh` | bestanden |

Nicht geprüft: Migration `0010` mit einer echten Bestandsdatenbank, Firefox und Safari, Screenreader.

### Zusätzliche Audioressourcen (früherer Zweig, ohne Docker-Stack)

| Prüfung (29.12.2026, Entwicklungscontainer) | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | 390 bestanden, davon neu: Abspielfolge mit drei Kapiteln am Ton erkannt, Einfügungen im WAV-Master samplegleich, Original-Prüfsummen unverändert, Platzierungsänderung ohne neue Synthese, fehlendes Original lässt den letzten Export stehen, gemeinsam mit freigegebenem Vertonungsplan |
| Migration `0008` → `0009`, zurück und erneut; `alembic check` | bestanden, keine Abweichung |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (181 Unit-Tests) |
| API-Gesamtablauf gegen `scripts/dev-local.sh` (Test-Engines) | 162 Prüfungen bestanden |
| Playwright Desktop + Pixel 7 gegen `dev-local.sh` + Vite-Vorschau | 59 bestanden, neu `workflow.zressourcen.desktop` und mobile Prüfung |
| `scripts/validate_compose.sh` | bestanden |

Nicht geprüft: echte Hörbücher und Musikdateien, lange Bücher auf dem Zielserver, Firefox und Safari, Screenreader.
Bewusst nicht umgesetzt: KI-Vorschläge für Platzierungen.

### Manueller Sprecher- und Rollen-Editor (dieser Zweig, ohne Docker-Stack)

| Prüfung (28.12.2026, Entwicklungscontainer) | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | 376 bestanden |
| Migration `0007` → `0008` mit Altdaten, zurück und erneut; `alembic check` | bestanden, keine Abweichung |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (164 Unit-Tests) |
| API-Gesamtablauf gegen `scripts/dev-local.sh` (Test-Engines) | 144 Prüfungen bestanden |
| Playwright Desktop + Pixel 7 gegen `dev-local.sh` + Vite-Vorschau | 53 bestanden, neu `editor.desktop` (ohne Erkennung, danach mit Vorschlägen) und `editor.mobil` |
| Folge mit 6 Stunden und 9 000 Abschnitten (synthetisch, ohne Audiodatei) in Chromium | bedienbar nach 1,3 s, Scrollen 16 ms je Bild (Median), Zuordnen rund 0,1 s |
| Sichtprüfung hell/dunkel, Desktop/Telefon | in Ordnung |
| `scripts/validate_compose.sh` | bestanden |

Nicht geprüft: echte Hörbücher, Firefox und Safari, Bedienung mit einem Screenreader, Laufzeit auf dem Zielserver.

### Sprechererkennung 2.0 (früherer Zweig, ohne Docker-Stack)

| Prüfung (23.12.2026, Entwicklungscontainer) | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy | bestanden |
| Pytest (Unit + Integration mit PostgreSQL 16 und Redis) | 340 bestanden |
| Migration `0006` → `0007` mit Altdaten, zurück und erneut; `alembic check` auf leerer Datenbank | bestanden, keine Abweichung |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (130 Unit-Tests) |
| API-Gesamtablauf gegen `scripts/dev-local.sh` (Test-Engines) | 144 Prüfungen bestanden |
| Playwright Desktop + Pixel 7 gegen `dev-local.sh` + Vite-Vorschau | 42 bestanden |
| `scripts/validate_compose.sh`, shellcheck `scripts/*.sh` | bestanden |
| Messung mit den echten ONNX-Modellen an synthetischen Mini-Hörspielen | siehe [speaker-recognition-v2.md](speaker-recognition-v2.md#5-messungen) |

Nicht geprüft: echte Hörspiele, Laufzeit auf dem Zielserver.

### Modellvererbung der Text-KI-Zuordnung (dieser Zweig, ohne Docker-Stack)

Fehlerbild: Aufgabe „Vertonung planen“ nutzte `qwen3:4b` (Voreinstellung der Verbindung „Ollama (bisher)“),
obwohl im Standard `qwen3.5:9b` eingetragen war – Aufgabenzeilen mit Verbindung, aber ohne Modell (z. B. nach
der Vorlage „Nur lokal“) erbten das Modell nicht. Jetzt erbt eine Ebene ohne Modell das Modell der
allgemeineren Ebene, solange diese dieselbe Verbindung meint; die Zuordnungstabelle zeigt das wirksame Modell
als Platzhalter. Neuer Integrationstest `test_task_inherits_model_from_standard_for_same_connection`;
Backend `pytest` (PostgreSQL 16 + Redis lokal) 286 bestanden, Ruff, Mypy, Frontend Lint/Typecheck/Vitest grün.

### Externer Chat (dieser Zweig, ohne Docker-Stack)

Lokal mit PostgreSQL 16, Redis, espeak-ng und FFmpeg; Docker-Images, Test-Stack und Playwright laufen in
GitHub Actions (siehe „CI-Läufe“).

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Prüfung + Format), Mypy (97 Dateien) | ohne Befund |
| Pytest (Unit + Integration inkl. Gesamtablauf) | 287 bestanden (nach Zusammenführung mit dem Besetzungsabgleich, inkl. neuer Figuren über den externen Chat); neu `tests/unit/test_external_chat.py` (JSON-Erkennung, gemeinsame Fachregeln, gleiche Prompts) und `tests/integration/test_external_chat.py` (Bestätigung, Berechtigung, Ausgangswächter gegen Transkript/Dateiname, Plan → Kapitel → Szene → Bibel mit Korrektur, Teilergebnisse, manuelle Blöcke bleiben, freigegebene Fassung gesperrt) |
| Frontend: ESLint, TypeScript, Vitest, Build | ohne Befund; 116 Tests, neu `externalChat.test.tsx` |
| Oberfläche im Browser | Dialog manuell gegen `scripts/dev-local.sh` + `vite preview` durchgeklickt (Paket, Fehlerliste mit Korrektur-Prompt, Übernahme mit Teilergebnis); kein Playwright-Test für den Dialog |
| Gleichzeitige Plananlage (Soundstudio) | CI-Lauf für `e20a894` scheiterte im API-Ablauf mit 500 bei `POST /sound/plan`: Skriptfreigabe startet die automatische Planung im Worker, die gleichzeitig `ensure_plan` aufruft → doppelte Plannummer. Behoben durch Sperre der Projektzeile mit erneuter Prüfung (`sound/plans.py`); Regressionstest `test_concurrent_plan_creation_yields_one_plan` scheitert ohne die Änderung mit genau diesem Fehler |

### Besetzungsabgleich (früherer Zweig, ohne Docker-Stack)

Lokal mit PostgreSQL 16, Redis und `scripts/dev-local.sh` (Testmodus, Test-Ollama, Mock für Freesound und
Openverse); Docker-Images und der Compose-Test-Stack wurden lokal **nicht** gebaut.

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Prüfung + Format), Mypy (96 Dateien) | ohne Befund |
| Pytest (Unit + Integration) | 267 bestanden (neu: `test_casting.py` mit 11 Unit-Tests – Abgleich, Teilnamen, Regelvorgaben, Datenquellen extern, Schema „Stimmbeschreibungen“, Handlungsplan mit neuen Figuren; `test_casting_flow.py` mit 4 Abläufen – Bibel → Rolle → Vorgabe → Stimmentwurf, Projektgrenzen, KI-Vorgaben lokal und extern mit Freigabe ohne Transkriptbegründungen, neue Figur aus dem Handlungsplan sperrt die Freigabe bis zur Besetzung) |
| `alembic upgrade head` + `alembic check` auf leerer Datenbank, Downgrade/Upgrade `0006` | ohne Befund |
| API-Gesamtablauf `tests/e2e/api_flow.py` gegen den laufenden Stack | 142 von 142 Prüfungen bestanden (neu: Abgleich listet alle Rollen als besetzt, Skript ohne offene Besetzung) |
| ESLint, TypeScript, Vitest (19 Dateien, 113 Tests), Produktions-Build | ohne Befund |
| Playwright Desktop + Mobil gegen `vite preview` und den laufenden Stack, Reihenfolge wie in CI (nach dem API-Ablauf) | 41 bestanden (neu: `workflow.zbesetzung.desktop.spec.ts` – Figuren erkennen, ausblenden, als Rolle anlegen, Vorgabe bearbeiten, zwei Stimmen entwerfen, bestätigen, Hinweis in Schritt 5) |

### Hörspiel-Soundstudio, Downloads, Sprecher-Höchstzahl (früherer Zweig, ohne Docker-Stack)

Lokal mit PostgreSQL 16, Redis und `scripts/dev-local.sh` (Testmodus, Test-Ollama, Mock für Freesound und
Openverse); Docker-Images und der Compose-Test-Stack wurden lokal **nicht** gebaut, sondern in GitHub Actions
(Lauf für `8fbbd29`, alle Jobs bestanden, siehe „CI-Läufe“).

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Prüfung + Format), Mypy (94 Dateien) | ohne Befund |
| Pytest (Unit + Integration, inkl. In-Prozess-Gesamtablauf) | 252 bestanden |
| `alembic upgrade head` + `alembic check` auf leerer Datenbank, Downgrade/Upgrade `0005` | ohne Befund |
| API-Gesamtablauf `tests/e2e/api_flow.py` gegen den laufenden Stack | 140 von 140 Prüfungen bestanden |
| ESLint, TypeScript, Vitest (18 Dateien, 107 Tests), Produktions-Build | ohne Befund |
| Playwright Desktop + Mobil gegen `vite preview` und den laufenden Stack | 40 bestanden |
| `scripts/validate_compose.sh`, `scripts/gen_truenas.py` | gültig, TrueNAS-Dateien aktuell |

### Benutzerverwaltung (dieser Zweig, ohne Docker-Stack)

| Prüfung | Ergebnis |
|---|---|
| `pytest` gegen PostgreSQL 16 + Redis (mit espeak-ng/ffmpeg) | 194 bestanden, 0 übersprungen (neu: `test_users.py` mit 6 Tests – Passwortwechsel-Pflicht, verbotene Admin-Endpunkte, Isolation privater Projekte inkl. Elternketten und Audio, Teilen/Privatstellen, Sperren/Zurücksetzen, Admin-Regeln und Löschen mit Übertragung, Live-Ereignisse; `test_external_ai_needs_account_permission`) |
| `scripts/validate_compose.sh` (neu: gleiche Modell-/Thread-Einstellungen für api und Worker; `HOERWERK_ASR_MODEL` lag nur bei `worker-asr`, die Einrichtung prüfte deshalb immer `small`) | ohne Befund |
| Ruff, Ruff-Format, Mypy (`hoerwerk`, 75 Dateien), `alembic check`, Migration 0002 → 0003 → 0002 → 0003 mit Daten | ohne Befund |
| Frontend: Lint, Typecheck, Vitest, Build | ohne Befund, 84 Unit-Tests |
| Playwright gegen `dev-local.sh` + Vite-Vorschau (Desktop + Pixel 7) | 32 bestanden (neu: 4 Desktop-Tests – Konto anlegen, eigenes Passwort beim ersten Anmelden, keine Einrichtung für Bearbeitung, privates Projekt für Administration unsichtbar und nach Teilen sichtbar, gesperrtes Konto) |
| API-Gesamtablauf `tests/e2e/api_flow.py` gegen denselben Stack | 78 Prüfungen bestanden |

### Text-KI-Anbieter (dieser Zweig, ohne Docker-Stack)

Keine Anfrage an echte Anbieter, keine echten Schlüssel, keine echten Projektdateien: Adapter- und
Ablauftests zeichnen den ausgehenden HTTP-Verkehr mit Test-Transporten auf (erfundene deutsche Texte,
Testschlüssel); Playwright und API-Ablauf leiten Cloud-Anbieter im Testmodus auf den lokalen
Test-Server (`scripts/fake_ollama.py`) um.

| Prüfung | Ergebnis |
| --- | --- |
| Ruff (Lint + Format), Mypy (73 Dateien) | bestanden |
| Pytest gesamt (Unit + Integration mit PostgreSQL 16 und Redis) | 187 bestanden |
| davon Text-KI: Adapter (Anfrageform, Antworten, Fehlerabbildung, Wiederholung, Schema-Korrektur), Netzschutz/Schlüssel/Ausgangswächter, Gesamtabläufe (lokal sendet nichts, Hybrid-Bibel mit getrennter Freigabe, Freigabe an Ziel/Modell/Quellen gebunden, Widerruf zwischen zwei Anfragen, falscher Master-Schlüssel, unbekannter Preis mit Limit, atomare Reservierung, unklare Zeitüberschreitung bleibt reserviert, Rate-Limit, Ausfall mit/ohne lokalem Ersatz, späte Ergebnisse, Legacy-Übernahme, ganz ohne Ollama, Rotation), Live-Prüfwerkzeug ohne Bestätigung/Schlüssel | bestanden (in der Gesamtzahl enthalten) |
| `alembic check` nach Migration | keine Änderungen |
| Frontend: ESLint, TypeScript, Vitest, Produktions-Build | bestanden (81 Unit-Tests) |
| API-Gesamtablauf `tests/e2e/api_flow.py` gegen `scripts/dev-local.sh` + Vite-Vorschau | 78 Prüfungen bestanden (neu: Betriebsart lokal, lokaler Plan ohne Freigabe, Cloud-Test im Modus „Nur lokal“ abgelehnt, Rollenauftrag lokal) |
| Playwright gegen `dev-local.sh` + Vite-Vorschau (Desktop + Pixel 7) | 28 bestanden (neu: 9 Desktop-Tests Text-KI – Standard lokal, Anbieter anlegen, Verbindungstest, Modellwahl, Schematest mit Kostenvorschau, Vorlage mit Vorschau, Projekt überschreiben/zurücksetzen, Übertragungsvorschau ablehnen/freigeben, Fehler mit Abhilfe „Modell wechseln“ auch nach Neuladen, Widerruf, Verbrauch, Löschen; 2 Mobil-Tests Einrichtung und Projekt-KI mit Vorschau) |
| `scripts/validate_compose.sh` (inkl. ohne Ollama, `compose.offline.yaml`, Text-KI-Variablen und Secrets nur in `api`/`worker`, keine Schlüssel-Variablen in Produktiv-Dateien) | bestanden |
| shellcheck `scripts/*.sh` | bestanden |
| Docker-Test-Stack mit Test-Cloud-Schlüssel (GitHub Actions, Lauf [50256203289](https://github.com/MacNite/audio-story-extension/actions/runs/50256203289) für `a098622`) | bestanden: vier Images, API-Gesamtablauf über nginx 81 Prüfungen, interne Ollama erreichbar (Freigabeliste), Playwright Desktop + Mobil 28 bestanden, Sicherung/Wiederherstellung |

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
* Qualität der automatisch erzeugten Stimmvorgaben (Regeln und „Stimmen beschreiben“) mit echtem
  Qwen3-TTS VoiceDesign und einem echten Sprachmodell; die Tests prüfen nur Ablauf, Daten und Freigaben.
* Qualität der Sprechertrennung bei echten Hörbüchern und Hörspielen (Musik, Geräusche, Überlappungen);
  gemessen wurde nur mit synthetischen Stimmen. Anleitung für eigene Aufnahmen:
  [speaker-recognition-v2.md](speaker-recognition-v2.md#7-mit-der-eigenen-sammlung-messen).
* Ollama mit einem echten Qwen3-Modell (Rollen, Serienbibel, Szenen); in CI läuft nur eine Test-Ollama
  bzw. der Start des internen Ollama-Containers.
* **Echte externe Text-KI-Anbieter** (OpenAI, Anthropic, Gemini, OpenAI-kompatibel): Anfrageformate
  wurden gegen die Quelltexte der offiziellen SDKs geprüft (die Dokumentationsseiten von OpenAI, Google
  und Ollama waren aus der Entwicklungsumgebung nicht erreichbar), aber **nicht** live. Prüfung mit
  eigenem Schlüssel und eigener Kostenfreigabe: Workflow `textai-live.yml` (nur manuell, Umgebung
  `textai-live`, Secret `HOERWERK_TEXTAI_LIVE_KEY`) oder `python -m hoerwerk textai-live-check`
  ([text-ki.md](text-ki.md#prüfung-mit-echten-anbietern)). Danach Kosten in der Preistabelle prüfen.
* Schlüsseleingabe im Browser hinter einem echten HTTPS-Reverse-Proxy auf TrueNAS.
* Wiedergabe der M4B-Exporte (Kapitelmarken, Metadaten) in verbreiteten Hörbuch-Apps.
* Installation über die TrueNAS-Oberfläche (Apps → Discover → Install via YAML) auf echter Hardware.
* **Echte Freesound- und Openverse-APIs:** Anfrageformate, Lizenzangaben und OAuth-Ablauf wurden gegen
  die offiziellen Dokumentationsquellen geprüft (freesound.org war aus der Entwicklungsumgebung nicht
  erreichbar), getestet wurde nur gegen den Mock `scripts/fake_sound_providers.py`. Nötig: Suche,
  Vorschau und Import mit eigenem Freesound-Schlüssel und anonym bzw. mit Openverse-Zugang.
* Klangqualität der Geräuschmischung (Ducking, Schleifen, Hall) mit echten Stimmen und echten Geräuschen;
  Rechenzeit der Szenenvorschau und der Hörspielproduktion auf dem Zielserver.
* Bedienung der Zeitleiste und Prüfliste mit sehr vielen Folgen (getestet mit zwei kurzen Quellen).

### Aus der Codeprüfung offen

* **C03:** Veröffentlichte Images entstehen in einem zweiten Build. Ziel: einmal bauen, per Digest testen,
  als zusammengehörigen Satz freigeben.
* **M03:** Manifest mit Revision, Dateigrößen und Prüfsummen je Modell; bisher wird nur die Revision
  gegen die bestätigte Stimmversion geprüft.
* **M06:** Weitgehend umgesetzt: serverseitige Betriebsart „Nur lokal“ (Standard) sperrt alle externen
  Text-KI-Ziele samt Modelllisten und Tests, Zieladressen werden geprüft (Freigabeliste, DNS-Prüfung),
  `OLLAMA_NO_CLOUD=1`, Ollama-Cloud-Modelle gesperrt, `deploy/compose.offline.yaml` bzw. die TrueNAS-
  Anleitung entziehen allen Diensten außer `web` den Internetzugang. Offen: der Modell-Download
  (Hugging Face) nutzt weiterhin keine Freigabeliste, sondern ist an die Einrichtung gebunden.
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
* Ein Schwerlast-Auftrag gleichzeitig (bewusst, wegen RAM). Auch rein externe Text-KI-Aufträge belegen
  diesen Platz; sie warten deshalb während einer Synthese, obwohl sie lokal kaum RAM brauchen.
* Kosten externer Anbieter sind nur so genau wie die selbst gepflegte Preistabelle; ohne Eintrag zeigt
  Hörwerk „Kosten unbekannt“, mit aktivem Projektlimit wird dann nichts gesendet.
* Die Oberfläche ist auf Deutsch; Transkription und Synthese sind für Deutsch konfiguriert.

## CI-Läufe

| Commit | Lauf | Ergebnis |
| --- | --- | --- |
| `8043dcf` | [50112360341](https://github.com/MacNite/audio-story-extension/actions/runs/50112360341) | fehlgeschlagen – Frontend noch nicht eingecheckt, Ruff-Format in `gen_truenas.py` |
| `9f75bfc` | [50117251590](https://github.com/MacNite/audio-story-extension/actions/runs/50117251590) | fehlgeschlagen – shellcheck SC2015 in `restore.sh`, Extra `tts` fehlte für das TTS-Image |
| `ddcf01b` | [50137073466](https://github.com/MacNite/audio-story-extension/actions/runs/50137073466) | „Prüfen“ bestanden; „Bauen + Testen“: alle vier Images gebaut, Importprüfung scheiterte an numba im schreibgeschützten Container |
| `7150106` | [50142996846](https://github.com/MacNite/audio-story-extension/actions/runs/50142996846) | **bestanden** – Prüfen, Bauen + Testen, Veröffentlichen (GHCR: `latest`, `sha-7150106`) |
| `d7a45ee` | [50231787917](https://github.com/MacNite/audio-story-extension/actions/runs/50231787917) | fehlgeschlagen – interne Ollama im Test-Stack nicht in der Freigabeliste (neuer Zielschutz wirkte wie vorgesehen) |
| `a098622` | [50256203289](https://github.com/MacNite/audio-story-extension/actions/runs/50256203289) | **bestanden** – Prüfen, Bauen + Testen (Text-KI eingeschlossen); Veröffentlichen übersprungen (kein Standardzweig) |
| `8fbbd29` | [50371038932](https://github.com/MacNite/audio-story-extension/actions/runs/50371038932) (PR #5), [50370907731](https://github.com/MacNite/audio-story-extension/actions/runs/50370907731) (Push) | **bestanden** – Prüfen, Bauen + Testen (Test-Stack mit `fake-sound`, API-Gesamtablauf, Playwright inkl. Soundstudio); Veröffentlichen übersprungen (kein Standardzweig). Screenshots im Artefakt `e2e-berichte` |
