# Hörwerk Studio auf TrueNAS SCALE (nur CPU)

Diese Anleitung installiert Hörwerk Studio als eigene App aus einer YAML-Datei mit fertigen Images aus
der GitHub Container Registry. Es wird kein Git-Checkout, kein Dockerfile und kein Build auf dem NAS
benötigt. Vorausgesetzt wird TrueNAS SCALE mit Docker-basierten Apps (24.10 „Electric Eel“ oder neuer).

| Datei | Wann |
|---|---|
| [`deploy/truenas/hoerwerk-intern-ollama.yaml`](../deploy/truenas/hoerwerk-intern-ollama.yaml) | Ollama läuft mit im Stack (einfachste Variante) |
| [`deploy/truenas/hoerwerk-extern-ollama.yaml`](../deploy/truenas/hoerwerk-extern-ollama.yaml) | Ollama läuft schon woanders im LAN (anderer Rechner oder eigene App) |
| [`deploy/truenas/hoerwerk-ohne-ollama.yaml`](../deploy/truenas/hoerwerk-ohne-ollama.yaml) | Ganz ohne Ollama: Text-KI nur über einen externen Anbieter oder gar nicht (Skript manuell importieren) |

Alle drei Dateien werden aus [`scripts/gen_truenas.py`](../scripts/gen_truenas.py) erzeugt und in CI auf
Gültigkeit geprüft. Ändern Sie sie nie von Hand im Repository, sondern über den Generator.

> **Text-KI:** Nach Installation und Update arbeitet Hörwerk **nur lokal** (Ollama). Externe
> Text-KI-Anbieter (OpenAI, Anthropic, Google Gemini, OpenAI-kompatible Server) sind optional und
> werden erst in der Weboberfläche eingeschaltet. Audio (Transkription, Sprecheranalyse, Stimmen,
> Synthese, Export) bleibt immer auf dem NAS. Einzelheiten, API-Schlüssel, Freigaben und Kosten:
> [text-ki.md](text-ki.md).

> **Hörspiel-Soundstudio:** Die Online-Geräuschsuche (Freesound, Openverse) ist nach Installation und
> Update gesperrt (Modus „Nur lokal“) und wird nur in der Einrichtung freigegeben; übertragen werden dann
> ausschließlich Suchbegriffe. Einstellungen stehen im Block `x-sound-env` (`HOERWERK_SOUND_OFFLINE`
> sperrt die Online-Suche vollständig, `HOERWERK_SOUND_LIBRARY_MAX_BYTES` begrenzt die Geräuschbibliothek
> unter `hoerwerk/data/sound-library`). Freesound-Schlüssel wie die Text-KI-Schlüssel als Datei
> `hoerwerk_sound_key_freesound` in `hoerwerk/secrets` (Eigentümer 568, Rechte 0400) oder in der
> Einrichtung. Einzelheiten: [soundstudio.md](soundstudio.md).

> **Wichtig zur Rechenleistung:** Alles läuft auf der CPU. Transkription, Stimmdesign und vor allem die
> Sprachsynthese mit Qwen3-TTS sind auf CPUs langsam. Hörwerk misst die tatsächliche Geschwindigkeit
> Ihres Servers mit einer Probesynthese und zeigt erst danach eine Laufzeitschätzung. Dieses Dokument
> nennt bewusst keine erfundenen Zeiten; messen Sie mit dem [Abnahmetest](abnahme.md).

---

## 1. Voraussetzungen prüfen

* **RAM:** Für den vollen Funktionsumfang (Qwen3-TTS 1.7B VoiceDesign + Ollama mit `qwen3:4b`) sollten
  mindestens 16 GB frei für Apps verfügbar sein, besser 32 GB. Es läuft immer nur **ein**
  rechenintensiver Auftrag gleichzeitig (Ollama eingeschlossen), damit sich die Modelle den Speicher
  nicht gegenseitig wegnehmen. Die Speichergrenzen je Container stehen in der YAML (`deploy.resources`)
  und lassen sich anpassen.
