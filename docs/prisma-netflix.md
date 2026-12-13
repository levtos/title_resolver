# Netflix in der Prisma-Katalogpflege

**Historischer Entwurf, durch [Prisma #268](https://github.com/levtos/prisma/issues/268) abgelöst.** Für Prisma ab 1.1.0 gilt der [gemeinsame Apple-TV-Katalog](reliability.md#prisma). Die folgenden Abschnitte dokumentieren ausschließlich den früheren Plan.

Stand des Vergleichs ist [Prisma d1c80df](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/docs/uebergabe.md#8-entscheidungen-für-den-bereich-media--titelkataloge). Dieser Entwurf enthält keine importierbare Konfiguration. Katalog, Typen und Verbindungen existieren in Prisma noch nicht.

## Empfehlung

In der Katalogpflege soll **Netflix** als eigener Titelkatalog erscheinen. Die erste Ausbaustufe liest die vorhandene HA-Entität. Die Anmeldung und alle Netflix-Abrufe bleiben im Title Resolver. So lässt sich später mit denselben Beispielen prüfen, ob eine interne Prisma-Quelle dieselben Ergebnisse liefert. Pro Profil soll zu jedem Zeitpunkt nur eine Komponente Netflix abfragen.

Der bestehende [Apple-TV-Titelparser](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/apple_tv_catalog.py) benötigt App-ID und Titel und leitet Schlüssel aus Text ab. Dem Netflix-Player stehen stattdessen Film- und Folgen-IDs sowie teilweise die Serien-ID zur Verfügung. Ein neuer **Quellentyp für Netflix-Titel** und ein eigener **Vertragstyp zur Klassifizierung** sind deshalb sinnvoll. Für die Auflösung eignet sich die vorhandene Regel `managed_catalog_lookup`. Ein neuer allgemeiner Resolver im Prisma-Kern ist dafür voraussichtlich entbehrlich.

| Vorschlag | Aufgabe |
|---|---|
| Katalog `media.netflix_titles`, Version 1 | Unter „Netflix“ Filme und Serien pflegen. Zunächst ein fester Gerätebereich `appletv`, Medienart `video`, Signal `title`. |
| Quellenprofil `netflix_title` | `ha_attribute` an `media_content_id` binden und die zusammengehörigen Attribute desselben HA-Ereignisses auswerten. Kein Aufteilen nach Titeltext. |
| Vertragstyp `media.netflix_title_class`, Version 1 | ID, Referenz, App, Status und Qualität prüfen. Erst dann eine verfügbare Klasse nachschlagen. Vorgeschlagene Instanz `media.netflix.title_class`. |
| Bestehender Apple-TV-Kontext | App-Klasse und Gerätestatus unabhängig belassen. Netflix nur über einen Titelpfad auswerten. Bei einem Konflikt keine andere Titelquelle als Ersatz wählen. |

Die Namen sind Vorschläge. Der [bisherige Gerätezuschnitt](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/catalog_scope.py#L35-L75) setzt für eine eindeutige Gerätezuordnung genau einen Geltungsbereich voraus. Der separate Netflix-Katalog wäre ein zusätzlicher Katalog für dasselbe Gerät, analog zu [Apple-TV-Apps und -Titeln](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/examples/apple-tv-templates-b22.json). Für mehrere Geräte muss vor einer Zusammenlegung entschieden werden, ob die Klassen je Gerät verschieden sein dürfen. Eine HA-Entitäts-ID oder ein Profilname ist kein dauerhafter Katalogschlüssel.

## Was in der Katalogpflege erscheinen soll

- **Film** als eigener Eintrag mit `netflix:item:<media_content_id>`. Eine unbekannte Medienart bleibt offen.
- **Serie** als übergeordneter Eintrag mit `netflix:series:<netflix_series_id>`. **Folge** als Variante mit eigenem `netflix:item:<media_content_id>`. Staffel und Folgennummer sind Anzeigedaten. Es bleiben zwei Ebenen.
- Bei fehlender Serien-ID nur die konkrete Folge vormerken. Gleichnamige Serien bleiben getrennt. Eine später eintreffende Serien-ID darf eine manuelle Zuordnung oder einen anderen übergeordneten Eintrag nicht still überschreiben.
- Bei derselben ID ändern korrigierte oder übersetzte Titel nur die Anzeige. Eine wiederholte Beobachtung erzeugt keinen zweiten Eintrag. Gleiche Titel mit verschiedenen IDs bleiben getrennt.
- Die vorhandene [Katalogpflege](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/frontend/src/features/catalog/CatalogCare.tsx) für Suche, offene Zuordnungen, Bearbeiten und Vererbung nutzen. Für die erste Fassung die vorhandenen Titelklassen prüfen. Eine fehlende Zuordnung ist keine bestätigte Klasse „Normal“. Änderungen nur über den vorhandenen versionierten Schreibweg.
- Neue, zulässige Kandidaten zuerst in einer Vorschlagsliste zur Prüfung anbieten. Eine Übernahme legt eine Katalogzuordnung an. Sichtungen und Abspielzähler bleiben davon getrennt. Der erste Probelauf schreibt weder Vorschläge noch Zuordnungen.

## Eingaben und Entscheidungen

Der Adapter muss die gebundene Referenz, den aktuellen lokalen Netflix-Kontext und die Resolver-Meldung zusammen prüfen. `reference_state` und `playback_state` stammen vom selben Player. Sie bilden zusammen keine zweite unabhängige Bestätigung. Netflix liefert Profilinformationen ohne Gerätebeweis.

| Situation | Verwendung in Prisma |
|---|---|
| Aktuelle Live-Meldung, passende Referenz, `provider=netflix`, `reference_app=netflix`, `playback_state=playing`, `attribution=exclusive_profile_correlation`, `title_identity=observed`, `current_title_quality=partial_evidence` | Nur bei plausiblen Zeitangaben, positiver numerischer ID, Titel, fehlerfreiem Abruf und `title_evidence` aus `accepted`, `accepted_on_entry` oder `bookmark_progress` einen vorläufigen Kandidaten bilden. Eine gefundene Klasse im Probelauf als vorläufig ausweisen. |
| `held`, Pause, Werbung, Katalogergänzung oder identischer Abruf | Keine neue Zuordnung und keine Sichtung. Eine vorhandene Anzeige darf als gehalten gekennzeichnet bleiben. Kein Auffrischen der Beobachtungszeit. |
| `input_restored`, HA-Snapshot, `restored` oder `assumed_state` | Nur Vergleichsstand. Ein HA-Ereignis nach dem Neustart kann trotz aktuell gemeldeter Wiedergabe einen wiederhergestellten Titel enthalten. |
| Fehlende ID oder Quelle, fremde Referenz, `attribution_pending`, `conflict`, `stale`, Abruffehler oder widersprüchliche Zeitangaben | Keine neue Klassifizierung. Grund aus Qualität, `title_reason` und `poll_error` erhalten. Ein sichtbarer alter Medientitel kann gleichzeitig einen Konflikt melden. |
| Stopp, App-Wechsel, Ausfall der Referenz oder Sitzungswechsel | Vorgemerkte Zuordnung abbrechen. Bei eindeutigem Ende ist der Titel nicht anwendbar, bei fehlendem Kontext unbekannt. Gerätewiedergabe getrennt weiterführen. |

`observed_at` datiert den Titelbeleg, `history_date` die Profilzeile und `last_successful_poll` den Transport. Ein altes Verlaufsdatum ist bei einer fortgesetzten Folge zulässig. Keine dieser Zeiten ist ein garantierter Startzeitpunkt. Für die spätere Gültigkeitsregel Pollintervall, Pausen, Backoff und gemessene Verzögerungen berücksichtigen. Keine feste Netflix-Frist aus dem fünfminütigen Neustartfenster ableiten.

`netflix_session_generation` ist lokal und beginnt nach einem Neustart von vorn. Nur zusammen mit Quellbindung und `netflix_session_started_at` zur Abgrenzung nutzen. Doppelte Ereignisse innerhalb einer Sitzung anhand von ID und Beobachtungszeit erkennen. Mehrere Fortschrittsmeldungen sind keine mehrfachen Wiedergaben. Weder Cookie noch Profilname, Profil-ID, vollständige Verlaufsseite oder rohe Lesezeichen in den Katalog übernehmen.

## Konkrete Arbeitspunkte in Prisma

1. **Quellenprofil zulassen.** [AdapterConfig](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/adapter_config.py#L15-L54) und [ManagedCatalogRule](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/declarative_models.py#L448-L462) erlauben bislang nur `stash_slot` und `apple_tv_title`. Profil, Bindungsprüfung, Sprachversion, Eingabeformular, Validierung und Export/Import gemeinsam erweitern. Der [HA-Adapter](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/adapters/ha.py#L436-L466) übergibt Attribute bereits an [registrierte Profile](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/catalog_profiles.py). Vorab prüfen, ob der tatsächlich eingesetzte Übertragungsweg alle Zusatzattribute transportiert und Änderungen bei gleichbleibender ID auslöst.
2. **Identität und Qualität prüfen.** Einen Netflix-Zweig in der [Katalogauflösung](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/managed_catalog.py#L218-L229) vorsehen. Für den Schlüssel die vorhandene Funktion `identity(scope, media_type, signal_type, key)` verwenden. [Prismas Qualitätsmodell](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/quality.py#L124-L156) verlangt bei `held` eine ausdrücklich definierte, befristete Haltezeit. Das gleichnamige HA-Attribut darf nicht direkt diesen Status setzen. Auch `valid` mit reduzierter Qualität ist im Kern nutzbar. Bis zur Freigabe bleiben vorläufige Werte außerhalb der produktiven Auswertung.
3. **Nachschlagen und Zählen trennen.** [catalog_hierarchy.lookup](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/catalog_hierarchy.py) ruft selbst `offer()` auf. Für einen reinen Probelauf einen lesenden Pfad ohne diesen Aufruf vorsehen. [catalog_playback.flush](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/extensions/catalog/catalog_playback.py#L339-L357) behandelt andere Hierarchien als Apple TV und Musik bisher wie Stash. Eine spätere Netflix-Zählung bräuchte eine eigene Prüfung von Quelle, ID, Sitzung und Qualität beim Vormerken und beim Abschluss. Bis es ein belastbares Zählkriterium gibt, bleibt sie aus.
4. **Katalogpflege ergänzen.** [Katalognamen](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/frontend/src/features/catalog/catalogLabels.ts), deutsche Legenden und Filter ergänzen. [EntryChange](https://github.com/levtos/prisma/blob/d1c80dfc4b62696633785b4cfefaf2c38a7c5db3/src/core_contracts/rules/catalog_models.py#L237-L265) begrenzt Anzeigedaten auf Titel und Interpret. Für dauerhaft gespeicherte Staffel- und Folgenfelder wäre eine versionierte Erweiterung nötig. Bereits vorhandene Apple-TV- und Stash-Einträge unverändert lassen. Keine automatische Übernahme historischer Netflix-Daten.

## Abnahme vor einer Migration

Die [sechs synthetischen Fälle](prisma-netflix-cases.json) enthalten jeweils einen Ausschnitt der HA-Attribute und einen getrennten Zielvorschlag. [Die Resolver-Tests](../tests/test_home_assistant.py) vergleichen `attributes` mit der unter Home Assistant erzeugten Entität. Für `proposed` existiert noch kein Prisma-Adapter. Die Fälle ersetzen weder die Prüfung der Zeitangaben und Bindungen noch einen Live-Test.

| Fall | Zu prüfen |
|---|---|
| `baseline` | Lokales Spielen ohne Titel bleibt möglich. |
| `new_episode`, `progress` | Gleiche Folgen-ID, gleicher Serienschlüssel, ein gemeinsamer Vorschlag. |
| `held` | Letzter positiver Beleg bleibt lesbar, erzeugt aber keinen neuen Vorschlag. |
| `conflict`, `restored` | Sichtbare Medienfelder dürfen keine neue Zuordnung auslösen. |

Zusätzlich mit einer eigens freigegebenen Testkonfiguration prüfen, dass ein Film keine Serienfelder erbt, eine neue Folge unter derselben Serie erscheint und eine fehlende Serien-ID keinen erfundenen Elternschlüssel erhält. Bei zwei Geräten, Profilwechsel, Verbindungsabbruch und vertauschter Ereignisreihenfolge darf kein fremder Titel zugeordnet werden.

**Reihenfolge für einen späteren Auftrag.** Zuerst die Beispiele offline gegen Prisma prüfen. Dann beide Auswertungen rein lesend vergleichen. Erst nach fachlicher Freigabe Katalogpflege und Zuordnungen aktivieren. Vor einem Wechsel der Datenquelle den bisherigen Abruf deaktivieren und den Rückweg zur HA-Quelle testen. Eine produktive Umschaltung, ein historischer Import und die Ablösung des HA-Resolvers sind eigene Entscheidungen.
