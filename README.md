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

## Wiedergabe-Referenz und Betrieb

Wähle unter **Einstellungen → Geräte & Dienste → Title Resolver → Konfigurieren** die optionale Media-Player-Referenz. Für die beschriebene Installation ist das `media_player.living_appletv`. Ohne Referenz, bei `unknown`, `unavailable`, ausgeschaltetem Gerät oder aktiver Fremd-App bleiben die aktuellen Medienattribute leer. Die Entität bleibt `idle`.

Die native Apple-TV-Integration liefert bei verfügbarer App-Erkennung `app_id` und `app_name`. Title Resolver erkennt Netflix an der App-ID und nutzt den App-Namen, wenn die ID fehlt. `idle` dient als Signal für Menü oder Ladezustand, `playing` für einen möglichen Wiedergabestart. Apple TV kann Pause, Suche und Stopp gemeinsam als `paused` melden. In diesem Fall behält Title Resolver vorhandene Titelinformationen bis zu einem eindeutigen Zustandswechsel. Fehlende App-Informationen führen zu leeren Medienattributen. [Apple-TV-Implementierung in Home Assistant](https://github.com/home-assistant/core/blob/dev/homeassistant/components/apple_tv/media_player.py)

Beim Öffnen von Netflix liest Home Assistant den neuesten Verlaufseintrag als Baseline. Bei Wiedergabestart fragt es sofort ab, dann je nach Antwortzeit ungefähr alle fünf Sekunden für die ersten 20 Sekunden. Anschließend beträgt der Abstand 15 Sekunden. Während einer Pause, bei ausgeschaltetem Apple TV und in fremden Apps gibt es keine regelmäßigen Abfragen. Ein Abruffehler führt zu wachsendem Backoff, HTTP 429 zu einer Pause gemäß `Retry-After` bei numerischer Angabe oder einem konservativen Ersatzwert. Bei aktiver Wiedergabe stößt `homeassistant.update_entity` einen Abruf an, sofern keine Sperrfrist läuft.

Mit dem beobachteten Netflix-Vorlauf von etwa drei Sekunden kann ein Titelstart unter zehn Sekunden sichtbar werden. Laufende Episodenwechsel können wegen des 15-Sekunden-Intervalls länger dauern. Für den Web-Endpunkt ist keine öffentliche Abrufquote dokumentiert. Netflix schränkt automatisierten Zugriff ohne ausdrückliche Erlaubnis ein. Die Integration begrenzt daher die kurzen Abstände auf den Wiedergabestart. Die Zeitwerte sind anhand der implementierten Abstände beschrieben. Messungen mit einem echten Profil stehen für diese Version aus. [Netflix-Nutzungsbedingungen, Abschnitt 1.8](https://help.netflix.com/de/legal/termsofuse)

Der erste Kandidat muss zeitlich zur lokalen Wiedergabe passen. Für einen späteren Titelwechsel verlangt Title Resolver dieselbe Serie oder eine passende lokale Netflix-URL, wenn Apple TV sie liefert. Eine Wiederholung derselben Content-ID ist bei neuerem Netflix-Zeitstempel zulässig. Nach einem Neustart dient die erste Antwort bei laufender Wiedergabe ausschließlich als Baseline. `history_date` stammt aus Netflix, `observed_at` ist der Annahmezeitpunkt in Home Assistant. `attribution: correlated` kennzeichnet die Zuordnung als Korrelation. Zeitgleiche Wiedergaben auf anderen Geräten desselben Profils bleiben bei ähnlichen Signalen mehrdeutig. Ein fremder neuerer Verlaufseintrag kann den passenden Titel verdecken, weil der Abruf den obersten Verlaufseintrag auswertet.

## Staffel und Episode

`media_season` und `media_episode` verwenden explizite Netflix-Felder. Fehlen sie bei einer Serienfolge mit Serien-ID, prüft Title Resolver im Hintergrund die authentifizierte MemberAPI. Dabei muss genau eine Episode im Katalog dieselbe Content-ID haben. Die zuletzt abgespielte Episode der Serie ist für diese Zuordnung unerheblich. Bei fehlender Serien-ID, nicht verfügbarem Katalog, fehlendem Treffer oder widersprüchlichen Treffern bleibt eine unbekannte Folgennummer leer. Die Abrufe ändern den Netflix-Verlauf nicht.

Der Regressionstest enthält für Content-ID `70143137` einen exakten Treffer mit Staffel 9 und Folge 8 neben einer anderen zuletzt gesehenen Episode. Ob die MemberAPI den Netflix-Katalogeintrag für „Babylon“ in deinem Profil derzeit tatsächlich liefert, wurde nicht live geprüft.

## Entwicklung

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
ruff format --check .
```
