# Text-KI: lokal, hybrid oder extern

Hörwerk nutzt eine Text-KI für acht Aufgaben: **Rollen vorschlagen**, **Stimmen beschreiben**
(Stimmvorgaben im [Besetzungsabgleich](besetzung.md)), **Kapitel analysieren**, **Serienbibel
zusammenführen**, **Handlung planen**, **Szenen schreiben**, **Szene überarbeiten** und **Vertonung
planen** (Soundstudio, [soundstudio.md](soundstudio.md)).
Alles andere – Transkription (faster-whisper), Sprechertrennung (sherpa-onnx), Stimmen (Qwen3-TTS, Piper),
Mischung und Export (FFmpeg) – läuft **immer auf dem eigenen Server**. Audio, Hörproben, Stimmprofile,
Dateinamen, interne Pfade und Zugangsdaten werden nie an eine Text-KI übertragen.

Die Text-KI ist optional: Ein Skript lässt sich jederzeit manuell importieren, und alle sechs Schritte
funktionieren auch ohne Textgenerierung.

## Die drei Betriebsarten

| Betriebsart | Wofür | Was nach außen geht |
|---|---|---|
| **Nur lokal** (Standard) | Ollama auf dem Server oder im LAN | nichts – externe Anbieter werden nicht einmal für Tests oder Modelllisten kontaktiert |
| **Hybrid** | z. B. lokal analysieren, extern schreiben | nur die Aufgaben, die du einem externen Anbieter zuordnest, nur im freigegebenen Umfang |
| **Text-KI extern** | kein Ollama nötig | alle zugeordneten Textaufgaben, jeweils nach Vorschau und Freigabe |

Nach Installation **und** Update ist „Nur lokal“ eingestellt. Es werden keine Cloud-Konten oder Schlüssel
benötigt. Unterstützte Anbieter:

