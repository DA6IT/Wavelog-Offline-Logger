# DA6IT.de Wavelog Offline Logger v0.26.0

## Deutsch

v0.26.0 bringt eine stark erweiterte **Statistik mit Karte**, das **Funkwetter** im Kopfbereich und behebt **doppelte QSOs beim WSJT-X/WS-Abgleich**.

### Highlights

- **Statistik mit Reitern:** Übersicht, **Reichweite** (ODX gesamt, je Band und Betriebsart, Entfernungsklassen, Durchschnitt/Median je Band), **DXCC & Diplome** (DXCC gearbeitet/bestätigt je Band als sortierbare Tabelle, Kontinente, CQ-/ITU-Zonen, Locator-Felder, US-Staaten, IOTA), **Zeit** (Monate, Wochentage, Uhrzeit × Band), **Signal** (Verteilung der dB-Rapporte). Unter **Bestätigt durch** wählst du, welche Dienste zählen (LoTW, QRZ, eQSL, ClubLog, DCL).
- **Karte:** alle Locator-Felder als **Weltkarte** oder **Großkreiskarte** ab deinem QTH mit Entfernungsringen; Farbe nach Band, bestätigte Felder ausgefüllt, Details beim Überfahren. Offline, Landumrisse aus Natural Earth.
- **Funkwetter (standardmäßig an):** kompakte Zeile oben mit SFI, K- und A-Index und einer Ampel je Bandgruppe für Tag oder Nacht an deinem QTH; alle Werte im Tooltip (Daten: N0NBH · hamqsl.com). Neu geloggte QSOs bekommen **SFI, A- und K-Index** automatisch eingetragen und so auch nach Wavelog übertragen. Abschaltbar unter **Einstellungen → Allgemein**.
- **WSJT-X/WS-Abgleich ohne Doppel-QSOs:** Hat WS ein QSO mehrfach geloggt (z. B. nach wiederholtem RR73), wird daraus kein zusätzliches QSO mehr – weder im Logbuch noch in Wavelog.
- **DXCC richtig gezählt:** Das Land kommt aus dem Rufzeichen (CTY.DAT), WAE-Gebiete wie Sizilien zählen zu ihrem DXCC.
- Windows **64 und 32 Bit**, macOS (Intel und Apple Silicon) und Linux (x64, arm64, Arch).

Dokumentation: [Deutsch](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.26.0/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.26.0/docs/en/USER_GUIDE.md)

---

## English

v0.26.0 brings much richer **statistics with a map**, **space weather** in the header and fixes **duplicate QSOs from the WSJT-X/WS sync**.

### Highlights

- **Statistics with tabs:** overview, **distance** (ODX overall, per band and mode group, distance classes, average/median per band), **DXCC & awards** (DXCC worked/confirmed per band as a sortable table, continents, CQ/ITU zones, grid squares, US states, IOTA), **time** (months, weekdays, time × band), **signal** (distribution of dB reports). Under **Confirmed by** you choose which services count (LoTW, QRZ, eQSL, ClubLog, DCL).
- **Map:** all grid squares on a **world map** or a **great-circle map** centred on your QTH with distance rings; colour by band, confirmed squares filled, details on hover. Offline, land outlines from Natural Earth.
- **Space weather (on by default):** a compact line at the top with SFI, K and A index and a traffic light per band group for day or night at your QTH; all values in the tooltip (data: N0NBH · hamqsl.com). Newly logged QSOs get **SFI, A and K index** filled in automatically and uploaded to Wavelog with them. Can be switched off under **Settings → General**.
- **WSJT-X/WS sync without duplicate QSOs:** if WS logged a QSO several times (e.g. after a repeated RR73), no extra QSO is created any more – neither in the logbook nor in Wavelog.
- **DXCC counted correctly:** the entity comes from the callsign (CTY.DAT); WAE areas such as Sicily count for their DXCC entity.
- Windows **64 and 32 bit**, macOS (Intel and Apple Silicon) and Linux (x64, arm64, Arch).

Dokumentation: [Deutsch](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.26.0/docs/USER_GUIDE.md) · [English](https://github.com/DA6IT/Wavelog-Offline-Logger/blob/v0.26.0/docs/en/USER_GUIDE.md)
