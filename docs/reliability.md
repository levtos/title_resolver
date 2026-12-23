# Entscheidungen und Abnahme für 0.6.0

[Auftrag #9](https://github.com/levtos/title_resolver/issues/9) · [Auftrag #7 (0.5.0)](https://github.com/levtos/title_resolver/issues/7) · [Betrieb und Diagnose](../README.md) · [Grundlegende Abnahme](live-acceptance.md)

## Haltezeit

pyatv meldet die App, die zuletzt etwas abgespielt hat, und nicht die sichtbare App. Während Netflix läuft, erscheint deshalb kurz eine alte pausierte Sitzung oder keine App. Bis 0.5.0 beendete das die Sitzung und der Titel ging verloren.

- Sofort gewechselt wird nur, wenn eine andere erkennbare App `playing` meldet. `off` und `standby` beenden sofort. Alles andere startet die Haltezeit von 180 Sekunden (60 bis 600 einstellbar). Dazu gehören auch `unknown` und `unavailable`, denn einen Verbindungsabbruch meldet Home Assistant nicht als `off`.
- Die Frist zählt ab dem ersten fremden Signal. Weitere fremde Signale verlängern sie nicht. Meldet sich die gehaltene App selbst, endet die Haltezeit.
- **Netflix** wird ab der ersten Meldung gehalten, auch ohne vorheriges `playing`. **Die neue Entität** hält eine App erst, wenn sie gespielt hat. Beide Zähler laufen getrennt.
- In der Haltezeit ruhen Verlaufs- und Katalogabrufe. Sitzung, Titel, Verlaufsseite und Vormerkung bleiben unverändert. Nach der Rückkehr wird sofort abgerufen und mit der Seite von vor dem Sprung verglichen. Ein Eintrag mit früherer Zeit als der Sprung zählt damit als neu.
- Trifft eine Antwort oder ein Fehler erst in der Haltezeit ein, wird sie verworfen. Ausnahme ist die erste Antwort einer Sitzung. Sie wird als Vergleichsbasis gebraucht, kann aber keinen Titel bestätigen. Eine Sperre nach HTTP 429 gilt immer.
- Nach Ablauf gilt als Austrittszeit der Beginn der Haltezeit.
- In der neuen Entität wird eine App seit 0.6.2 nur durch `playing` aktiv. Nach Ablauf der Haltezeit ist keine App aktiv, auch wenn das Gerät eine früher gespielte App als pausiert meldet. Eine alte Sitzung und eine echte Rückkehr sehen gleich aus. Pausiert die aktive App selbst, bleibt sie aktiv.
- Die neue Entität hält App und Titel, den Status seit 0.6.1 nur eingeschränkt. Meldet das Gerät `paused` oder `idle`, wird aus `playing` sofort `paused`. Bei `unknown` und `unavailable` bleibt der letzte Status, ebenso ein vorheriges `paused` oder `idle`.
- Die Netflix-Entität behält in der Haltezeit ihren Status sowie `reference_app`, `reference_state` und `playback_state`. `title_identity` ist `held`. Bei verlorener Referenz zeigt `reference_state` weiterhin `unknown` oder `unavailable`.
- Nach einem Neustart von Home Assistant ist nicht bekannt, was vorher gespielt hat. Eine pausierte App erscheint in der neuen Entität erst nach dem Fortsetzen.

## Medienart

Die Regeln je App stehen als Daten in [`apps.py`](../custom_components/title_resolver/apps.py). Eine neue App braucht dort nur einen Eintrag. Liefert die Regel keine Medienart, fragt der Resolver TMDB, sobald ein Titel zehn Sekunden unverändert spielt.

- Es zählen nur exakte Titel oder Originaltitel. Groß- und Kleinschreibung und Satzzeichen sind egal.
- Ein Film braucht eine gemeldete Dauer von mindestens 40 Minuten. Sonst ließe sich ein Trailer mit demselben Titel nicht ausschließen.
- Gibt es Film und Serie mit demselben Titel, entscheidet ein Folgenwechsel oder eine Laufzeit, die nur zu einer Seite passt. Sonst bleibt `unknown`.
- Treffer gelten 180 Tage, weil die [TMDB-Bedingungen](https://www.themoviedb.org/api-terms-of-use) eine Speicherung über sechs Monate verbieten. „Nicht gefunden“ gilt sieben Tage. Fehler werden nicht gespeichert. Ohne Token werden gespeicherte Ergebnisse gelöscht.
- Wird der volle Titel weder als Film noch als Serie gefunden, folgt eine Suche mit dem Teil vor dem ersten ` - `, ` – ` oder `: `. Ein exakter Serientreffer ohne gleichnamigen Film ergibt `tvshow` mit dem Grund `short_title_match`. Alles andere bleibt `not_found`.
- TMDB ändert nie `media_title`, nur Medienart und Serienname.
- Ein Poster erscheint nur bei genau einem exakten Treffer der passenden Medienart. Bei Netflix steht die Medienart aus dem Verlauf fest, TMDB liefert dort nur das Bild. Netflix-Folgen zählen nie als Folgenwechsel für andere Apps.
- Treffer aus Versionen vor 0.7.0 bleiben gültig und werden beim nächsten Abspielen einmal neu gesucht, um das Poster zu ergänzen. Scheitert die Suche, bleibt der alte Treffer erhalten.

## Titel und Sitzung

Der lokale Player beschreibt die App und den Wiedergabezustand. Die erste Seite des Profilverlaufs liefert vorläufige Evidenz. Ein exklusives Profil bleibt eine Annahme. Der Resolver erkennt Werbung nicht direkt. Ein Spot, ein Trailer und ein Menü sind bei identischen Eingangsdaten nicht voneinander zu unterscheiden.

Bei durchgehendem `playing` reicht ein eindeutiger neuerer Eintrag oder der steigende Bookmark einer vergleichbaren Zeile. Auch eine ältere Zeile kann gewinnen. Der Wechsel A → B → C → A benötigt keine neue App-Sitzung. Bei mehreren signalgebenden IDs oder doppelten Schlüsseln im Vergleich bleibt die Auswahl gesperrt.

Bei einer Unterbrechung kann der Resolver A weiter anzeigen und gleichzeitig genau eine Änderung für B vormerken. Er speichert den Zeilenschlüssel, den Bookmark, die Herkunft des Signals und den Beginn der Vormerkung nur im Arbeitsspeicher. Eine solche Vormerkung setzt ein exklusives Profil voraus. Seit 0.6.0 ist kein sichtbarer Titel mehr nötig, denn der erste Eintrag einer Sitzung erscheint oft schon im Leerlauf. Ohne die Bestätigung bei `playing` wird er nie angezeigt. Für einen bestätigten App-Wechsel gilt weiterhin die eigenständige Eintrittsprüfung mit der Austrittszeit als Untergrenze.

Ein bei `playing` gestarteter und in `playing` abgeschlossener Abruf muss die Zeile bestätigen. Bei einer neuen Folge muss sie weiterhin die jüngste sein. Bei einer fortgesetzten Folge darf sie weiter unten stehen. Ein bislang vorhandener Bookmark darf weder fehlen noch zurückgehen. Konkurrenz, fehlende Bestätigung, Stop, Sitzungsende, Referenzverlust, Reload und Fehler verwerfen die Vormerkung. Eine spätere unabhängige Beobachtung bleibt möglich.

- `candidate_pending` benennt die offene Bestätigung. Währenddessen behalten A und sein `observed_at` ihre bisherige Bedeutung.
- Erst das Zusammentreffen des ursprünglichen positiven Signals mit der aktuellen lokalen Wiedergabe und der erfolgreichen Gegenprüfung begründet B. Dann erhält B als `observed_at` den Zeitpunkt dieser erstmaligen qualifizierten Zuordnung. `history_date` behält den Netflix-Zeitstempel. Ein weiterer identischer Poll ergibt `held` ohne Verlängerung.
- Die Frist beträgt zehn Minuten ab Beginn der Vormerkung beziehungsweise des ungeklärten Wechsels. Das entspricht zwei maximal einstellbaren Pollintervallen und lässt Platz für mehrere Spots. Es ist eine lokale Obergrenze für Unsicherheit, keine gemessene Werbedauer. Identische Seiten verlängern sie nicht. Die Auswertung erfolgt beim nächsten Vergleich, Fehler oder Kontextwechsel. Während einer Pause oder einer langen Abrufsperre kann die Anzeige bis dahin stehen bleiben.
- Nach Ablauf bleiben weder der offene Kandidat noch ein ungeklärter alter Titel freigegeben. Bei unterdrücktem Titel ist die Qualität `unknown`. Ein unveränderter Film oder eine normale Pause ohne Widerspruch behalten die letzte Identität als `held`. Sie bestätigen keine Aktualität.
- Stop trennt laufende Anfragen sowohl beim Eintritt als auch beim Fortsetzen. Die App-Generation bleibt davon unabhängig. Die Neustartprüfung gilt weiterhin nur für einen eindeutig passenden jüngsten Eintrag innerhalb von fünf Minuten nach dem Speichern. Konflikte, ausstehende Bestätigung und Datenlücken schließen die Speicherung aus. Restore bleibt `input_restored` mit der ursprünglichen Beobachtungszeit.

## Lücken und Abrufschutz

Eine gemischte Seite mit unbrauchbaren Zeilen, ein Datum nach dem lokalen Empfangszeitpunkt oder eine leere Seite darf weder das bisherige Maximum erhöhen noch eine Position über eine Lücke hinweg bestätigen. Die Diagnose unterscheidet `incomplete_history`, `future_history` und `empty_history`. Eine komplett unlesbare Antwort ist ein Abruffehler. Nach einem Bruch wird die Vergleichsbasis neu aufgebaut. Bei einer initial leeren Seite gilt die lokale Leerzeit als Schwelle. Ein gehaltener Titel mit Datenlücke bleibt bis zur neuen Evidenz `stale` oder wird nach Ablauf ausgeblendet. Bei Zukunftsdaten auch die HA-Uhr prüfen.

Die Standardintervalle von 5 und 10 Sekunden bleiben unverändert. Es gibt einen History-Task und einen Folgetermin. Ein manueller Aufruf teilt den laufenden Task. Bei HTTP 429 sperrt eine gemeinsame monotone Frist neue automatische, manuelle und Katalogabrufe. Sie überlebt den Reload innerhalb desselben HA-Prozesses. Ein vollständiger Neustart setzt den Arbeitsspeicher zurück. Gültige HTTP-Daten und Sekundenwerte können auch länger als einen Tag sperren. Der Mindestwert beträgt 120 Sekunden, der Ersatzwert 300 Sekunden.

Eine Katalogantwort muss vor dem Zwischenspeichern und Anwenden zu Sitzung, Stop-Grenze, konkret angefragtem Titel und Sprache passen. Der Cache enthält höchstens 128 Einträge. Positive Ergebnisse gelten eine Stunde, fehlende oder unpassende Treffer fünf Minuten. Der Ablauf löst selbst keinen Abruf aus. `catalog_status` meldet `matched`, `cached`, `no_match`, `request_failed` oder `rate_limited`. Eine Anreicherung kann Medienfelder ergänzen, ohne die Beobachtungszeit zu verändern. Bei widersprüchlichem Typ oder abweichender Staffel oder Folge bleibt der Verlauf maßgeblich.

## Prisma

[Prisma 1.1.0](https://github.com/levtos/prisma/blob/v1.1.0/docs/beta/b22/P7.md) nutzt optional den Apple-TV-Katalog mit der Vorlage v2. Eine neue Folge behält `accepted`, ein qualifizierter Wiedereintritt `accepted_on_entry` und ein Fortschritt `bookmark_progress`. Die Bestätigung nach einem Hold benötigt keinen neuen Evidenzwert. Es bleibt bei `exclusive_profile_correlation` und `partial_evidence`. Eine gehaltene oder wiederhergestellte Identität, ein Konflikt oder ein Transporterfolg ergeben keine neue Zuordnung. Die TTL des Verbrauchers bezieht sich auf die Beobachtungszeit. Eine gehaltene Meldung kann schon vor dem TTL-Ende keine nutzbare Klasse mehr liefern. Keine automatische Netflix-Zählung.

## Prüfzuordnung

Die 95 Auditfälle sind eine Prüfmatrix. Mehrere Fälle teilen sich dieselbe technische Regel. Die Zahl der automatisierten Tests entspricht daher keiner Anzahl real beobachteter Geräteabläufe.

| Gruppe | Synthetische Prüfung | Verbleibende Grenze |
|---|---|---|
| W01–W20 und A01–A10 | [Wiedergabe](../tests/test_playback.py), [Unterbrechung und Rückkehr](../tests/test_reliability.py) und [HA-Sequenz](../tests/test_runtime_reliability.py) | Tatsächliche App-Signale bei Werbung, Vorschau, Intro, Staffelwechsel und langen Pausen. |
| D01–D24 | [Parser](../tests/test_netflix.py) und [Seitendifferenzen](../tests/test_reliability.py) | Unsichtbare Wiederholung, Verlauf außerhalb der ersten Seite, Profilwechsel am Gerät und verspätete fremde Fortschritte. |
| Z01–Z15 und N01–N18 | [HA-Lebenszyklus](../tests/test_home_assistant.py) und [verzögerte Antworten, Fehler, Cache und Abbruch](../tests/test_runtime_reliability.py) | Kein Lasttest, kein absichtlicher Ausfall am Dienst, keine Garantie über das Netflix-Antwortformat. |
| P01–P08 | [Sechs Projektionen](prisma-netflix-cases.json), HA-Folge und [Verbrauchertests](https://github.com/levtos/prisma/blob/v1.1.0/tests/test_netflix.py) | Aktive Bindung, lokale Gültigkeitsdauer und nachgelagerte Cover-Anzeige separat abnehmen. |
| Haltezeit, App-Regeln, Medienart (0.6.0) | [App-Sitzung](../tests/test_session.py), [Regeln je App](../tests/test_apps.py), [TMDB](../tests/test_tmdb.py) und [HA-Abläufe beider Entitäten](../tests/test_apple_tv.py) | Joyn, Infuse und Swiftfin sind nicht gemessen. Ob eine App die Dauer meldet, zeigt erst der Alltag. |

Die Sequenzen S01–S03 prüfen mehrere Folgen, das Vormerken und Konkurrenz. S04–S06 und S14 vergleichen Rückkehr, gleiche Zeiten und Reset. S07–S12 betreffen Lücken, Zukunftsdaten, das Verschwinden von Zeilen, Stop und unveränderte Seiten. S13 und S15–S16 unterscheiden wiederkehrende IDs und Textänderungen. Ein verspäteter Anstieg einer älteren Zeile kann dieselben Daten liefern wie eine echte Rückkehr. Ein identischer vollständig gesehener Titel ohne Delta bleibt unentscheidbar.

## Live-Abnahme

1. Geladene Version, lokale Referenz und Profilannahme prüfen. Nur die bestehende Konfiguration verwenden. Keine parallelen Abrufe für den Test einrichten.
2. Automatische Folgewechsel mit und ohne Spot vergleichen. Während der Unterbrechung auf Phase, Vormerkung und unveränderte Beobachtungszeit achten. Nach Rückkehr ID, Titel, Staffel und Episode zusammen prüfen.
3. Eine ältere teilweise und eine vollständig gesehene Folge erneut starten. Prüfen, ob ein neuer Eintrag oder ein vergleichbarer Anstieg sichtbar ist. Ohne Signal keine sichere Zuordnung erwarten.
4. Pause, Stop, App-Wechsel und Rückkehr prüfen. Eine alte Antwort darf den ausgeblendeten Titel nicht freigeben. Bei optionaler Prisma-Anbindung die Schlüssel und unveränderte Zähler kontrollieren.
5. Ab 0.6.0 im normalen Alltag beide Entitäten im HA-Verlauf vergleichen. Bei kurzen Sprüngen müssen Titel und `netflix_session_generation` gleich bleiben. Nach echten App-Wechseln und AirPlay die aktive App prüfen.
6. Für eine Rückmeldung genügen relative Zeiten, A/B/C, Zustände und Entscheidungswerte. Keine echten Titel, Inhaltskennungen, Profilinformationen, Rohantworten oder Zugangsdaten veröffentlichen.
