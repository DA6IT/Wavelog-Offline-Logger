# DA6IT QSODesk v1.0.1

## Deutsch

> **1.0.1 behebt einen Fehler in 1.0.0:** Unter Windows startete das Programm nicht („Die Anwendung wurde unerwartet beendet“). Lade in dem Fall die neue EXE hier herunter und starte sie. Deine QSOs, Profile und Einstellungen sind nicht betroffen.

Aus dem **Wavelog Offline Logger** wird **DA6IT QSODesk**. Angefangen hat er als Offline-Ergänzung zu Wavelog, inzwischen ist er ein vollständiges Logbuch, mit und ohne Wavelog. Deine QSOs, Profile und Einstellungen bleiben beim Update erhalten.

### Neu

- **Online-Logbücher ohne Wavelog:** QSODesk lädt QSOs direkt zu **LoTW** (über TQSL), **eQSL.cc**, **Club Log** und **QRZ.com** hoch und holt die Bestätigungen ab. **QRZCQ** ist als Experiment dabei, nur zum Hochladen. Alles ist aus, bis du es unter **Schnittstellen** einschaltest.
- **Keine doppelten Uploads:** Nutzt du Wavelog, lädt weiterhin Wavelog hoch, und QSODesk holt nur die Bestätigungen. Ausnahme ist QRZCQ, das Wavelog nicht kennt.
- **eQSL-Karten und QSL-Album:** Wähle ein QSO aus, und die Karte erscheint neben dem Logbuch. Im Album siehst du alle Karten zusammen, ungeöffnete liegen als Umschlag bereit.
- **Cabrillo-Export für Conteste:** mit Vorschau und Prüfung. Bei DARC-Contesten steht dein **DOK** an der richtigen Stelle. Punkte rechnet QSODesk nicht aus.
- **Menüpunkt „Schnittstellen“:** Wavelog, Online-Logbücher, Callbook, QSL Card Manager, WSJT-X/WS und DX-Spotter richtest du jetzt an einer Stelle ein.

### Behoben

- Contest-Logging: In CW und RTTY steht der Rapport jetzt auf 599, bisher war er nach dem ersten QSO leer.
- Contest-Logging: Im DARC 10-m-Contest lassen sich ausländische Stationen ohne DOK loggen.
- Englische Oberfläche: Viele noch deutsche Texte sind übersetzt.
- Linux: Logo und Bilder werden wieder angezeigt.

### Gut zu wissen

- Die direkten Verbindungen sind neu. Schau nach dem ersten Upload bitte beim jeweiligen Dienst nach, ob alles angekommen ist, und melde Fehler auf GitHub.
- **macOS:** Die App heißt jetzt **DA6IT QSODesk.app**. Lösche die alte App nach dem Update selbst.
- **Linux:** Das Paket heißt weiter `wavelog-offline-logger`.
- Die Programme für Windows und macOS sind nicht signiert, deshalb warnt das System beim ersten Start.

Dokumentation: [Deutsch](https://github.com/DA6IT/QSODesk/blob/v1.0.1/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/QSODesk/blob/v1.0.1/docs/en/USER_GUIDE.md)

---

## English

> **1.0.1 fixes a bug in 1.0.0:** the program did not start on Windows. If that happened to you, download the new EXE here and start it. Your QSOs, profiles and settings are not affected.

The **Wavelog Offline Logger** is now **DA6IT QSODesk**. It started as an offline add-on for Wavelog and has become a complete logbook, with or without Wavelog. Your QSOs, profiles and settings are kept when you update.

### New

- **Online logbooks without Wavelog:** QSODesk uploads QSOs directly to **LoTW** (through TQSL), **eQSL.cc**, **Club Log** and **QRZ.com** and fetches the confirmations. **QRZCQ** is included as an experiment, upload only. Everything is off until you enable it under **Interfaces**.
- **No duplicate uploads:** if you use Wavelog, Wavelog keeps doing the uploads and QSODesk only fetches confirmations. The exception is QRZCQ, which Wavelog does not support.
- **eQSL cards and QSL album:** select a QSO and its card appears next to the logbook. The album shows all cards together, unopened ones wait as envelopes.
- **Cabrillo export for contests:** with preview and checks. For DARC contests, your **DOK** is written in the right place. QSODesk does not calculate the score.
- **“Interfaces” menu:** Wavelog, online logbooks, callbook, QSL Card Manager, WSJT-X/WS and DX spotter are now set up in one place.

### Fixed

- Contest logging: the report defaults to 599 in CW and RTTY; it used to be empty after the first QSO.
- Contest logging: foreign stations can be logged without DOK in the DARC 10 m contest.
- English interface: many texts that were still German are translated.
- Linux: logo and images are shown again.

### Good to know

- The direct connections are new. After your first upload, please check at the service that everything arrived, and report problems on GitHub.
- **macOS:** the app is now called **DA6IT QSODesk.app**. Delete the old app yourself after updating.
- **Linux:** the package is still called `wavelog-offline-logger`.
- The programs for Windows and macOS are not signed, so the system warns on first start.

Documentation: [Deutsch](https://github.com/DA6IT/QSODesk/blob/v1.0.1/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/QSODesk/blob/v1.0.1/docs/en/USER_GUIDE.md)
