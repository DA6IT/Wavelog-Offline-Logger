# User guide — DA6IT QSODesk 1.0.1

[Deutsch](../USER_GUIDE.md) · **English**

This guide covers the complete application. Its screenshots are generated with isolated demo data and contain no private logs, tokens or credentials.

## 1. Language, theme and profiles

Open **Settings → General** to select **English** or **German**, Light or Dark theme, and QSO desktop notifications. The same page contains the pseudonymous usage-statistics control, the visible random installation ID and the deletion action for statistics stored for that ID.

![Usage-statistics settings](../screenshots/en/settings-usage-statistics.png)

On first start of v0.21.0, a dedicated notice is shown before any usage-statistics heartbeat is allowed. Closing the notice without choosing an option does not trigger a statistics transmission.

![First-start usage-statistics notice](../screenshots/en/usage-statistics-notice.png)

Save and restart the application after changing language or theme. These are app-wide preferences; station, Wavelog, CAT, cluster and UDP values remain profile-specific.

Use the profile selector in the header to switch operating contexts. The app stops the old UDP listener before switching and starts the new profile's listener when its autostart option is enabled. A profile can be created, renamed, duplicated or deleted locally. Local profile deletion never deletes Wavelog data.

## 2. Normal QSO logging

![Log QSO](../screenshots/en/qso-logging.png)

Enter callsign, frequency, band, mode, reports and any optional locator, name, QTH, xOTA references, comment and notes. **Save QSO** writes the contact to ADI immediately. The form is cleared after successful manual or external logging. The most recently saved QSO remains available as a separate DX-spot candidate.

The callsign field indicates worked status and shows recent matching contacts. If own and remote grid locators are known, the sidebar displays approximate distance and bearing. Wavelog or QRZ.com lookup can fill name, locator, QTH and photo; logging continues normally when lookup or internet is unavailable. **Open QRZ.com** opens the currently entered callsign in the default browser.

## 3. Fast Log / DXpedition

![Fast Log](../screenshots/en/fast-log.png)

Set fixed band, mode, frequency, reports and power once. Enter a callsign and press Enter for each contact. Every QSO is stored locally at once. The session counter and rate are local. Only the most recent QSO can be undone, and only while it is still exclusively local.

## 4. Contest logging

![Contest logging](../screenshots/en/contest-logging.png)

Create or select a contest preset, choose operator and start the session. Presets contain the ADIF contest name, time range, starting serial, exchange fields and defaults. Numeric Wavelog session IDs are assigned automatically during synchronization and are not entered as the ADIF contest name. **Sync with Wavelog** exchanges sessions and QSO assignments bidirectionally. Contest QSOs use the same ADI logbook and safety rules as normal QSOs.

### Cabrillo file for the contest organizer

![Export Cabrillo](../screenshots/en/cabrillo-export.png)

Most HF contests accept logs in **Cabrillo** format. Select the preset on the contest page and click **Export Cabrillo …**. QSODesk takes all QSOs of the latest event of this contest, fills in what it knows and shows the finished file as a preview.

1. Check contest name, callsign and period.
2. Enter your **DOK**. It is mandatory for German stations in DARC contests; use **NM** if you are not a DARC or VFDB member.
3. Choose entry, power, band and mode, and state whether you used a DX cluster.
4. Read the notes above the preview. Red ones must be solved before the file can be saved.
5. **Save file …**, upload it to the organizer and read the reply of the log robot.

QSODesk remembers DOK, name and club, and reads power, mode and operators from the log each time. With **Automatic**, German stations send the DOK in WAG and in the DARC Christmas, Easter and CW trainee contests, and number plus DOK in the DARC 10 m contest; other stations send a number. The DARC FT4 contest and WW Digi use the four character locator. All other contests follow the exchange fields of the preset; for CQ WW and IARU HF, enter your CQ or ITU zone as sent text.

Duplicates stay in the file, because organizers want them there. QSODesk does not calculate the score, does not store WAE QTCs and does not write the EDI format of VHF contests.

## 5. xOTA

![xOTA](../screenshots/en/xota.png)

