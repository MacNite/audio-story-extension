# Besetzungsabgleich: Personen der Geschichte und ihre Stimmen

Rollen entstehen an mehreren Stellen: aus der Sprechererkennung (Schritt 3), von Hand, beim
Manuskript-Import, aus der Serienbibel und – neu – aus dem Handlungsplan. Der **Besetzungsabgleich**
führt diese Quellen zusammen und zeigt, welche Person der Geschichte noch keine Rolle, keine Stimme oder
keine bestätigte Stimme hat. Für diese Personen entsteht aus ihrer Beschreibung eine **Stimmvorgabe**
(Beschreibung und Probesatz). Daraus entwirft das Stimmdesign Varianten. Anhören, Auswählen und
Bestätigen bleiben bewusste Entscheidungen in der Rollenkarte.

## Wo

* **Schritt 4 (Stimmenstudio), oben: „Besetzungsabgleich“** (Sprungziel `#besetzung`).
* **Schritt 5 (Skript):** Hinweis „Besetzung unvollständig“ mit der Schaltfläche **Besetzung prüfen**.
  Er ist als Warnung markiert, sobald eine Rolle mit Text im aktuellen Skript noch keine bestätigte Stimme
  hat. Die Freigabe des Skripts bleibt dann serverseitig gesperrt.
* **Serienbibel:** Status je Figur sowie **Als Rolle übernehmen** und **Alle ohne Rolle übernehmen**.
* **Stimmdesign in der Rollenkarte:** Die Stimmvorgabe der Rolle ist der Startwert für „Stimme
  beschreiben“ und „Satz für die Hörproben“. Weicht sie später ab, bietet **Vorgabe übernehmen** sie an.

## Abgleich

Personen werden aus drei Quellen gelistet:

1. **Rollen** des Projekts.
2. **Figuren der Serienbibel**, die keiner Rolle zugeordnet sind.
3. **Namen aus dem Handlungsplan** der aktuellen Fassung, die weder Rolle noch Bibel-Figur sind (z. B.
   nach Handbearbeitung). Als aktuelle Fassung gilt der Entwurf, sonst die neueste freigegebene Fassung.

Eine Rolle gehört zu einer Bibel-Figur, wenn eine der folgenden Regeln greift (in dieser Reihenfolge):

1. ausdrückliche Verknüpfung (Vorgabe bearbeiten → „Figur in der Serienbibel“),
2. gleicher Name (Groß-/Kleinschreibung und Leerzeichen egal),
3. **eindeutiger** Teilname, z. B. „Frieda“ ↔ „Frieda Larsen“. Anreden, Titel und
   Verwandtschaftswörter („Frau“, „Kapitän“, „Opa“ …) zählen dabei nicht. Passt ein Teilname zu mehreren
   Figuren oder Rollen, bleibt er offen.

| Status | Bedeutung | nächster Schritt |
|---|---|---|
| Rolle fehlt | Figur aus Bibel oder Handlungsplan ohne Rolle | **Als Rolle anlegen** oder **Ausblenden – spricht nicht** |
| Stimme fehlt | Rolle ohne Stimme | **Stimmen entwerfen** (oder Stimmart in der Rollenkarte wählen) |
| Stimme bestätigen | Stimme vorhanden, aber keine bestätigte Version | Variante anhören, auswählen, bestätigen |
| Stimme gesperrt | Einwilligung widerrufen | in der Rollenkarte erneut bestätigen oder andere Stimme |
| Besetzt | bestätigte Stimme | – |

Ausgeblendete Personen (z. B. eine Katze, die nur erwähnt wird) bleiben unter „Ausgeblendet“ sichtbar und
lassen sich wieder einblenden. Ausblenden geht nur für Personen ohne Rolle.

## Rückkopplung aus der Geschichte

* **Handlungsplan:** Die Text-KI darf neue, für die Handlung nötige Figuren in `new_characters`
  vorschlagen (höchstens acht, mit Kurzbeschreibung). Nach dem Plan legt der Server dafür Rollen an
  (Herkunft „neu im Handlungsplan“, mit Beschreibung) und ergänzt eine regelbasierte Stimmvorgabe. Bereits
  vorhandene Rollen werden nicht doppelt angelegt; Szenenrollen werden auf die vorhandene Schreibweise
  angeglichen. Unbekannte Rollen in Szenen, die nicht als neue Figur angelegt sind, weist die Prüfung
  weiterhin zurück.
* **„Rollen, die vorkommen sollen“** aus der Vorlage einer neuen Fassung wird jetzt an die Planung
  übergeben (bisher wirkungslos).
* **Serienbibel:** neue Figuren erscheinen sofort im Abgleich und lassen sich mit Beschreibung und
  Stimmvorgabe als Rolle übernehmen (Herkunft „aus Serienbibel“, verknüpft mit der Figur).

