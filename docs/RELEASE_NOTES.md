# DA6IT.de Wavelog Offline Logger v0.25.0

## Deutsch

v0.25.0 bringt den **DX-Alarm**, macht den Abgleich fit für **Wavelog 3.2.6**, verhindert doppelt gestartete Logger und gibt es für Windows jetzt auch als **32-Bit-Version**.

### Highlights

- **DX-Alarm (standardmäßig aus):** Systemhinweis bei neuem DXCC, neuem Band oder optional neuem Mode – aus deinem DX Cluster und den Live DXpeditionen, geprüft gegen dein Logbuch. Filter für Bänder und Betriebsarten, höchstens ein Hinweis je Station/Band/Mode in 30 Minuten, gebündelt bei vielen Treffern, offline ohne Fehlermeldungen. Schalter unter **Einstellungen → DX-Alarm** und direkt auf den Seiten DX Cluster und Live DXpeditionen.
- **Bereit für Wavelog 3.2.6:** keine Massen-Änderungen nach dem Server-Update; Sendeleistung, Operator und Contest-ID aus Wavelog werden übernommen, ohne lokale Werte still zu überschreiben (abweichende Leistung → Konflikt zur Entscheidung). Eine Bearbeitung im Logger überschreibt in Wavelog keine eigenen Locator- oder POTA/SOTA/WWFF-Referenzen mehr, ungültige Werte blockieren den Upload nicht mehr.
- **Nur ein Logger gleichzeitig:** Ein zweiter Start holt das offene Fenster nach vorne, statt mit einem zweiten Logger dieselbe Log-Datei zu öffnen.
- **Belegte Ports klar benannt:** Ist beim Start z. B. Port 2237 (UDP Logging) belegt, zeigt ein Hinweis oben Port, Funktion und Ursache, mit **Erneut versuchen**. CAT verbindet sich nicht mehr versehentlich mit einem fremden rigctld.
- **Eigene Benachrichtigungen unter Windows:** „Neues QSO geloggt“ kommt mit Namen und Logo des Loggers statt „Python“; ein an die Taskleiste angeheftetes Fenster startet den Logger richtig.
- **Windows 32-Bit:** zusätzlich `*-windows-x86.exe` für ältere 32-Bit-Windows-Rechner.

Dokumentation: [Deutsch](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.25.0/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.25.0/docs/en/USER_GUIDE.md)

---

## English

v0.25.0 adds the **DX alert**, gets the sync ready for **Wavelog 3.2.6**, prevents a second running logger and is now also available as a **32-bit Windows build**.

### Highlights

- **DX alert (off by default):** desktop notification for a new DXCC, a new band or optionally a new mode – from your DX cluster and Live DXpeditions, checked against your logbook. Band and mode filters, at most one alert per station/band/mode in 30 minutes, bundled when many arrive, no error messages when offline. Switch under **Settings → DX alert** and directly on the DX Cluster and Live DXpeditions pages.
- **Ready for Wavelog 3.2.6:** no mass changes after the server update; TX power, operator and contest ID from Wavelog are taken over without silently overwriting local values (a differing power becomes a conflict for you to decide). Editing in the logger no longer overwrites the QSO's own locator or POTA/SOTA/WWFF references in Wavelog, and invalid values no longer block the upload.
- **Only one logger at a time:** starting it again brings the open window to the front instead of opening the same log file in a second logger.
- **Busy ports named clearly:** if e.g. port 2237 (UDP logging) is taken at startup, a notice at the top names port, function and cause, with **Try again**. CAT no longer connects to a foreign rigctld by accident.
- **Own notifications on Windows:** "New QSO logged" shows the logger's name and logo instead of "Python"; a window pinned to the taskbar now starts the logger correctly.
- **Windows 32-bit:** additional `*-windows-x86.exe` for older 32-bit Windows PCs.

Dokumentation: [Deutsch](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.25.0/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.25.0/docs/en/USER_GUIDE.md)
