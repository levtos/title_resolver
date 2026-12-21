# Live-Abnahme und Prisma-Vorbereitung

Ab Version 0.5.0 gilt ergänzend die [Abnahme in den Entscheidungsregeln](reliability.md#live-abnahme). Die früheren Überlegungen zu Prisma sind historisch.

## Ausgangsbefund

Release `v0.3.2` zeigt auf `b4e6add`. PR #1 wurde danach in `3ca154e` gemergt, ohne das Manifest anzuheben oder einen neuen Release zu veröffentlichen. Ein Neustart mit dem veröffentlichten Paket lädt deshalb weiterhin Code ohne die vier Diagnoseattribute. Der neue Stand meldet `resolver_version` aus dem geladenen Manifest. Die produktiv geladenen Dateien wurden für diese Diagnose nicht abgefragt. [Releases](https://github.com/levtos/title_resolver/releases) · [HACS-Versionierung](https://hacs.dev/docs/publish/start/)

Die vom Nutzer bereitgestellte HA-Historie vom 11.12.2026 ergibt in Europe/Berlin Abstände von 14 und 8 Sekunden für Outlander sowie 28 und 21 Sekunden für The Lost City. Das sind Abstände zwischen Netflix-Zeitstempel und HA-Erkennung, keine gemessenen Startlatenzen. Outlander hatte in beiden Fällen ID `80103583` und einen unterschiedlichen Zeitstempel. Werbung gegen 15:53 und Stopp gegen 15:54 sind Nutzerbeobachtungen bei Netflix Standard mit Werbung. Kurze Sitzungen lieferten teilweise keinen unmittelbar sichtbaren neuen Zeitstempel.

## Modell und Übergänge

Der Abruf liefert eine Profilseite. Der Parser normalisiert die nutzbaren Zeilen mit Content-ID, Datum und Bookmark. Das HA-unabhängige Sitzungsmodell vergleicht dieselben Zeilenpaare über Polls und erfasst neu sichtbare Zeilen, Änderungen numerischer Bookmarks sowie die relative Reihenfolge gemeinsamer Einträge. `history_page_changes` enthält die Änderungen des letzten Vergleichs. Die getrennten Revisionszähler machen Änderungen und Bookmark-Änderungen in HA nachvollziehbar. Historische Änderungen dienen der Diagnose.

Eine Apple-TV-Aktivierung außerhalb von Netflix öffnet keine Sitzung. Beim Eintritt gilt der erste Poll als Baseline. Titel, Content-ID, Episodendaten und die Zeit der Titelbeobachtung bleiben leer. Ein exklusives Profil und lokales `playing` erlauben die vorläufige Zuordnung eines eindeutigen neueren Eintrags. Ein Bookmark kann dann eine bereits beobachtete Identität stützen. Ohne exklusives Profil bleibt ein neuer Titel nur Profilevidenz. Konflikte behalten gegebenenfalls den bisherigen Titel als gehaltene Identität. `partial_evidence`, `attribution_pending` und `conflict` orientieren sich an Prisma-Reason-Codes. Eine direkt validierte, gerätegebundene Identität ist mit dieser Quelle noch nicht verfügbar.

Pause, Werbung, Pufferung und uneindeutiges Browsing halten eine beobachtete Identität. `observed_at` ändert sich erst mit einer neuen qualifizierten Beobachtung. Explizites Stoppsignal blendet den Titel bis zu erneuter Evidenz aus. Das interne Modell hält ihn bis zum App-Austritt. `idle` bei aktiver Netflix-App allein gilt nicht als eindeutig erkanntes Menü. App-Austritt, TV aus, Verlust der Referenz und Reload trennen den Kontext. Bei einem regulären Home-Assistant-Neustart kann der Resolver einen gespeicherten Titel nach erneuter Prüfung als `input_restored` ausweisen. Das Wiederherstellungsfenster beträgt fünf Minuten. Es gibt keinen Werbetimer und keinen eigenen Playcount.

Die HA-Entität projiziert alle Medienfelder aus einem Snapshot. Recorder kann Zustands-, Titel-, Episoden-, Sitzungs-, Revisions- und Quality-Änderungen über dieselbe Entität nachvollziehen. Das vermeidet redundante Feld-Sensoren mit getrennten Zustandswechseln. Eine zusätzliche Projektion einzelner Sensoren wäre erst dann sinnvoll, wenn Live-Abnahme oder ein Verbraucher eigene Sensorzeitreihen benötigt. Sie sollte denselben Snapshot lesen und keine Netzabfragen auslösen.

## Vergleich in der Live-Umgebung

Für den Test ungefähr 30 Sekunden Pollintervall verwenden und Änderungen relativ zur tatsächlichen Aktion in UTC messen. Den Netflix-Zeitstempel, letzten Poll ohne Änderung und ersten Poll mit Änderung getrennt protokollieren. Bei Pause und Backoff sind Lücken zu kennzeichnen. Für den Paralleltest Exklusivität deaktivieren. Firefox zählt zunächst als separates Beobachtungsgerät. In einem zweiten Durchlauf dient sein eigener Webplayer zum Vergleich lokaler Aktionen mit den aus einer anderen Sitzung sichtbaren Profildaten. Keine Rohantworten, Zugangsdaten, Profil-IDs oder HAR-Dateien teilen.

| Fälle | Erwartung oder zu messende offene Frage |
|---|---|
| 1 Einschalten ohne Netflix · 2 App erneut öffnen · 3 erster alter Treffer | Kein alter Titel, keine alte Content-ID, kein Cover aus alten Medienfeldern. |
| 4 erster Start · 5 gleiche Folge wiederholen · 6 fortsetzen · 7 Serie wechseln | Neue und fortgesetzte Profilevents unterscheiden. Wiederholte Content-ID allein bedeutet weder neue Sitzung noch neuen Titel. |
| 8 Werbung · 9 mehrfache Werbung · 10 Pause/Wiederaufnahme · 11 Pufferung · 12 Spulen | Titel halten. Status und Zeitstempel separat beobachten. Keine aus Playerwechseln abgeleitete Sichtung. |
| 13 eindeutiges Menü · 14 uneindeutiges Browsing | Expliziten Stopp und fehlende technische Unterscheidbarkeit separat testen. |
| 15 Autoplay · 16 Serie/Film | ID, Titel, Typ und Serienfelder konsistent prüfen. |
| 17 App verlassen · 18 ausschalten · 19 Neustart · 20 Referenzverlust · 30 neue App-Sitzung | Neue Baseline. Nur beim regulären Neustart mit erfolgreich geprüftem Kandidaten ist `restored_after_restart` zulässig. |
| 21 parallel im selben Profil · 22 ältere Zeile jenseits der ersten 50 | Keine Gerätezuordnung aus Profilzeit. Im Netflix-Browser mit **Mehr anzeigen** prüfen, ob alte Zeilen mutieren oder wieder auf Seite eins erscheinen. |
| 23 Bookmark ohne neues Datum · 24 neues Datum bei gleicher ID | Position und Zählwert bleiben offen. Änderungen gegen die lokale Wiedergabe vergleichen. |
| 25 Netzfehler, Reauth, verzögerte Antworten | Backoff, Wiedereinstieg und Verwerfen einer Antwort der alten Sitzung prüfen. |
| 26 abgeschnittener Titel · 27 Entitätskonsistenz · 28 unveränderte Polls · 29 Werbung und Zählung | Exakten Katalogtreffer, gemeinsame Projektion, unveränderte Beobachtungszeit und fehlenden künstlichen Playcount prüfen. |

Der aktuelle Abruf bleibt auf Seite eins begrenzt. AUI-Pagination ist im Universal Trakt Scrobbler implementiert. Ohne Nachweis, dass relevante Wiedergaben nur auf älteren Seiten sichtbar werden, ist ein größerer Poll-Fächer nicht gerechtfertigt. Die Änderung verwendet keine neue Netflix-Route. Playback Counter, abrufbare gerätegebundene Playback Session ID, Vollständigkeit des Filmkatalogs im deutschen Profil sowie Einheit und Aktualität des Bookmarks bleiben ungeklärt. [AUI-Referenz](https://github.com/trakt-tools/universal-trakt-scrobbler/blob/0.10.1/src/services/netflix/NetflixApi.ts)

## Ergänzende Abnahme für 0.4.4

Werbung mit 0.4.2 und der Neustart mit 0.4.3 wurden positiv zurückgemeldet. Die folgenden Fälle sind mit 0.4.4 noch am Gerät zu prüfen.

1. Öffne eine neue Folge mit vorgeschalteter Werbung. Prüfe nach mehreren Abrufen `title_evidence` neben `candidate_decision`. Bei einem Widerspruch darf derselbe vorgemerkte Eintrag nach der Werbung ohne neue Beobachtung keinen Titel liefern.
2. Setze eine ältere Folge fort. Bei `bookmark_progress` müssen Titel, Folge und `media_content_id` zusammenpassen. Prüfe, ob die optionale `netflix_series_id` bei der nächsten Folge gleich bleibt. Ein sinkender Bookmark allein darf `observed_at` nicht verschieben.
3. Prüfe beim nächsten regulären Neustart mit laufendem jüngstem Titel, ob die Anzeige auf aktuelle Playerdaten wartet und nach der erneuten Prüfung den ursprünglichen Beobachtungszeitpunkt behält. App-Wechsel oder unklare Zuordnung dürfen den alten Titel nicht wiederherstellen.

## Anschluss in Prisma

Der [Entwurf für die Katalogpflege und den Resolver-Typ](prisma-netflix.md) beschreibt den geprüften Prisma-Code, die offenen Entscheidungen und synthetische Abnahmefälle. Es ist keine Migration aktiv.

`media.appletv.app_class` bleibt der lokale App-Kontext. Für `media.appletv.title_class` sind Provider, gerätebezogener Kontext, Netflix-Content-ID, Typ, Film-/Serien-/Episodentitel, Serien-ID und Strukturfelder als gemeinsamer Quellenframe sinnvoll. `media.playback_facts` sollte den lokalen Wiedergabestatus unabhängig vom Titel verwenden. Dazu gehören Zeitpunkt der Beobachtung, Herkunft, Restore-Kennzeichen und Quality-Reason. Fehlende Dauer und Position bleiben leer. Übernahme als interne Netflix-Quelle sollte am vorhandenen Adapter- und Evidence-Modell ansetzen. [Apple-TV-Paket](https://github.com/levtos/prisma/blob/main/src/core_contracts/apple_tv_package.py) · [HA-Adapter](https://github.com/levtos/prisma/blob/main/src/core_contracts/adapters/ha.py) · [Evidence](https://github.com/levtos/prisma/blob/main/src/core_contracts/evidence.py) · [Quality](https://github.com/levtos/prisma/blob/main/src/core_contracts/quality.py)

Für den Netflix-Katalog empfiehlt sich eine gerätebezogene Zuordnung mit Provider und Content-ID. Der bestehende Prisma-Tracker behandelt Live-Evidence, Restore, Titelstabilität, Wiedergabesitzungen und Wiederholungen bereits. Gehaltene oder lediglich profilkorrelierte Titel, Werbewechsel und Kataloganreicherungen dürfen keine frischen Sichtungen auslösen. Dazu muss Prisma bei einer späteren Migration die Herkunft und den Beobachtungstyp explizit berücksichtigen. [Katalog-Tracker](https://github.com/levtos/prisma/blob/main/src/core_contracts/extensions/catalog/catalog_playback.py)
