# Title Resolver

Home-Assistant-Custom-Integration, die das rohe Apple TV bereinigt und eine eindeutige Quelle für App, Status, Titel, Folge und Medienart liefert. Netflix ist freiwillig; mit Netflix kommen dessen Titel aus dem Titelverlauf des gewählten Profils. Auf Wunsch meldet eine eigene Entität, welche Sendung der LG-Fernseher bei Live-TV zeigt.

| Entität | Inhalt |
|---|---|
| `media_player.title_resolver_apple_tv` | alle Apple-TV-Apps, bereinigt |
| `media_player.title_resolver_netflix` | Netflix mit ausführlicher Diagnose, nur mit eingerichtetem Netflix |
| `media_player.title_resolver_live_tv` | laufende Sendung bei Live-TV auf dem LG- oder Philips-Fernseher, nur mit ausgewähltem Fernseher |

## Installation

Home Assistant ab **2026.10.4**.

- **HACS bis Home Assistant 2026.10**. Öffne HACS, füge `https://github.com/levtos/title_resolver` als benutzerdefiniertes Repository vom Typ **Integration** hinzu und lade **Title Resolver** herunter. [HACS-Anleitung](https://hacs.xyz/docs/faq/custom_repositories/)
- **Home Assistant ab 2026.11**. Öffne **Einstellungen → Marketplace**, wähle **Über Link hinzufügen** und gib `https://github.com/levtos/title_resolver` ein. [Marketplace-Anleitung](https://www.home-assistant.io/integrations/marketplace/)

Starte Home Assistant anschließend neu. Bei einer Neuinstallation öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und suche nach **Title Resolver**. Ein vorhandener Integrationseintrag verwendet seine gespeicherte Netflix-Sitzung weiter.

## Mit oder ohne Netflix ab 0.12.0

Beim Hinzufügen fragt Home Assistant zuerst **Mit Netflix** oder **Ohne Netflix**. Ohne Netflix brauchst du keinen Cookie. Danach wählst du unter **Konfigurieren** dein Apple TV und auf Wunsch den Fernseher für Live-TV.

Ohne Netflix gibt es keine Netflix-Entität, keine Verlaufsabfragen und keine Aufforderung zur Neuanmeldung. Die Netflix-Optionen sind ausgeblendet. Läuft Netflix auf dem Apple TV, zeigt die Apple-TV-Entität App und Status ohne Titel.

Ändern kannst du das jederzeit: **Einstellungen → Geräte & Dienste → Title Resolver → ⋮ → Neu konfigurieren**.

- **Nachrüsten:** Cookie-Header einfügen und Profil bestätigen. Ein exklusiv genutztes Profil gibst du danach unter **Konfigurieren** frei.
- **Sitzung erneuern:** derselbe Weg, mit demselben Profil.
- **Entfernen:** Löscht den gespeicherten Cookie, die Netflix-Entität, die Netflix-Optionen und die lokal gemerkten Wiedergabezeiten. Eigene Namen oder Symbole der Netflix-Entität gehen dabei verloren.

## Netflix-Sitzung einrichten

1. Wähle **Mit Netflix** und öffne über den Einrichtungsdialog die [originale Netflix-Anmeldeseite](https://www.netflix.com/login). Melde dich an, wähle das gewünschte Profil und öffne dessen [Titelverlauf](https://www.netflix.com/viewingactivity).
2. Öffne die Entwicklerwerkzeuge im Browser und gehe zu **Netzwerk**. Lade den Titelverlauf neu und wähle die Dokumentanfrage an `www.netflix.com` mit dem Pfad `/settings/viewed` oder `/viewingactivity`. Unter **Anfrage-Header** findest du `Cookie`. Kopiere dessen Wert.
3. Füge den Wert ausschließlich im Passwortfeld des Home-Assistant-Dialogs ein. Home Assistant überprüft den Sitzungs-Cookie und liest testweise den Titelverlauf. Bestätige anschließend das von Netflix gemeldete Profil.

Netflix blockiert seine Anmeldeseite im iFrame. Die Anmeldung findet deshalb in einem normalen Netflix-Tab statt. Sobald das Profil bestätigt ist, übernimmt Home Assistant die Abrufe. Der Browser kann geschlossen werden. Bei abgelaufenen oder widerrufenen Cookies zeigt Home Assistant einen Dialog zur erneuten Authentifizierung. [So funktioniert `X-Frame-Options: DENY`](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/X-Frame-Options)

Die Cookie-Werte sind Zugangsdaten. Die Integration filtert den eingefügten Header auf `NetflixId`, `SecureNetflixId` und, wenn vorhanden, `nfvdid`. Home Assistant speichert sie im lokalen Integrationseintrag. Die HA-Konfigurationsdaten und Backups enthalten sie daher im Klartext, sofern das jeweilige Backup nicht verschlüsselt ist. Der Client sendet sie ausschließlich per HTTPS an `www.netflix.com` und folgt keinen Weiterleitungen auf andere Hosts. Teile den Cookie-Header weder in GitHub-Issues noch in Chats oder Logs.

## Bereinigtes Apple TV

Das Apple TV meldet zeitweise eine alte pausierte App, obwohl eine andere läuft. Der Resolver wechselt sofort, wenn eine andere App wirklich spielt oder das Gerät aus ist. Sonst hält er App und Titel bis zu 180 Sekunden. Während dieser Zeit ist `held` wahr. Meldet das Gerät dabei `paused` oder `idle`, wird aus `playing` sofort `paused`. Bei verlorener Verbindung bleibt der letzte Status. Die Haltezeit ist unter **Konfigurieren** einstellbar. [Regeln im Detail](docs/reliability.md#haltezeit)

| Attribut | Bedeutung |
|---|---|
| `media_title` | Folge, Film, Lied oder Video. Meldet die App nur die Serie, steht hier die Serie. |
| `media_series_title`, `media_season`, `media_episode` | nur wenn belegt |
| `media_artist`, `media_channel` | Kanal, Sendung oder Interpret, bei Live-TV der Sender |
| `media_kind` | `movie`, `tvshow`, `music`, `other` oder `unknown` |
| `media_kind_source` | `app`, `netflix` oder `tmdb` |
| `tmdb_id` | TMDB-Kennung bei einem eindeutigen Treffer, bei Serien die Serienkennung |
| `media_kind_reason` | Grund, zum Beispiel `episode_pattern`, `ambiguous` oder `too_short` |
| `held`, `held_since`, `held_until` | Haltezeit |
| `title_source`, `title_quality`, `observed_at` | Herkunft, Qualität und Zeitpunkt des Titels |

### Medienart und Poster über TMDB

Manche Apps melden nicht, ob ein Film oder eine Serie läuft. Mit einem [API-Lesezugriffstoken von TMDB](https://www.themoviedb.org/settings/api) schlägt der Resolver das nach. Trage es unter **Konfigurieren** ein. Dafür sendet er den Titel an TMDB, einmal je Titel. Findet TMDB einen Titel mit Untertitel nicht, sucht der Resolver einmal mit dem Teil vor ` - `, ` – ` oder `: `. Titel aus AirPlay, Fotos und stashyTV werden nie gesendet. Seit 0.11.0 gehen mit Token auch die Sendungstitel aus [Live-TV](#tmdb-für-live-tv-ab-0110) an TMDB. Ohne Token oder bei einem Ausfall fehlen nur Medienart und Poster.

Seit 0.7.0 liefert `media_player.title_resolver_apple_tv` bei Netflix auch ein Poster. Der Titel kommt weiter aus dem Netflix-Verlauf. Mit Token sucht der Resolver den Seriennamen oder Filmtitel dazu bei TMDB, sobald er zehn Sekunden spielt. Bei Serien ist es das Poster der Serie, nicht der Folge. Titel anderer Apps, die ohnehin nachgeschlagen werden, bekommen ihr Poster ohne zusätzliche Suche. Home Assistant lädt das Bild von TMDB und gibt es selbst an deine Geräte weiter.

| `poster_reason` | Bedeutung |
|---|---|
| `found` | Poster vorhanden |
| `no_unique_poster` | kein Treffer, mehrere gleichnamige Treffer oder kein Bild bei TMDB |
| `pending` | Suche steht noch aus |
| `lookup_failed`, `invalid_key`, `no_key` | TMDB nicht erreichbar, Token abgelehnt, kein Token |
| leer | für diesen Inhalt wird kein Poster gesucht |

Home Assistant speichert das Token wie den Netflix-Cookie im Klartext in seinen Konfigurationsdaten. Es erscheint weder in Attributen noch in Logs.

<a href="https://www.themoviedb.org"><img src="https://upload.wikimedia.org/wikipedia/commons/8/89/Tmdb.new.logo.svg" alt="TMDB" width="120"></a>

This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.

## Live-TV vom LG-Fernseher ab 0.9.0, vom Philips ab 0.13.0

### Einrichtung

Du brauchst die Home-Assistant-Integration [LG webOS TV](https://www.home-assistant.io/integrations/webostv/). Öffne **Einstellungen → Geräte & Dienste → Title Resolver → Konfigurieren** und wähle unter **Fernseher für Live-TV** deinen Fernseher. Die Auswahl ist freiwillig. Entfernst du sie wieder, bleibt die alte Entität als nicht verfügbar stehen, bis du sie löschst.

### Philips-Fernseher ab 0.13.0

Du brauchst die Home-Assistant-Integration [Philips TV](https://www.home-assistant.io/integrations/philips_js/) und wählst den Fernseher an derselben Stelle aus.

Der Philips meldet bei Live-TV nur den Sender. Die laufende Sendung liest der Resolver deshalb aus dem Programm von **Das Erste, WDR und ZDF**, nach Sender und Uhrzeit. Daraus folgt:

- Bei anderen Sendern steht nur der Sendername da, `title_reason` ist `no_program`.
- Die Angaben folgen dem geplanten Programm. Schaust du zeitversetzt oder wird kurzfristig umgeplant, kann die Sendung abweichen. Das Programm wird stündlich neu gelesen.
- Laufen regionale Sendungen parallel, steht nur der gemeinsame Name da, etwa „Lokalzeit“, ohne Bild.
- `app_id` ist wie beim LG `com.webos.app.livetv`, damit Automationen nur einen Wert kennen müssen.

Die folgenden Abschnitte über Abfragen am Fernseher gelten für den LG.

### Was die Entität zeigt

Die Hierarchie ist **Live-TV → Sendung → Folge**. Live-TV steht dort, wo sonst die App steht. Die Sendung ist die Serie, die Folge liegt darunter. Der Sender ist eine Angabe an der Wiedergabe.

| Fernseher meldet (Beispiel) | `media_series_title` | `media_episode` | `media_title` | `media_kind` |
|---|---|---|---|---|
| `Quizabend (1455)` | Quizabend | 1455 | Folge 1455 | `tvshow` |
| `Abendnachrichten` | leer | leer | Abendnachrichten | `unknown` |
| `Der Beispielfilm (2019)`, 95 Minuten | leer | leer | Der Beispielfilm (2019) | `unknown` |

Eine Folgennummer ist nur eine Zahl in Klammern am Ende des Titels. Eine Zahl von 1900 bis zum nächsten Kalenderjahr gilt ab 70 Minuten Sendedauer als Jahreszahl. Ist die Dauer unbekannt, bleibt der Titel bei einer solchen Zahl ebenfalls ganz.

Bei Live-TV ist der Status `playing`, sonst `off`. Dazu kommen `app_id` `com.webos.app.livetv`, `app_name` `Live-TV` und `media_channel` mit dem Sender. Home Assistant lässt diese Angaben und die Medienfelder bei `off` weg.

| Attribut | Bedeutung |
|---|---|
| `media_kind` | `tvshow` bei erkannter Folge, sonst nach TMDB `movie` oder `tvshow`, sonst `unknown` |
| `raw_title` | Titel, wie der Fernseher ihn meldet |
| `description` | Beschreibung aus der Mediathek, sonst die des Fernsehers |
| `subtitle` | Untertitel oder Folgentitel aus dem ARD-Programm |
| `metadata_source` | `ARD` oder `ZDF`, wenn Zusatzangaben gefunden wurden |
| `tmdb_id`, `poster_reason` | TMDB-Kennung und Grund zum Poster, [siehe unten](#tmdb-für-live-tv-ab-0110) |
| `tmdb_season`, `tmdb_episode`, `first_aired`, `tmdb_episode_reason` | Staffel und Folge nach TMDB, Tag der Erstausstrahlung und Stand der Suche |
| `program_start`, `program_end` | Beginn und Ende der Sendung in UTC |
| `observed_at` | wann der Resolver die Sendung zuerst gesehen hat |
| `title_reason` | warum der Titel leer ist, sonst leer |
| `reference_entity`, `resolver_version` | gewählter Fernseher und Version |

| `title_reason` | Bedeutung |
|---|---|
| `not_live_tv` | der Fernseher ist aus oder zeigt kein Live-TV |
| `pending` | die erste Antwort steht noch aus |
| `no_program` | der Fernseher nennt für den Sender keine Sendung |
| `request_failed` | die Abfrage ist fehlgeschlagen |

### Bild und Beschreibung ab 0.10.0

| Sender | Quelle | Bild |
|---|---|---|
| Das Erste, WDR | öffentliches ARD-Programm (`programm-api.ard.de`) | fast immer |
| ZDF | Schnittstelle der ZDF-App (`zdf-prod-futura.zdf.de`) | nicht bei Nachrichten und manchen Wiederholungen |

Der Resolver ordnet eine Sendung über Sender, Startzeit (höchstens zehn Minuten Abweichung) und Titel zu. Gibt es mehrere passende, etwa bei regionalen Fassungen, lässt er die Angaben weg. Er sendet nur Datum und Sender, liest ein Tagesprogramm frühestens nach einer Stunde neu (nach einem fehlenden Treffer nach 15, nach einem Fehler nach 5 Minuten) und ändert die Angaben vom Fernseher nicht. Beide Quellen sind nicht offiziell zugesichert. Bilder und Texte gehören den Sendern.

Bei allen Sendern liefern `media_duration`, `media_position` und `media_position_updated_at` den Fortschritt aus Beginn und Ende.

### Abfragen

Meldet der Fernseher einen neuen Sendernamen, fragt der Resolver sofort und verwirft Antworten zum alten Sender. Der Fernseher meldet den Namen nicht zu jeder Zeit, deshalb bleiben die regelmäßigen Abfragen.

Der Resolver fragt nur, solange der Fernseher eingeschaltet ist und Live-TV zeigt: sofort beim Wechsel, danach alle 30 Sekunden und kurz nach dem gemeldeten Ende. Als eingeschaltet gelten `on`, `playing`, `paused` und `idle`. Er nutzt `webostv.command` mit `tv/getCurrentChannel` und `tv/getChannelCurrentProgramInfo`, nie zwei Abfragen gleichzeitig und jede mit zehn Sekunden Zeitlimit. Schaltest du zwischen beiden um, verwirft er die Antwort und fragt kurz danach erneut. Nach einem Abruffehler bleibt der letzte Titel höchstens bis zum gemeldeten Ende.

### TMDB für Live-TV ab 0.11.0

**Mit eingetragenem TMDB-Token sendet der Resolver die Titel aus Live-TV an TMDB.** Bisher wurden sie nie gesendet. Gesucht wird der Name ohne Folgennummer, einmal je Titel, nachdem er zehn Sekunden zu sehen war. Ohne Token passiert nichts davon.

- **Ohne Folgennummer** gibt es Kennung, Poster und Medienart nur, wenn die Suche zusammen mit der Sendedauer eindeutig ist. Eine Jahreszahl im Titel grenzt die Suche ein.
- **Bild:** zuerst das Bild des Senders, sonst das TMDB-Poster. `poster_reason` bedeutet dasselbe [wie beim Apple TV](#medienart-und-poster-über-tmdb).
- **`media_series_title`, `media_episode` und `media_title`** bleiben, wie der Fernseher sie meldet. Die TMDB-Zählung steht nur in den `tmdb_`-Attributen.

#### Staffel und Folge

Die Nummer des Fernsehers zählt anders als TMDB und beweist allein nichts. Für Sendungen mit Folgennummer auf **Das Erste und WDR** sucht der Resolver deshalb den Tag der Erstausstrahlung:

- **Wiederholung:** Derselbe Untertitel derselben Sendung lief an einem früheren Tag. Es zählt der früheste.
- **Neue Folge:** Kein früherer Tag passt, und alle anderen Ausstrahlungen der Sendung an diesem Tag sind belegte Wiederholungen.
- Ein Untertitel beweist nichts, wenn er leer ist, mit verschiedenen Beschreibungen vorkommt oder an zwei Tagen auf demselben Sendeplatz lief.
- Lief der früheste Treffer auf einem Sendeplatz, der auch Wiederholungen zeigt, oder am ältesten bekannten Tag, bleibt das Ergebnis leer.
- TMDB muss an diesem Tag genau eine Folge kennen.

Dafür baut der Resolver einen Index aus den ARD-Tagesprogrammen: je Ausstrahlung Sendung, Sender, Uhrzeit und Prüfsummen von Untertitel und Beschreibung. Er lädt ihn erst, wenn so eine Sendung läuft, höchstens 35 Tage zurück, nie zwei Abfragen gleichzeitig, mit zwei Sekunden Abstand und jeden vergangenen Tag nur einmal. **ARD hält derzeit nur etwa drei Wochen vor.** Ältere Erstausstrahlungen lassen sich deshalb erst belegen, wenn der Index über die Zeit gewachsen ist. Unter 14 Tagen Verlauf wird nichts behauptet.

Eine belegte Zuordnung aus Sendung und Fernsehnummer wird gespeichert und bei Wiederholungen direkt genutzt, auch auf Sendern ohne Programmdaten. Widerspricht ein späterer Beleg, wird sie verworfen. TMDB-Angaben bleiben höchstens 180 Tage gespeichert. Wählst du den Fernseher ab oder entfernst du die Integration, werden sie gelöscht.

| `tmdb_episode_reason` | Bedeutung |
|---|---|
| `matched` | über den Tag der Erstausstrahlung belegt |
| `remembered` | früher belegt, aus dem Speicher |
| `pending` | Suche oder Index läuft noch |
| `no_guide` | kein ARD-Programm für diesen Sender oder diese Sendung |
| `ambiguous` | nicht eindeutig |
| `not_found` | TMDB kennt die Sendung oder die Folge dieses Tages nicht |
| leer | keine Folgennummer oder kein Token |

## Zuverlässigkeit ab 0.5.0

Erscheint die nächste Folge während einer uneindeutigen Unterbrechung, hält der Resolver den bisherigen Titel und kann die neue Folge vormerken. Ein bei `playing` gestarteter Abruf muss den Eintrag eindeutig bestätigen. Das funktioniert auch bei unverändertem Verlauf nach der Unterbrechung. Ohne eindeutige Profildaten bleiben Wiederholungen und manche automatischen Wechsel unerkennbar. Es gibt keine eigene Werbeerkennung.

Die Vormerkung und die Anzeige bei einem ungeklärten Wechsel sind auf zehn Minuten begrenzt. Die Prüfung erfolgt bei der nächsten Auswertung. Eine normale Pause oder ein unveränderter Film lösen diesen Ablauf nicht aus. [Entscheidungsregeln, Fehlerfälle und Abnahme](docs/reliability.md)

## Wiedergabe-Referenz und Betrieb

Wähle unter **Einstellungen → Geräte & Dienste → Title Resolver → Konfigurieren** die optionale Media-Player-Referenz. Für die beschriebene Installation ist das `media_player.living_appletv`. Ein exklusiv auf dieser Referenz genutztes Netflix-Profil kann ausdrücklich für eine vorläufige Titelzuordnung freigegeben werden. Für geteilte Profile bleibt die Live-Titelzuordnung aus.

Die native Apple-TV-Integration liefert bei verfügbarer App-Erkennung `app_id` und `app_name`. Title Resolver erkennt Netflix an der App-ID und nutzt den App-Namen, wenn die ID fehlt. Der lokale Wiedergabestatus bestimmt das Abrufintervall. Fehlen App-Informationen länger als die Haltezeit, sind die Medienattribute leer. [Apple-TV-Implementierung in Home Assistant](https://github.com/home-assistant/core/blob/dev/homeassistant/components/apple_tv/media_player.py)

Beim Öffnen von Netflix ruft Home Assistant den Titelverlauf ab. Das Menü-Intervall beträgt standardmäßig 10 Sekunden, bei aktiver Wiedergabe sind es 5 Sekunden. Beide Werte sind unter **Konfigurieren** bis 300 Sekunden einstellbar. Beim Starten und Fortsetzen wird sofort abgefragt, sofern kein Abruf läuft und keine Sperrfrist besteht. Im Menü kann auch `homeassistant.update_entity` einen Abruf anstoßen. In einer Pause ruhen die regelmäßigen Abfragen nach der ersten beantworteten History-Anfrage. Fehlt diese, ist ein erster Abruf mit Fehlerwiederholung möglich. Außerhalb von Netflix gibt es keine Verlaufsabfragen. Abruffehler führen zu wachsendem Backoff. HTTP 429 führt zu einer Pause gemäß `Retry-After` (Sekunden oder HTTP-Datum, mindestens 120 Sekunden, bei ungültiger Angabe 300 Sekunden). Diese Sperren gelten auch für manuelle Abrufe.

Der Web-Endpunkt hat keine dokumentierte öffentliche Abrufquote. Die Standardintervalle entsprechen bei kurzen Antworten bis zu ungefähr zwölf Verlaufsabfragen pro Minute bei Wiedergabe bzw. sechs im Menü, zusätzlich zu einzelnen Startabfragen. Ein längeres Intervall reduziert diese Last. Netflix schränkt automatisierten Zugriff ohne ausdrückliche Erlaubnis ein. Die Intervalle sind keine Aussage zur Zulässigkeit oder zu garantierten Antwortzeiten. [Netflix-Nutzungsbedingungen, Abschnitt 1.8](https://help.netflix.com/de/legal/termsofuse)

Der erste erfolgreiche History-Abruf setzt die Vergleichsbaseline. Bei lokalem `playing` kann ein neuer, eindeutiger Profileintrag danach einen vorläufigen Titel liefern, sofern das Profil exklusiv auf dem Referenzgerät genutzt wird. `attribution: exclusive_profile_correlation` kennzeichnet diese Annahme. Der Resolver bestätigt damit keine gerätegebundene Netflix-Wiedergabe. Bei Pause, Pufferung und uneindeutigem Browsing bleibt eine bereits beobachtete Identität erhalten. Ein explizites Stoppsignal blendet sie bis zur nächsten geeigneten Beobachtung aus. Ein echter App-Austritt, Ausschalten, ein Referenzverlust über die Haltezeit hinaus und ein Neustart erzwingen eine neue Baseline.

Beim Fortsetzen einer früher begonnenen Folge kann auch ein steigender Bookmark-Wert in derselben Verlaufszeile (`bookmark_progress`) eine vorläufige Zuordnung auslösen. Dazu muss Home Assistant zwei verwertbare Werte innerhalb derselben App-Sitzung beobachten. Die Folge kann weiter unten auf der ersten Verlaufsseite stehen. Mehrdeutige Titeländerungen, unveränderte Bookmarks und fehlende Werte führen zu keiner neuen Titelzuordnung.

Nach einem bestätigten Wechsel zu einer anderen App vergleicht der Resolver den ersten neuen Abruf mit der zuletzt bekannten Verlaufsseite. Bei exklusiver Profilnutzung kann er genau einen neu sichtbaren Eintrag berücksichtigen, dessen Netflix-Zeitstempel nach dem App-Austritt und nach dem bisherigen Verlaufsstand liegt. Bei zunächst uneindeutigem Playerzustand wartet der Resolver mit der Anzeige auf `playing` und einen weiteren Abruf, der denselben Eintrag zeigt. Die Entscheidung heißt `accepted_on_entry`. Nach Ausschalten, Referenzverlust oder Neustart fehlt dieser sitzungsübergreifende Vergleich.

Bei einem regulären Home-Assistant-Neustart kann der Resolver einen bereits zugeordneten Titel erneut prüfen. Beim Herunterfahren speichert er einen Kandidaten, wenn Netflix auf der Referenz spielt, das Profil als exklusiv eingestellt ist und ein aktueller erfolgreicher Abruf denselben Titel als jüngsten Profileintrag zeigt. Innerhalb von fünf Minuten muss dieselbe Referenz erneut Netflix und `playing` melden und ein neuer Abruf muss dieselbe Content-ID mit demselben Netflix-Zeitstempel als eindeutigen jüngsten Eintrag liefern. Die Entscheidung heißt `restored_after_restart`, die Qualität `input_restored` und `observed_at` behält seinen ursprünglichen Wert. Ohne übereinstimmende Signale bleibt der Titel unbekannt.

Mit `restored` oder `assumed_state` markierte Referenzzustände gelten als unbekannt. Erst eine aktuelle Meldung des Players erlaubt wieder Abrufe. Bei Konflikten, ausstehender Zuordnung oder mehreren jüngsten Einträgen mit demselben Zeitpunkt speichert der Resolver keinen Neustartkandidaten. Eine fortgesetzte Folge weiter unten im Verlauf braucht nach dem Neustart erneut eigene Fortschrittsdaten.

### Diagnose

Wenn du nachträglich prüfen möchtest, wie ein Titel erkannt wurde, lies `title_evidence` zusammen mit `observed_at`. Das Feld bleibt beim nächsten unveränderten Abruf erhalten. `candidate_decision` zeigt dagegen immer die Entscheidung des letzten Vergleichs. `candidate_pending` zeigt eine noch ausstehende Bestätigung an. `catalog_status` beschreibt die optionale Metadatenanreicherung. Ein späterer Fortschritt kann den ursprünglichen Erkennungsweg durch `bookmark_progress` ersetzen. Bei ausgeblendetem Titel ist das Feld leer.

| `title_evidence` | Letzte Grundlage des sichtbaren Titels |
|---|---|
| `accepted` | Ein neuerer Eintrag wurde während der Sitzung erkannt. |
| `accepted_on_entry` | Der erste Abruf nach dem App-Wechsel enthielt bereits einen eindeutigen neuen Eintrag. |
| `bookmark_progress` | Das Lesezeichen derselben Verlaufszeile ist gestiegen. |
| `restored_after_restart` | Der vor dem Neustart beobachtete Titel wurde erneut geprüft. |

`netflix_series_id` enthält die von Netflix gelieferte Serien-ID als Text, soweit für den sichtbaren Titel verfügbar. `media_content_id` bezeichnet den Film oder die konkrete Folge. Bei fortgesetzten Folgen kann sich `history_bookmark` auf eine andere, jüngere Zeile beziehen. Es ist keine Wiedergabeposition des angezeigten Titels.

Unter **Entwicklerwerkzeuge → Zustände → `media_player.title_resolver_netflix`** zeigen `reference_app`, `reference_state` und `session_phase` den lokalen Kontext. `history_selected_row` zeigt die Position des ausgewählten Eintrags in der Netflix-Antwort, beginnend bei 1. `history_first_row_time` zeigt den Zeitstempel der ersten Zeile. Mit `candidate_history_time` lässt sich prüfen, ob eine spätere Zeile der Antwort neuer war. `last_successful_poll`, `poll_interval_seconds` und `retry_in_seconds` beschreiben den Abruf. `poll_error` zeigt Abruf-, Format-, Rate-Limit- oder Authentifizierungsfehler. Bei einem Abruffehler kennzeichnet `metadata_quality: stale` den letzten verfügbaren Eintrag.

`resolver_version` stammt aus dem von Home Assistant geladenen Manifest. `playback_state` zeigt das lokale Signal unabhängig vom Titel. Die native Entität meldet `playing` und `paused` direkt, `idle` bei lokal erkannter Beendigung und sonst `unknown`. `title_identity` bezeichnet einen Titel als neu beobachtet (`observed`), gehalten (`held`) oder unbekannt. Die Qualitätsdiagnose weist Profilkorrelation als `partial_evidence`, widersprüchliche Beobachtungen als `conflict` und Abruffehler bei vorhandenem Titel als `stale` aus. Die Diagnose einer unveränderten Zeile erneuert `observed_at` nicht.

Nach einem einzelnen Abruffehler stellt eine erfolgreiche Antwort mit derselben unveränderten Verlaufszeile den gehaltenen Titel in derselben Sitzung wieder her. Echte Widersprüche unterliegen weiter der Unsicherheitsfrist von zehn Minuten.

`history_bookmark` zeigt den numerischen Netflix-Rohwert der ausgewählten Zeile. Ab 0.8.0 zeichnet ihn der Home-Assistant-Recorder auf, sofern die Entität im Recorder enthalten ist. `history_bookmark_changed_at` ist die HA-Beobachtungszeit eines Unterschieds zwischen zwei verfügbaren Werten für dieselbe Content-ID mit demselben Netflix-Zeitstempel. Sie wird beim Wechsel der Zeile, bei fehlendem Wert, beim Verlassen von Netflix oder beim Neustart zurückgesetzt. Einheit, Zeitpunkt der Netflix-Aktualisierung und Grund für die Änderung bleiben offen. Ein Bookmark kann beim Starten, Pausieren, Spulen, Stoppen oder zeitversetzt geschrieben worden sein.

### Vermutete Unterbrechungen und geschätzte Folgen ab 0.8.0

Die Option **Vermutete Netflix-Unterbrechungen und geschätzte Folgen anzeigen** ist standardmäßig aktiv. Du kannst sie unter **Konfigurieren** abschalten. Die bestehende Einrichtung und das vorhandene TMDB-Token gelten weiter. Die TMDB-Kennung erscheint bei Netflix auch an der Netflix-Entität. Bereits gespeicherte TMDB-Treffer erhalten ihre Kennung beim nächsten regulären Nachschlagen.

| Attribut | Bedeutung |
|---|---|
| `interruption`, `interruption_since` | Vermutete Pause (`likely_pause`), vermutete Werbung (`likely_ad`) oder unklare Unterbrechung (`unclear`) mit Beginn. Eine vermutete Werbung wird nach mehr als 120 Sekunden unklar. |
| `last_interruption`, `session_ad_seconds` | Art und Dauer der letzten Unterbrechung sowie die Summe abgeschlossener vermuteter Werbeblöcke in der laufenden Sitzung, jeweils in Sekunden. |
| `estimated_season`, `estimated_episode`, `estimated_title` | Geschätzte laufende Folge. Die Schätzung reicht bis zu drei Folgen derselben Staffel voraus. Netflix-Bestätigungen setzen den Anker neu. |
| `last_episode_played_seconds`, `last_episode_runtime_seconds` | Gezählt abgespielte Zeit und TMDB-Laufzeit der vorigen Folge, sobald Netflix die nächste Folge bestätigt. |

Der Resolver zählt ausschließlich Zeit mit Netflix im Zustand `playing` ab dem Netflix-Zeitstempel `history_date`. Er speichert dafür lokal Zeiträume für bis zu 14 Tage. So kann er eine Folge auch dann über mehrere Abende zusammenzählen, wenn ihr Verlaufseintrag verspätet erscheint. Bei einem neuen Start derselben Folge zählt die bisherige Spielzeit mit, sofern sie unter 90 Prozent der Laufzeit lag. TMDB liefert Laufzeiten und Namen mit einer zwischengespeicherten Abfrage je Staffel. Nach einem Neustart beginnt die Schätzung wieder mit der nächsten Netflix-Bestätigung.

Die Felder `media_title`, `media_season` und `media_episode` verwenden weiterhin bestätigte Netflix-Daten. Eine Schätzung gilt nie als gesehene Folge. Das Lesezeichen bleibt ein Diagnosewert.

## Staffel und Episode

Der Resolver reichert Film- und Episodentitel sowie Staffel und Folge über einen exakten ID-Treffer der MemberAPI an. Bei einer Serie zählt die konkrete Episode. Filme erhalten keine Serienfelder durch einen vorherigen Titel. Dauer und Wiedergabeposition bleiben leer, solange Netflix-Feldeinheit und Bedeutung für diese Quellen nicht verifiziert sind.

[Live-Abnahme](docs/live-acceptance.md) · [Prisma 1.1.0 und Apple-TV-Katalog](docs/reliability.md#prisma)

## Entwicklung

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
ruff format --check .
```
