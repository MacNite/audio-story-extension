# Hörspiel-Soundstudio

Das Soundstudio ist ein **optionaler** Schritt zwischen Skript und Produktion. Es plant Geräusche,
Atmosphären und Musik aus dem freigegebenen Skript, sucht passende Dateien in der eigenen Bibliothek und –
nur nach ausdrücklicher Freigabe – bei Freesound und Openverse, und mischt sie in der Produktion unter die
Stimmen. Für Hörbücher bleibt alles wie bisher: Dort ist das Soundstudio aus und blockiert nichts.

* Standard nach Installation und Update: **Nur lokal** – keine Online-Geräuschsuche.
* Die KI plant nur **was** und **wann** (Beschreibung, englischer Suchbegriff, Anker). Sie wählt nie
  Dateien und erfindet keine URLs; Dateien kommen ausschließlich aus der Bibliothek oder von den Anbietern.
* Die Automatik umgeht keine Kontrolle: Online-Suche nur mit Freigabe, Lizenzen nach Projektrichtlinie,
  Freigabe des Plans immer durch einen Menschen.

## Projekttypen und Schritte

| Projekttyp | Soundstudio | Voreinstellung |
|---|---|---|
| **Hörbuch** | aus (Schritt 6 „optional“) | Erzähler und Figurenstimmen wie bisher |
| **Hörspiel** | an | Geräusche und Atmosphäre an, Musik aus, automatische Planung und Suche an |

Beim Anlegen eines Projekts wird der Typ gewählt (bei „Hörspiel“ mit den Optionen Geräusche, Atmosphäre,
Musik und automatische Planung). Typ und Optionen lassen sich später im Soundstudio unter
**Einstellungen** ändern; ein Hörbuch kann das Soundstudio auch einfach einschalten. Bestehende Projekte
werden bei der Migration als Hörbuch geführt.

Die sieben Schritte: 1 Quellen · 2 Transkript · 3 Sprecher & Hörproben · 4 Stimmenstudio · 5 Skript ·
**6 Soundstudio (optional)** · 7 Produktion. Adressen verwenden jetzt Schlüssel
(`/projekte/<id>/schritt/soundstudio`); alte Lesezeichen mit Zahlen werden umgeleitet (die alte „6“ ist
die Produktion).

## Ablauf

1. **Skript freigeben** (Schritt 5). Geräusche werden an stabilen Skriptblöcken verankert. Ist
   „Automatische Geräuschplanung“ eingeschaltet, startet die Freigabe die Planung sofort – aber nur, wenn
   die Aufgabe *Vertonung planen* vollständig **lokal** läuft. Würde sie Skriptauszüge an einen externen
   Text-KI-Anbieter senden, wartet sie auf den Knopf *Hörspiel automatisch vertonen* mit Übertragungsvorschau
   und Freigabe.
2. **Hörspiel automatisch vertonen** (Knopf im Bereich *Automatik*):
   * plant alle noch nicht analysierten Szenen (KI-Aufgabe *Vertonung planen* oder regelbasiert aus den
     Regieanweisungen und Geräuschangaben des Skripts),
   * sucht danach passende Dateien (lokal → Freesound → Openverse),
   * übernimmt je nach Automatisierungsstufe sicher passende Treffer.
   Fortschritt (analysierte Szenen, laufende Aufträge) ist sichtbar; jeder Teilschritt lässt sich auch
   einzeln auslösen („Fehlende Szenen analysieren“, „Alle Szenen neu analysieren“, „Geräusche suchen“).
3. **Geräuschregie** prüfen: Ereignisse je Szene mit Art, Anker, Priorität, Begründung, Konfidenz,
   zugewiesener Datei und Lizenz. Nicht übernommene Vorschläge der KI (z. B. nur erinnerte Geräusche)
   stehen mit Begründung unter „nicht übernommen“. Mehrfachauswahl für Bestätigen, Übernehmen,
   Überspringen, Stummschalten, Verwerfen.
4. **Zeitleiste**: Mehrspuransicht (Erzähler, Figuren, Geräusche, Atmosphäre, Musik) mit Zoom, Lineal,
   Wiedergabekopf, Verschieben und Trimmen per Maus/Touch oder Tastatur, Schnellformular für Lautstärke,
   Panorama, Blenden, Loop, Ducking und Stumm, Mute/Solo je Spur. „Szenenvorschau erzeugen“ synthetisiert
   die Szene und zeigt dann **tatsächliche** statt geschätzter Zeiten; Mute/Solo wirken auf die Stems der
   Vorschau.
