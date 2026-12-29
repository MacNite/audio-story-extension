# Sicherung und Wiederherstellung

Gesichert werden müssen **Datenbank** und **Mediendaten** (`/data`: Originale, Transkript-Stände,
Hörproben, Stimmversionen, Renderings, Exporte, zusätzliche Audioressourcen, Szenenvorschauen und die Geräuschbibliothek
`/data/sound-library` des Soundstudios). Modelle und der Ollama-Cache lassen sich jederzeit neu
laden und müssen nicht gesichert werden.

**Text-KI-Schlüssel gesondert:** Die Datenbank enthält im Browser eingegebene API-Schlüssel nur
verschlüsselt. Der **Master-Schlüssel** (`hoerwerk_textai_master_key`) und die Secret-Dateien
(`hoerwerk_textai_key_<name>`) liegen im Secrets-Verzeichnis (TrueNAS: `hoerwerk/secrets`, Compose:
`secrets/textai/`) und werden von `backup.sh` **absichtlich nicht** gesichert. Sichern Sie sie getrennt
(z. B. Passwortmanager oder verschlüsselter Offline-Datenträger), nie zusammen mit dem Datenbank-Dump
am selben ungeschützten Ort. Ohne Master-Schlüssel bleiben gespeicherte API-Schlüssel nach einer
Wiederherstellung gesperrt; lokale Funktionen laufen weiter, die Schlüssel lassen sich neu eingeben.
Rotation: [text-ki.md](text-ki.md#master-schlüssel-sichern-und-rotieren). Dasselbe gilt für die
Schlüssel der Online-Geräuschsuche (`hoerwerk_sound_key_*`, siehe [soundstudio.md](soundstudio.md)).

Sicherungen enthalten Hörbücher, Transkripte und Stimmdaten. Legen Sie sie nur an sicheren Orten ab,
verschlüsselt, wenn sie den Server verlassen.

## Variante A: ZFS-Snapshots (TrueNAS, empfohlen)

1. *Data Protection → Periodic Snapshot Tasks → Add*: Dataset `hoerwerk`, **Recursive**, z. B. täglich,
   Aufbewahrung 2 Wochen. `hoerwerk/models` und `hoerwerk/ollama` können ausgenommen werden.
   `hoerwerk/secrets` (falls als eigenes Dataset angelegt) nur dorthin replizieren, wo der Zugriff
   genauso geschützt ist.
2. Für eine garantiert konsistente Datenbank zusätzlich vor dem Snapshot einen Dump anlegen (Variante B)
   oder Snapshots zu Zeiten ohne laufende Aufträge planen.
3. Wiederherstellen: App stoppen, Snapshot des Datasets zurückrollen (*Datasets → Snapshots → Rollback*),
   App starten.
4. Für die Auslagerung *Replication Tasks* auf ein zweites System verwenden.

## Variante B: Logische Sicherung mit Skripten

Die Skripte liegen im Repository unter `scripts/` und brauchen nur `docker` (sowie `sha256sum`, `gzip`
und `tar` auf dem Host). Sie finden die Container über die Compose-Projekt-Labels.

### Sichern

```sh
# lokal (Projekt „hoerwerk“), konsistent
scripts/backup.sh ./backups

# TrueNAS (App-Name „hoerwerk“ → Projekt „ix-hoerwerk“)
sudo HOERWERK_PROJECT=ix-hoerwerk scripts/backup.sh /mnt/DEIN_POOL/sicherungen/hoerwerk

# ohne Unterbrechung, aber möglicherweise inkonsistent (siehe unten)
scripts/backup.sh ./backups --online
```

**Standard (konsistent):** Das Skript stoppt Web und alle Worker und merkt sich, welche davon liefen.
Ohne Web erreicht keine Anfrage mehr die API, ohne Worker schreibt kein Auftrag – Datenbank-Dump und
Medienarchiv zeigen damit denselben Stand. Danach startet das Skript genau die vorher laufenden
Container wieder, auch wenn die Sicherung fehlschlägt, und wartet, bis die Weboberfläche wieder bereit
ist. Während der Sicherung ist die Oberfläche nicht erreichbar. Laufende Aufträge werden unterbrochen
und danach vom Watchdog an ihrem letzten Checkpoint fortgesetzt.

**`--online`:** Nichts wird gestoppt (frühere Arbeitsweise). Ändert sich während der Sicherung etwas –
ein Clip wird neu gerendert, ein Projekt gelöscht –, können Dump und Medienarchiv verschiedene Stände
zeigen. Nach einer Wiederherstellung fehlen dann zum Beispiel Dateien, die die Datenbank kennt. Das
Skript warnt deshalb ausdrücklich. Nur verwenden, wenn keine Unterbrechung möglich ist, und zusätzlich
regelmäßig konsistent sichern.

Ergebnis (alle drei Dateien gehören zusammen und werden nur für den ausführenden Benutzer lesbar
angelegt):

| Datei | Inhalt |
| --- | --- |
| `hoerwerk-db-<zeit>.dump` | PostgreSQL-Dump (Custom-Format) |
| `hoerwerk-medien-<zeit>.tar.gz` | Mediendaten aus `/data` |
| `hoerwerk-<zeit>.sha256` | SHA-256-Prüfsummen genau dieser beiden Dateien |

Schlägt die Sicherung fehl, entfernt das Skript die unvollständigen Dateien dieses Laufs.

**Nicht gesichert werden:**

* `/data/tmp` – Zwischendateien.
* `/data/uploads` – **offene, noch nicht abgeschlossene Uploads werden bewusst verworfen.** Nach einer
  Wiederherstellung können sie in der Oberfläche noch als offen erscheinen; die API ermittelt den
  empfangenen Stand aber aus der Datei, die fehlt, also mit 0 Bytes. Solche Uploads neu starten (Datei
  erneut auswählen). Abgeschlossene Uploads liegen als Quelle im Projekt und sind vollständig gesichert.
* `/data/.restore-*` – von `restore.sh` aufbewahrte Altstände und Zwischenordner.
* Modelle und Ollama-Cache.

### Wiederherstellen

```sh
scripts/restore.sh --ja backups/hoerwerk-db-<zeit>.dump backups/hoerwerk-medien-<zeit>.tar.gz
# TrueNAS:
sudo HOERWERK_PROJECT=ix-hoerwerk scripts/restore.sh --ja <dump> <tar.gz>
```

`--ja` bestätigt, dass Datenbank und Mediendaten ersetzt werden. Postgres, Redis/Valkey und API müssen
laufen. Ablauf:

1. **Prüfen – bevor irgendetwas verändert wird.**
   * Die Prüfsummendatei `hoerwerk-<zeit>.sha256` muss neben dem Dump liegen und beide Dateinamen
     enthalten. Das Skript berechnet die SHA-256-Summen genau der beiden übergebenen Dateien und
     vergleicht sie mit diesen Einträgen. Ein vertauschtes oder beschädigtes Archiv fällt hier auf.
   * Dump und Medienarchiv müssen denselben Zeitstempel `<zeit>` tragen.
   * Das Medienarchiv wird vollständig gelesen (`gzip -t`, `tar -t`); ein abgeschnittenes Archiv fällt
     hier auf. Absolute Pfade und `..` werden abgelehnt.
   * Der Dump wird mit `pg_restore` vollständig gelesen.

   Scheitert eine Prüfung, bricht das Skript ab. Es wurde dann nichts gestoppt und nichts verändert.
   Nur wenn keine Prüfsummendatei vorhanden ist (z. B. bei umbenannten Dateien), lässt sich die
   Prüfsummen- und Zeitstempelprüfung mit `--ohne-pruefsumme` abschalten – auf eigenes Risiko:
   `scripts/restore.sh --ohne-pruefsumme --ja <dump> <tar.gz>`. Die Lesbarkeitsprüfungen laufen
   trotzdem.
2. **Schreiber stoppen:** Web und alle Worker, die liefen.
3. **Neuen Stand getrennt vorbereiten:** Der Dump wird in eine neue, leere Datenbank `hoerwerk_restore`
   eingespielt (in einer Transaktion), das Medienarchiv in den leeren Ordner `/data/.restore-neu`
   entpackt; die Zahl der entpackten Einträge wird mit dem Archiv verglichen. Der laufende Stand bleibt
   dabei unberührt. Scheitert etwas, werden die Zwischenstände verworfen, Web und Worker wieder
   gestartet, und es gilt weiter der bisherige Stand.
4. **Umschalten – erst nach vollständiger Prüfung:** Verbindungen zur Datenbank `hoerwerk` werden
   getrennt und beide Datenbanken in einer Transaktion umbenannt (`hoerwerk` →
   `hoerwerk_vor_restore_<zeit>`, `hoerwerk_restore` → `hoerwerk`). Danach wandert der bisherige
   Inhalt von `/data` nach `/data/.restore-alt-<zeit>` und der neue aus `/data/.restore-neu` an seine
   Stelle. Das sind nur Umbenennungen im selben Dateisystem und dauert Sekunden; `/data/tmp` bleibt
   erhalten, Strg+C wird währenddessen ignoriert. **Scheitert das Umschalten, schaltet das Skript
   automatisch zurück:** Medien zurück an ihren Platz, Datenbanken zurück umbenannt (die eingespielte
   heißt dann `hoerwerk_fehlgeschlagen_<zeit>` und kann gelöscht werden), Web und Worker wieder
   gestartet. Der alte Stand ist danach unverändert aktiv.
5. **Abschluss:** Auftragswarteschlange leeren, API neu starten (die Migrationen laufen beim Start), Web
   und Worker wieder starten. Aufträge, die zum Sicherungszeitpunkt liefen, setzt der Watchdog danach an
   ihren Checkpoints fort oder markiert sie nach drei Versuchen als fehlgeschlagen.

Scheitert ausnahmsweise auch das automatische Zurückschalten (etwa weil ein Container verschwunden
ist), bleiben Web und Worker **gestoppt**, damit nichts weiter verändert wird. Das Skript zeigt an,
welche Datenbanken vorhanden sind und was in `/data` liegt; weiter geht es mit
[Zurückschalten von Hand](#zurückschalten-von-hand). Schlägt nach vollständigem Umschalten nur ein
Abschlussschritt fehl, nennt das Skript die Befehle, um ihn von Hand nachzuholen.

**Speicherplatz:** Während der Wiederherstellung liegen alter und neuer Stand nebeneinander. Im
Datenbank-Volume und in `/data` muss Platz für eine zweite Kopie frei sein.

Eine Sicherung kann in eine **neuere** Version eingespielt werden (die API migriert beim Start). In eine
ältere Version nur, wenn die Datenbank-Migrationen gleich sind. Das Skript nicht zweimal gleichzeitig
ausführen.

### Alten Stand aufräumen

Der vorherige Stand wird nicht automatisch gelöscht. Wenn die Anwendung mit dem eingespielten Stand
geprüft ist, entfernen Sie ihn mit den Befehlen, die `restore.sh` am Ende ausgibt, zum Beispiel:

```sh
docker exec hoerwerk-api-1 rm -rf /data/.restore-alt-<zeit>
docker exec hoerwerk-postgres-1 psql -U hoerwerk -d postgres -c 'DROP DATABASE hoerwerk_vor_restore_<zeit>'
```

Auf TrueNAS heißen die Container `ix-hoerwerk-api-1` usw. (`sudo docker ps`). Übrig gebliebene
Datenbanken `hoerwerk_fehlgeschlagen_<zeit>` und Ordner `/data/.restore-verworfen-<zeit>` werden auf
dieselbe Weise entfernt.

### Zurück zum alten Stand

Solange `/data/.restore-alt-<zeit>` und die Datenbank `hoerwerk_vor_restore_<zeit>` existieren, lässt
sich eine Wiederherstellung rückgängig machen. Container-Namen wie oben, `<zeit>` aus der Ausgabe von
`restore.sh`:

```sh
TS=<zeit>
# 1. Web und Worker stoppen
docker stop hoerwerk-web-1 hoerwerk-worker-1 hoerwerk-worker-asr-1 hoerwerk-worker-tts-1

# 2. Medien: aktuellen Stand nach /data/.restore-verworfen-$TS, alten Stand zurückholen
docker exec hoerwerk-api-1 sh -c '
  set -e; cd /data; alt=.restore-alt-$1; weg=.restore-verworfen-$1
  mkdir -p "$weg"
  if [ "$2" = ja ]; then
    for e in * .[!.]* ..?*; do
      [ -e "$e" ] || [ -L "$e" ] || continue
      case "$e" in tmp|.restore-*|.zfs|lost+found) continue ;; esac
      mv "$e" "$weg/"
    done
  fi
  for p in "$alt"/* "$alt"/.[!.]* "$alt"/..?*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    mv "$p" .
  done
  rmdir "$alt"; rm -f ".restore-umschaltung-$1"' sh "$TS" ja

# 3. API stoppen, Datenbanken zurück umbenennen, Warteschlange leeren, API starten (Migrationen)
docker stop hoerwerk-api-1
docker exec hoerwerk-postgres-1 psql -U hoerwerk -d postgres -v ON_ERROR_STOP=1 \
  -c "ALTER DATABASE hoerwerk RENAME TO hoerwerk_verworfen_$TS" \
  -c "ALTER DATABASE hoerwerk_vor_restore_$TS RENAME TO hoerwerk" \
  -c "ALTER DATABASE hoerwerk ALLOW_CONNECTIONS true"
docker exec hoerwerk-redis-1 valkey-cli FLUSHDB
docker start hoerwerk-api-1

# 4. Web und Worker starten (nur die, die vorher liefen)
docker start hoerwerk-web-1 hoerwerk-worker-1 hoerwerk-worker-asr-1 hoerwerk-worker-tts-1
```

Danach `/data/.restore-verworfen-<zeit>` und die Datenbank `hoerwerk_verworfen_<zeit>` wie oben
entfernen.

### Zurückschalten von Hand

Nur nötig, wenn `restore.sh` meldet, dass das automatische Zurückschalten fehlgeschlagen ist. Web und
Worker sind dann noch gestoppt. Gehen Sie wie unter [Zurück zum alten Stand](#zurück-zum-alten-stand)
vor, mit diesen Abweichungen:

* **Medien (Schritt 2):** Hat das Skript „Mediendaten: wieder auf dem alten Stand“ gemeldet, entfällt
  der Schritt. Sonst prüfen, ob `/data/.restore-umschaltung-<zeit>` existiert
  (`docker exec hoerwerk-api-1 ls -A /data`). Wenn ja, liegen in `/data` bereits Teile des neuen Stands
  – den Befehl wie angegeben mit `ja` ausführen. Wenn nein, sind die Einträge in `/data` noch alt – den
  Befehl mit `nein` statt `ja` am Ende ausführen; dann werden nur die bereits verschobenen alten
  Einträge zurückgeholt. Anschließend `docker exec hoerwerk-api-1 rm -rf /data/.restore-neu`.
* **Datenbank (Schritt 3):** Hat das Skript „Datenbank: wieder auf dem alten Stand“ gemeldet oder gibt
  es keine Datenbank `hoerwerk_vor_restore_<zeit>` (Liste mit
  `docker exec hoerwerk-postgres-1 psql -U hoerwerk -d postgres -c '\l'`), nur die letzte Zeile
  (`ALLOW_CONNECTIONS true`) ausführen. Eine übrig gebliebene Datenbank `hoerwerk_restore` kann gelöscht
  werden.

Ohne Entfernen von `/data/.restore-umschaltung-<zeit>` verweigert `restore.sh` weitere Läufe – so wird
ein halb umgeschalteter Stand nicht versehentlich überschrieben.

## Vor Updates

Vor jedem Update eine Sicherung anlegen (Snapshot oder `backup.sh`). Siehe Rollback in
[truenas.md](truenas.md#8-updates-und-rollback).
