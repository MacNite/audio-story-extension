# Benutzer und Projektsichtbarkeit

Hörwerk Studio kann von mehreren Personen genutzt werden. Jede Person hat ein eigenes Konto. Projekte sind
entweder **privat** (nur für das Konto sichtbar, dem sie gehören) oder **geteilt** (für alle angemeldeten
Konten sichtbar und bearbeitbar).

## Rollen

| Rolle | Darf |
| --- | --- |
| **Administration** | alles, was „Bearbeitung“ darf; außerdem **Einrichtung** (Modelle, Ollama, KI-Anbieter, Aufgabenzuordnung, Preise, Kostenklärung) und **Benutzer** (anlegen, Rollen, sperren, Passwort zurücksetzen, löschen). Darf externe Text-KI immer freigeben. |
| **Bearbeitung** | eigene Projekte anlegen und bearbeiten, an geteilten Projekten mitarbeiten. Die Einrichtung kann nur gelesen werden (Statusanzeigen), nicht geändert. |

Zusätzlich gibt es je Konto die Berechtigung **„Externe Text-KI“**. Nur wer sie hat, kann Übertragungen
an externe Anbieter (z. B. OpenAI/ChatGPT) freigeben **und starten** – auch dann, wenn jemand anderes die
Freigabe im Projekt bereits gemerkt hat. Hintergrund: externe Aufrufe kosten Geld über euren
API-Schlüssel. Lokale Text-KI (Ollama) dürfen alle nutzen. Administrationskonten haben die Berechtigung
immer.

Das Konto aus der Installation (`HOERWERK_ADMIN_USER`, Standard `admin`) ist ein Administrationskonto.
Nach einem Update von einer Version ohne Benutzerverwaltung werden alle bestehenden Konten zu
Administrationskonten.

## Projekte: privat oder geteilt

| | privat | geteilt |
| --- | --- | --- |
| sehen, öffnen, Audio abspielen | nur das eigene Konto | alle Konten |
| bearbeiten (alle sechs Schritte) | nur das eigene Konto | alle Konten |
| Sichtbarkeit ändern, löschen, KI-Datenumfang, Budget und Aufgabenzuordnung des Projekts | das eigene Konto | das eigene Konto und die Administration |
| privat stellen | das eigene Konto | nur das eigene Konto |

* **Neue Projekte sind privat.** Beim Anlegen lässt sich „Für alle Benutzer“ wählen, später über das
  Menü der Projektkarte („Für alle Benutzer freigeben“ bzw. „Nur für mich sichtbar machen“).
* **Auch die Administration sieht fremde private Projekte nicht** – weder in der Projektliste noch über
  direkte Links, Audio-Adressen, Aufträge oder Live-Fortschritt. In der Kostenübersicht erscheinen
  deren Kosten nur als „Privates Projekt (anderes Konto)“, ohne Titel.
* Bestehende Projekte aus der Zeit vor der Benutzerverwaltung bleiben **geteilt** und gehören dem ältesten
  Konto. Am Verhalten ändert sich nichts.

> Wer Zugriff auf den Server selbst hat (Shell, Datenbank, Datasets), kann alle Daten lesen. Die
> Sichtbarkeit schützt innerhalb der Anwendung, nicht gegen Personen mit Serverzugang.

## Konten verwalten (Administration)

Oben in der Navigation **Benutzer** öffnen.

1. **Benutzer anlegen:** Benutzername (2–80 Zeichen: Buchstaben, Ziffern, `.`, `-`, `_`, `@`),
   Startpasswort (wird zufällig vorgeschlagen, mind. 10 Zeichen), Rolle und optional „Externe Text-KI“.
   Standardmäßig muss beim ersten Anmelden ein **eigenes Passwort** festgelegt werden – vorher lässt der
   Server nichts anderes zu. Das Startpasswort auf sicherem Weg weitergeben.
2. **Passwort zurücksetzen:** setzt ein neues Startpasswort, meldet das Konto auf allen Geräten ab und
   verlangt beim nächsten Anmelden ein eigenes Passwort. (Das eigene Passwort ändert man über das
   Benutzermenü → „Passwort ändern“.)
3. **Sperren:** meldet das Konto sofort überall ab (auch Live-Verbindungen); Anmelden ist bis zum
   Entsperren nicht möglich. Projekte und Daten bleiben erhalten.
4. **Rolle ändern:** „Zur Administration machen“ bzw. „Administrationsrechte entziehen“.
5. **Konto löschen:** Gehören dem Konto Projekte, wählt man ein Konto, das sie übernimmt. Private
   Projekte bleiben privat – sie sind danach nur für das übernehmende Konto sichtbar. Wer nichts
   übertragen möchte, sperrt das Konto stattdessen.

Schutzregeln: Es bleibt immer mindestens ein aktives Administrationskonto. Das eigene Konto lässt sich
weder sperren noch löschen noch herabstufen.

## Notfall: kein Zugang mehr

Auf dem Server (Shell), z. B. TrueNAS:

```sh
sudo docker exec -it ix-hoerwerk-api-1 python -m hoerwerk reset-password --user admin
# Konto, das Administrationsrechte bekommen soll (z. B. wenn niemand mehr Admin ist):
sudo docker exec -it ix-hoerwerk-api-1 python -m hoerwerk reset-password --user admin --admin
```

Das neue Passwort (mind. 10 Zeichen) wird verdeckt abgefragt. Der Befehl entsperrt das Konto, beendet alle
Sitzungen und legt es an, falls es nicht existiert. Docker Compose: `docker compose exec api python -m
hoerwerk reset-password …`.

## Technische Umsetzung

* Rollen und Status liegen in der Tabelle `users` (`is_admin`, `disabled`, `must_change_password`,
  `allow_external_ai`, `last_login_at`), Eigentum und Sichtbarkeit in `projects` (`owner_id`,
  `visibility`); Migration `0003`.
* Jede API-Anfrage bindet das angemeldete Konto an ihre Datenbanksitzung. Ein Sitzungs-Ereignis prüft
  **jede geladene Zeile**, die zu einem Projekt gehört – direkt oder über die Elternzeile (Segment →
  Quelle, Stimmversion → Stimme, Skriptblock → Skriptfassung, Export → Produktion). Gehört sie zu einem
  nicht sichtbaren Projekt, antwortet die API mit 404 wie bei einer unbekannten ID
  (`backend/hoerwerk/access.py`). Listen filtern im SQL auf sichtbare Projekte.
* Live-Ereignisse (SSE) prüfen Sichtbarkeit und Sitzung alle 15 Sekunden neu; gesperrte Konten verlieren
  die Verbindung.
* Endpunkte für Einrichtung, KI-Anbieter, Preise, Kostenklärung und Benutzer verlangen
  Administrationsrechte (`AdminDep`).
* Tests: `backend/tests/integration/test_users.py`, `test_textai_flow.py::test_external_ai_needs_account_permission`,
  `frontend/e2e/users.desktop.spec.ts`.