* **Wenig RAM (unter 16 GB für Apps):** Modelle nicht im Speicher halten, sondern zwischen den
  Arbeitsschritten entladen: `HOERWERK_LLM_KEEP_ALIVE: "0"` (Ollama entlädt das Sprachmodell direkt nach
  jeder Antwort – gilt auch für eine externe Ollama-Instanz) und `HOERWERK_MODEL_IDLE_UNLOAD_SECONDS: "60"`
  (Whisper, Sprecheranalyse, Qwen3-TTS und Piper werden nach einer Minute Leerlauf freigegeben). Das kostet
  bei jedem Schrittwechsel Ladezeit, senkt aber die gleichzeitige Belegung. Maßgeblich ist der
  **Spitzenwert aller Container zusammen** plus Reserve für TrueNAS und den ZFS-Cache: während eines
  Abnahmelaufs mit `sudo docker stats` beobachten (siehe [Abnahme](abnahme.md)).
* **CPU:** x86-64 (linux/amd64). Mehr Kerne verkürzen Transkription und Synthese. Die Zahl der Threads
  je Auftrag steuert `HOERWERK_CPU_THREADS` (Standard 4).
* **Speicherplatz:** Modelle ca. 8–10 GB (Whisper small, sherpa-onnx, Qwen3-TTS 0.6B + 1.7B, Piper,
  Ollama `qwen3:4b`), dazu Ihre Hörbücher und Arbeitsdateien (Analyse-WAVs, Hörproben, Renderings,
  Exporte) – grob das Drei- bis Vierfache der Hörbuchgröße.
* **Wenig RAM ohne Ollama:** Mit `hoerwerk-ohne-ollama.yaml` entfällt der Speicherbedarf des
  Sprachmodells; die Text-KI-Aufgaben laufen dann über einen externen Anbieter oder entfallen.
* **Internet:** Im Betriebsmodus „Nur lokal“ nur für das Herunterladen der Images und – einmalig – der
  Modelle; danach arbeitet die Anwendung offline. Erst wenn Sie in der Einrichtung einen externen
  Text-KI-Anbieter einschalten und eine Übertragung freigeben, verbinden sich `api`/`worker` mit genau
  diesem Anbieter. Es gibt keine Telemetrie.

## 2. Datasets anlegen

Unter **Datasets** im gewünschten Pool ein Eltern-Dataset `hoerwerk` und darunter je ein Kind-Dataset
anlegen (Dataset-Preset „Apps“ bzw. „Generic“):

| Dataset | Inhalt | Container-Pfad |
|---|---|---|
| `hoerwerk/media` | Hörbücher, Transkripte, Stimmen, Renderings, Exporte | `/data` |
| `hoerwerk/models` | Whisper-, sherpa-onnx-, Qwen3-TTS- und Piper-Modelle | `/models` |
| `hoerwerk/postgres` | Datenbank | `/var/lib/postgresql/data` |
| `hoerwerk/redis` | Auftragswarteschlange (Valkey) | `/data` (im Redis-Container) |
| `hoerwerk/ollama` | Ollama-Sprachmodelle (nur bei interner Ollama-Variante) | `/ollama` |
| `hoerwerk/secrets` | *Optional:* Text-KI-API-Schlüssel und Master-Schlüssel als Dateien | `/run/secrets/hoerwerk` (schreibgeschützt, nur `api` und `worker`) |

