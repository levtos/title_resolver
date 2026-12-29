# Änderungsverlauf

## 0.13.0

- Live-TV funktioniert jetzt auch mit einem Philips-Fernseher. (#27)
- Der Philips nennt nur den Sender. Die Sendung kommt deshalb aus dem Programm von Das Erste, WDR und ZDF; bei anderen Sendern steht nur der Sendername da.
- Laufen beim WDR regionale Sendungen parallel, steht nur der gemeinsame Name da, etwa „Lokalzeit“.

## 0.12.0

- Netflix ist jetzt freiwillig. Bei der Einrichtung wählst du mit oder ohne Netflix, ohne wird kein Cookie abgefragt. (#24)
- Netflix rüstest du unter **Neu konfigurieren** nach, erneuerst dort die Sitzung oder entfernst es wieder.
- Ohne Netflix gibt es keine Netflix-Entität, keine Verlaufsabfragen und keine Aufforderung zur Neuanmeldung. Apple TV und Live-TV laufen weiter, nur Netflix-Titel fehlen.
- Für bestehende Einrichtungen ändert sich nichts.

## 0.11.0

- **Neu: Mit TMDB-Token gehen jetzt auch Titel aus Live-TV an TMDB**, einmal je Titel. Bisher wurden sie nie gesendet. Ohne Token bleibt alles wie in 0.10.0. (#23)
- Live-TV nennt die TMDB-Kennung und zeigt ein Poster, wenn es kein Bild vom Sender gibt. Titel ohne Folgennummer bekommen das nur bei einem eindeutigen Treffer.
- Bei Sendungen mit Folgennummer auf Das Erste und WDR ermittelt der Resolver Staffel und Folge nach TMDB über den Tag der Erstausstrahlung. Dafür merkt er sich das ARD-Programm der letzten Wochen. Ist es nicht sicher, bleibt es leer.
- Einmal belegte Folgen erkennt er bei Wiederholungen wieder, auch auf anderen Sendern.
- Titel, Serie und Folgennummer vom Fernseher bleiben unverändert.

## 0.10.0

- Schaltest du um, zeigt Live-TV die neue Sendung sofort, sobald dein Fernseher den Sender meldet. Die Abfrage alle 30 Sekunden bleibt als Rückfall. (#21)
- Bei Das Erste, WDR und ZDF kommen Bild und Beschreibung dazu, bei Das Erste und WDR auch der Untertitel. Beim ZDF haben Nachrichten und manche Wiederholungen kein Bild.
- Live-TV hat jetzt Dauer und Position, damit Dashboards einen Fortschrittsbalken zeigen können.
- An ARD und ZDF gehen nur Datum und Sender. Fällt eine der Quellen aus, fehlen nur Bild und Zusatztext.

## 0.9.0

- Neu ist `media_player.title_resolver_live_tv`. Die Entität zeigt, welche Sendung dein LG-Fernseher bei Live-TV gerade zeigt. Wähle den Fernseher dafür unter **Konfigurieren** aus. Ohne Auswahl ändert sich nichts. (#19)
- Endet ein Titel mit einer Zahl in Klammern, ist das eine Folge: Die Sendung steht als Serie da, die Folge darunter. Bei Sendungen ab 70 Minuten gilt eine Jahreszahl nicht als Folge.
- Der Resolver fragt den Fernseher nur während Live-TV, beim Wechsel sofort, danach alle 30 Sekunden und kurz nach dem Ende der Sendung.
- Titel aus Live-TV werden nicht an TMDB gesendet. Apple TV und Netflix arbeiten wie bisher.

## 0.8.0

- Nach einem einzelnen Netflix-Abruffehler gibt dieselbe unveränderte Verlaufszeile den gehaltenen Titel wieder frei. Die ursprüngliche Beobachtungszeit bleibt erhalten. (#16)
- Eindeutige TMDB-Treffer liefern `tmdb_id`, bei Serien die Serienkennung. Die Kennung stammt aus der bestehenden Suche. (#15)
- Die Netflix-Entität zeigt vermutete Werbung und Pausen, geschätzte Folgen und den Spielzeitvergleich in eigenen Attributen. Die Einstellung ist standardmäßig an. (#17)
- Die Folgenschätzung zählt ausschließlich gemeldete Netflix-Spielzeit, auch über mehrere Abende. Home Assistant zeichnet den Lesezeichen-Rohwert zur Diagnose auf. (#17)

## 0.7.0

- `media_player.title_resolver_apple_tv` zeigt bei Netflix jetzt ein Cover. Der Titel kommt wie bisher aus dem Netflix-Verlauf, das Poster dazu von TMDB. Bei Serien ist es das Poster der Serie.
- Das vorhandene TMDB-Token reicht. Neu ist, dass damit auch deine Netflix-Titel an TMDB gesendet werden, je Serie oder Film einmal.
- Gibt es mehrere gleichnamige Treffer, bleibt das Cover leer, damit kein falsches erscheint. Das neue Attribut `poster_reason` nennt den Grund.
- Auch Titel anderer Apps, die der Resolver schon bei TMDB nachschlägt, bekommen ein Poster.
- Damit das Cover im Combined Media Player erscheint, brauchst du dort Version 1.14.0.

## 0.6.2

- Verlässt du eine App, erscheint nach der Haltezeit keine früher gespielte App mehr als „pausiert“. `media_player.title_resolver_apple_tv` meldet dann `idle`, bis wieder etwas spielt.
- Das gilt auch nach AirPlay: Eine vorher pausierte App erscheint erst wieder beim Weiterspielen. Pausierst du die laufende App, bleibt sie wie bisher sichtbar.
- Serien, deren Titel einen Untertitel enthält, werden besser erkannt. Findet TMDB den vollen Titel nicht, sucht der Resolver einmal mit dem Teil davor. Daraus folgt nur „Serie“, nie „Film“. Der angezeigte Titel bleibt unverändert.
- Gespeicherte „nicht gefunden“-Ergebnisse früherer Versionen verfallen, damit die neue Suche sofort greift.

## 0.6.1

- Verlässt du eine App direkt aus der Wiedergabe, zeigt `media_player.title_resolver_apple_tv` jetzt sofort `paused` statt bis zu 180 Sekunden `playing`. App und Titel bleiben wie bisher gehalten.
- Bei verlorener Verbindung bleibt der letzte Status. War die App vorher schon pausiert oder untätig, ändert sich nichts.
- `media_player.title_resolver_netflix`, der Verlaufsvergleich und die Haltedauer sind unverändert.

## 0.6.0

- Neue Entität `media_player.title_resolver_apple_tv` für alle Apple-TV-Apps. Sie zeigt eine eindeutige App mit Status, Titel, Serie, Folge und Medienart. `media_player.title_resolver_netflix` bleibt mit allen Attributen bestehen, die Einrichtung läuft ohne Neuanlage weiter.
- Netflix-Titel gehen nicht mehr verloren, wenn das Apple TV kurz eine alte pausierte App oder gar keine App meldet. Der Resolver hält Titel und Verlaufsvergleich bis zu 180 Sekunden. Die Zeit ist einstellbar. Spielt eine andere App oder ist das Gerät aus, gilt das sofort.
- Der Resolver merkt eine neue Netflix-Folge jetzt auch vor, wenn noch kein Titel sichtbar ist. Angezeigt wird sie erst nach einer Bestätigung während der Wiedergabe.
- Jede App hat eine eigene Regel für ihre Titel. Beide Schreibweisen von Prime Video ergeben dieselbe Folge, Doppelfolgen von Disney+ werden erkannt, und Titel mit Bindestrich bleiben ganz.
- Mit einem TMDB-Token erkennt der Resolver Film oder Serie auch bei Apps, die das nicht melden. Unklare Fälle, Trailer und kurze Clips bleiben unbekannt. Titel aus AirPlay, Fotos und stashyTV werden nie gesendet. Ohne Token läuft alles andere normal.
- Die Live-Abnahme am Apple TV steht aus.

## 0.5.0

- Der Resolver kann nach einer Unterbrechung die nächste Folge erkennen, auch wenn der Verlauf beim Fortsetzen unverändert bleibt. Der bisherige Titel bleibt während der Prüfung sichtbar.
- Ein ungeklärter Wechsel bleibt höchstens zehn Minuten vorgemerkt. Normale Pausen erhalten den Titel. Verspätete Antworten vor einem Stopp oder App-Wechsel werden verworfen.
- Unvollständige Verlaufsdaten und zukünftige Zeitstempel lösen keinen Titelwechsel aus. Die optionale Katalogergänzung prüft den aktuellen Titel und widersprüchliche Angaben.
- Bei einer Abrufsperre versteht der Resolver auch HTTP-Datumsangaben. Die Sperre gilt für manuelle Abrufe und bleibt bei einem Reload erhalten.
- `candidate_pending` und `catalog_status` erklären den aktuellen Stand. Abrufintervalle und Prisma-Evidenzwerte bleiben unverändert.

## 0.4.4

- Verwirft einen beim App-Wechsel vorgemerkten Titel, sobald Fortschritt eines anderen Titels widerspricht. Das gilt auch während Werbung.
- Doppelte Verlaufszeilen können keinen Fortschritt vortäuschen. Ein sinkendes Lesezeichen erneuert die Titelbeobachtung nicht.
- Wartet bei wiederhergestellten oder geschätzten Playerzuständen auf aktuelle Daten. Konflikte und mehrdeutige jüngste Einträge verhindern das Speichern eines Neustartkandidaten.
- Ergänzt `title_evidence` und `netflix_series_id` an der vorhandenen Entität. Dokumentiert den Entwurf für einen eigenen Netflix-Katalog in Prisma.
- Der Nutzer hat den Neustartfall mit 0.4.3 positiv zurückgemeldet. Die Live-Abnahme von 0.4.4 am Apple TV steht aus.

## 0.4.3

- Prüft einen vor einem regulären Home-Assistant-Neustart bereits zugeordneten Netflix-Titel erneut und kann ihn bei gleichbleibendem Profilverlauf und aktiver Wiedergabe als wiederhergestellt anzeigen.
- Der Live-Test des Neustartfalls am Apple TV steht aus. Der Werbefall aus 0.4.2 wurde am Apple TV bestätigt.

## 0.4.2

- Vergleicht beim Wiedereintritt in Netflix den ersten Abruf mit der letzten bekannten Verlaufsseite. Bei exklusiver Profilnutzung und lokalem `playing` kann ein eindeutiger neuer Eintrag nach dem bestätigten App-Austritt als `accepted_on_entry` angezeigt werden.
- Der Live-Test am Apple TV steht aus.

## 0.4.1

- Erkennt eine fortgesetzte Folge vorläufig anhand eines steigenden Bookmarks in einer vorhandenen Verlaufszeile, wenn Netflix auf der Referenz spielt und das Profil exklusiv genutzt wird.
- Unveränderte Verlaufseinträge und widersprüchliche Änderungen lösen keine neue Titelzuordnung aus.
- Der Live-Test am Apple TV steht aus.

## 0.4.0

- Geladene Manifest-Version und nativen Wiedergabestatus sichtbar machen.
- Netflix-Sitzung ohne Titel beginnen. Profilkorrelation zur Anzeige nur bei ausdrücklich exklusiver Profilnutzung und neuer Evidenz.
- Beobachtete Titel bei Werbung, Pufferung und Pause halten. History-Änderungen der gesamten ersten Seite diagnostizieren.
- Film- und Episodentitel über den exakten Netflix-Katalogtreffer anreichern.

## 0.3.2

- Zeigt bei aktiver Netflix-App den jüngsten Eintrag des konfigurierten Profils, einschließlich Netflix-Menü und Pause.
- Wählt innerhalb der empfangenen Historie nach Zeitstempel und zeigt die ausgewählte Zeile sowie den Zeitstempel der ersten Zeile in der Diagnose.
- Kennzeichnet die Metadaten als `profile_history`.

## 0.3.1

- Verspätete Apple-TV-Signale können beim beobachteten Start bis zu 60 Sekunden früher datierte Netflix-Ereignisse zuordnen. Baseline, bestätigte Sitzungsgrenzen und Neustart-Schutz bleiben wirksam.
- Die Entität zeigt den Netflix-Zeitstempel des geprüften Kandidaten, den lokalen Wiedergabestart und die angewendete Startgrenze.
- Regressionstests decken verspätete Signale mit und ohne Menü-Baseline sowie die Ablehnung alter Einträge ab.

## 0.3.0

- Netflix-App-Sitzung, Wiedergabestatus, gespeicherter Titel und sichtbare Metadaten separat behandelt.
- Spät eintreffende erste Titel, Film- und Serienwechsel sowie Fortsetzen desselben Titels unterstützt.
- Menü- und Wiedergabeintervalle konfigurierbar. Backoff, Rate-Limits und Reauth bleiben erhalten.
- Diagnoseattribute für Kontext, Abfragen, Kandidatenentscheidung und Qualität ergänzt.
- Regressionstests für Baseline-Rennen, lange Pause, Wiederholung, App-Wechsel, verspätete Antworten und Referenzverlust erweitert.

## 0.2.0

- Optionale Media-Player-Referenz über die Integrationsoptionen.
- Lokale Sitzungsgrenzen, Baseline, Zeitkorrelation und Schutz vor verspäteten Antworten.
- Bedarfsabhängige Netflix-Abfragen mit kurzer Startphase, Fehler-Backoff und Reauth.
- Episodennummern aus dem exakten authentifizierten Netflix-Katalogtreffer.
- Regressionstests für Start, App-Wechsel, Pause, Episodenwechsel, Neustart und Fehler.

## 0.1.2

Erste GitHub-Veröffentlichung. Home Assistant speichert die einmalig importierte Netflix-Sitzung, prüft das Profil beim Einrichten und ruft anschließend den Titelverlauf direkt ab. Abgelaufene Sitzungen können im HA-Dialog erneuert werden.
