# Screenshot-Galerie

**Deutsch** · [English](en/SCREENSHOTS.md)

Die Bilder zeigen Version 0.21.0 mit automatisch erzeugten, isolierten Demo-Daten. Der Prozess greift weder auf echte Logger-Profile noch auf Funkgerät, Netzwerk, API-Tokens oder persönliche ADI-Dateien zu.

## QSO loggen

![QSO loggen](screenshots/qso-logging.png)

## Fast Log / DXpedition

![Fast Log](screenshots/fast-log.png)

## Contest Logging

![Contest Logging](screenshots/contest-logging.png)

## xOTA

![xOTA-Aktivierung mit mehreren möglichen Referenzen](screenshots/xota.png)

## Logbuch und Sync

![Logbuch und Sync](screenshots/logbook-sync.png)

## QSL Card Manager

![QSL Card Manager](screenshots/qsl-card-manager.png)

## QSL-Empfehlungen

![Lokale eQSL-basierte QSL-Empfehlungen](screenshots/qsl-recommendations.png)

## Statistiken

![Statistiken](screenshots/statistics.png)

## CAT Setup

![CAT Setup](screenshots/cat-setup.png)

## FLRig im Netzwerk

![FLRig-Adresse und automatische Suche](screenshots/cat-flrig.png)

## DX Cluster

![DX Cluster](screenshots/dx-cluster.png)

## UDP Logging

![UDP Logging](screenshots/udp-logging.png)

## Einstellungen – Allgemein

![Allgemeine Einstellungen](screenshots/settings-general.png)

## Einstellungen – Nutzungsstatistik

![Nutzungsstatistik mit Installations-ID und Löschfunktion](screenshots/settings-usage-statistics.png)

## Erststart-Hinweis zur Nutzungsstatistik

![Hinweis zur pseudonymen Nutzungsstatistik](screenshots/usage-statistics-notice.png)

## Englisch und Dark-Theme

![Englische Oberfläche im Dark-Theme](screenshots/qso-logging-english-dark.png)

## Schnittstellen – Wavelog

![Station und Wavelog](screenshots/settings-wavelog.png)

## Schnittstellen – Callbook

![Callbook und Online-Dienste](screenshots/settings-callbook.png)

## Schnittstellen – DX-Spotter & xOTA

![Daten und Verbindungen](screenshots/settings-data-connections.png)

## Automatischer Sync läuft

![Laufender Sync](screenshots/sync-progress-running.png)

## Automatischer Sync abgeschlossen

![Abgeschlossener Sync](screenshots/sync-progress-complete.png)

## Screenshots aktualisieren

Unter Windows aus einer interaktiven PowerShell im Projektordner:

```powershell
.\scripts\capture-doc-screenshots.ps1
```

Ohne Projektordner genügt ein Doppelklick auf `scripts/Logger-Screenshots-erstellen.cmd`: Die Datei lädt den aktuellen Stand, nutzt das Python des installierten Loggers und legt die Bilder daneben in `Logger-Screenshots` ab.

Das Skript erzeugt alle Pflichtbilder neu, validiert den vollständigen Satz und löscht sein temporäres Demo-Profil anschließend wieder.
