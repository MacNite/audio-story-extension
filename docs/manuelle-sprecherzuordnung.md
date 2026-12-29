# Sprecher und Rollen von Hand zuordnen

Schritt 3 „Sprecher & Hörproben“ hat zwei gleichwertige Wege, die sich jederzeit mischen lassen:

* **Manuell zuordnen** – Editor mit Zeitleiste. Braucht nur eine transkribierte Folge, kein weiteres Modell.
* **Automatisch erkennen** – die Sprechererkennung liefert Vorschläge
  ([Einzelheiten](speaker-recognition-v2.md)), die im selben Editor korrigiert werden.

Der Editor liegt im Reiter **Zeitleiste & Editor**. Er ist eine Beschriftung: Die Audiodatei wird nie
verändert, geschnitten oder neu geschrieben.

## Begriffe

| Begriff | Bedeutung |
|---|---|
| Sprecher | Person, die in der Aufnahme zu hören ist – projektweit, über alle Folgen |
| Rolle | Figur der Geschichte oder der Erzähler |
| Ausgabestimme | spätere synthetische Stimme (Schritt 4); eine Zuordnung erzeugt nie eine Einwilligung |

## Schnellstart

1. Schritt 1: Datei hochladen, Rechte bestätigen. Schritt 2: transkribieren.
2. Schritt 3 → **Manuell zuordnen** → Modus wählen.
3. Abschnitt anklicken, **Auswahl hören** (oder Eingabetaste).
4. Sprecher und Rolle wählen oder mit **+ Neu …** anlegen, dann **Zuordnen und weiter** – die nächste offene
   Stelle ist ausgewählt.
5. Ab der zweiten Stelle genügen die Schnellwahl-Schaltflächen oder die Tasten **1–9**.
6. Ist die Folge fertig, bietet der Editor die nächste an. Danach **Sprecher bestätigen**.

## Modus

| | Sprecher = Rollen (1:1) | Sprecher und Rollen getrennt |
|---|---|---|
| Wofür | Jede Person spricht genau eine Figur | Eine Person spricht mehrere Figuren oder auch den Erzähler |
| Auswahl | ein Feld; ein neuer Name legt Sprecher **und** Rolle verknüpft an | zwei unabhängige Felder; „Unverändert“ lässt die andere Seite stehen |
| Verknüpfung | genau ein Partner je Seite | beliebig viele; eine neue Verbindung wird mit „Verknüpfen und zuordnen“ bestätigt |

* Neue Projekte fragen beim ersten Öffnen. Projekte von vor dem Update bleiben im getrennten Modus.
* **1:1 → getrennt** ändert keine Daten. **Getrennt → 1:1** prüft der Server: Bei Mehrfachbeziehungen bleibt
  alles, wie es ist, und eine Liste zeigt die Stellen zum Auflösen.
* Gleiche Namen werden nie von selbst verknüpft.
* Hat ein Sprecher mehrere Rollen, bleibt die Rolle eines Abschnitts **offen**, bis sie ausdrücklich gewählt
  ist. Hat er genau eine, gilt sie automatisch.

## Zeitleiste

Drei Spuren auf derselben Zeitachse: **Audio** (Wellenform), **Transkript** (bei hohem Zoom einzelne Wörter) und
**Zuordnung** (im getrennten Modus „Sprecher“ und „Rolle“ untereinander). Es ist immer eine Folge geöffnet;
gewechselt wird über die Folgenauswahl oder die Pfeile daneben.

| Darstellung | Bedeutung |
|---|---|
| gestrichelt, neutral, „Nicht zugeordnet“ / „Rolle offen“ | noch zu tun |
| farbig mit gestricheltem Rand, „auto“ | automatisch erkannt |
| farbig mit durchgezogenem Rand | von Hand zugeordnet |
| „?“ | unsicher |
| Streifen | mehrere sprechen gleichzeitig |

Stark verkleinert fassen lange Folgen eng liegende Abschnitte zusammen; offene haben dabei Vorrang.

### Auswählen

* **Klick** wählt einen Abschnitt, **Doppelklick** spielt ihn. Klick auf Audio oder Lineal springt dorthin.
  (Früher startete der Klick auf einen Abschnitt sofort die Wiedergabe.)
* **Ziehen** über Audio oder Zuordnung markiert einen Bereich. Die Griffe und die Felder „von/bis“ korrigieren
  ihn. „Anfang hier“ / „Ende hier“ setzen die Grenzen beim Hören.
* **Umschalt+Klick** wählt durchgehend, **Strg/⌘+Klick** einzelne Abschnitte. Bei nicht zusammenhängender
  Auswahl spielt „Auswahl hören“ nur die markierten Abschnitte nacheinander.
* **Touch:** „Mehrere markieren“ macht aus Antippen eine Mehrfachauswahl, „Mit dem Finger Bereich ziehen“
  ersetzt vorübergehend das Scrollen. Die Liste „Abschnitte als Liste“ bietet dieselbe Auswahl mit Kästchen.
* Liegt im markierten Bereich kein Text, kann man ihn hören, aber nicht zuordnen.

### Einen Teil eines Abschnitts zuordnen

„Einrasten an“ steht normalerweise auf **Abschnitte**: Ausgewählt wird, was überwiegend im Bereich liegt.
Auf **Wörter** gestellt, endet die Auswahl an Wortgrenzen. Ohne Ziehen geht es über **Nur einen Teil zuordnen …**
und Markieren des Textes.

Vor dem Teilen zeigt der Editor, welcher Text gemeint ist, und die Schaltfläche heißt „Teilen und zuordnen“.
Der übrige Text behält seine Zuordnung; es geht kein Wort verloren und keines wird doppelt.

