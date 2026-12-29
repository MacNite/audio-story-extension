# Sprechererkennung 2.0

Stand: 23.12.2026. Diese Datei beschreibt die geprüften Befunde, den Plan, den Aufbau, die Messungen und
wie du die Erkennung an eigenen Aufnahmen misst.

**Wichtig zu den Zahlen:** Alle Messwerte stammen von *synthetischen* Mini-Hörspielen (Piper-Stimmen mit
rechnerisch erzeugter Musik, Geräuschen, Telefonklang, Flüstern und Überlappung). Echte, frei nutzbare deutsche
Hörspiele mit Sprecherangaben standen nicht zur Verfügung. Die Werte taugen zum Vergleich der Verfahren, nicht
als Zusage für echte Folgen. Eigene Messung: [Abschnitt 7](#7-mit-der-eigenen-sammlung-messen).

## 1. Befunde

Zeilennummern beziehen sich auf den Stand vor dem Umbau (`9711916`). Kürzel: *tasks* = `worker/tasks.py`,
*speakers* = `services/speakers.py`.

| Nr. | Urteil | Stelle | Ursache | Schwere | Korrektur | Risiko |
|---|---|---|---|---|---|---|
| 1 | bestätigt | speakers 52–83, tasks 304 | `limit_clusters` legt die kleinsten Gruppen zusammen, bis die Höchstzahl stimmt – ohne Untergrenze der Ähnlichkeit | kritisch | Zwangsgrenze entfernt, Anzahl nur noch Erwartung mit Hinweis | mehr kleine Sprecher sichtbar; dafür Prüfliste |
| 2 | bestätigt | tasks 349–396 | Jede Fenstergruppe tritt der ersten passenden Gruppe bei; Ergebnis hängt von der Reihenfolge ab | hoch | Average Linkage über alle Passagen der Folge | Laufzeit (1200 Passagen ≈ 1 s) |
| 3 | bestätigt | tasks 352–353 | „Gleiches Fenster = verschiedene Personen“ wurde als sicher behandelt, obwohl das Fenster selbst zersplittert | hoch | Nur gleichzeitiges Sprechen trennt sicher | sehr ähnliche Stimmen; daher Schwellen je Modell |
| 4 | bestätigt | tasks 303–304 | Die Höchstzahl wurde nach den Trennregeln angewandt | kritisch | entfällt mit Nr. 1 | – |
| 5 | teilweise | config 76 | 30-Minuten-Fenster sind nicht das Problem, sondern das getrennte Gruppieren je Fenster. Für lange Dateien nötig (RAM) | mittel | Fenster bleiben zum Lesen, gruppiert wird über die ganze Folge | – |
| 6 | bestätigt | tasks 237–245 | Acht längste Passagen werden zu einem Klang verkettet; Mischungen bleiben unbemerkt | hoch | Ein Abdruck je Passage, Ausreißerprüfung, bis zu 16 Proben je Sprecher und Folge mit Güte | Speicher in der Datenbank gering |
| 7 | bestätigt | config 77–79, speakers 490 | Eine Schwelle für alle Modelle; in der Oberfläche als „%“ gezeigt | hoch | Schwellen je Modell gemessen, getrennt für Gruppieren, Zuschlagen, Vorschlag, zuverlässig, gemischt; Anzeige als Einstufung | gilt nur für gemessene Modelle |
| 8 | bestätigt | speakers 485 | Paare derselben Quelle werden übersprungen | mittel | Dubletten in einer Folge werden vorgeschlagen, außer sie sprechen gleichzeitig | – |
| 9 | bestätigt | speakers 510–512, 552 | Zusammenführen mittelt zwei Vektoren ungewichtet, Abtrennen löscht den Abdruck und lässt den alten stehen | hoch | Profile entstehen immer neu aus den zugeordneten Proben | – |
| 10 | bestätigt | speakers 586–638 | Neuanalyse löscht Sprecher der Quelle samt Namen, Rollen- und Handzuordnung | kritisch | Entscheidungen bleiben, Zuordnung über zeitliche Deckung, Vorschau, Rückgängig | – |
| 11 | bestätigt (gemessen) | – | Überlappung und Geräusche verfälschen Abdrücke | mittel | Abdruck nur aus Stellen mit genau einer Stimme; Dialogspur als Versuch | Dialogspur half nicht, siehe Abschnitt 5 |
| 12 | bestätigt | `textai/inputs.py` 107 | Auswahl allein nach Länge | hoch | Auswahl nach Aussagekraft (Selbstvorstellung, Anrede, Erzählstil) plus zwei lange Proben | – |
| 13 | bestätigt | `services/writing.py` 252 | „genau einen Eintrag“ je Sprecher erzwingt Raten | hoch | Sprecher dürfen fehlen oder mehrere Rollen haben | weniger Vorschläge |
| 14 | bestätigt | `services/writing.py` 218–243 | Geprüft wurde nur, ob das Zitat existiert | hoch | Beleg wird eingeordnet (stellt sich vor, wird angesprochen, nur erwähnt …) und begrenzt die Sicherheit | Regeln kennen nicht jede Formulierung |
| 15 | bestätigt | tasks 453 | `speaker_ids` wird auch bei bestätigten Rollen ergänzt | kritisch | Bestätigte Rollen erhalten nur einen Vorschlag; Ablehnung bleibt gemerkt | – |
| 16 | bestätigt | `SpeakerCard.tsx` 358–374 | Auswahlfeld entfernt den Sprecher aus allen anderen Rollen | hoch | Rollen einzeln hinzufügen und lösen | – |
| 17 | bestätigt | `SpeakerCard.tsx` 228, 317 | Wiedergabe nutzt die Quelle des Sprechers statt der des Abschnitts; auch „Hörprobe hinzufügen“ schnitt aus der falschen Datei | kritisch | Jeder Abschnitt nennt seine Quelle | – |
| 18 | bestätigt | `SpeakersStep.tsx` | Eine lange Liste ohne Reihenfolge nach Wirkung | mittel | Prüfliste, Vergleich, Zeitleiste, Besetzung | – |

Zusätzlich gefunden: Das Löschen einer Quelle entfernte Sprecher, die auch in anderen Folgen vorkommen. Behoben:
Die Person bleibt und zieht in eine andere Folge um.

> Sprecher und Rollen lassen sich auch ganz ohne Erkennung zuordnen:
> [manuelle-sprecherzuordnung.md](manuelle-sprecherzuordnung.md). Von Hand Zugeordnetes, Rollen je Abschnitt und
> bewusst geleerte Abschnitte bleiben bei jeder Erkennung erhalten; geleerte nur dann nicht, wenn sie im
> Dialog vor der Erkennung ausdrücklich freigegeben werden (`reopen_empty`).

## 2. Plan und Stand

| Stufe | Inhalt | Stand |
|---|---|---|
| P0 | Keine Zwangsgrenze, Entscheidungen bleiben, Rückgängig, Vorschau, richtige Wiedergabe, bestätigte Rollen geschützt, Messwerkzeug | umgesetzt |
| P1 | Mehrere Stimmproben, Schwellen je Modell, Personen über Folgen, Prüfansicht, Dialogspur (Versuch) | umgesetzt |
| P2 | Modelle verglichen, drei Voreinstellungen, Rollenvorschläge mit geprüften Belegen | umgesetzt |
| Offen | Messung an echten Hörspielen, Überlappung trennen, weitere Modelle | siehe Abschnitt 8 |

## 3. Aufbau

```
Analysedatei ─ Segmentierung (pyannote 3.0, ONNX) ─ Passagen + Überlappung
             ─ Stimmabdruck je Passage (nur saubere Stellen)
             ─ Gruppieren über die ganze Folge (Average Linkage, feste Entscheidungen als Anker)
             ─ Abgleich mit bisherigen Sprechern ─ Stimmproben ─ Vorschläge ─ Prüfliste
```

| Begriff | Speicherung |
|---|---|
| Person (über Folgen) | `speakers` ohne `merged_into_id`; Name, weitere Namen, `verified_at` |
| Gruppe in einer Folge | `speakers` mit `merged_into_id` auf die Person |
| Stimmprobe | `speaker_samples`: Zeitbereich, Vektor, Modellstand, Güte |
| „Verschiedene Stimmen“ | `speaker_constraints` |
| Rückgängig | `speaker_operations`: vorheriger Stand der betroffenen Zeilen |
| Analyse | `diarization_runs`: Modell, Voreinstellung, Parameter |
| Rolle / Figur | `roles`, frei mit mehreren Sprechern verknüpfbar; offene Vorschläge in `proposals` |
| Ausgabestimme | unverändert an der Rolle; eine Verknüpfung erzeugt nie eine Einwilligung |

Entscheidungen:

* **Nichts wird automatisch zusammengeführt.** „Sehr ähnliche“ Paare lassen sich gemeinsam bestätigen und mit
  einem Klick zurücknehmen.
* **Fest bei einer neuen Analyse** sind geprüfte, zusammengeführte, aufgeteilte, als verschieden markierte
  Sprecher und solche mit Einwilligung. Einzeln von Hand zugeordnete Abschnitte bleiben, ziehen aber andere
  Passagen nicht mit. Namen und Rollen bleiben, solange die Stimme wiedergefunden wird.
* **Transitive Widersprüche:** A = B und B = C wird abgelehnt, wenn A ≠ C bestätigt ist.
* **Modellstände werden nie gemischt.** Abdrücke verschiedener Modelle gelten als nicht vergleichbar; fehlende
  berechnet „Stimmabdrücke berechnen“ nach, ohne Zuordnungen zu ändern.
* **Keine Prozentwerte.** Kosinus-Ähnlichkeit ist keine Wahrscheinlichkeit.
* **Projekte bleiben getrennt.** Es gibt keinen Vergleich über Projekte hinweg. Audio, Stimmabdrücke und
  Stimmprofile verlassen den Server nicht; die Text-KI erhält wie bisher nur Text nach Freigabe – neu ist die
  Zeile davor und danach je Probe (steht in der Vorschau).
* **Rückgängig** nimmt immer die letzte Änderung zurück und lässt spätere Einzelentscheidungen stehen.

## 4. Update bestehender Projekte

Migration `0007_speaker_identities`:

* Sprecher, Namen, Rollen, Handzuordnungen, Hörproben und Zusammenführungen bleiben unverändert.
* Eine geänderte Höchstzahl (≠ 10) wird zur erwarteten Stimmenzahl.
* Abgelehnte Paare werden zu „verschiedene Stimmen“, offene alte Vorschläge werden neu berechnet.
* Alte Stimmabdrücke kennen ihren Modellstand nicht und werden deshalb nicht verglichen. Die Prüfliste bietet
  „Stimmabdrücke berechnen“ an.
* `downgrade` ist möglich; dabei gehen nur die neuen Angaben verloren.

Die API bleibt verträglich: `max_speakers` wird angenommen, begrenzt aber nichts mehr. Ohne Auswahl gilt das
bisher eingestellte Modell (`HOERWERK_DIARIZATION_EMBEDDING`) – auch in der Oberfläche und auch dann, wenn weitere
Modelle installiert sind. Nur wenn es fehlt, schlägt die Oberfläche eine installierte Stufe vor. Entfallen ist nur `merged_by_limit` im Auftragsergebnis.

## 5. Messungen

Umgebung: Entwicklungscontainer, 4 Prozesse zu je einem Thread gleichzeitig, 23.12.2026. Zwei Sätze mit
verschiedenen Stimmen, je 6 Folgen zu 8 Minuten (3 Folgen, je trocken und mit Musik/Geräusch/Effekten).
Schwellen wurden **nur** auf „Kalibrierung“ eingestellt; „Prüfung“ diente allein zum Messen.

* **Zersplittert:** überzählige Gruppen je echter Person. **Verloren:** Personen, die in einer anderen aufgingen
  (falsch zusammengelegt). **Handgriffe:** nötige Zusammenführungen plus Trennungen.
* **Vorschläge** zwischen Folgen: Genauigkeit / gefundener Anteil. RTF = Rechenzeit ÷ Spieldauer.

### Prüfsatz

| Verfahren | DER | Zersplittert | Verloren | Handgriffe | Alle Vorschläge | „Sehr ähnlich“ | RTF | RAM |
|---|---|---|---|---|---|---|---|---|
| Bisher (TitaNet Small, höchstens 10) | 0,385 | 20 | 14 | 34 | 0,86 / 0,78 | – | 0,302 | 941 MB |
| Schnell (TitaNet Small) | 0,177 | 14 | 5 | 19 | 0,79 / 0,55 | 1,00 / 0,16 | 0,033 | 767 MB |
| Ausgewogen (CAM++) | 0,066 | 10 | 0 | 10 | 0,95 / 0,75 | 1,00 / 0,62 | 0,027 | 624 MB |
| Maximale Genauigkeit (ERes2Net) | 0,065 | 4 | 0 | 4 | 0,95 / 0,89 | 1,00 / 0,80 | 0,052 | 773 MB |

### Kalibriersatz (zur Einordnung, nicht unabhängig)

| Verfahren | DER | Zersplittert | Verloren | Handgriffe | Alle Vorschläge | „Sehr ähnlich“ |
|---|---|---|---|---|---|---|
| Bisher | 0,339 | 22 | 16 | 38 | 0,64 / 0,70 | – |
| Schnell | 0,235 | 16 | 9 | 25 | 0,53 / 0,61 | 1,00 / 0,19 |
| Ausgewogen | 0,106 | 3 | 4 | 7 | 0,69 / 0,98 | 0,95 / 0,84 |
| Maximale Genauigkeit | 0,104 | 3 | 4 | 7 | 0,78 / 1,00 | 0,97 / 0,86 |

### Ziele

| Ziel | Schnell | Ausgewogen | Maximale Genauigkeit |
|---|---|---|---|
| ≥ 50 % weniger Zersplitterung | **nein** (30 %) | knapp ja (50 %) | ja (80 %) |
| ≥ 50 % weniger falsche Zusammenlegungen | ja (64 %) | ja (100 %) | ja (100 %) |
| ≥ 90 % Genauigkeit zwischen Folgen | nur „sehr ähnlich“ | ja; auf dem Kalibriersatz nur „sehr ähnlich“ | wie „Ausgewogen“ |
| ≥ 50 % weniger Handgriffe | **nein** (44 %) | ja (71 %) | ja (88 %) |
| Keine verlorene bestätigte Korrektur | durch Tests belegt, unabhängig vom Modell | ← | ← |

Bezug ist der Prüfsatz mit synthetischen Stimmen. **Wer nach dem Update nichts nachlädt, bleibt bei „Schnell“
und erreicht zwei der Ziele nicht.** „Ausgewogen“ lohnt den Download (rund 28 MB).

### Dialogspur (Spleeter)

Nur die drei Folgen mit Musik und Geräuschen, Original → Dialogspur:

| Satz | Modell | DER | Handgriffe | Gefundene Paare (alle) |
|---|---|---|---|---|
| Kalibrierung | Ausgewogen | 0,118 → 0,145 | 4 → 16 | 0,96 → 0,34 |
| Kalibrierung | Maximale Genauigkeit | 0,102 → 0,150 | 3 → 11 | 1,00 → 0,74 |
| Prüfung | Ausgewogen | 0,088 → 0,133 | 8 → 22 | 0,67 → 0,22 |
| Prüfung | Maximale Genauigkeit | 0,076 → 0,145 | 3 → 11 | 0,84 → 0,50 |

Das Ergebnis wurde in **jedem** Fall schlechter, vermutlich weil die Trennung Klangmerkmale der Stimme
verändert. Die Funktion bleibt deshalb ausgeschaltet und als experimentell gekennzeichnet. Aufwand: rund 45 s je
8 Minuten auf einem Thread, rund 620 MB RAM.

## 6. Geprüfte Modelle und Projekte

| Kandidat | Ergebnis |
|---|---|
| TitaNet Small / Large, CAM++, ERes2Net EN / Base | gemessen; Large und Base ohne Vorteil gegenüber CAM++ bzw. ERes2Net EN |
| Pyannote Community-1 | nicht eingebunden: Zugang nur mit Hugging-Face-Konto und Zustimmung, braucht PyTorch im ASR-Container. Nicht gemessen |
| Bandit v2 | nicht eingebunden: PyTorch, Gewichte extern. Nicht gemessen |
| Voice_Extractor | nicht eingebunden: setzt auf zugangsbeschränkte Modelle und PyTorch |
| masis-dub | Code Apache-2.0, einzelne Gewichte nicht-kommerziell; nur als Anregung gelesen |

Ein weiteres ONNX-Modell braucht einen Eintrag in `engines/catalog.py` und gemessene Schwellen in
`services/acoustics.py` (`PROFILES`).

## 7. Mit der eigenen Sammlung messen

Alles bleibt auf deinem Server. Ausgegeben werden nur Kennzahlen und Zeitmarken mit neutralen Kennungen.

1. Lege ein Projekt mit 3–5 Folgen derselben Serie an, transkribiere und lasse die Sprecher erkennen.
2. Arbeite die Prüfliste ab und kontrolliere die Zeitleiste jeder Folge **vollständig**. Was du nicht prüfst,
   gilt sonst fälschlich als richtig.
3. Lade unter Einrichtung → Modelle die Modelle, die du vergleichen willst.
4. Referenz ausgeben (die Projektkennung steht in der Adresszeile):

   ```sh
   docker compose exec worker-asr python -m hoerwerk speaker-export --project PROJEKTKENNUNG --out /data/messung
   ```

5. Messen, `--legacy` vergleicht mit dem früheren Verfahren:

   ```sh
   docker compose exec worker-asr python -m hoerwerk speaker-eval --manifest /data/messung/manifest.json --models nemo-titanet-small,wespeaker-campplus,3dspeaker-eres2net-en --legacy --out /data/messung/ergebnis/report.json
   ```

   Auf TrueNAS führst du nur den Teil ab `python` in der Shell des Containers `worker-asr` aus.

Die Zeitgrenzen dieser Referenz stammen aus der Erkennung selbst. Aussagekräftig sind daher Verwechslung,
Zersplitterung, verlorene Personen, Handgriffe und Vorschläge, **nicht** Fehlalarm und verpasste Sprache. Für diese
brauchst du von Hand gesetzte RTTM-Dateien (z. B. aus Audacity oder ELAN); das Manifest-Format zeigt
`speaker-eval --help`. Mit `--sweep` siehst du, ob andere Schwellen besser passen. Setze sie nur, wenn sie sich
auf Folgen bestätigen, die du **nicht** zum Einstellen benutzt hast: `HOERWERK_SPEAKER_CLUSTER_THRESHOLD` und
`HOERWERK_SPEAKER_MATCH_THRESHOLD`.

Synthetischer Vergleich zum Nachstellen: `scripts/make_speaker_benchmark.py` (Piper-Stimmen selbst laden).

## 8. Grenzen und nächste Schritte

* Keine Messung an echten Hörspielen. Schauspieler verstellen sich stärker als synthetische Stimmen; mit mehr
  Zersplitterung ist zu rechnen.
* Gleichzeitige Sprache wird erkannt und angezeigt, der Text aber nur einer Person zugeordnet.
* Sehr kurze Rollen (unter etwa 10 s) bleiben oft eigene, unsichere Gruppen. Das ist gewollt.
* Hat ein Sprecher mehrere Rollen und der Abschnitt keine eigene, wird nicht geraten: Der Skriptimport hält an,
  bis die Rolle ausdrücklich gewählt ist
  ([manuelle-sprecherzuordnung.md](manuelle-sprecherzuordnung.md#abschluss-und-folgeschritte)).
* Die Belegregeln für Rollennamen kennen übliche deutsche Formulierungen, keine Grammatik.
* Nächste Schritte in dieser Reihenfolge: Messung mit echten Folgen, danach Schwellen prüfen, dann ein
  Verfahren für überlappende Sprache.