5. **Freigabe**: *Als geprüft markieren* → *Vertonung freigeben*. Blockierend sind veraltete Ereignisse,
   erforderliche Ereignisse ohne Datei, fehlende oder veränderte Dateien und unzulässige Lizenzen. Mit
   „Vor Übernahme manuell bestätigen“ (Standard) blockieren außerdem **automatisch übernommene** Dateien,
   bis ein Mensch sie angehört und bestätigt hat (einzeln oder gesammelt über „… automatisch übernommene
   Geräusche bestätigen“). Offene normale/optionale Ereignisse dürfen nur nach ausdrücklicher Bestätigung
   übersprungen werden.
6. **Produktion** (Schritt 7) mischt den freigegebenen, eingefrorenen Stand. Ohne Freigabe ist der Start
   gesperrt – außer man wählt ausdrücklich „Ohne Geräusche, Atmosphäre und Musik produzieren“ (der Server
   prüft das unabhängig von der Oberfläche).

### Automatisierungsstufen

| Stufe | Planung | Suche | Übernahme |
|---|---|---|---|
| Manuell | nur auf Anforderung | nur auf Anforderung | nur von Hand |
| Unterstützt (Standard) | automatisch möglich | automatisch | du wählst aus |
| Automatisch | automatisch | automatisch | sicher passende Treffer ab der Mindestkonfidenz (Standard 0,75) und nur mit automatisch zulässiger Lizenz (nie NC, nie unbekannt/„andere“) |

Freigeben muss in jeder Stufe ein Mensch. Der Knopf *Hörspiel automatisch vertonen* sucht immer nach
der Planung; online (Freesound/Openverse) nur, wenn „automatische Online-Geräuschsuche“ an ist oder die
Stufe *Automatisch* gewählt ist – und stets nur nach Einrichtung und Freigabe.

## KI-Aufgabe „Vertonung planen“

Die Aufgabe `sound_design` läuft über die bestehende Text-KI-Architektur (Zuordnung je Aufgabe, Plan,
Übertragungsvorschau und Freigabe bei externen Anbietern, Budget, Verbrauch). In der Vorlage
„Lokal analysieren, extern schreiben“ bleibt sie lokal. Je Szene bekommt die KI nur die Skriptblöcke dieser
Szene (Rolle, Text, Regie) und antwortet nach einem JSON-Schema. Der Server prüft jede Antwort:

* **Tatsächlich hörbar** vs. **erwähnt/erinnert/geträumt/metaphorisch** – nur Tatsächliches wird vertont;
  Verworfenes wird mit Begründung protokolliert.
* Keine Übervertonung: Ereignisse je Szene sind nach Intensität begrenzt (*Minimalistisch*, *Ausgewogen*,
  *Atmosphärisch*, *Filmisch*); Dubletten, abgeschaltete Arten und zu dichte optionale Vorschläge werden
  verworfen.
* Findet sich das zitierte Beleg-Zitat nicht im Block, sinkt die Konfidenz.
* Suchbegriffe müssen kurzes ASCII-Englisch sein (höchstens 8 Wörter); Antworten mit ungültigen
  Blockverweisen oder Suchbegriffen werden zurückgewiesen und neu angefordert.

Neuanalyse ersetzt nur unbestätigte KI-Vorschläge. **Manuelle, bestätigte und verworfene Ereignisse bleiben
erhalten.**

Das Verfahren „Regieanweisungen“ braucht keine Text-KI: Es erkennt typische Geräuschangaben in den
Regieanweisungen der Skriptblöcke (z. B. „Tür knarrt“, „Regen“, „Stille“) über feste Muster und ist damit
auch ganz ohne Ollama nutzbar.

### Ereignisse und Anker

Arten: Geräusch, Foley, Atmosphäre, Übergang, Musik, Stille. Anker: vor dem Block, mit Blockbeginn,
während des Blocks, nach dem Block, mit Satzbeginn, nach dem Satz, mit Szenenbeginn, zum Szenenende,
absolute Zeit. Dazu Versatz, Dauer, Endblock (für durchgehende Flächen), Lautstärke, Panorama, Blenden,
Hall (Raum, Halle, draußen), Schnitt (Anfang/Ende), Loop, Ducking, Stumm, Priorität.