* **Ollama** (lokal oder im LAN) – inklusive „Modell herunterladen“
* **OpenAI** (Responses API, `store: false`, striktes JSON-Schema) – fester Host `api.openai.com`
* **Anthropic** (Messages API, strukturierte Ausgabe) – fester Host `api.anthropic.com`
* **Google Gemini** (Gemini API, JSON-Schema) – fester Host `generativelanguage.googleapis.com`
* **OpenAI-kompatibel** (eigener Server, z. B. vLLM, llama.cpp-Server, LM Studio) – nur mit Freigabe
  durch die Administration (siehe [Eigene Server](#eigene-server-freigabeliste))

### API-Abrechnung ist nicht dasselbe wie ein Chat-Abo

Für OpenAI, Anthropic und Gemini braucht Hörwerk einen **API-Schlüssel** aus der Entwicklerkonsole des
Anbieters. Abgerechnet wird nach Tokens über das API-Konto. Ein Abo für ChatGPT, Claude.ai oder die
Gemini-App enthält **keine** API-Nutzung und lässt sich hier nicht verwenden. Lege für Hörwerk am besten
einen eigenen Schlüssel mit Ausgabenlimit beim Anbieter an.

### Ohne API: „Externer Chat“ (Kopieren und Einfügen)

Wer keinen API-Schlüssel hat, kann die Schreibaufgaben trotzdem von einem größeren Modell erledigen lassen –
über die normale Chat-Oberfläche (auch kostenlose Zugänge). Hörwerk überträgt dabei **selbst nichts**:

1. **Paket erstellen** – Skript → Fassung → „Externer Chat“ (Handlungsplan, Szenen eines Kapitels),
   bei einer Szene „Externer Chat“ (Szene neu schreiben) oder in der Serienbibel „Externer Chat“
   (Serienbibel überarbeiten). Der Dialog zeigt die enthaltenen Datenarten; erst nach dem Häkchen
   „Ich möchte diese Daten selbst in einen externen Chat kopieren“ entsteht das Paket.
2. **Herunterladen oder kopieren** – eine Markdown-Datei mit denselben Anweisungen wie für die eingebaute
   Text-KI, der **ungekürzten** Freigabefassung der Serienbibel, Vorlage, Rollennamen, dem JSON-Schema,
   einem Beispiel und der Regel „nur ein ```json-Block“.
3. **In den Chat einfügen**, die Antwort (den JSON-Block) kopieren und in Hörwerk unter „Antwort
   einfügen“ einsetzen.
4. **Prüfen und übernehmen** – gleiche Prüfungen wie bei der eingebauten Text-KI (Schema, genaue
   Kapitelzahl, eindeutige Szenen-IDs, nur bekannte Rollen, keine Regie in eckigen Klammern im Text).
   Ungültige Antworten werden nie gespeichert; Hörwerk zeigt die Fehler und einen fertigen
   **Korrektur-Prompt** für denselben Chat.

Hinweise:

* **Kapitelweise statt szenenweise:** Ein Paket enthält alle noch fehlenden Szenen eines Kapitels. Ein
  großes Modell schreibt sie in einem Zug – mit besserem Zusammenhang als die lokale Einzelszenen-Schleife.
  Teilergebnisse (z. B. nur zwei von vier Szenen) werden übernommen; offene Szenen bleiben für das nächste
  Paket. Vorhandene Szenen werden nur mit „Vorhandene Szenen ersetzen“ überschrieben, manuell bearbeitete
  Blöcke bleiben erhalten.
* **Datenumfang:** wie „Nur geprüfte Zusammenfassungen und Schreibvorgaben“ (Freigabefassung der
  Serienbibel, Vorlage, Rollennamen, Handlungsplan, Skripttext). Transkripte, Dateinamen, Pfade, Audio,
  Stimmprofile und Schlüssel sind nie enthalten; das fertige Paket wird vor der Ausgabe mit demselben
  Ausgangswächter geprüft wie externe Anfragen. „Kapitel analysieren“ und „Rollen vorschlagen“
  (Transkriptausschnitte) gibt es bewusst nicht als Paket.
* **Berechtigung:** Pakete erstellen dürfen nur Konten mit „Externe Text-KI“ (Administration immer).
  Unabhängig davon gilt: Was du in einen Chat kopierst, verarbeitet dessen Anbieter nach seinen Regeln.
* **Herkunft:** Übernommene Blöcke tragen die Herkunft `external` (Kennzeichen „Externer Chat“),
  Handlungsplan und Serienbibel vermerken `external_chat` in ihrer Herkunft.
* API: `POST /api/script-versions/{id}/external/export|import`,
  `POST /api/projects/{id}/bible/external/export|import`. Inhalte stehen nur im Anfrage- bzw.
  Antworttext, nie in URLs oder Logs.

## Wann zum ersten Mal Daten übertragen werden und Kosten entstehen

Nie automatisch und nie beim Öffnen einer Seite. Projektdaten gehen erst an einen externen Anbieter, wenn
**alle** folgenden Punkte erfüllt sind:

1. Betriebsart „Hybrid“ oder „Text-KI extern“ (Einrichtung → KI-Anbieter),
2. eine externe Verbindung mit Schlüssel ist einer Aufgabe zugeordnet (global oder im Projekt),
3. der **Datenumfang des Projekts** erlaubt die Aufgabe (Projekt → KI-Einstellungen; Standard „Nur lokal“),
4. du startest den KI-Schritt bewusst, siehst die **Übertragungsvorschau** (Ziel, Modell, Datenarten,
   Umfang, Kostenschätzung, Textvorschau) und wählst „Nur diesen Auftrag freigeben“ oder
   „Für diese Aufgabe im Projekt merken“.

Vorher können nur zwei Dinge den Anbieter erreichen – beide ohne Projektdaten und nur in den
Betriebsarten Hybrid/extern: **Verbindung testen** und **Modelle abrufen** (beim Anbieter üblicherweise
kostenlos) sowie der ausdrücklich bestätigte **Schema-Test** mit erfundenem deutschem Beispieltext
(eine kurze, möglicherweise kostenpflichtige Anfrage; Ziel, Modell und Kosten werden vorher angezeigt).

## Bestehende Installation aktualisieren

Das Update übernimmt die bisherige Ollama-Einstellung (aus der Einrichtung bzw. `HOERWERK_OLLAMA_URL`
und `HOERWERK_LLM_MODEL`) als lokale Verbindung „Ollama (bisher)“ und ordnet sie allen sechs Aufgaben zu.
Am Verhalten ändert sich nichts, bis du selbst etwas umstellst. Eine früher im Browser eingetragene
Ollama-Adresse außerhalb der Freigabeliste bleibt gesperrt, bis du sie in der Einrichtung mit deinem
Passwort bestätigst.

* **Docker Compose:** `git pull`, `.env` mit `.env.example` vergleichen (neu: `HOERWERK_TEXTAI_ALLOWED_TARGETS`,
  `HOERWERK_TEXTAI_SECRETS_HOST_DIR`), `scripts/init-env.sh` (legt `secrets/textai/` an),
  `docker compose up -d --build`.
* **TrueNAS SCALE:** vorher sichern ([truenas.md, Abschnitt 8](truenas.md#8-updates-und-rollback)),
  die YAML mit `python3 scripts/gen_truenas.py --tag <version>` neu erzeugen (neu ist das schreibgeschützt
  eingebundene Verzeichnis `/mnt/DEIN_POOL/hoerwerk/secrets` für api und worker), deine Werte wieder
  eintragen, App → **Edit** → Save. Migrationen laufen beim Start.

Rollback: vorherigen Image-Tag eintragen **und** die Sicherung von vor dem Update einspielen
(die neue Datenbankrevision kennt die ältere Version nicht).

## Einrichtung „Lokal analysieren, extern schreiben“

Typischer Hybridbetrieb: Transkriptausschnitte bleiben auf dem Server (Rollen, Kapitelnotizen, Serienbibel
mit Ollama), nur die geprüfte Serienbibel und deine Schreibvorgaben gehen zum externen Schreibmodell.

1. Schlüssel als Secret-Datei hinterlegen (nächster Abschnitt), z. B. `hoerwerk_textai_key_openai`.
2. **Einrichtung → KI-Anbieter:** Betriebsart **Hybrid** wählen.
3. **Anbieter hinzufügen** → Typ (z. B. OpenAI), Name „OpenAI Schreiben“ → Anlegen.
4. **Schlüssel** → Server-Schlüssel `openai` zuordnen.
5. **Verbindung testen**. Ein grüner Test bestätigt Erreichbarkeit und Schlüssel, aber noch keine
   strukturierte Generierung.
6. **Modelle abrufen** → Modell suchen → „Als Standard“ (oder Modell-ID manuell eintragen).
7. Optional **Schema-Test**: Vorschau mit Ziel, Modell und Kosten, dann „Anfrage senden“.
8. **Einrichtung → Aufgabenzuordnung → Vorlage** „Lokal analysieren, extern schreiben“, externe Verbindung
   wählen → **Vorschau** → Speichern. Nichts wird ohne diesen Schritt geändert.
9. **Projekt → KI-Einstellungen → Datenumfang:** „Nur geprüfte Zusammenfassungen und Schreibvorgaben“.
10. **Projekt → KI-Einstellungen → Freigabefassung der Serienbibel** prüfen – genau diese Fassung wird
    beim Planen und Schreiben übertragen (abgeleitet aus der Bibel, ohne Quellenbezüge; bearbeitbar).
11. In Schritt 5 zeigt jede KI-Schaltfläche das Ziel, z. B. „Extern · OpenAI Schreiben · <Modell>“, und die
    Kostenschätzung. Beim Start erscheint die Übertragungsvorschau.

## API-Schlüssel sicher hinterlegen

Es gibt zwei erlaubte Wege. Gespeicherte Schlüssel werden **nie** an den Browser zurückgegeben – die
Oberfläche zeigt nur Status und Herkunft. Schlüssel erscheinen nicht in URLs, Logs, Fehlermeldungen,
SSE-Ereignissen, Auftragsparametern, der Warteschlange oder Sicherungen der Mediendaten.

### Weg 1 (empfohlen): Secret-Datei auf dem Server

Dateiname `hoerwerk_textai_key_<name>` (Kleinbuchstaben, Ziffern, `_`, `-`), Inhalt nur der Schlüssel.
Das Verzeichnis wird **schreibgeschützt und nur in `api` und `worker`** eingebunden – nicht in ASR, TTS,
Datenbank oder Web. In der Einrichtung erscheint `<name>` als „Server-Schlüssel“ zur Auswahl.

**TrueNAS SCALE** (Shell, als Administrator):

```sh
cd /mnt/DEIN_POOL/hoerwerk
sudo mkdir -p secrets                     # besser: eigenes Dataset „secrets“ (siehe Sicherung)
read -rs KEY && printf '%s' "$KEY" | sudo tee secrets/hoerwerk_textai_key_openai >/dev/null; unset KEY
sudo chown -R 568:568 secrets
sudo chmod 0500 secrets && sudo chmod 0400 secrets/hoerwerk_textai_key_*
```

`read -rs` liest den Schlüssel verdeckt ein, er landet nicht in der Shell-History. Neue oder ersetzte
Dateien werden ohne Neustart erkannt. **Docker Compose:** dasselbe in `./secrets/textai/`
(`HOERWERK_TEXTAI_SECRETS_HOST_DIR`), Eigentümer `HOERWERK_UID` (Standard 568).

Nie Schlüssel in die YAML, die `.env`, Compose-Dateien oder Git schreiben.

### Weg 2: Eingabe im Browser (verschlüsselt in PostgreSQL)

Die Eingabe ist nur möglich, wenn

* ein separater **Master-Schlüssel** auf dem Server liegt: Datei `hoerwerk_textai_master_key` im selben
  Secret-Verzeichnis (mind. 32 Zeichen, z. B. `openssl rand -base64 48`; lokal:
  `scripts/init-env.sh --textai-master-key`), und
* die Verbindung **HTTPS** ist (HTTPS-Reverse-Proxy mit `HOERWERK_COOKIE_SECURE=true`, siehe
  [truenas.md](truenas.md#https-variante-empfohlen-sobald-das-netz-nicht-vollständig-vertrauenswürdig-ist))
  oder direkt am Server über Loopback erfolgt.

Sonst bleibt die Eingabe gesperrt; Secret-Dateien funktionieren weiterhin. Verschlüsselt wird mit Fernet
(AES-128-CBC + HMAC-SHA256 aus der Bibliothek `cryptography`) mit Schlüsselkennung; der Schlüssel ist an
Verbindung und Ziel gebunden. Das Eingabefeld wird nach dem Speichern geleert.
Fehlt der Master-Schlüssel oder ist er falsch, bleiben die betroffenen Verbindungen gesperrt – lokale
Funktionen bleiben nutzbar.

### Schlüssel ersetzen, entfernen, Ziel ändern

* **Ersetzen:** Secret-Datei überschreiben bzw. in der Oberfläche „Schlüssel ersetzen“.
* **Entfernen:** „Schlüssel entfernen“; die Verbindung bleibt, sendet aber nichts mehr.
* **Adresse geändert:** Ein Schlüssel geht nie automatisch an ein neues Ziel. Gespeicherte Schlüssel
  werden beim Ändern der Adresse entfernt, Server-Schlüssel müssen neu zugeordnet werden.

### Master-Schlüssel sichern und rotieren

* Den Master-Schlüssel **getrennt** von Datenbank-Sicherungen aufbewahren (Passwortmanager oder
  Offline-Medium). Wer Datenbank-Dump und Master-Schlüssel zusammen hat, kann die Schlüssel entschlüsseln.
  `scripts/backup.sh` sichert das Secret-Verzeichnis nicht mit.
* **Rotation:** neuen Schlüssel als `hoerwerk_textai_master_key`, den bisherigen als
  `hoerwerk_textai_master_key_previous` ablegen, App neu starten, dann im API-Container
  `python -m hoerwerk textai-rotate-key` ausführen (gibt nur Anzahlen aus), danach die `_previous`-Datei
  löschen und neu starten.
* Master-Schlüssel verloren: gespeicherte Schlüssel sind nicht wiederherstellbar – in der Oberfläche
  neu eingeben oder auf Secret-Dateien wechseln.

## Eigene Server (Freigabeliste)

Für Ollama im LAN und OpenAI-kompatible Server legt die Administration genaue Ziele fest:

```
HOERWERK_TEXTAI_ALLOWED_TARGETS=192.168.1.30:8000=lokal,llm.example.org:443=extern
```

* Nur exakte `host:port`, keine Platzhalter. Die Adresse aus `HOERWERK_OLLAMA_URL` ist automatisch lokal
  freigegeben.
* `lokal` = Daten verlassen das eigene Netz nicht (HTTP erlaubt). `extern` = wie ein Cloud-Anbieter
  (Freigabe, Datenumfang, Kosten; HTTPS mit Zertifikatsprüfung).
* Hörwerk prüft die normalisierte Adresse und die tatsächlich aufgelösten IP-Adressen bei jeder
  Verbindung (auch nach DNS-Änderungen), folgt keinen Weiterleitungen und sendet keine Proxy-Header.
* Cloud-Anbieter haben feste offizielle Hosts; dort ist kein eigenes Adressfeld möglich.

## Aufgaben zuordnen und im Projekt überschreiben

**Einrichtung → Aufgabenzuordnung:** je Aufgabe Verbindung, Modell, optional lokaler Ersatz, dazu der
benötigte Datenumfang und der aktuelle Status. „Für alle übernehmen“ und die Vorlagen zeigen vorher eine
Vorschau; „Auf Standard zurücksetzen“ setzt alle Aufgaben auf den globalen Standard. Vorlagen ändern nie
Freigaben oder den Datenumfang eines Projekts.

**Projekt → KI-Einstellungen:** je Aufgabe erben, überschreiben oder zurücksetzen; angezeigt werden das
wirksame Ziel und seine Herkunft (Projekt, Aufgabenzuordnung, globaler Standard). Ein Projekt kann die
globale Sperre „Nur lokal“ nicht aufheben.

Datenumfang je Projekt:

| Datenumfang | erlaubt extern |
|---|---|
| Nur lokal (Standard) | nichts |
| Nur geprüfte Zusammenfassungen und Schreibvorgaben | Stimmen beschreiben, Handlung planen, Szenen schreiben, Szene überarbeiten, Vertonung planen |
| Auch genehmigte Transkriptausschnitte | zusätzlich Rollen vorschlagen, Kapitel analysieren, Serienbibel zusammenführen |

## Quellenart und Rollenvorgabe

Die Quellenart (Schritt 1) und „Nur vorhandene Rollen verwenden“ (Schritt 5) gelten für lokale Modelle, externe
Anbieter und den externen Chat gleich. Beide gehören zum geprüften Plan: Ändern sie sich, ist für externe Ziele eine
neue Freigabe nötig ([quellen-stimmen-rollen.md](quellen-stimmen-rollen.md)).

## Freigabe und Widerruf

* Die Übertragungsvorschau zeigt Ziel, Modell, Datenarten, Quellen (neutral als Q1, Q2 …), Umfang,
  Kosten und auf Wunsch den Text der ersten Anfrage. **Abbrechen** erzeugt keinen Auftrag.
* „Nur diesen Auftrag freigeben“ gilt einmal. „Für diese Aufgabe im Projekt merken“ gilt, bis sich Ziel,
  Modell, Quellenstand oder Datenumfang ändern.
* Die Freigabe ist serverseitig an den geprüften Plan gebunden; ohne passende Freigabe startet nichts.
* **Widerruf:** Projekt → KI-Einstellungen → Freigaben → „Widerrufen“ (oder alle). Weitere Anfragen
  laufender Aufträge werden gestoppt. Bereits übertragene Inhalte kann Hörwerk beim Anbieter nicht
  zurückholen.

## Modell wechseln

Verbindung → **Modelle abrufen** → „Als Standard“, oder je Aufgabe bzw. im Projekt ein Modell eintragen.
Hörwerk rät keine Modellnamen. Vorhandene Ergebnisse bleiben erhalten; Änderungen wirken erst beim nächsten
bewusst gestarteten Auftrag. Jeder Auftrag nennt danach das tatsächlich verwendete Ziel. Ein lokaler
Ersatz wird nur genutzt, wenn er ausdrücklich eingeschaltet ist (Standard: aus), und nur mit dem gewählten
lokalen Modell.

## Kosten kontrollieren

* Lokal: „lokal, keine API-Gebühr“. Extern unterscheidet Hörwerk **Schätzung**, **vom Anbieter gemeldet**
  und **unbekannt** – Unbekanntes wird nie als 0 gezählt.
* **Einrichtung → Verbrauch und Preise:** Übersicht je Anbieter/Modell/Projekt und eine versionierte, von dir
  gepflegte **Preistabelle** (Preis je 1 Mio. Eingabe-/Ausgabe-Tokens, mit Quelle und Stand). Ohne
  Eintrag zeigt Hörwerk „Kosten unbekannt“ statt eines geratenen Preises.
* **Projektlimit:** Projekt → KI-Einstellungen → Kostenlimit. Vor jeder Anfrage wird der Höchstbetrag
  atomar reserviert; reicht das Limit nicht, startet die Anfrage nicht. Bei aktivem Limit ohne
  hinterlegten Preis (oder in anderer Währung) wird nichts gesendet. Bricht eine Verbindung nach dem
  Senden ab (unklar, ob berechnet), bleibt die Reservierung bestehen, bis du den Eintrag unter
  Einrichtung → Verbrauch und Preise („Ausgang unklar – Betrag bleibt reserviert“) mit „Als verbraucht buchen“
  oder „Nicht berechnet – freigeben“ klärst. Bis dahin wird dieselbe Anfrage nicht erneut gesendet.
* Das Ausgabenlimit beim Anbieter selbst ist die zweite Sicherung.

## Fehler und Abhilfe

Fehler nennen eine konkrete Abhilfe: **Schlüssel ersetzen**, **Verbindung prüfen**, **Modell wechseln**,
**Datenumfang prüfen**, **Budget prüfen**, **Verbrauch klären**, **Lokal fortsetzen** oder
**Freigabe prüfen**.
Wiederholt wird nur bei vorübergehenden Fehlern (Rate-Limit, Überlastung) mit begrenzter Wartezeit; eine
Anfrage, deren Ergebnis nach dem Senden unklar ist, wird nicht automatisch erneut gesendet. Späte
Ergebnisse überschreiben keine manuellen Änderungen.

## Betrieb ohne Ollama

`COMPOSE_PROFILES=` und `HOERWERK_OLLAMA_URL=` (leer) bzw. auf TrueNAS
`deploy/truenas/hoerwerk-ohne-ollama.yaml`. Dann gibt es keine lokale Text-KI: Textaufgaben laufen nur
über externe Anbieter (Betriebsart „Text-KI extern“) oder entfallen (manueller Skriptimport). Fehlendes
Ollama blockiert keine anderen Schritte.

## „Nur lokal“ zusätzlich per Netzwerk absichern

Die Betriebsart „Nur lokal“ wird serverseitig erzwungen. Wer zusätzlich eine Netzwerkregel möchte, trennt
nach dem Modelldownload die Anwendung vom ausgehenden Netz:

* **Docker Compose:** `docker compose -f compose.yaml -f deploy/compose.offline.yaml up -d`
  (api, worker, worker-asr, worker-tts und die interne Ollama hängen dann nur noch im internen Netz).
* **TrueNAS:** in der installierten App-YAML bei `api`, `worker`, `worker-asr`, `worker-tts` (und
  `ollama`) `networks: [internal, egress]` durch `networks: [internal]` ersetzen → Save.

Modell-Installation (Einrichtung → System und Modelle bzw. „Modell herunterladen“ bei Ollama) braucht ausgehenden Zugang, der
laufende lokale Betrieb nicht. Für Modell-Updates oder externe Anbieter die Regel vorübergehend
zurücknehmen. Eine externe Ollama-Instanz im LAN ist mit dieser Regel nicht erreichbar.

## Sicherung und Wiederherstellung

* Profile, Zuordnungen, Freigaben, Verbrauch und verschlüsselte Schlüssel liegen in PostgreSQL und sind
  in jeder Datenbanksicherung enthalten ([backup.md](backup.md)).
* Secret-Dateien und Master-Schlüssel getrennt sichern (siehe oben). Auf TrueNAS `secrets` als eigenes
  Dataset anlegen und von Replikationen auf fremde Systeme ausnehmen.
* Nach einer Wiederherstellung ohne Master-Schlüssel sind gespeicherte Schlüssel gesperrt; lokale
  Funktionen laufen weiter.

## Prüfung mit echten Anbietern

Automatische Tests verwenden ausschließlich einen Test-Server mit erfundenen Antworten und Testschlüsseln.
Für eine bewusste Prüfung mit einem echten Anbieter gibt es den manuellen Workflow
`.github/workflows/textai-live.yml` bzw. im API-Container
`python -m hoerwerk textai-live-check --kind openai --model <modell> --ich-bestaetige-kosten`
(Schlüssel aus dem Server-Slot `live`; erfundene Beispieldaten; höchstens drei kurze Anfragen; Ausgabe
nur Status und Token-Zahlen). Das kann Kosten verursachen.