xOTA combines POTA, SOTA, WWFF, IOTA and COTA/WCA references. GPS and Maidenhead conversion work without requiring Wavelog. Online services can complete place data and candidate references. Select multiple candidates with Ctrl/Shift, verify them and explicitly accept them.

POTA candidates use a locally cached official catalogue. Nearby markers up to 10 km and additional large-park candidates up to 25 km are shown. Catalogue coordinates are not proof that the station is inside the park; **Check POTA boundary** opens the selected reference on pota-map.info for manual verification.

## 6. Logbook and synchronization

![Logbook and sync](../screenshots/en/logbook-sync.png)

Important states are `LOCAL ONLY`, `WAVELOG ✓`, changed, conflict and sync error.

**Search callsign:** while you type, the search field above the table shows only QSOs whose callsign contains the text – `dl1` finds DL1AB and DL1XYZ/P, for example. Case does not matter; `*` stands for any number of characters, `?` for exactly one (`DL?AB`). The number of matches is shown next to the field. **Ctrl+F** jumps to the search field, **Esc** or **✕** clears it, **arrow down** moves into the results. Editing, deleting and sending QSLs work on the selected matches as usual; synchronization, statistics and the normal **Export ADIF** button always use the whole logbook.

**Filters:** below the search field the list can additionally be narrowed by **band**, **mode**, **period** (today, last 7/30 days, last 12 months or a year), **country** (DXCC entity of the callsign from CTY.DAT, otherwise the name stored in the QSO; "(no country)" for unknown ones), **QSL** status (confirmed by any service, not confirmed, LoTW/QRZ/eQSL/ClubLog/DCL confirmed, e-mail QSL sent/not sent) and **sync** status (local only, synchronized, open/conflict/error). All filters and the callsign search apply together; "N of M QSOs" is shown next to the search field. The lists only contain values present in the logbook. **Reset filters** shows everything again, **Export filtered** writes exactly the QSOs shown to an ADIF file. In narrow windows the filters use two lines.
 Deleted QSOs disappear from the list immediately while the logbook is saved in the background. Until that save has finished – usually less than a second even for large logbooks – further deleting, editing and switching profiles are briefly locked, and closing the app waits for it. Select a row to see the stored reason. A conflict is resolved only by explicitly choosing the local or Wavelog version. Missing external ADI data is never interpreted as an automatic remote-deletion request.

Online mode pushes only new, never-linked QSOs. Optional startup and shutdown delta syncs also upload only new local QSOs; they never download, edit, delete, reconcile integrity or resolve conflicts. Those complete reconciliation operations remain available through manual sync only. Automatic delta sync displays a blocking progress window and a final summary before the app becomes usable or closes. Cancelling a shutdown delta sync continues closing the app immediately. Existing automatic startup and shutdown settings are migrated safely to the matching delta-sync settings without overwriting an explicitly selected new option; a cancelled manual full sync retains its checkpoint and journal for resume.

The QRZ, LoTW, eQSL, ClubLog and DCL columns show status supplied by Wavelog when available. Since v0.19.0, confirmation requests are restricted to station locations belonging to the active logger profile. ClubLog upload state is also read from Wavelog ADIF, while received confirmations preferably come from the confirmation API.

ADIF import validates records, creates a ZIP backup, skips duplicates and verifies the merged log. Export writes the current profile log. Since 0.17.0 each profile uses one continuous ADI file; older daily files are backed up and safely merged.

### Online logbooks (LoTW, eQSL.cc, Club Log, QRZ.com, QRZCQ)

![Online logbooks under Interfaces](../screenshots/en/interfaces-online-logbooks.png)

**Interfaces → Online logbooks** connects the logger directly to your online logbooks, even without Wavelog. Every service is switched on separately per profile and is off by default.

| Service | Upload QSOs | Fetch confirmations | You need |
|---|---|---|---|
| LoTW | yes, through TQSL | yes | installed TQSL with certificate and station location; username and password for fetching |
| eQSL.cc | yes | yes, with cards | username and password, the QTH nickname if you have several profiles |
| Club Log | yes | yes, matches with the log of the other station | personal token |
| QRZ.com | yes | yes | API key of the logbook; a subscription according to QRZ.com |
| QRZCQ | experimental | no | API key |

