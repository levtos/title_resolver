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

Beim Öffnen von Netflix erfasst Home Assistant den Verlauf als Baseline. Das Menü-Intervall beträgt standardmäßig 10 Sekunden, bei aktiver Wiedergabe sind es 5 Sekunden. Beide Werte sind unter **Konfigurieren** bis 300 Sekunden einstellbar. Beim Starten und Fortsetzen wird sofort abgefragt. Im Menü kann auch `homeassistant.update_entity` einen Abruf anstoßen. Während einer Pause und außerhalb von Netflix gibt es keine regelmäßigen Abfragen. Abruffehler führen zu wachsendem Backoff. HTTP 429 führt zu einer Pause gemäß numerischem `Retry-After` oder einem konservativen Ersatzwert. Diese Sperren gelten auch für manuelle Abrufe.

Der Web-Endpunkt hat keine dokumentierte öffentliche Abrufquote. Die Standardintervalle entsprechen bei kurzen Antworten bis zu ungefähr zwölf Verlaufsabfragen pro Minute bei Wiedergabe bzw. sechs im Menü, zusätzlich zu einzelnen Startabfragen. Ein längeres Intervall reduziert diese Last. Netflix schränkt automatisierten Zugriff ohne ausdrückliche Erlaubnis ein. Die Intervalle sind keine Aussage zur Zulässigkeit oder zu garantierten Antwortzeiten. [Netflix-Nutzungsbedingungen, Abschnitt 1.8](https://help.netflix.com/de/legal/termsofuse)

Ein Ereignis wird anhand von Netflix-Content-ID und Verlaufszeit erkannt. Ein neuer Film, eine andere Serie oder dieselbe Content-ID mit neuerem Zeitstempel kann während lokaler Wiedergabe angenommen werden. Es gibt keine Ausschlussfrist für die erste Erkennung und keine pauschale Altersgrenze für einen später eintreffenden Eintrag. Der Eintrag muss zur lokalen Wiedergabe gehören können und neuer als der Vergleichsstand sein. Bei einem beobachteten Wiedergabestart akzeptiert Title Resolver Zeitstempel bis zu 60 Sekunden vor dem Apple-TV-Signal, auch wenn Netflix erst kurz zuvor als aktive App erkannt wurde. Eine sicher erkannte Inaktivität und das bestätigte Ende der vorherigen Netflix-Sitzung begrenzen dieses Fenster. Bekannte Baseline-Einträge und bereits akzeptierte Ereignisse aus früheren Sitzungen bleiben ausgeschlossen. Bei einem HA-Neustart mit bereits laufender Wiedergabe und beim Fortsetzen nach einer Pause muss ein neuer Verlaufseintrag ab dem beobachteten Start bzw. Fortsetzen liegen. Die bisherige Metadatenannahme bleibt beim Fortsetzen erhalten. Der vorhandene Netflix-Verlauf dient im Menü als Vergleichsstand. Wenn während einer Menüabfrage die Wiedergabe beginnt, wird ein passender neuer Eintrag aus dieser Antwort als Kandidat geprüft.

Beim Menüwechsel verschwinden die sichtbaren Medienattribute, der letzte akzeptierte Titel bleibt in derselben App-Sitzung gespeichert. Beim anschließenden Start kann er vorläufig erscheinen, bis ein neuer passender Verlaufseintrag eintrifft. Beim Verlassen von Netflix, Ausschalten oder Verlust der Referenz wird der Speicher gelöscht. `attribution: correlated` bleibt ein Hinweis auf die profilbezogene Zuordnung. Parallele Nutzung desselben Netflix-Profils kann dazu führen, dass der oberste Eintrag von einem anderen Gerät stammt. Wenn Apple TV eine Netflix-Watch-URL liefert, muss deren Content-ID zum Kandidaten passen. Andernfalls kann der einzelne Netflix-Verlauf diese Fälle nicht zuverlässig unterscheiden.

### Diagnose

Unter **Entwicklerwerkzeuge → Zustände → `media_player.title_resolver_netflix`** zeigen `reference_app`, `reference_state` und `session_phase` den erkannten lokalen Kontext. `last_successful_poll`, `poll_interval_seconds`, `retry_in_seconds` und `baseline_available` beschreiben den Abruf. `candidate_decision` zeigt den letzten Kandidatenentscheid, etwa `accepted`, `before_local_start`, `baseline_event`, `ambiguous_timestamp` oder `local_id_mismatch`. `candidate_history_time` zeigt den Netflix-Zeitstempel des zuletzt geprüften Kandidaten, auch bei Ablehnung. `local_playback_started_at` zeigt den beobachteten lokalen Start und `local_start_boundary` die früheste zulässige Zeit. Die Werte werden als ISO-Zeitstempel in UTC angegeben. `discarded_responses` zählt verspätete Antworten. `poll_error` zeigt Abruf-, Format-, Rate-Limit- oder Authentifizierungsfehler. `metadata_quality` kennzeichnet vorhandene Angaben als `correlated`, `provisional`, `ambiguous` oder bei einem Abruffehler als `stale`. Die Diagnosefelder enthalten keine Sitzungs-Cookies.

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
