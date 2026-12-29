# Quellenart, Stimmgrundlage und Rollenvorgabe

Drei Entscheidungen, die von den Quellen bis zum Skript durchgereicht werden, und wo sie serverseitig gelten.

## Schritt 1: Was sind diese Dateien?

| Auswahl (`source_mode`) | Bedeutung |
|---|---|
| **Mehrere Hörbücher** (`separate_books`, Standard) | Jede Datei ist ein eigenes Werk, z. B. Folgen einer Serie. |
| **Kapitel desselben Hörbuchs** (`same_book_chapters`) | Alle Dateien sind zusammen ein Werk; die Reihenfolge der Liste ist die Erzählreihenfolge. |

Die Angabe ist Kontext für die Text-KI (Rollennamen, Kapitelnotizen, Serienbibel, Auftragspaket für den externen
Chat). Dateien werden nicht zusammengefügt und Zeitmarken nicht verändert. **Sprecher werden dadurch nie
zusammengeführt**, bestätigte Zuordnungen bleiben unberührt.

Umschalten oder Umsortieren macht vorhandene Ergebnisse nicht ungültig, kennzeichnet aber Serienbibel und
Skriptfassungen als „auf früherem Stand erzeugt“ – mit Grund. Neu erzeugt wird nur auf Klick.

## Schritt 3: Sprecher je Rolle

Jede Rollenkarte zeigt die zugeordneten Sprecher in einer Zeile (z. B. „Sprecher 1, Sprecher 4 +2“) und klappt die
Mehrfachauswahl erst auf Klick oder per Tastatur auf. Ab acht Sprechern gibt es ein Suchfeld (Name oder Quelle).
Änderungen werden sofort gespeichert, je Rolle nacheinander; schlägt das Speichern fehl, bieten
„Erneut versuchen“ und „Verwerfen“ den nächsten Schritt an.

## Schritt 4: Stimmen entstehen aus der Hörprobe

Hat eine Rolle Sprecher mit Hörproben, entsteht ihre Stimme **verbindlich** aus einer davon. Beschriebene Stimmen und
Standardstimmen sind nur für Rollen ohne Hörprobe möglich.

* **Vorauswahl:** geeigneter Favorit, sonst beste Qualität, sonst feste Reihenfolge. Sie ist ein Vorschlag – die
  Einwilligung, „Als Referenz verwenden“ und das Bestätigen der Version bleiben eigene Schritte.
* **Sichtbare Herkunft:** Sprecher, Quelle, Zeitbereich, Text und Zustand „Vorgeschlagen“, „Gewählt – noch zu
  bestätigen (Version n)“ oder „Aktuell bestätigt (Version n)“. „Referenz anhören“ spielt immer die gespeicherte
  Referenz der Version, auch wenn die Hörprobe in Schritt 3 später geändert oder gelöscht wurde.
* **Eine Referenz muss zur Rolle passen:** Sie muss von einer Person stammen, die der Rolle zugeordnet ist
  (zusammengeführte Sprecher zählen als eine Person). Sonst wird sie abgelehnt.
* **Keine Hörprobe geeignet** (z. B. zu kurz, Quelle ohne Stimmfreigabe): Meldung mit Verweis auf Schritt 3, kein Ersatz.
* **Bestandsstimmen:** Bereits bestätigte Design- oder Standardstimmen bleiben nutzbar und sind als solche
  gekennzeichnet; „auf Hörprobe umstellen“ ist eine bewusste Entscheidung.

Durchgesetzt in `services/voice_basis.py` für Anlegen, Varianten, neue Versionen, Testsätze, Bestätigen, Zuweisen an
Rollen und Textblöcke, Sammelentwurf im Besetzungsabgleich und in den Aufträgen. Fehlercodes:
`reference_required`, `reference_mismatch`.

## Schritt 5: Nur vorhandene Rollen verwenden

Projektschalter (`existing_roles_only`, Standard aus). Eingeschaltet sind nur **bestätigte** Rollen aus Schritt 3
erlaubt, je Fassung zusätzlich eingrenzbar über die Rollenauswahl.

| Weg | Verhalten |
|---|---|
| Serienbibel, Handlungsplan, Szenen (lokal und extern) | abschließende Rollenliste in der Anweisung; jede Antwort wird geprüft, bei Verstoß begrenzt nachgefordert, dann abgelehnt |
| Externer Chat | Vorgabe steht im Auftragspaket, dieselbe Prüfung beim Import |
| Manuskript-Import, Fassung aus Transkripten | unbekannte Sprecher werden gemeldet, nie als Rolle angelegt |
| Bearbeiten von Bibel, Plan und Blöcken, direkte API-Aufrufe | nicht erlaubte Rollen werden abgelehnt |
| Rollen aus Bibel-Figuren (Besetzungsabgleich) | gesperrt |
| Freigabe und Produktion | gesperrt, solange Sprechtext einer nicht erlaubten Rolle vorhanden ist |

Zentral aufgelöst in `services/role_policy.py`, Fehlercode `role_limit`. Einstellung und Rollenstand gehören zum Auftrag:
Ändern sie sich, während er läuft, wird das Ergebnis verworfen. Vorhandene Texte werden beim Umschalten nie
geändert; Konflikte erscheinen als Hinweis mit Weg zur Korrektur.

**Grenze:** Geprüft werden Rollen, Figurenlisten, Szenenbesetzungen und Sprecherangaben. Ob in frei formuliertem
Erzähltext doch ein neuer Name fällt („der alte Bäcker Hansen winkte“), steuert nur die Anweisung an das Modell –
das lässt sich nicht zuverlässig automatisch erkennen. Lies die Szenen vor der Freigabe.

## Bestehende Projekte

Migration `0011` ergänzt `projects.source_mode` und `projects.existing_roles_only` mit den Standardwerten. Bestehende
Projekte verhalten sich in Schritt 1 und 5 wie bisher; vorhandene Serienbibeln werden durch das Update nicht als
veraltet markiert. Neu gilt für alle Projekte die Hörproben-Pflicht bei **neuen** Stimmen (Schritt 4).