- **Club Log token:** on clublog.org open **Settings → API**, enter a label, leave **Test mode** unticked and click **Create token**. The token is shown only once; copy it into the logger. Do not share it, everybody needs their own.
- **Start date:** "Upload QSOs from" is set to today at first. Clear the field for the whole log.
- **Manually:** **Logbook & Sync → Sync online logs** shows how many QSOs would be uploaded per service and asks first. "No" only fetches confirmations.
- **Automatically:** if enabled, new QSOs are uploaded every 15 minutes and confirmations fetched every 12 hours. If a service rejects the credentials, its automatic runs pause until you change them or a manual sync succeeds. For Club Log only a new token helps, because Club Log blocks repeated failed attempts.
- **Only your callsign:** QSOs with the station callsign of the profile are uploaded. Use a separate profile for e.g. DA6IT/P.
- **Not a full sync:** the logger changes and deletes nothing at the services. If you edit or delete a QSO that was already uploaded, do the same at the service.
- **Rejected QSOs:** select the QSO in the logbook; the reason is shown below the list. "Retry rejected QSOs" in the settings releases them. "Unclear" means the reply of the service was missing. For LoTW the next download settles it, which needs username and password there.
- **QRZCQ** only queues the log; whether every QSO arrived is visible only there.

**Together with Wavelog:** Wavelog uploads to LoTW, eQSL.cc, Club Log and QRZ.com itself. To avoid duplicates, the logger uploads nothing there while Wavelog is configured in the profile, nor later any QSO that was once linked to Wavelog. It still fetches confirmations. **Exception QRZCQ:** Wavelog does not support this service, so the logger uploads there even together with Wavelog. If you set up Wavelog afterwards, Wavelog also uploads QSOs the logger has already sent; the four services detect such duplicates.

**eQSL cards:** select a QSO under **Logbook & Sync**. If an eQSL was received, the card appears in the preview on the right. The table hides some columns when it needs the room; the preview shows their content. **Hide preview** switches it off. Small windows have no preview, there **eQSL card** opens the large view. Leaf through with ◀ ▶ or the arrow keys.

**QSL album:** this menu entry shows all received cards as a picture wall, newest first. Cards not loaded yet wait as envelopes; a click opens them. eQSL.cc allows at most six cards per minute and no download of whole inboxes, so the logger only loads cards you select. Each card is loaded once and stays available offline. Cards are not part of the backup; they can be loaded again.

![QSL album](../screenshots/en/qsl-album.png)

## 7. Statistics

![Statistics](../screenshots/en/statistics.png)

![Statistics with world map](../screenshots/en/statistics-map.png)

Statistics are calculated only from the local ADI log. Filter by period and operator; under **Confirmed by** choose which services count as a confirmation (LoTW, QRZ, eQSL, ClubLog, optionally DCL), saved per profile. Tabs: **Overview** (QSO count, entities, bands, modes, countries, callsigns, sync and QSL status), **Distance** (ODX overall/per band/per mode group, distance classes, average and median per band, longest QSOs), **DXCC & awards** (DXCC worked/confirmed per band as a sortable table, continents, CQ and ITU zones, grid squares, US states, IOTA, missing zones), **Time** (QSOs per month and year, by weekday, time (UTC) × band), **Signal** (distribution of sent and received dB reports of digital modes, average per band) and **Map** (all grid squares on a world map or a great-circle map centred on your QTH with distance rings; colour = band, filled = confirmed; hover for details). The DXCC entity is derived from the callsign (CTY.DAT) so different spellings in imported QSOs do not split one entity.

## 8. CAT / Rotor / Hamlib

![CAT Setup](../screenshots/en/cat-setup.png)

Select the radio model, interface or network target, serial parameters and polling interval. Save, then start CAT or test the connection. CAT deliberately starts manually after every app launch. Frequency and safe mode information feed normal, Fast and contest logging. TUNE/ATU asks for confirmation, turns red while active and never enables PTT by itself.


