# DA6IT QSODesk v1.0.1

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
