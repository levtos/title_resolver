# Title Resolver

Home-Assistant-Custom-Integration für Netflix-Titelmetadaten. Nach einmaliger Einrichtung ruft Home Assistant den Titelverlauf des gewählten Profils direkt ab. Das Ergebnis erscheint in `media_player.title_resolver_netflix`.

## Installation

Home Assistant ab **2026.10.4**.

- **HACS bis Home Assistant 2026.10**. Öffne HACS, füge `https://github.com/levtos/title_resolver` als benutzerdefiniertes Repository vom Typ **Integration** hinzu und lade **Title Resolver** herunter. [HACS-Anleitung](https://hacs.xyz/docs/faq/custom_repositories/)
- **Home Assistant ab 2026.11**. Öffne **Einstellungen → Marketplace**, wähle **Über Link hinzufügen** und gib `https://github.com/levtos/title_resolver` ein. [Marketplace-Anleitung](https://www.home-assistant.io/integrations/marketplace/)

Starte Home Assistant anschließend neu. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und suche nach **Title Resolver**. Bei einem vorhandenen Eintrag fordert Home Assistant die Netflix-Sitzung über die erneute Authentifizierung an.

## Netflix-Sitzung einrichten

1. Öffne über den Einrichtungsdialog die [originale Netflix-Anmeldeseite](https://www.netflix.com/login). Melde dich an, wähle das gewünschte Profil und öffne dessen [Titelverlauf](https://www.netflix.com/viewingactivity).
2. Öffne die Entwicklerwerkzeuge im Browser und gehe zu **Netzwerk**. Lade den Titelverlauf neu und wähle die Dokumentanfrage an `www.netflix.com` mit dem Pfad `/settings/viewed` oder `/viewingactivity`. Unter **Anfrage-Header** findest du `Cookie`. Kopiere dessen Wert.
3. Füge den Wert ausschließlich im Passwortfeld des Home-Assistant-Dialogs ein. Home Assistant überprüft den Sitzungs-Cookie und liest testweise den Titelverlauf. Bestätige anschließend das von Netflix gemeldete Profil.

Netflix blockiert seine Anmeldeseite im iFrame. Die Anmeldung findet deshalb in einem normalen Netflix-Tab statt. Sobald das Profil bestätigt ist, übernimmt Home Assistant die Abrufe. Der Browser kann geschlossen werden. Bei abgelaufenen oder widerrufenen Cookies zeigt Home Assistant einen Dialog zur erneuten Authentifizierung. [So funktioniert `X-Frame-Options: DENY`](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/X-Frame-Options)

Die Cookie-Werte sind Zugangsdaten. Die Integration filtert den eingefügten Header auf `NetflixId`, `SecureNetflixId` und, wenn vorhanden, `nfvdid`. Home Assistant speichert sie im lokalen Integrationseintrag. Die HA-Konfigurationsdaten und Backups enthalten sie daher im Klartext, sofern das jeweilige Backup nicht verschlüsselt ist. Der Client sendet sie ausschließlich per HTTPS an `www.netflix.com` und folgt keinen Weiterleitungen auf andere Hosts. Teile den Cookie-Header weder in GitHub-Issues noch in Chats oder Logs.

## Betrieb

Home Assistant fragt die erste Seite des Profilverlaufs einmal pro Minute über den Netflix-Web-Endpunkt AUI ab. Verwende für einen manuellen Test die Aktion `homeassistant.update_entity` mit `media_player.title_resolver_netflix`. Netflix verwendet seinen eigenen Zeitstempel für den Verlauf. `observed_at` kommt erst hinzu, wenn Home Assistant nach der Startabfrage eine Änderung erkennt.

Die Entität bleibt `idle` und zeigt den letzten Verlaufseintrag profilbezogen an. Sie stellt, soweit von Netflix geliefert, Titel, Serienname, Inhaltstyp, Staffel, Episode und die Content-ID mit Netflix-Link bereit. Ein fehlender Serientitel reicht für die Klassifizierung als Film nicht aus. Fehlende Folgen- oder Staffelnummern bleiben leer.

Der direkte Zugriff basiert auf dem Web-Ablauf von Netflix. Einrichtung und Abruf sind gegen reproduzierbare Testantworten geprüft. Ein Live-Test mit einem angemeldeten Netflix-Profil steht aus. Änderungen am Netflix-Web-Endpunkt können eine Anpassung erforderlich machen.

## Entwicklung

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
ruff format --check .
```