Ereignisse hängen an **stabilen Block-IDs**. Ändert sich ein Block in einer neuen Skriptfassung, werden
betroffene Ereignisse als **veraltet** markiert; manuelle und bestätigte Ereignisse werden in den Plan der
neuen Fassung übernommen. Pläne haben die Status *Entwurf*, *geprüft*, *freigegeben* (eingefroren) und
*archiviert*; jede Änderung an einem geprüften oder freigegebenen Plan setzt ihn auf *Entwurf* zurück.

## Geräuschquellen und Suche

Reihenfolge: **lokale Bibliothek → Freesound → Openverse → manuell**.

1. Suchbegriffe in Stufen: Hauptbegriff, Alternativen der KI, vereinfachte Begriffe, Kategorie.
2. Jeder Treffer wird bewertet: Inhalt (Schlagworte, Titel, Beschreibung), Dauer passend zur Art,
   Lizenz (CC0/PD vor BY vor BY-SA), Qualität (Abtastrate, Stereo für Atmosphären, Bewertung, Downloads),
   Bonus für bereits lokal vorhandene und loopfähige Dateien.
3. Reicht die lokale Bibliothek, wird nicht online gesucht (Hybrid). Bei „Online“ werden alle Quellen
   gemeinsam durchsucht.
4. Fällt ein Anbieter aus (Fehler, Zeitüberschreitung, Ratenbegrenzung, Anmeldung, keine Treffer), wird auf
   den nächsten ausgewichen. Der **Ausweichgrund** steht am Ereignis („Ausweichen auf Openverse:
   Freesound nicht erreichbar“). Ein Ausfall verändert den Plan nie – Ereignisse bleiben offen.
5. Treffer werden 7 Tage zwischengespeichert (`HOERWERK_SOUND_CACHE_HOURS`), Anfragen je Anbieter sind
   unterhalb der dokumentierten Limits gedrosselt.

Es wird nur über die dokumentierten APIs gearbeitet (Freesound APIv2, Openverse API v1) – kein Scraping,
keine Umgehung von Anmeldung, Download-Beschränkungen oder Limits.

### Freesound

* API-Schlüssel (Token) für Suche und Vorschau-Downloads (MP3/OGG in Vorschauqualität).
* Optional OAuth2 mit einer eigenen Freesound-API-Anwendung für Originaldateien: Einrichtung →
  Soundstudio → „Mit Freesound verbinden“, Code eingeben. Tokens werden verschlüsselt gespeichert und
  erneuert.
* Lizenzen: CC0, CC BY, CC BY-NC (und veraltete Sampling+-Varianten werden als NC behandelt).

### Openverse

* Ohne Anmeldung nutzbar (anonyme Limits), mit eigener Client-ID/-Secret höhere Limits.
* Ausweichquelle für Freesound; Duplikate (Freesound-Einträge in Openverse) werden erkannt und bevorzugt
  über die Originalquelle bezogen.

### Lokale Bibliothek

* Eigene Uploads (MP3, M4A, WAV, FLAC, OGG) mit Pflichtangaben: Titel, Lizenz, bei Namensnennung Urheber,
  und **Rechtebestätigung** (serverseitig erzwungen).
* Importierte Online-Dateien mit vollständigen Lizenz- und Herkunftsangaben.
* Dateien liegen inhaltsadressiert unter `/data/sound-library/` (gleiche Inhalte nur einmal), mit
  Prüfsumme, Dauer, Format, Abtastrate und Kanälen; „Prüfen“ vergleicht die Prüfsumme erneut. „Aufräumen“ entfernt nicht verwendete Dateien; verwendete Dateien
  lassen sich nicht löschen.
* Sichtbarkeit: privat (nur eigenes Konto) oder für alle Benutzer. Die Nutzungsliste zeigt nur Projekte,
  die das Konto sehen darf.

## Lizenzen und Credits