**Ohne zuverlässige Wortzeiten** – nach einer Textkorrektur oder wenn die Transkription keine lieferte – fragt
der Editor nach Textstelle **und** Schnittzeit. Er schätzt keine Zeiten.

### Tastatur

| Taste | Wirkung (im Editor, nie in Eingabefeldern) |
|---|---|
| ← → ↑ ↓, Pos1, Ende | Abschnitt wechseln |
| Umschalt + Pfeil | Auswahl erweitern |
| Leertaste | Abschnitt markieren |
| Eingabe | Auswahl hören |
| 1–9 | Schnellwahl zuordnen und weiter |
| Esc | Auswahl aufheben |
| Strg/⌘ + Z | letzten Schritt zurücknehmen |
| Strg/⌘ + Mausrad | Zoom um den Zeiger |

## Korrigieren und Rückgängig

* „Zuordnung entfernen“ leert Sprecher und Rolle. Im getrennten Modus lässt sich über „Nicht zugeordnet“ auch
  nur eine Seite leeren.
* **Rückgängig** nimmt eine ganze Aktion zurück – auch Teilungen, neu angelegte Sprecher und Rollen und neue
  Verknüpfungen – und funktioniert nach dem Neuladen. Spätere, unabhängige Entscheidungen bleiben.
* Ist das nicht mehr sicher möglich, weil etwa die neue Rolle inzwischen eine Stimme hat, sagt der Editor das
  und ändert nichts.
* Hat jemand (oder ein zweiter Tab) die Folge inzwischen geändert, wird nichts überschrieben: Der aktuelle
  Stand wird geladen, die Auswahl bleibt, danach erneut zuordnen.

## Zusammenspiel mit der automatischen Erkennung

* Zuordnungen von Hand bleiben bei jeder (auch der ersten) Erkennung bestehen, ebenso Rollen je Abschnitt.
* Von Hand **geleerte** Abschnitte bleiben leer. Im Dialog vor der Erkennung lassen sie sich ausdrücklich
  wieder freigeben.
* Nach einer neuen Transkription werden Handzuordnungen über ihre Zeitbereiche wiederhergestellt.
* Läuft für eine Folge eine Transkription oder Erkennung, ist nur diese Folge zum Ändern gesperrt; Anhören geht
  weiter.
* Eine Folge gilt nicht als „analysiert“, nur weil sie von Hand zugeordnet wurde.

## Abschluss und Folgeschritte

„Sprecher bestätigen“ verlangt mindestens einen zugeordneten Sprecher, mindestens eine Rolle, keine offenen
Rollenvorschläge und im 1:1-Modus eindeutige Paare. Bleiben Abschnitte offen, nennt ein Dialog ihre Zahl; sie
dürfen bewusst offen bleiben. Folgen ohne Rechte oder ohne passende Verwendung zählen nicht mit.

* Spätere Änderungen setzen Schritt 3 auf „Veraltet“, bis er erneut bestätigt ist. Stimmen, Skriptfassungen und Produktionen werden
  nie von selbst umgeschrieben; Schritt 5 weist auf einen veralteten Import hin.
* Beim **Skriptimport aus Transkripten** gilt die Rolle am Abschnitt. Ist sie nicht eindeutig, hält der Import an
  und bietet an, diese Stellen bewusst dem Erzähler zu geben – es wird nie still die erste Rolle genommen.

## Grenzen

* Ein Abschnitt hat genau einen Sprecher und höchstens eine Rolle. Gleichzeitige Stimmen kann der Editor
  kennzeichnen, aber nicht trennen.
* Eine Folge ist gleichzeitig geöffnet; eine Zeitleiste über alle Folgen gibt es nicht.
* Es gibt kein Wiederholen (Redo).
* Der Verlauf umfasst die letzten 200 Editor-Aktionen je Projekt.

## Technik

| Teil | Ort |
|---|---|
| Zuordnen, Teilen, Anlegen, Verknüpfen in einer Transaktion | `services/speaker_editor.py` |
| Modus, 1:1-Prüfung, Revision, Sperren, Fortschritt, Abschlussprüfung | `services/assignments.py` |
| Rückgängig für Editor-Aktionen | `services/editor_history.py` (auf `speaker_operations`/`transcript_ops`) |
| Schutz von Handarbeit, Stimmproben, Personen | `services/identities.py` |
| Oberfläche | `frontend/src/features/steps/speakers/editor/` |

| Endpunkt | Zweck |
|---|---|
| `GET /api/projects/{id}/speaker-editor` | Modus, Folgen mit Fortschritt und Sperren, Abschlussprüfung, Rückgängig |
| `POST /api/projects/{id}/speaker-editor/assign` | eine Editor-Aktion; je Seite `keep`, `assign`, `create` oder `clear` |
| `PUT /api/projects/{id}/speaker-editor/mode` | Modus wechseln |
| `GET /api/sources/{id}/speaker-timeline?detail=true` | ganzer Text, Rollen, Kennungen und Revision |
| `GET /api/sources/{id}/speaker-timeline/words?start&end` | Wortzeiten eines Ausschnitts (höchstens 15 Minuten) |

Konflikte kommen als HTTP 409 mit `code`: `stale_revision`, `link_required`, `speaker_mode_conflict`,
`open_passages`, `unclear_roles`.

Migration `0008_speaker_editor` ergänzt nur Spalten: `projects.speaker_mode` (leer = getrennt, wie bisher),
`projects.speakers_confirmation`, `segments.role_manual` und `script_versions.assignment_fingerprint`. Schon
gesetzte Rollen an Abschnitten gelten als Handarbeit; frühere Bestätigungen bleiben gültig.
Migration `0010_confirmation_baseline` hinterlegt für sie den Stand beim Update als Vergleich, damit auch dort
spätere Änderungen Schritt 3 auf „Veraltet“ setzen.