### Rotor control

The **Rotor control** area in CAT Setup uses Hamlib `rotctld` independently from radio CAT. Choose the Hamlib rotor model, interface/COM port, baud rate, local `rotctld` port and polling interval. The app-managed daemon listens on `127.0.0.1` only.

**Hamlib Dummy [ID 1]** provides hardware-free testing and simulates movement so live position, target, compass and STOP can be verified.

When both station grids are known, the QSO form uses the calculated bearing as the target. **Turn rotor** starts movement only after an explicit click; **STOP** halts it. Callsign lookup and bearing calculation never move hardware automatically. On Az/El rotors the last known elevation is preserved.

Profile changes, Hamlib replacement and application shutdown stop the app-managed rotor runtime.

### Wavelog radio connection (replaces WaveLogGate)

Under **CAT → Wavelog radio connection** the Logger takes over WaveLogGate's tasks. **Close WaveLogGate first**, because both use the same ports.

- **Send frequency and mode to Wavelog:** after every change the Logger reports frequency, mode and – if entered in the QSO form – TX power to Wavelog. The radio appears in Wavelog's radio selection under the configured name (default “QSODesk”). The API v2 token needs the **radio:write** permission (for example create it with Wavelog's “WaveLogGate” preset).
- **Accept QSY from Wavelog:** a click on a DX spot or the bandmap in Wavelog tunes the radio via CAT (port 54321). Optionally the mode reported by Wavelog is set as well (e.g. LSB/USB, CW, RTTY, data).
- **Live connection (WebSocket):** select **“Live - WebSocket”** as radio in Wavelog to see frequency and mode without delay (port 54322).
- **Rotor follows Wavelog's bearing:** a callsign lookup or satellite tracking in Wavelog turns the rotor to the reported direction. Requires a connected rotor and the live connection.

Both local services listen on `127.0.0.1` only and accept requests only from the Wavelog address configured in the settings. If Wavelog is also opened under another address (e.g. a LAN IP), add it under **Additional Wavelog addresses**. Chrome and Edge may ask once whether the site may access devices on the local network – please allow it. Safari blocks unencrypted connections from HTTPS pages to `127.0.0.1`; QSY and the live WebSocket therefore do not work there yet, sending to Wavelog does.

QSOs from WSJT-X and other programs are still received by **UDP logging** and uploaded to Wavelog in online mode.

### Updating Hamlib

On Windows, **Check for update** in CAT Setup performs an on-demand check. The app accepts stable Hamlib releases only, downloads the official Windows x64 archive from the Hamlib GitHub release, verifies GitHub's published SHA-256 digest and runs `rigctld --version` before activating it. Any active CAT and rotor connections are stopped first.

The previous runtime is retained. Use **Restore previous version** to swap back if a radio works less reliably with the update. Profiles, CAT settings and QSOs are never changed by this operation.

On Linux and macOS, Hamlib remains part of the platform-specific application package because it must be built and, where applicable, signed for that platform and architecture. It is therefore updated with the regular app package.

### FLRig over the network

![FLRig address and automatic discovery](../screenshots/en/cat-flrig.png)

Select **FLRig** as the radio. The serial interface field changes to **FLRig address (IP/hostname:port)**. The default is `127.0.0.1:12345` when FLRig runs on the same computer.

- The endpoint always remains directly editable.
- **Find FLRig** checks the local computer first, followed by a bounded search of private local IPv4 networks on the FLRig default port and any port already entered manually.
- A candidate is accepted only when the FLRig XML-RPC service answers; an open TCP port alone is not enough.
- Save the CAT settings after selecting a result, or test the connection directly.

Discovery runs only when **Find FLRig** is clicked. Manual configuration remains available when nothing is found. Enter the endpoint directly when a firewall, another subnet, IPv6 or a custom network setup prevents discovery. FLRig must expose its XML-RPC service on the intended network interface.

## 9. DX Cluster

![DX Cluster](../screenshots/en/dx-cluster.png)

### Live DXpeditions

