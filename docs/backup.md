# Sicherung und Wiederherstellung

Gesichert werden müssen **Datenbank** und **Mediendaten** (`/data`: Originale, Transkript-Stände,
Hörproben, Stimmversionen, Renderings, Exporte). Modelle und der Ollama-Cache lassen sich jederzeit neu
laden und müssen nicht gesichert werden.

Sicherungen enthalten Hörbücher, Transkripte und Stimmdaten. Legen Sie sie nur an sicheren Orten ab,
verschlüsselt, wenn sie den Server verlassen.

## Variante A: ZFS-Snapshots (TrueNAS, empfohlen)

1. *Data Protection → Periodic Snapshot Tasks → Add*: Dataset `hoerwerk`, **Recursive**, z. B. täglich,
   Aufbewahrung 2 Wochen. `hoerwerk/models` und `hoerwerk/ollama` können ausgenommen werden.
2. Für eine garantiert konsistente Datenbank zusätzlich vor dem Snapshot einen Dump anlegen (Variante B)
   oder Snapshots zu Zeiten ohne laufende Aufträge planen.
3. Wiederherstellen: App stoppen, Snapshot des Datasets zurückrollen (*Datasets → Snapshots → Rollback*),
   App starten.
4. Für die Auslagerung *Replication Tasks* auf ein zweites System verwenden.

## Variante B: Logische Sicherung mit Skripten

Die Skripte liegen im Repository unter `scripts/` und brauchen nur `docker`. Sie finden die Container
über die Compose-Projekt-Labels.

```sh
# lokal (Projekt „hoerwerk“)
scripts/backup.sh ./backups

# TrueNAS (App-Name „hoerwerk“ → Projekt „ix-hoerwerk“)
sudo HOERWERK_PROJECT=ix-hoerwerk scripts/backup.sh /mnt/DEIN_POOL/sicherungen/hoerwerk
```

Ergebnis: `hoerwerk-db-<zeit>.dump` (PostgreSQL Custom-Format), `hoerwerk-medien-<zeit>.tar.gz` und eine
Prüfsummendatei. Sicherungsdateien werden nur für den ausführenden Benutzer lesbar angelegt.

### Wiederherstellen

```sh
scripts/restore.sh --ja backups/hoerwerk-db-<zeit>.dump backups/hoerwerk-medien-<zeit>.tar.gz
# TrueNAS:
sudo HOERWERK_PROJECT=ix-hoerwerk scripts/restore.sh --ja <dump> <tar.gz>
```

Das Skript prüft die Prüfsummen, stoppt Web und Worker, spielt Datenbank und Medien ein, leert die
Auftragswarteschlange und startet alles wieder. Aufträge, die zum Sicherungszeitpunkt liefen, setzt der
Watchdog danach an ihren Checkpoints fort oder markiert sie nach drei Versuchen als fehlgeschlagen.

Eine Sicherung kann in eine **neuere** Version eingespielt werden (die API migriert beim Start). In eine
ältere Version nur, wenn die Datenbank-Migrationen gleich sind.

## Vor Updates

Vor jedem Update eine Sicherung anlegen (Snapshot oder `backup.sh`). Siehe Rollback in
[truenas.md](truenas.md#8-updates-und-rollback).