Mit **„Nur vorhandene Rollen verwenden“** (Schritt 5) entfällt diese Rückkopplung: Weder Plan noch Bibel legen
Rollen an, „Als Rolle übernehmen“ ist gesperrt
([quellen-stimmen-rollen.md](quellen-stimmen-rollen.md#schritt-5-nur-vorhandene-rollen-verwenden)).

## Stimmvorgaben

**Aus Beschreibungen (Regeln, sofort, lokal):** Aus der Beschreibung (Bibel-Figur vor Rollenbeschreibung)
werden Geschlecht, Alter („45-jährig“, „jung“, „alt“, „Großvater“ …) und Art abgeleitet, z. B.
„Männliche Stimme, älter und reif, Deutsch, natürliche und deutliche Aussprache. Passend zur Figur: …“.
Der Probesatz lautet „Ich bin <Vorname>. <neutraler Satz>“. Der Erzähler bekommt eine ruhige,
gut verständliche Erzählstimme mit dem Grundton der Geschichte.

**Mit Text-KI („Stimmen beschreiben“, `voice_briefs`):** formuliert Beschreibung und einen
charakteristischen Probesatz je Rolle, in Stapeln zu höchstens zehn Rollen. Es gelten die üblichen
Regeln der Text-KI ([text-ki.md](text-ki.md)): Ziel je Aufgabe, Datenumfang, Übertragungsvorschau und
Freigabe, die an den geprüften Plan gebunden ist (Rollenauswahl und „Bearbeitete Vorgaben ersetzen“
gehören dazu).

* Übertragen werden Rollenname, Art (Erzähler/Figur), Beschreibung, Ton und Schauplatz – **extern nur aus
  der Freigabefassung der Serienbibel** bzw. aus Rollenbeschreibungen, die du selbst angelegt hast. Die
  aus Transkripten abgeleitete Begründung von Rollenvorschlägen geht nie an externe Ziele.
* Keine Transkripte, keine Hörproben, keine Stimm- oder Audiodaten.
* Datenumfang „Nur geprüfte Zusammenfassungen und Schreibvorgaben“ genügt. In der Vorlage „Lokal
  analysieren, extern schreiben“ bleibt die Aufgabe lokal.

Von Hand bearbeitete Vorgaben („bearbeitet“) werden weder von Regeln noch von der Text-KI überschrieben,
außer „Bearbeitete Vorgaben ersetzen“ ist gewählt.

## Stimmen entwerfen

**Stimmen entwerfen** startet für jede gewählte Rolle einen Auftrag „Stimmvarianten erzeugen“
(Qwen3-TTS VoiceDesign; im Testmodus die sichtbar gekennzeichnete Test-Engine) mit 1–4 Varianten.
Fehlt einer Rolle noch die Vorgabe oder der Probesatz, wird beides zuerst regelbasiert ergänzt. Rollen
ohne Stimme bekommen eine neue beschriebene Stimme „<Rolle> (Design)“. Läuft für eine Stimme bereits ein
Entwurf, wird er weiterverwendet.

Rollen mit Hörproben aus Schritt 3 werden ebenfalls übersprungen: Ihre Stimme entsteht verbindlich aus der Hörprobe
([Stimmgrundlage](quellen-stimmen-rollen.md#schritt-4-stimmen-entstehen-aus-der-hörprobe)).

Übersprungen (mit Grund) werden Rollen mit gesperrter oder bereits bestätigter Stimme und Rollen mit
Standard- oder Referenzstimme. Die schweren Aufträge laufen wie immer nacheinander. Ist die
Stimmdesign-Engine nicht eingerichtet, schlägt der Auftrag mit klarer Meldung fehl; es wird nichts still
ersetzt. Keine Variante wird automatisch übernommen oder bestätigt.

## Schnittstellen

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/projects/{id}/casting` | Abgleich: Personen, Status, Zusammenfassung |
| POST | `/api/projects/{id}/casting/roles` | Rollen aus Bibel-Figuren (`names`, optional `with_briefs`) |
| POST | `/api/projects/{id}/casting/ignore` | Person ohne Rolle aus- bzw. einblenden |
| POST | `/api/projects/{id}/casting/briefs[?plan_id=…]` | Vorgaben: `method` `rules` (sofort) oder `ai` (Auftrag `voice_briefs`) |
| POST | `/api/projects/{id}/casting/voices` | Stimmen entwerfen (`role_ids`, `count` 1–6) |
| PATCH | `/api/roles/{id}` | zusätzlich `bible_name`, `voice_instruct`, `voice_sample` |

Datenmodell (Migration `0006`): `roles.origin` (speaker, manual, import, bible, outline), `bible_name`,
`voice_instruct`, `voice_sample`, `voice_brief_origin` (rules, ai, manual). Ausgeblendete Namen stehen in
den Projekt-Metadaten (`casting_ignored`).