The **Live DXpeditions** page lists only DXpeditions spotted within the **last 30 minutes**, one line per active band and mode with frequency, age of the spot, country, heading and distance from your locator (from the DXpedition grid, otherwise approximately from the CTY.DAT centre of the entity) and end date. Sources: the DA6IT.de DXpedition calendar and its spot summary, plus spots of your own DX Cluster connection. Data is fetched only while the page is open (spots every minute, calendar every three hours; automatic refresh can be switched off). **Status** compares with your local logbook per band and mode: **New DXCC!** (red), **New band/mode** (orange, entity missing on this band/mode), **DXCC ✓, new call** (blue) and **✓ worked** (green). **Worked** lists every band/mode already logged with the DXpedition; **Only not yet worked** hides green lines. The newest spot is on top by default; click a column heading to sort by it (click again to reverse). Double-click or Enter tunes the radio, **Use for QSO** fills the form, **Open QRZ.com** opens the callsign page.

Connect manually to receive live spots. Filter by band, mode, time and spotter region; sort by headings. The spots are a table with fixed columns (UTC, DX call, DX country, Worked, MHz, band, mode, spotter, spotter country, comment); new spots are inserted without moving the selection or scroll position. New spots (< 2 min) are light blue, worked ones green, and the **Worked** column shows "✓ Call" or "✓ Country". Worked markers compare band and mode. Double-click or Enter tunes the radio without changing page; **Use for QSO** fills the log form and **Open QRZ.com** opens the selected spot callsign in the browser. Public spotting uses a separate profile-specific DXSpider connection.

### DX alert

![Set up the DX alert](../screenshots/en/settings-dx-alarm.png)

The **DX alert** shows a desktop notification when a spot brings something new for the logbook of the active profile. It is **off** by default; switch it on under **Settings → DX alert** or with the **DX alert** switch below the spot table (DX Cluster) or below the Live DXpeditions table. Settings are per profile and apply immediately. Triggers: **New DXCC** (on; entity never worked), **New band** (on; entity worked, but not on this band) and **New mode** (off; entity worked on this band, but not in this mode – SSB/USB/LSB count as one mode, FT8 and FT4 separately). The entity comes from the callsign via CTY.DAT, as in the **Worked** column (also for `EA8/DL1ABC`). Sources are your own DX Cluster spots as they arrive (no extra network) and Live DXpeditions: while the alert is on, the DA6IT.de spot summary is fetched in the background every 5 minutes, even when the page is closed. Both sources, the bands (160 m – 6 m) and the mode groups (CW, SSB, FT8/FT4, other digital) can be switched individually. The same call on the same band and mode alerts at most every 30 minutes; cluster spots older than 10 minutes, your own callsign and spots while the logbook is still loading are ignored. Offline, with a disconnected cluster or when DA6IT.de does not answer there is no error message – just no alerts; the status line of the DX alert card shows the last check and the last alert.

### Space weather (HamQSL)

A compact line below the profile selector (top right, on every page) shows the current space weather: **SFI · K · A** (K from 4 amber, from 5 red) and one traffic-light dot per HamQSL band group **80-40, 30-20, 17-15 and 12-10** (green = good, amber = fair, red = poor, grey = unknown). Day or night values are chosen by the sun position at the profile locator (day down to 6° below the horizon); without a locator 06–18 UTC counts as day. In narrow windows the band labels go first, then the dots. The tooltip lists every value (SFI, sunspots, A and K index, X-ray, solar wind, geomagnetic field, noise, aurora, band conditions for day and night, the HamQSL time in GMT, the age of the last download) and the credit "Data: N0NBH · hamqsl.com"; right-click to **refresh now**, **hide** it or open the settings.

Space weather is **on by default** and loads the public feed from `hamqsl.com` at most **once per hour**. Switch it off under **Settings → General → Show space weather** – then there is no download and no timer. Offline there is no message: the line keeps the last values (grey when older than 3 hours) and the tooltip says "last updated … ago · offline".

