# Title Resolver

Home-Assistant-Custom-Integration für Netflix-Titelmetadaten. Nach einmaliger Einrichtung ruft Home Assistant den Titelverlauf des gewählten Profils direkt ab. Das Ergebnis erscheint in `media_player.title_resolver_netflix`.

## Installation

Home Assistant ab **2026.10.4**.

- **HACS bis Home Assistant 2026.10**. Öffne HACS, füge `https://github.com/levtos/title_resolver` als benutzerdefiniertes Repository vom Typ **Integration** hinzu und lade **Title Resolver** herunter. [HACS-Anleitung](https://hacs.xyz/docs/faq/custom_repositories/)
- **Home Assistant ab 2026.11**. Öffne **Einstellungen → Marketplace**, wähle **Über Link hinzufügen** und gib `https://github.com/levtos/title_resolver` ein. [Marketplace-Anleitung](https://www.home-assistant.io/integrations/marketplace/)

Starte Home Assistant anschließend neu. Bei einer Neuinstallation öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und suche nach **Title Resolver**. Ein vorhandener Integrationseintrag verwendet seine gespeicherte Netflix-Sitzung weiter.

## Netflix-Sitzung einrichten

1. Öffne über den Einrichtungsdialog die [originale Netflix-Anmeldeseite](https://www.netflix.com/login). Melde dich an, wähle das gewünschte Profil und öffne dessen [Titelverlauf](https://www.netflix.com/viewingactivity).
2. Öffne die Entwicklerwerkzeuge im Browser und gehe zu **Netzwerk**. Lade den Titelverlauf neu und wähle die Dokumentanfrage an `www.netflix.com` mit dem Pfad `/settings/viewed` oder `/viewingactivity`. Unter **Anfrage-Header** findest du `Cookie`. Kopiere dessen Wert.
3. Füge den Wert ausschließlich im Passwortfeld des Home-Assistant-Dialogs ein. Home Assistant überprüft den Sitzungs-Cookie und liest testweise den Titelverlauf. Bestätige anschließend das von Netflix gemeldete Profil.

Netflix blockiert seine Anmeldeseite im iFrame. Die Anmeldung findet deshalb in einem normalen Netflix-Tab statt. Sobald das Profil bestätigt ist, übernimmt Home Assistant die Abrufe. Der Browser kann geschlossen werden. Bei abgelaufenen oder widerrufenen Cookies zeigt Home Assistant einen Dialog zur erneuten Authentifizierung. [So funktioniert `X-Frame-Options: DENY`](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/X-Frame-Options)

Die Cookie-Werte sind Zugangsdaten. Die Integration filtert den eingefügten Header auf `NetflixId`, `SecureNetflixId` und, wenn vorhanden, `nfvdid`. Home Assistant speichert sie im lokalen Integrationseintrag. Die HA-Konfigurationsdaten und Backups enthalten sie daher im Klartext, sofern das jeweilige Backup nicht verschlüsselt ist. Der Client sendet sie ausschließlich per HTTPS an `www.netflix.com` und folgt keinen Weiterleitungen auf andere Hosts. Teile den Cookie-Header weder in GitHub-Issues noch in Chats oder Logs.

## Wiedergabe-Referenz und Betrieb

Wähle unter **Einstellungen → Geräte & Dienste → Title Resolver → Konfigurieren** die optionale Media-Player-Referenz. Für die beschriebene Installation ist das `media_player.living_appletv`. Ohne Referenz, bei `unknown`, `unavailable`, ausgeschaltetem Gerät oder aktiver Fremd-App bleiben die aktuellen Medienattribute leer. Die Entität bleibt `idle`.

Die native Apple-TV-Integration liefert bei verfügbarer App-Erkennung `app_id` und `app_name`. Title Resolver erkennt Netflix an der App-ID und nutzt den App-Namen, wenn die ID fehlt. Der lokale Wiedergabestatus bestimmt das Abrufintervall. Fehlende App-Informationen führen zu leeren Medienattributen. [Apple-TV-Implementierung in Home Assistant](https://github.com/home-assistant/core/blob/dev/homeassistant/components/apple_tv/media_player.py)

Beim Öffnen von Netflix ruft Home Assistant den Titelverlauf ab. Das Menü-Intervall beträgt standardmäßig 10 Sekunden, bei aktiver Wiedergabe sind es 5 Sekunden. Beide Werte sind unter **Konfigurieren** bis 300 Sekunden einstellbar. Beim Starten und Fortsetzen wird sofort abgefragt. Im Menü kann auch `homeassistant.update_entity` einen Abruf anstoßen. Während einer Pause bleibt das erste erfolgreiche Ergebnis sichtbar und regelmäßige Abfragen ruhen. Außerhalb von Netflix gibt es keine Verlaufsabfragen. Abruffehler führen zu wachsendem Backoff. HTTP 429 führt zu einer Pause gemäß numerischem `Retry-After` oder einem konservativen Ersatzwert. Diese Sperren gelten auch für manuelle Abrufe.

Der Web-Endpunkt hat keine dokumentierte öffentliche Abrufquote. Die Standardintervalle entsprechen bei kurzen Antworten bis zu ungefähr zwölf Verlaufsabfragen pro Minute bei Wiedergabe bzw. sechs im Menü, zusätzlich zu einzelnen Startabfragen. Ein längeres Intervall reduziert diese Last. Netflix schränkt automatisierten Zugriff ohne ausdrückliche Erlaubnis ein. Die Intervalle sind keine Aussage zur Zulässigkeit oder zu garantierten Antwortzeiten. [Netflix-Nutzungsbedingungen, Abschnitt 1.8](https://help.netflix.com/de/legal/termsofuse)

Solange die Referenz Netflix als aktive App meldet, zeigt Title Resolver den jüngsten gültigen Eintrag der abgerufenen Profilhistorie. Die Integration vergleicht dafür die Zeitstempel aller Zeilen der empfangenen Seite. Bei gleichen Zeitstempeln gilt die Reihenfolge der Netflix-Antwort. Die Anzeige gilt auch im Netflix-Menü und bei Pause. Beim Verlassen von Netflix, Ausschalten oder Verlust der Referenz leert sich die Entität und verspätete Antworten der alten Sitzung werden verworfen.

`attribution: profile_history` kennzeichnet die Metadaten als Verlaufseintrag des konfigurierten Profils. Bei paralleler Nutzung desselben Profils kann der Eintrag von einem anderen Gerät stammen. Der Netflix-Zeitstempel unter `history_date` zeigt, wie aktuell der Eintrag ist.

### Diagnose

Unter **Entwicklerwerkzeuge → Zustände → `media_player.title_resolver_netflix`** zeigen `reference_app`, `reference_state` und `session_phase` den lokalen Kontext. `history_selected_row` zeigt die Position des ausgewählten Eintrags in der Netflix-Antwort, beginnend bei 1. `history_first_row_time` zeigt den Zeitstempel der ersten Zeile. Mit `candidate_history_time` lässt sich prüfen, ob eine spätere Zeile der Antwort neuer war. `last_successful_poll`, `poll_interval_seconds` und `retry_in_seconds` beschreiben den Abruf. `poll_error` zeigt Abruf-, Format-, Rate-Limit- oder Authentifizierungsfehler. Bei einem Abruffehler kennzeichnet `metadata_quality: stale` den letzten verfügbaren Eintrag.

`playback_state` zeigt das lokale Referenzsignal als `playing`, `paused`, `stopped` oder `unknown`. Bei bestätigter Fremd-App oder ausgeschalteter Referenz steht es auf `stopped`. Menü, Pufferung, Spulen und fehlende Referenz bleiben `unknown`. Die Entität selbst behält ihren bisherigen HA-Zustand `idle`. `current_title_quality: unknown` gilt auch bei lokalem `playing`. Die üblichen Medienattribute repräsentieren weiterhin den Profilverlauf.

`history_bookmark` zeigt den numerischen Netflix-Rohwert der ausgewählten Zeile. `history_bookmark_changed_at` ist die HA-Beobachtungszeit eines Unterschieds zwischen zwei verfügbaren Werten für dieselbe Content-ID mit demselben Netflix-Zeitstempel. Sie wird beim Wechsel der Zeile, bei fehlendem Wert, beim Verlassen von Netflix oder beim Neustart zurückgesetzt. Einheit, Zeitpunkt der Netflix-Aktualisierung und Grund für die Änderung bleiben offen. Ein Bookmark kann beim Starten, Pausieren, Spulen, Stoppen oder zeitversetzt geschrieben worden sein.

#### Live-Test mit Apple TV und Firefox

1. Öffne den Verlauf desselben Profils in Firefox. Lass dort während der Apple-TV-Reihe keinen Netflix-Player laufen. Vergleiche die vorgesehenen Titel im Verlauf vor dem Start, beim laufenden Video und nach dem Stoppen. Verwende **Mehr anzeigen** für ältere Einträge. Damit lässt sich prüfen, ob eine Wiederholung den Eintrag auf Seite eins verschiebt oder eine ältere Zeile ändert.
2. Nutze während des Tests die HA-Diagnose oben. Wähle zum Einstieg ein moderates konfigurierbares Intervall, beispielsweise 30 Sekunden, und vermeide zusätzliche manuelle Abrufe während der Messung. Bei einem Fehler respektiere `retry_in_seconds`. Regelmäßige Abrufe können bei Pause aussetzen. Markiere diese Zeit als Beobachtungslücke. Die Messung kann optional mit normalem, manuellem Aktualisieren des Netflix-Verlaufs in Firefox ergänzt werden.
3. Notiere pro Szenario die UTC-Zeit der sichtbaren Aktion, das erste passende lokale Signal, den letzten erfolgreichen Abruf ohne Änderung und den ersten mit Änderung. Halte Content-ID oder ein lokales Kürzel, Netflix-Zeitstempel, Änderung des Bookmarks und Änderungen der ausgewählten Zeile getrennt fest. Eine Änderung nach einem Poll-Intervall liefert eine Latenzspanne. Bleibt ein Signal aus, notiere das Ende des Beobachtungsfensters.
4. Wiederhole die Reihe mit Firefox als Wiedergabegerät und beobachte den Verlauf zusätzlich aus einem zweiten angemeldeten Browserprofil, falls verfügbar. Verwende im Webplayer nur die normalen Bedienelemente. Unterscheide lokale Player-Ereignisse und ausgehende Log-Requests von Antworten, die in der getrennten Sitzung abrufbar sind. Für geteilte Ergebnisse genügen Szenario, Feldnamen, relative Zeiten und anonymisierte Werte. Keine Cookies, Tokens, Profil-GUIDs, Rohantworten oder HAR-Dateien teilen.

| Testfälle | Was beobachten |
|---|---|
| 1 Erststart · 2 vollständig gesehene Folge erneut starten · 3 Folge von gestern fortsetzen | Erscheint eine neue Zeile, ändern sich Zeitstempel oder Bookmark, und geschieht das schon während der Wiedergabe? |
| 4 A → B → A · 5 dieselbe Folge mehrfach am selben Tag · 8 automatische Folgeepisode | Hält die Quellenzeile mit jedem Wechsel Schritt? Bleibt die ID gleich, prüfe, ob sich Zeitstempel oder Bookmark ändern. |
| 6 Pause/Fortsetzen · 7 Spulen · 9 Stopp zurück ins Menü · 10 App verlassen | Vergleiche lokales Signal und serverseitige Änderungen. Kontrolliere beim App-Wechsel, dass der Profilverlauf aus der Entität verschwindet. |
| 11 anderer Stream mit demselben Profil · 12 Wiederholung eines Titels außerhalb der ersten 50 · 13 kurze Sitzung | Prüfe Fremdzuordnung, Verschiebung auf Seite eins, Änderungen tieferer Seiten und fehlende Zeilen. |
| 14 Resolver während Wiedergabe neu laden · 15 Netzwerkfehler, abgelaufene Sitzung und verspätete Synchronisation | Prüfe Reset, Reauth und Backoff. Ein nach dem Neuladen gelesener alter Verlaufseintrag muss weiterhin als Profilverlauf gekennzeichnet sein. |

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
