# Zusätzliche Audioressourcen

Fertige Audiodateien – Intro, Titelmusik, Trenner, Outro, Jingle – laufen im Hörbuch oder Hörspiel **so, wie
sie hochgeladen wurden**: vollständig, einmal je Platzierung, in Originalgeschwindigkeit, Originaltonhöhe und
Originalpegel, zwischen den gesprochenen Teilen. Die Funktion ist freiwillig und unabhängig vom
[Soundstudio](soundstudio.md): Sie funktioniert auch, wenn es ausgeschaltet ist, und neben einem freigegebenen
Vertonungsplan.

Audioressourcen sind **keine Quellen**. Sie werden nie transkribiert, nach Sprechern ausgewertet, zum Klonen
von Stimmen, für die Text-KI oder die Sprachsynthese verwendet und nie an einen Dienst übertragen.

## In drei Schritten

1. **Schritt 1 → „Zusätzliche Audioressourcen“:** Typ wählen, Dateien hineinziehen (MP3, M4A, M4B, WAV, FLAC,
   OGG), Nutzungsrechte je Datei bestätigen. Der Typ schlägt eine Standardplatzierung vor; beides lässt sich
   getrennt ändern.
2. **Schritt 5 → „Audioressourcen“** (optional): für diese Skriptfassung Regeln ändern, einzelne Kapitel
   auslassen oder Dateien gezielt platzieren – auch über das Menü eines Textblocks („Vor/Nach diesem Block …“).
   Im Text erscheinen Einspielungen als gestrichelte Markierung. Sie zählen nicht als Wörter und werden nie
   vorgelesen.
3. **Schritt 7 → „Audioressourcen & Abspielreihenfolge“** (optional): die wirksame Abspielfolge prüfen, ordnen,
   für diese Produktion übersteuern, einzelne Dateien ausschließen oder ausdrücklich „Ohne zusätzliche
   Audioressourcen produzieren“ wählen. „Übergang anhören“ erzeugt eine kurze Hörprobe der Stelle mit dem
   Text davor und danach.

| Typ | Vorgeschlagene Platzierung |
| --- | --- |
| Intro | einmal am Buchanfang |
| Titelmusik / Theme Song | einmal am Buchanfang, nach dem Intro |
| Kapitel-Intro | vor jedem Kapitel |
| Trenner / Übergang | zwischen den Kapiteln, nicht nach dem letzten |
| Kapitel-Outro | nach jedem Kapitel |
| Outro | einmal am Buchende |
| Sonstige | nur manuell – läuft erst, wenn sie platziert wurde |

## Was gilt?

* **Vorrang:** Projektvorgabe (Schritt 1) → Skriptfassung (Schritt 5) → Produktion (Schritt 7). Die spätere
  Angabe gewinnt; die Herkunft steht an jeder Einspielung.
* **Kein versehentliches Doppeln:** Eine Einzelplatzierung an derselben Stelle ersetzt die Regel derselben
  Datei. Läuft eine Datei trotzdem zweimal direkt hintereinander, erscheint ein Hinweis.
* **Kapitelgrenze:** Kapitelende → „Zwischen den Kapiteln“ → übliche Kapitelpause → Kapitelanfang. Es entstehen
  keine zusätzlichen Pausen.
* **Kapiteldateien:** Buchanfang gehört zum ersten, Buchende zum letzten Kapitel, „Zwischen den Kapiteln“ zum
  vorhergehenden. WAV-Master, M4B, Gesamt-MP3 und die Kapitel-MP3s nacheinander enthalten dieselbe Folge.
* **Feste Ziele:** Platzierungen hängen an der stabilen Kennung von Kapitel, Szene oder Block. Verschwindet das
  Ziel, wird die Platzierung als veraltet gemeldet und kann neu gewählt, abgeschaltet oder entfernt werden –
  sie wandert nie von selbst.
