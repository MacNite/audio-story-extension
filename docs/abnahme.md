# Abnahmetest mit echten Modellen

Die CI testet den kompletten Ablauf im **Testmodus** mit deterministischen Ersatz-Engines (schnell,
reproduzierbar, ohne Modell-Downloads). Ob die echten CPU-Modelle auf Ihrer Hardware schnell genug sind
und in den Speicher passen, misst der separate Abnahmetest. Er ist im API-Image enthalten.

## Was gemessen wird

Je Schritt: Rechenzeit, Audiodauer, **Echtzeitfaktor** (RTF = Rechenzeit / Audiodauer; unter 1 heißt
schneller als Echtzeit), maximal belegter Host-Arbeitsspeicher während des Schritts (aus `/proc/meminfo`),
Spitzen-Speicher des zuständigen Workers und die Größe des geladenen Ollama-Modells.

1. Upload + Analyse (FFmpeg)
2. Transkription je Datei (faster-whisper)
3. Sprecheranalyse (sherpa-onnx)
4. Rollennamen (Ollama)
5. Stimmdesign (Qwen3-TTS VoiceDesign 1.7B)
6. Synthese mit der gewählten Designstimme (Qwen3-TTS Base 0.6B)
7. Stimmklon aus einer Hörprobe (nur mit `--einwilligung-bestaetigt`; dann Pflicht – ohne geeignete
   Hörprobe scheitert die Abnahme, statt den Schritt auszulassen)
8. Standardstimme (Piper)
9. optional `--produktion`: Serienbibel, Plan und Szenen per Ollama sowie eine Produktion von etwa einer
   Minute mit allen Exporten

Der Bericht (JSON + Markdown-Tabelle) enthält nur Messwerte, keine Texte oder Audioinhalte. Das
Testprojekt wird am Ende samt aller abgeleiteten Dateien gelöscht (außer mit `--behalten`).

## Auf dem NAS ausführen

1. Ein kurzes Audiostück (2–10 Minuten), an dem Sie die Rechte haben, in das Medien-Dataset kopieren,
   z. B. nach `/mnt/DEIN_POOL/hoerwerk/media/abnahme/probe.m4b` (im Container: `/data/abnahme/probe.m4b`).
   Alternativ synthetisches Testaudio auf einem Linux-Rechner mit `espeak-ng` und `ffmpeg` erzeugen:
   `python3 scripts/make_test_audio.py testdata/generated`.
2. Modelle in der Einrichtung laden (oder beim Test `--download` angeben).
3. In der TrueNAS-Shell:

```sh
sudo docker exec -it ix-hoerwerk-api-1 python -m hoerwerk acceptance \
    --audio /data/abnahme/probe.m4b --rechte-bestaetigt --produktion
```

Das Passwort des Kontos `admin` wird abgefragt. `--einwilligung-bestaetigt` nur angeben, wenn die
Personen in der Aufnahme dem Nachbilden ihrer Stimme zugestimmt haben (bei synthetischem Testaudio
unkritisch). Ergebnis: Tabelle in der Konsole und `/data/abnahme/abnahme-<zeit>.json|.md`.

Lokal mit Docker Compose entsprechend:

```sh
docker compose exec api python -m hoerwerk acceptance --audio /data/abnahme/probe.m4b --rechte-bestaetigt
```

## Auf einem GitHub-Runner

Der Workflow **„Echtmodell-Abnahme“** (`.github/workflows/acceptance-realmodels.yml`) lässt sich unter
*Actions* manuell starten. Er baut die Images, lädt alle Modelle, misst mit synthetischem Testaudio und
legt den Bericht als Artefakt und in der Zusammenfassung ab. Die Werte gelten für die Runner-Hardware
(4 vCPU, 16 GB RAM), nicht für Ihren NAS.

## Bewertung

* RTF der Transkription und Sprecheranalyse bestimmt, wie lange Schritt 2 und 3 für ein ganzes Hörbuch
  dauern (RTF × Hörbuchlänge).
* RTF der Qwen3-TTS-Synthese bestimmt die Produktionsdauer (RTF × Länge der Fortsetzung). Die Anwendung
  nutzt den gemessenen Wert der Probesynthese in Schritt 6 für ihre Schätzung.
* Wird ein Worker mit Exit 137 beendet, reicht die Speichergrenze nicht: Grenze erhöhen,
  `qwen3:4b` statt größerer Modelle verwenden oder VoiceDesign nur kurz nutzen.

### Grenzen der Messwerte

* **Worker-Spitzenwert:** Der Wert stammt aus `ru_maxrss` und ist der bisherige Höchstwert des
  Worker-Prozesses. Nach einem großen Auftrag kann ein kleiner Schritt diesen Wert „erben“; FFmpeg und
  der getrennte Ollama-Dienst sind darin nicht enthalten. Für die Entscheidung über Speichergrenzen
  während des Laufs zusätzlich `sudo docker stats` für alle Container mitschreiben (z. B.
  `while sleep 5; do date +%T; sudo docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'; done`)
  und die Werte den Zeitfenstern der Schritte zuordnen. Maßgeblich ist die Summe aller Container plus
  Reserve für TrueNAS und den ZFS-Cache.
* **Mehrstimmige Produktion:** `--produktion` besetzt die Rollen mit der Piper-Standardstimme. Für eine
  Vollabnahme zusätzlich von Hand mindestens zwei Kapitel mit zwei verschiedenen Stimmen erzeugen,
  darunter eine ausdrücklich erlaubte Qwen-Referenzstimme, und WAV, MP3 und M4B anhören (Übergänge,
  Kapitelanfänge, letzter Satz, Titel und Cover).