`hoerwerk/secrets` dürfen Sie leer lassen (die App legt das Verzeichnis sonst beim Start an). Ein eigenes
Dataset ist sinnvoll, weil Sie es dann getrennt von den Medien sichern und mit engeren Rechten versehen
können (siehe unten und [text-ki.md](text-ki.md#api-schlüssel-sicher-hinterlegen)).

### Berechtigungen

Alle Container laufen als unprivilegierter Benutzer **`apps` (UID 568, Gruppe 568)** – nie als root,
ohne zusätzliche Capabilities, mit schreibgeschütztem Root-Dateisystem.
Deshalb müssen die Datasets diesem Benutzer gehören:

1. Dataset `hoerwerk` → **Edit Permissions** (bzw. *Berechtigungen bearbeiten*).
2. Eigentümer **User: apps**, **Group: apps** setzen, „Apply User/Group“ aktivieren,
   **„Apply permissions recursively“** (auf alle Kind-Datasets anwenden) aktivieren.
3. Rechte: Eigentümer Lesen/Schreiben/Ausführen, Gruppe Lesen/Ausführen, Andere: keine (`750`).

Alternativ in der TrueNAS-Shell (Pool-Namen ersetzen):

```sh
sudo chown -R 568:568 /mnt/DEIN_POOL/hoerwerk
sudo chmod 750 /mnt/DEIN_POOL/hoerwerk /mnt/DEIN_POOL/hoerwerk/*
# Schlüsselverzeichnis enger: nur lesen, nur Benutzer apps
sudo chmod 0500 /mnt/DEIN_POOL/hoerwerk/secrets
```

Schlüsseldateien darin bekommen Eigentümer `568:568` und Rechte `0400`. Geben Sie `hoerwerk/secrets`
nie per SMB/NFS frei. Wie Sie einen Schlüssel ohne Shell-History anlegen, steht in
[text-ki.md](text-ki.md#weg-1-empfohlen-secret-datei-auf-dem-server).

> Die Daten enthalten Hörbücher, Transkripte und Stimmdaten. Geben Sie diese Datasets **nicht** per
> SMB/NFS für andere frei, außer bewusst für Sicherungen.

## 3. YAML anpassen

YAML-Datei öffnen (aus dem Repository herunterladen oder im Browser kopieren) und **alle Platzhalter**
ersetzen. Die Anwendung startet nicht, solange `BITTE_AENDERN…` gesetzt ist.

| Platzhalter | Ersetzen durch | Hinweis |
|---|---|---|
| `/mnt/DEIN_POOL/hoerwerk` | Pfad Ihres Datasets, z. B. `/mnt/tank/hoerwerk` | mehrfach vorhanden – „Alle ersetzen“ |
| `LAN-IP-ERSETZEN` | LAN-Adresse des NAS, z. B. `192.168.1.10` | Web nur in diesem Netz erreichbar |
| `BITTE_AENDERN_SCHLUESSEL_MIN_32_ZEICHEN` | Zufallswert (64 Hex-Zeichen) | Sitzungsschlüssel |
| `BITTE_AENDERN_DATENBANKPASSWORT` | Zufallswert | steht nur einmal in der Datei (Anker) |
| `BITTE_AENDERN_ADMINPASSWORT` | Ihr Anmeldepasswort (mind. 10 Zeichen) | Benutzername `admin`; gilt nur für den ersten Start |
| `OLLAMA-HOST-ERSETZEN` (nur externe Variante) | Adresse des Ollama-Rechners | z. B. `192.168.1.20` |

Zufallswerte erzeugen Sie in der TrueNAS-Shell mit `openssl rand -hex 32` (Schlüssel) bzw.
`openssl rand -hex 24` (Passwörter). Verwenden Sie **keine** Passwörter, die Sie anderswo nutzen.

Optional anpassen:

* `HOERWERK_CPU_THREADS` – Threads je Auftrag (z. B. Anzahl physischer Kerne minus 2).
* `HOERWERK_LLM_MODEL` – Ollama-Modell (`qwen3:4b` Standard; `qwen3:8b` besser, braucht mehr RAM).
* `HOERWERK_ASR_MODEL` – Whisper-Größe (`small` Standard; `base` schneller, `medium` genauer, langsamer).
  Steht im gemeinsamen Block `x-env`, damit Einrichtung (`api`) und `worker-asr` dasselbe Modell prüfen
  bzw. laden – nicht nur beim `worker-asr` setzen, sonst meldet die Einrichtung das Modell dauerhaft als fehlend.
* `HOERWERK_DIARIZATION_MAX_SPEAKERS` – veraltet, begrenzt nichts mehr. Die erwartete Stimmenzahl und die
  Genauigkeit wählst du je Projekt in Schritt 3 ([speaker-recognition-v2.md](speaker-recognition-v2.md)).
* `HOERWERK_TEXTAI_ALLOWED_TARGETS` – nur für **eigene** OpenAI-kompatible Server oder ein zusätzliches
  Ollama: kommagetrennte Freigabeliste genauer Ziele mit Port, z. B. `"192.168.1.30:8000=lokal"`. Cloud-Anbieter
  brauchen keinen Eintrag (feste HTTPS-Adressen). Siehe [text-ki.md](text-ki.md#eigene-server-freigabeliste).
* `memory`-Grenzen der Worker, falls der NAS weniger oder mehr RAM hat.
* Port `8080` links vom Doppelpunkt, falls bereits belegt.
* Image-Tag `latest` → feste Version (`sha-<commit>` oder `1.2.3`), siehe Abschnitt 8.

## 4. App installieren

1. **Apps → Discover Apps → ⋮ (Menü) → Install via YAML** (je nach Version auch unter
   *Custom App → Install via YAML*).
2. Name: `hoerwerk`. YAML einfügen. **Save/Install**.
3. TrueNAS lädt die Images und startet die Container. Der Status wechselt nach einigen Minuten auf
   *Running*. Die API führt beim Start automatisch die Datenbank-Migrationen aus.

### Wenn die Images nicht geladen werden können

Fehlermeldungen wie `denied` oder `unauthorized` beim Pull bedeuten, dass die Pakete in der GitHub
Container Registry (noch) nicht öffentlich sind oder noch nicht veröffentlicht wurden. Prüfen Sie im
Repository unter **Packages**, ob `audio-story-extension-web`, `-api`, `-worker-asr` und `-worker-tts`
existieren. Dann entweder

* die Pakete in den Paketeinstellungen auf *Public* stellen (Ihre Entscheidung), oder
* auf dem NAS mit einem GitHub-Token (nur Recht `read:packages`) anmelden:
  `sudo docker login ghcr.io -u <github-benutzer>` und das Token als Passwort eingeben.

## 5. Erster Aufruf und Modelle laden

1. Im Browser `http://<LAN-IP>:8080` öffnen und mit `admin` und Ihrem Passwort anmelden.
2. Die Oberfläche öffnet die **Einrichtung**. Sie zeigt für jedes Modell Zweck, Quelle, Lizenz,
   ungefähre Größe und Status sowie den Zustand von Workern und Ollama.
3. **Herunterladen** für die Pflichtmodelle wählen (Whisper, Sprecher-Segmentierung, Sprecher-Embeddings,
   Qwen3-TTS Base) und optional Qwen3-TTS VoiceDesign und Piper. Die Downloads laufen als Aufträge mit
   Fortschritt in die Caches unter `hoerwerk/models`.
4. **Ollama-Modell laden** (interne Variante) – lädt `qwen3:4b` in `hoerwerk/ollama`.
   Bei der externen Variante muss das Modell auf dem Ollama-Rechner vorhanden sein
   (`ollama pull qwen3:4b`) und Ollama im LAN erreichbar sein (`OLLAMA_HOST=0.0.0.0:11434` dort).
   Bei `hoerwerk-ohne-ollama.yaml` entfällt dieser Schritt; die Einrichtung meldet Ollama als „nicht
   eingerichtet“, ohne andere Schritte zu blockieren.
5. Sobald alle Voraussetzungen grün sind, ist die Anwendung einsatzbereit. Im Modus „Nur lokal“ ist
   danach kein Internet mehr nötig.
6. *Optional:* **Einrichtung → KI-Anbieter** für hybriden oder externen Betrieb (Anleitung:
   [text-ki.md](text-ki.md#einrichtung-lokal-analysieren-extern-schreiben)). Vorher werden keine Daten
   übertragen und keine Kosten ausgelöst.
7. *Optional:* **Benutzer** (oben in der Navigation) für weitere Konten mit der Rolle Administration
   oder Bearbeitung. Neue Projekte sind privat; geteilte Projekte sehen alle Konten
   ([benutzer.md](benutzer.md)).

**Erster Funktionstest:** ein kurzes eigenes Hörbuchstück hochladen, Transkription starten, dann die
Probesynthese in Schritt 6 – sie liefert die Geschwindigkeit Ihres Servers. Für belastbare Messwerte
den [Abnahmetest](abnahme.md) ausführen.

## 6. Zugriff im LAN

* Erreichbar ist nur die Weboberfläche auf `LAN-IP:8080`. Datenbank, Valkey, API und Ollama haben keine
  veröffentlichten Ports und hängen in einem internen Docker-Netz ohne Internetzugang
  (Datenbank, Valkey) bzw. nur mit ausgehendem Zugang (API und Worker – für Modell-Downloads,
  optionale externe Text-KI und die optionale Online-Geräuschsuche –, Ollama – für Modell-Downloads).
* **„Nur lokal“ zusätzlich absichern:** Wenn Sie nie einen externen Anbieter nutzen wollen, entfernen
  Sie nach dem Laden der Modelle in der YAML bei `api`, `worker`, `worker-asr`, `worker-tts` und `ollama`
  das Netz `egress` (nur `internal` bleibt) und speichern die App. Dann kann kein Dienst außer `web`
  ins Internet, selbst bei einer Fehlkonfiguration. Für spätere Modell-Downloads oder Updates des
  Sprachmodells `egress` vorübergehend wieder eintragen. Mehr dazu in
  [text-ki.md](text-ki.md#nur-lokal-zusätzlich-per-netzwerk-absichern).
* Die Anmeldung ist immer aktiv. Fehlversuche werden gebremst.
* Für Zugriff von außerhalb des LANs **keine Portweiterleitung** im Router einrichten. Verwenden Sie
  ein VPN (z. B. WireGuard/Tailscale) oder einen HTTPS-Reverse-Proxy (siehe unten).
* **Ohne HTTPS** gehen Anmeldung, Sitzungs-Cookie und Audiodaten unverschlüsselt durchs Netz. Die
  Standardvorlage setzt deshalb ein vertrauenswürdiges, abgeschottetes LAN voraus.

### HTTPS-Variante (empfohlen, sobald das Netz nicht vollständig vertrauenswürdig ist)

1. **TLS terminieren** mit einem Reverse-Proxy auf dem NAS oder im LAN (z. B. Caddy, Traefik oder
   Nginx Proxy Manager als TrueNAS-App) mit einem Zertifikat für einen festen Namen, etwa
   `hoerwerk.heim.example`. Ziel ist `http://<NAS-IP>:8080`.
2. **Direkten Port einschränken:** In der YAML statt `"LAN-IP-ERSETZEN:8080:8080"` nur die Adresse
   eintragen, über die der Proxy zugreift – läuft der Proxy auf demselben NAS, `"127.0.0.1:8080:8080"`.
   So ist die unverschlüsselte Oberfläche aus dem übrigen Netz nicht mehr erreichbar.
3. **Sicheres Cookie und Herkunft:** `HOERWERK_COOKIE_SECURE: "true"` und
   `HOERWERK_TRUSTED_ORIGINS: "https://hoerwerk.heim.example"` setzen (ohne Schrägstrich am Ende).
   Fehlt die Herkunft, werden Änderungen mit „Anfrage von fremder Herkunft abgelehnt“ blockiert.
   `HOERWERK_COOKIE_SECURE: "true"` ist zugleich eine Voraussetzung dafür, dass API-Schlüssel im Browser
   eingegeben werden dürfen (zusätzlich zum Master-Schlüssel, siehe [text-ki.md](text-ki.md)).
4. **Proxy-Einstellungen:** Uploads bis 80 MiB je Teilstück (Musik/Geräusche bis 300 MiB am Stück)
   zulassen, Zeitlimits für Anfragen auf mindestens 10 Minuten setzen und für `/api/events`
   (Fortschrittsanzeige, Server-Sent Events) das Puffern abschalten. Die Login-Bremse zählt die Adresse,
   die das nginx im Web-Container sieht (frei wählbare `X-Forwarded-For`-Einträge werden ignoriert).
   Hinter einem Reverse-Proxy ist das dessen Adresse: alle Zugriffe teilen sich dann einen Zähler
   (10 Fehlversuche, danach 15 Minuten Sperre).
5. **Prüfen:** Im Browser über `https://…` anmelden, eine Quelle hochladen, eine Hörprobe abspielen und
   einen laufenden Auftrag beobachten. Von einem anderen Gerät `http://<NAS-IP>:8080` aufrufen – das
   muss scheitern.

## 7. Diagnose

| Symptom | Prüfen |
|---|---|
| App startet nicht, API „unhealthy“ | Logs der API: Platzhalter noch gesetzt? Datenbankpasswort an beiden Stellen gleich (Anker in der YAML)? |
| `Permission denied` in Logs | Eigentümer der Datasets 568:568 (Abschnitt 2) |
| Einrichtung: „Worker antwortet nicht“ | Container `worker-asr`/`worker-tts` laufen? Logs prüfen, oft Speichergrenze zu klein (OOM) |
| Ollama nicht erreichbar | Interne Variante: Container `ollama` läuft? Externe Variante: Adresse, Firewall, `OLLAMA_HOST=0.0.0.0` |
| Aufträge bleiben „wartet“ | Es läuft bereits ein rechenintensiver Auftrag – das ist Absicht (nur einer gleichzeitig) |
| Auftrag nach Neustart „fortgesetzt“ | Normal: Aufträge setzen nach Absturz/Neustart an Checkpoints fort, max. 3 Versuche |
| Container wird beendet (Exit 137) | Speichergrenze überschritten – `memory` erhöhen oder kleineres Modell wählen |
| KI-Anbieter: „Schlüsseleingabe im Browser gesperrt“ | Master-Schlüssel fehlt in `hoerwerk/secrets` oder Zugriff nicht über HTTPS (Abschnitt 6) – oder Weg 1 (Secret-Datei) nutzen |
| KI-Anbieter: „Schlüssel nicht verfügbar“ | Secret-Datei: Name `hoerwerk_textai_key_<name>`, Eigentümer 568, Rechte 0400, YAML mit `secrets`-Einbindung (ab dieser Version) |
| KI-Anbieter: „Schlüssel gesperrt (Master-Schlüssel fehlt oder ist falsch)“ | Master-Schlüssel aus der Sicherung zurückspielen oder Schlüssel neu eingeben |
| KI-Anbieter: „Das Ziel … ist nicht freigegeben“ | Eigener Server fehlt in `HOERWERK_TEXTAI_ALLOWED_TARGETS` (genauer Host und Port) |
| Externe Text-KI nicht erreichbar | `egress` bei `api`/`worker` entfernt (Absicherung „Nur lokal“) oder Firewall/DNS des NAS |

Logs und Status in der TrueNAS-Shell (Container heißen `ix-hoerwerk-<dienst>-1`; prüfen mit
`sudo docker ps`):

```sh
sudo docker ps --filter name=hoerwerk
sudo docker logs --tail 200 ix-hoerwerk-api-1
sudo docker logs --tail 200 ix-hoerwerk-worker-tts-1
sudo docker stats --no-stream
```

Die Logs enthalten keine Transkripte, Texte oder Audiodaten, nur Auftragsarten, IDs und Fehlertypen.
Passwort vergessen (das Passwort aus der YAML gilt nur für den allerersten Start):

```sh
sudo docker exec -it ix-hoerwerk-api-1 python -m hoerwerk reset-password --user admin
# neues Passwort (mind. 10 Zeichen) wird verdeckt abgefragt; bestehende Sitzungen werden beendet
# mit --admin bekommt das Konto zusätzlich Administrationsrechte (z. B. wenn niemand mehr Admin ist)
```

Andere Konten setzt die Administration unter **Benutzer → Passwort zurücksetzen** zurück.

## 8. Updates und Rollback

Die Images werden von GitHub Actions bei jedem grünen Stand auf dem Standardzweig mit drei Arten von
Tags veröffentlicht: `latest`, `sha-<kurzer-commit>` und bei Releases `1.2.3` / `1.2`.
Alle vier Images eines Stands tragen jeweils dieselben Tags – verwenden Sie immer **einen** Tag für alle.
Die YAML verweist an **fünf** Stellen auf diese vier Images: `web`, `api`, `worker` (nutzt das API-Image),
`worker-asr` und `worker-tts`.

* **Empfohlen: feste Version.** Erzeugen Sie die YAML mit festem Tag neu, statt von Hand zu ersetzen:
  `python3 scripts/gen_truenas.py --tag 1.2.3 --out /tmp/hoerwerk-yaml` und Ihre Werte (Passwörter,
  LAN-IP) wieder eintragen. Von Hand: alle **fünf** `:latest` durch denselben Tag ersetzen
  (z. B. `:sha-1a2b3c4` oder `:1.2.3`), App → **Edit**. Prüfen:
  `grep -c "audio-story-extension-.*:1.2.3" hoerwerk.yaml` muss `5` ergeben.
* **Update mit `latest`:** App → **Update** (bzw. *Pull images* / *Redeploy*). Migrationen laufen beim
  Start automatisch. `latest` folgt jedem grünen Stand des Standardzweigs – für den produktiven Betrieb
  besser eine feste Version wählen.
* **Vor jedem Update sichern** (Abschnitt 9) – Migrationen können nicht immer rückwärts laufen.
* **Update auf die Version mit Text-KI-Anbietern:** Die YAML hat neue Einträge (`x-textai-env`,
  Einbindung von `hoerwerk/secrets` in `api` und `worker`). Erzeugen Sie sie neu oder übernehmen Sie
  die Abschnitte aus der neuen Datei. Mit der alten YAML startet die App ebenfalls und bleibt „Nur lokal“;
  nur Secret-Dateien und die Schlüsseleingabe im Browser stehen dann nicht zur Verfügung. Die bisherige
  Ollama-Einstellung wird übernommen.
* **Rollback:** App → Edit → vorherigen Tag eintragen → Save. Wenn das Update die Datenbank migriert
  hat, zusätzlich die Sicherung von vor dem Update einspielen.

## 9. Sicherung und Wiederherstellung

Siehe [backup.md](backup.md). Kurzfassung:

* **ZFS-Snapshots** des Datasets `hoerwerk` (rekursiv) – am besten bei gestoppter App oder in einer
  ruhigen Phase ohne laufende Aufträge. Periodic Snapshot Task unter *Data Protection*.
* **Logische Sicherung** mit `scripts/backup.sh` (Datenbank-Dump + Medien), auf TrueNAS mit
  `HOERWERK_PROJECT=ix-hoerwerk`.
* Die Modelle (`hoerwerk/models`, `hoerwerk/ollama`) müssen nicht gesichert werden; sie lassen sich
  über die Einrichtung neu laden.
* **`hoerwerk/secrets` getrennt sichern** (z. B. verschlüsselt offline oder im Passwortmanager) – vor
  allem den Master-Schlüssel: Ohne ihn lassen sich im Browser hinterlegte API-Schlüssel nach einer
  Wiederherstellung nicht mehr entschlüsseln (die Verbindungen bleiben gesperrt, alles Lokale
  funktioniert weiter). `scripts/backup.sh` sichert dieses Verzeichnis absichtlich **nicht**.

## 10. Deinstallation und Löschen von Daten

* Einzelne Projekte löscht man in der Oberfläche; dabei werden Quellen, Transkripte, Hörproben,
  Stimmversionen, Renderings und Exporte des Projekts von der Platte entfernt.
* App entfernen: Apps → hoerwerk → Delete. Die Datasets bleiben bestehen und müssen bei Bedarf separat
  gelöscht werden (inklusive Snapshots).