| Code | Bedeutung | automatisch übernehmbar |
|---|---|---|
| `cc0`, `pdm` | gemeinfrei | ja |
| `by` | Namensnennung | ja (Credits) |
| `by-sa` | Namensnennung, gleiche Bedingungen | ja, wenn im Projekt zugelassen (Standard an) |
| `by-nc`, `by-nc-sa` | nicht kommerziell | **nie automatisch**; manuell nur in nicht kommerziellen Projekten mit „NC zulassen“ |
| `…-nd` | keine Bearbeitung | nie (Mischen ist eine Bearbeitung) |
| `own` | eigene Aufnahme | ja |
| `other`, `unknown` | sonstige/unbekannt | nie ungeprüft; „andere“ nur nach ausdrücklicher Lizenzbestätigung in der Bibliothek |

Die Lizenzrichtlinie gilt je Projekt (Einstellungen → *Lizenzen*). Die Produktion legt den Exporten
**nur für tatsächlich verwendete Dateien** bei: `credits.txt`, `credits.json`, `lizenzen.md`,
`lizenzen.html` (Titel, Urheber, Lizenz mit Link, Quelle, Hinweis auf Bearbeitung im Mix).

## Datenschutz und Online-Zugriffe

Online-Suche ist nur möglich, wenn **alle** Bedingungen erfüllt sind – geprüft auf dem Server bei jeder
Suche, jeder Vorschau und jedem Import:

1. Betriebsart der Installation *Hybrid* oder *Online* (Administration, Einrichtung → Soundstudio),
2. keine globale Offline-Sperre (`HOERWERK_SOUND_OFFLINE`, gesetzt von `deploy/compose.offline.yaml`),
3. das Konto hat die Berechtigung „Online-Geräuschsuche“ (Administration → Benutzer; Admins immer),
4. das Projekt hat die Online-Suche ausdrücklich freigegeben (Einstellungen → *Online-Geräuschsuche*,
   mit Anzeige der übertragenen Daten vor der ersten Suche; jederzeit widerrufbar),
5. der Anbieter ist eingeschaltet und – bei Freesound – ein Schlüssel hinterlegt.

**Übertragen werden ausschließlich** kurze englische Geräuschsuchbegriffe, gewünschte Dauer und
Lizenzfilter. **Nie übertragen** werden Hörbuch- oder Audiodateien, Stimmprofile, Skripttexte,
Figurennamen oder Projektnamen. Die Betriebsart der Text-KI ist davon unabhängig.

### Download-Schutz

* Nur HTTPS, nur freigegebene Hosts (Freesound, Openverse und deren Datei-Hosts; zusätzliche über
  `HOERWERK_SOUND_DOWNLOAD_HOSTS`), Prüfung **jeder** Weiterleitung (höchstens 3).
* Keine privaten, Loopback-, Link-Local- oder internen Adressen; die aufgelöste IP wird festgehalten
  (Schutz vor DNS-Rebinding).
* Download-URLs der Anbieter werden nicht ungeprüft übernommen; Vorschau und Import beziehen URLs nur
  aus dem serverseitigen Trefferregister bzw. erneut vom Anbieter.
* Größen- und Zeitgrenzen (`HOERWERK_SOUND_MAX_DOWNLOAD_BYTES`, `…_TIMEOUT_SECONDS`), Prüfung des
  Dateiinhalts (nicht nur der Endung), Analyse mit FFprobe, Dauergrenze, atomare Ablage, Prüfsumme.
* Externe Metadaten und Beschreibungen gelten als nicht vertrauenswürdig (Länge begrenzt, als Text
  dargestellt).

### Schlüssel

Wie bei der Text-KI (siehe [text-ki.md](text-ki.md)): als Datei im Secret-Ordner
(`hoerwerk_sound_key_freesound`, `hoerwerk_sound_key_freesound_client_secret`,
`hoerwerk_sound_key_openverse_client` als JSON mit `client_id`/`client_secret`), als Umgebungsvariable `HOERWERK_SOUND_KEY_<NAME>` (nur `api` und
`worker`) oder in der Einrichtung verschlüsselt gespeichert (Master-Schlüssel der Text-KI). Schlüssel
erscheinen nie im Browser, in Logs, SSE-Ereignissen, Auftragsparametern oder Fehlermeldungen; die
Oberfläche zeigt nur die Herkunft.

## Mischung

FFmpeg, nur CPU, kapitelweise mit Checkpoints (Fortsetzen nach Neustart):