**Add SFI, A and K index to new QSOs** (on by default, only while space weather is on) writes the ADIF fields `SFI`, `A_INDEX` and `K_INDEX` when a QSO is saved from the QSO form, Fast Log, Contest Logging or UDP (WSJT-X/WS) – only with fresh data (at most 3 hours old) and a QSO time within 3 hours of now. Existing values are never overwritten; ADIF import, Wavelog synchronization and the WSJT-X/WS file sync add nothing. The values stay in the ADI file and exports and are sent to Wavelog when a new QSO is uploaded (later edits do not change them in Wavelog).

## 10. UDP / WSJT-X

![UDP Logging](../screenshots/en/udp-logging.png)

The receiver supports native WSJT-X status/logged-QSO packets and complete ADIF records ending in `<EOR>`. The primary WSJT-X UDP server is required for live callsign, locator, frequency, mode and report preview. The secondary ADIF broadcast carries completed contacts only. Configure the same free address/port on both sides; normally use `127.0.0.1`.

External QSOs are saved locally first, deduplicated and optionally enriched from the selected callbook source. Existing received values are never overwritten. Autostart is profile-specific and applies at app startup and profile changes.

### WSJT-X file synchronization

![WSJT-X / WS sync](../screenshots/en/interfaces-wsjtx.png)

The dedicated **WSJT-X / WS Sync** settings tab links the active Logger profile to one log file of WSJT-X or **WS** (WS – Digital Mode Suite, formerly WSJT-X Improved). It supports `%LOCALAPPDATA%\WS\wsjtx_log.adi` and `%LOCALAPPDATA%\WS - <rig-name>\wsjtx_log.adi`, the WSJT-X folders `%LOCALAPPDATA%\WSJT-X[ - <rig-name>]\wsjtx_log.adi`, a log file chosen in WS/WSJT-X itself (read-only from `WS.ini` / `WS - <rig-name>.ini`, together with your callsign for display), and a manually selected path. WS profiles are listed first; WS copies the WSJT-X log once and then only writes to its own folder, so the tab warns when an old WSJT-X folder with a WS counterpart is still selected.

Synchronize at any time with **Synchronize with WSJT-X / WS now** in the tab or **Sync WSJT-X / WS** on **Logbook & Sync**. With Wavelog configured and reachable this runs the full three-way sync, otherwise only the local file merge. The time and result of the last sync are shown below the button. Startup, shutdown and manual full sync triggers can additionally be enabled per Logger profile.

QSODesk remains the local merge hub. Missing QSOs are added between QSODesk and WSJT-X; with Wavelog configured, the normal full synchronization can combine this into a controlled three-way workflow. A missing record is never treated as an automatic deletion request.

Before `wsjtx_log.adi` is changed, the logger creates a timestamped backup. Duplicate matching uses callsign, band, mode and a small time tolerance. A clearly foreign `STATION_CALLSIGN` is not imported into the active Logger profile. When the WSJT-X record has no station callsign, the active Logger identity and available station defaults can be filled in.

File synchronization and **UDP Logging** are complementary: UDP provides live status and `QSO Logged` events while WSJT-X is running, while file synchronization reconciles the persistent WSJT-X log.
## 11. Settings and online services

**Settings → Station & log files** stores operator/station identity, local defaults and the local log path. Since v1.0.0 all connections have their own menu entry **Interfaces**; saved values are kept when updating. **Wavelog** there holds the API URL/token, the selected Wavelog station profile and the automatic sync options. **Callbook** chooses Wavelog or direct QRZ.com and automatic lookup. QRZ direct lookup works independently from Wavelog but may require a QRZ XML subscription. Personal eQSL credentials are entered under **Online logbooks**; independently, the QSL Card Manager downloads the eQSL member list without those credentials for local recommendations. **DX spotter & xOTA** contains the DX spotting connection and the xOTA source URLs. **More** leads to UDP Logging, CAT Setup and DX Cluster.

## 12. Backup and restore

**Settings → General → Data & backup** creates a ZIP containing all profiles, app preferences, metadata and ADI logs, including external log directories. Treat it like a credential because stored tokens may be included. Restore validates format, paths and limits, creates a safety backup first, restores into safe profile directories and then closes the app for a clean restart.