* **Sperren:** Fehlende oder veränderte Dateien, fehlende Rechte, ungeeignete Lizenzen und veraltete Ziele
  sperren die Produktion, bis sie behoben oder ausgeschlossen sind. Nicht verwendete Dateien sperren nichts.
* **Zeiten** in Schritt 5 und 7 sind geschätzt, bis der Text vertont ist. Kapitelmarken und Dauern der Exporte
  werden aus dem tatsächlich zusammengesetzten Ton berechnet.
* **Kurze Vorschau:** enthält nur Einspielungen, deren Stelle im Ausschnitt liegt, und nennt die Zahl der
  übrigen.

## „Unverändert“ – genau genommen

Das Original bleibt Byte für Byte erhalten; seine Prüfsumme wird beim Hochladen gespeichert und vor der
Verwendung geprüft. Es gibt kein Kürzen, Wiederholen, Blenden, Absenken und keine Lautheitsanpassung – auch
nicht für die fertige Gesamtdatei.

Für eine gemeinsame Datei müssen Abtastrate und Kanalzahl angeglichen werden. Das geschieht nur auf einer
verlustfreien Arbeitskopie. **MP3 und M4B sind verlustbehaftet:** Beim Kodieren des Exports wird der gesamte Ton
neu komprimiert, deshalb ist er dort nicht bitgenau gleich dem Original. Am nächsten kommt der WAV-Master.
Würde die Umrechnung übersteuern, erscheint ein Hinweis an der Datei; leiser gemacht wird sie nicht.

## Rechte, Lizenzen und Credits

Ohne bestätigte Rechte läuft eine Datei in keiner Produktion (serverseitig geprüft). Unter „Lizenz und Nachweis“
lassen sich Lizenz, Urheber und Herkunft eintragen. Es gelten dieselben Regeln wie im Soundstudio: NC-Lizenzen
nicht in kommerziellen Projekten, unbekannte Lizenzen nur mit Nachweis, ND-Lizenzen gar nicht, weil das Einfügen
als Bearbeitung gelten kann. Verwendete Dateien mit Nennungspflicht stehen in den Credits des Exports.

## Produzieren, aktualisieren, löschen

* Beim Start wird die geprüfte Abspielfolge mit Prüfsummen **eingefroren**. Fortsetzen und Wiederholen nutzen
  genau diesen Stand; spätere Änderungen markieren die Produktion als „nicht mehr aktuell“. Dazu gehören auch das
  Umschalten von „Ohne zusätzliche Audioressourcen produzieren“ und ein geänderter Nachweis, der bei besonderen
  Lizenzen in den Credits steht. Wer nur beim Start über die API `without_resources` angibt, trifft eine einmalige
  Wahl – sie gilt unabhängig vom Schalter.
* Ist eine Änderung an Platzierungen nicht gespeichert, bleibt der Hinweis stehen, bis du sie wiederholst oder
  verwirfst. Bis dahin starten weder Produktion noch Hörprobe.
* Ändert sich nur eine Platzierung, wird neu zusammengesetzt, aber nichts neu gesprochen.
* Fehlt eine eingeplante Datei oder ist sie beschädigt, bricht die Produktion mit einer Meldung ab. Es entsteht
  kein scheinbar vollständiges Hörbuch ohne die Datei; der letzte gültige Export bleibt erhalten.
* Beim Entfernen einer Datei werden ihre Verwendungen genannt. Braucht eine vorhandene Produktion sie noch,
  bleibt das Original bis zu deren Löschung gespeichert.
* Die Dateien liegen unter `/data/projects/<projekt-id>/` und sind damit in der [Sicherung](backup.md) enthalten.

## Grenzen

* Einspielungen laufen immer nacheinander, nie unter der Sprache. Hintergrundmusik, Lautstärke, Kürzen und
  Blenden sind Aufgabe des Soundstudios.
* Es gibt keine KI-Vorschläge für Platzierungen.
* Szenen- und Blockziele setzen eine Fassung mit geschriebenem Text voraus; geplante, noch leere Kapitel lassen
  sich erst danach wählen.