* Platzierung anhand der **tatsächlichen** Satzdauern nach der Synthese. Effekte vor/nach einem Block
  bekommen Platz: Pausen werden bei Bedarf verlängert (höchstens 4 s), Sprache wird nie überdeckt.
* Busse: Einzeleffekte (Pegel, Panorama, Blenden, Hall, Begrenzer) und Flächen (Atmosphäre, Musik) mit
  **Ducking** unter Sprache (Sidechain); bewusste Stille dämpft die Flächen.
* Lange Atmosphären laufen über eine nahtlose Schleife (Überblendung, zwischengespeichert).
* Danach das bestehende Mastering (Lautheit, Begrenzer) und die Exporte M4B, MP3, WAV.
* Die Szenenvorschau verwendet dieselbe Mischung und liefert zusätzlich Stems (Erzähler, Figuren,
  Geräusche, Atmosphäre, Musik). Die Mischung lässt sich in der Zeitleiste als MP3 herunterladen.

Aufträge: `sound_design` (Text-KI), `sound_search`, `sound_download` (leichte Warteschlange),
`sound_preview` (Schwerlast, über den Semaphor wie die Produktion).

## Konfiguration

| Variable (nur `api`/`worker`) | Standard | Bedeutung |
|---|---|---|
| `HOERWERK_SOUND_OFFLINE` | `false` | sperrt jede Online-Geräuschsuche (compose.offline setzt `true`) |
| `HOERWERK_SOUND_DOWNLOAD_HOSTS` | leer | zusätzliche Download-Hosts (`.beispiel.org` = mit Subdomains) |
| `HOERWERK_SOUND_LIBRARY_MAX_BYTES` | 20 GiB | Grenze der Geräuschbibliothek |
| `HOERWERK_SOUND_MAX_DOWNLOAD_BYTES` | 200 MiB | Grenze je Download |
| `HOERWERK_SOUND_MAX_DURATION_SECONDS` | 1800 | längste importierbare Datei |
| `HOERWERK_SOUND_TIMEOUT_SECONDS` / `…_DOWNLOAD_TIMEOUT_SECONDS` | 20 / 300 | Zeitgrenzen |
| `HOERWERK_SOUND_CACHE_HOURS` | 168 | Zwischenspeicher für Suchergebnisse |
| `HOERWERK_SOUND_FREESOUND_PER_MINUTE` / `…_OPENVERSE_PER_MINUTE` | 50 / 20 | eigene Drosselung |
| `HOERWERK_SOUND_TEST_BASE` | leer | **nur Testmodus**: alle Anbieter gegen einen lokalen Mock |

TrueNAS: die Variablen stehen im Block `x-sound-env` der YAML-Dateien (erzeugt von
`scripts/gen_truenas.py`).

## Tests

* Unit- und Integrationstests (`backend/tests/unit/test_sound.py`,
  `backend/tests/integration/test_sound_flow.py`): Lizenzrichtlinie, Download-Schutz (SSRF,
  Weiterleitungen, Rebinding, Typen, Größen), Bewertung, Ausweichen, KI-Antwortprüfung, Anker,
  Mischung mit echtem FFmpeg, Freigaben, Rechte.
* `scripts/fake_sound_providers.py`: Mock für Freesound und Openverse (dokumentierte Formate, synthetische
  Audiodateien, gezielte Ausfälle). Im Test-Stack als Dienst `fake-sound`, lokal über
  `scripts/dev-local.sh`.
* `backend/tests/e2e/api_flow.py`: Hörspiel-Gesamtablauf inkl. Openverse-Ausweichen, Szenenvorschau,
  Mehrspur-Produktion und Credits; prüft über die Mock-Statistik, dass nur Suchbegriffe übertragen werden.
* `frontend/e2e/workflow.soundstudio.desktop.spec.ts`: Oberfläche (Projekttyp, Einrichtung,
  Online-Freigabe, Automatik, Regie, Bibliothek-Upload, Zeitleiste, Freigabe, Produktion mit Credits).

In CI gibt es **keine** echten Schlüssel und keine Anfragen an echte Anbieter. Eine Prüfung gegen die
echten APIs von Freesound und Openverse ist manuell nötig (siehe [status.md](status.md)).