## 13. Updates and What's new

The app checks GitHub Releases silently. After confirmation it downloads only the matching HTTPS package and validates its SHA-256 checksum. On Windows the bootstrapper records the exact path and filename of the EXE actually launched. After clean shutdown a helper replaces precisely that file and restarts it at the same location under the same custom name; the download and rollback copy are kept in the protected update directory. macOS/Linux packages are downloaded for normal system installation. A one-time **What's new?** page appears on first start of each release and remains available under Settings.

## 14. Privacy and troubleshooting

Core logging, profiles, ADI, statistics and CTY.DAT work offline. Network can be used by configured Wavelog, QRZ, the DA6IT.de QSL Card Manager, the locally evaluated eQSL member-list download, xOTA, DX Cluster/spotting, the Live DXpeditions page (DA6IT.de calendar and spot summary, only while the page is open, or every 5 minutes in the background while the optional DX alert is on), space weather (on by default, at most hourly a plain request for the public HamQSL feed from `hamqsl.com`, no callsign or QSO data; switch off under Settings → General), release checks, initial Windows runtime setup and the pseudonymous usage statistics enabled after the first-start notice. The usage heartbeat contains only the random installation ID, application version and operating-system family; it can be disabled and deleted from Settings. See [Troubleshooting](TROUBLESHOOTING.md), [Privacy](../../PRIVACY.md) and [Security](../../SECURITY.md).

## DA6IT.de QSL Card Manager

![QSL Card Manager](../screenshots/en/qsl-card-manager.png)


Store the Connection Key under **Interfaces → QSL Card Manager**. In **QSL Card Manager**, synchronize QSOs, load motifs and select one per station profile. **Preview** renders the card locally.

In **Logbook & Sync**, **Send QSL Email** sends one selected QSO directly. Multiple QSOs selected with Ctrl/Shift are handed to the DA6IT.de server-side mail queue.

The **Email QSL** column shows `✅` when the server records the mail as sent. This does not confirm delivery or reading.

### QSL recommendations

![QSL recommendations](../screenshots/en/qsl-recommendations.png)


The QSL Card Manager downloads the eQSL member list locally and shows email-QSL recommendations only for QSOs with a usable email recipient. An eQSL entry with a log upload within the last six months is treated as active and is not recommended. Missing entries or older activity can make a QSO eligible. Already sent and queued/pending QSL emails are hidden from the recommendation list.

Recommendations never send mail automatically. **Send QSL by email** starts the existing DA6IT.de delivery path with the server-side QRZ recipient check.

### Private control copy

Under **Interfaces → QSL Card Manager**, **Send a control copy to me** can optionally be enabled with an email address. The server adds the same QSL card privately by BCC; the other station cannot see the control-copy address.

The already verified QSL account email can be used immediately. A different address requires approval through a message sent to the QSL account email before the new control-copy address becomes active.

### Automatic QSL synchronization

After the one-time setup, the logger uses the local QSL cache immediately and synchronizes new QSOs, QSL status and motifs automatically in the background. Changing profiles also refreshes the matching motif/layout. Offline logging remains independent of this.

Under **Interfaces → QSL Card Manager**, an optional private **control copy** can be enabled and sent to a verified personal email address. The remote station never sees this control address.

Automatic background synchronization never sends QSL mail on its own. Sending still requires an explicit user action.

### QSL Card Manager – workflow

After the QSL connection key has been configured once, the QSL integration works automatically during normal operation. Existing local QSL data and motifs are used immediately from the cache, followed by background updates of new QSO mappings, status and motifs.

A newly logged QSO is automatically added to the QSL system and receives its `qsoUid`. If a QSL is sent immediately and the mapping is still missing, the Logger synchronizes exactly that QSO automatically before sending.

Changing the active profile automatically refreshes the matching QSL motif and personal field positions. Manual QSL synchronization remains available as a force refresh.

An optional private control copy can be enabled under **Interfaces → QSL Card Manager**. The configured verified personal email address is not visible to the remote station.

Automatic background synchronization never sends QSL email. Every QSL email still requires an explicit user action.
