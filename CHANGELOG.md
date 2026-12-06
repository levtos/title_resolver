# Änderungsverlauf

## 0.2.0

- Optionale Media-Player-Referenz über die Integrationsoptionen.
- Lokale Sitzungsgrenzen, Baseline, Zeitkorrelation und Schutz vor verspäteten Antworten.
- Bedarfsabhängige Netflix-Abfragen mit kurzer Startphase, Fehler-Backoff und Reauth.
- Episodennummern aus dem exakten authentifizierten Netflix-Katalogtreffer.
- Regressionstests für Start, App-Wechsel, Pause, Episodenwechsel, Neustart und Fehler.

## 0.1.2

Erste GitHub-Veröffentlichung. Home Assistant speichert die einmalig importierte Netflix-Sitzung, prüft das Profil beim Einrichten und ruft anschließend den Titelverlauf direkt ab. Abgelaufene Sitzungen können im HA-Dialog erneuert werden.
