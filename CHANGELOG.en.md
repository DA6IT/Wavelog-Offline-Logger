# Changelog

[Deutsch](CHANGELOG.md) · **English**

## 1.0.1 — 2026-12-26

### Fixed

- **Windows:** version 1.0.0 did not start because `cabrillo.py` was missing in the EXE. QSOs, profiles and settings were not affected. The finished EXE is now started automatically before every release.
- Links and the update check use the new repository address `DA6IT/QSODesk`.

## 1.0.0 — 2026-12-26

### Added

- **Cabrillo export for contests:** “Export Cabrillo …” on the contest page. Cabrillo 3.0 with preview, categories, DOK (`SPECIFIC`) for DARC contests and the matching exchange for WAG, DARC 10 m, Christmas, Easter, CW trainee and FT4 contests as well as WW Digi. Missing details, placeholders, duplicates and omitted QSOs are shown. No score calculation, no QTCs, no EDI.
- **Online logbooks without Wavelog:** the logger uploads QSOs directly to **LoTW** (through the installed TQSL), **eQSL.cc**, **Club Log**, **QRZ.com** and, experimentally, **QRZCQ**, and fetches confirmations from LoTW, eQSL.cc, Club Log and QRZ.com. Club Log uses the personal token of its new REST API. Interfaces → Online logbooks, per profile, off by default; manually with a confirmation prompt via "Sync online logs" or automatically (upload every 15 minutes, confirmations every 12 hours). Only callsign, time, band/frequency, mode, report, locator, operator and, depending on the service, power are sent; comments, notes, name and QTH are not. Not a full sync: nothing is changed or deleted at the services.
- **Protection against duplicate uploads:** while Wavelog is configured in the profile, the logger uploads nothing to LoTW, eQSL.cc, Club Log and QRZ.com and only fetches confirmations there; to QRZCQ, which Wavelog does not support, it uploads even together with Wavelog. The same applies to QSOs that were linked to Wavelog earlier and to QSOs already marked as sent in ADIF. A transfer with an unknown outcome is only repeated at services that detect duplicates themselves.
- **eQSL cards in the logbook:** select a QSO and the received card appears in the preview next to the table, together with all QSO details. View it large, leaf through with the arrow keys, save it; opened cards stay available offline.
- **QSL album:** all received eQSL cards as a picture wall with search. Cards not loaded yet wait as envelopes and open with a click; eQSL.cc does not allow mass downloads.

### Fixed

- **Contest logging:** The report defaults to 599 in CW and RTTY; it used to be empty after the first QSO. Foreign stations can be logged without DOK in the DARC 10 m contest.
- English interface: about 40 texts that were still German are now translated, for example "Import ADIF", "Send QSL e-mail" and the help for UDP and the QSL Card Manager.
- **Linux packages:** logo and images were not shown because an image module was missing from the package.
- **Statistics:** no more background errors when wrapping tile texts on Linux.

### Changed

- **New name: DA6IT QSODesk**, formerly "DA6IT.de Wavelog Offline Logger". Data folder, profiles, settings and updates stay the same. On Linux the package is still called `wavelog-offline-logger`. On macOS the app is now **DA6IT QSODesk.app**; delete the old app afterwards.
- Confirmations from the direct connections count in the logbook, filters and statistics like those from Wavelog.
- **New menu entry "Interfaces":** Wavelog, online logbooks, callbook, QSL Card Manager, WSJT-X/WS sync, DX spotter and xOTA sources are configured there. "Settings" keeps General, Station & log files and DX alert. All saved values are kept.

## 0.26.0 — 2026-12-25

### Added

- **Statistics with tabs:** Overview, Distance, DXCC & awards, Time, Signal and Map. **Distance:** distance from your own and the other station's locator (at least 4 characters), ODX overall, per band and per mode group, distance classes, average/median per band, longest QSOs. **DXCC & awards:** DXCC worked/confirmed per band as a sortable table, continents, CQ and ITU zones, grid squares, US states, IOTA, missing CQ zones. **Time:** QSOs per month/year, weekday and time (UTC) × band. **Signal:** distribution of dB reports of digital modes, sent and received, per band. **Map:** all grid squares on a world map or a great-circle map centred on your QTH (distance rings), coloured by band, confirmed squares filled, details on hover; land outlines from Natural Earth (public domain), offline. **Confirmed by:** choose which services count as a confirmation (LoTW, QRZ, eQSL, ClubLog on by default, DCL optional), saved per profile. Calculated in the background; only the visible tab is drawn.
- **Space weather (on by default):** a compact line at the top of every page with SFI, K and A index (K amber from 4, red from 5) and a traffic light each for 80–40, 30–20, 17–15 and 12–10 m – day or night from the sun position at your own locator. The tooltip shows all values (sunspots, X-ray, solar wind, geomagnetic field, noise, band conditions day and night, timestamp, source N0NBH · hamqsl.com); right-click refreshes or hides it. Data from HamQSL, at most hourly, last result cached; silent when offline. Can be switched off under Settings → General.
- **SFI, A and K index in new QSOs (on by default):** QSOs logged live (QSO form, Fast Log, contest, UDP from WSJT-X/WS) get the current space-weather values if they are at most 3 hours old; existing values are never overwritten, imports and syncs are never filled. They are sent when uploading to Wavelog (Wavelog stores them on create; the Wavelog API does not transfer later local edits of these fields).

### Fixed

- **WSJT-X/WS sync no longer creates duplicate QSOs:** WS/WSJT-X sometimes logs one QSO several times (repeated final exchange, "Log QSO" confirmed again) with times a few minutes apart. So far the sync only treated entries within 90 seconds as the same QSO; when the existing QSO (e.g. from Wavelog) was further away, the repeat was imported as a new QSO and uploaded to Wavelog. Now, for FT8/FT4 and similar modes, entries with the same station and band that follow each other directly in the WS log (start at most 90 seconds after the previous entry ended) count as one QSO – even if the reports differ slightly, as is usual for WS repeats. In addition, an entry counts as already present when the logbook (or, in the other direction, the WS file) holds the same QSO with identical reports (sent and received, "-3" = "-03") within 10 minutes. A second QSO with the same station that starts more than 90 seconds after the first one ended and has different reports stays a QSO of its own. ADIF file import and UDP logging check duplicates as before.

### Changed

- **Statistics overview:** the DXCC count and "Top countries / DXCC" now derive the entity from the callsign (CTY.DAT). Different spellings in imported QSOs no longer count as several entities; the number may differ from 0.25.
- The sync result message (German only) now says "QSL-Status geprüft N" instead of "QSL-Status N": the number counts the linked QSOs whose QSL status is queried on every sync, not changes to transfer.

## 0.25.0 — 2026-12-15

### Added

- **DX alert (off by default):** desktop notification for a new DXCC, a new band or optionally a new mode – from your own DX Cluster spots and Live DXpeditions. Worked status from the local logbook via CTY.DAT, band (160–6 m) and mode filters, at most one alert per call/band/mode in 30 minutes; bursts are bundled (at most two alerts plus "N more"), FT8/FT4 spots without a comment are recognised by their frequency window; no error messages when offline, a quiet hint when the PC clock is far off. Switch under Settings → DX alert and directly on the DX Cluster and Live DXpeditions pages; while it is on, the logger fetches the DA6IT.de DXpedition spots every 5 minutes in the background. The Live DXpeditions page now says "New DXCC" instead of "New country".
- **Only one logger at a time:** the logger now runs only once per user: a second start opens no second window and does not touch the logbook or database; it brings the running window to the front (restoring it if minimised). A lock left behind by a crash never blocks the start. Pinning the window to the Windows taskbar now relaunches the logger EXE instead of pythonw.exe.
- **Busy ports at startup:** if e.g. port 2237 (UDP logging) or a Wavelog connection port (QSY 54321 / WebSocket 54322) is taken – usually by a second logger, JTAlert/GridTracker or WaveLogGate – a notice at the top names port, function and likely cause once, with "Try again". Ports reserved by Windows (e.g. by Hyper-V/WSL) are named as such, asking for a different port. CAT and rotor now report a busy local rigctld/rotctld port right away instead of accidentally connecting to another program.

### Fixed

- **Wavelog 3.2.6:** after the server update QSOs are no longer treated as "changed in Wavelog" en masse; pending local edits are uploaded instead of becoming conflicts.
- **Wavelog 3.2.6:** an edit in Wavelog no longer clears the local operator, contest ID or TX power (except a TX power deliberately cleared in Wavelog after the update); the QSO end is stored correctly as QSO_DATE_OFF/TIME_OFF.
- **Wavelog 3.2.6:** TX power, operator and contest ID added or changed in Wavelog are pulled, including QSOs downloaded under 3.2.5. A power change made in Wavelog is no longer overwritten by the next local edit; a power cleared in Wavelog is cleared locally too (also with "take Wavelog's version" in a conflict); if a local power differs at the first sync after the update, you decide in a conflict.
- **Wavelog 3.2.6:** if the TX power differs between the logger and Wavelog (e.g. QSOs linked to an existing Wavelog QSO by older logger versions, where Wavelog holds the station location's default power), neither side is overwritten silently after the update; the QSO shows up as a conflict for you to decide. The one-time adoption of the new Wavelog fields is much faster on large logbooks and is counted separately in the sync result instead of as "updated from Wavelog". Switching back to a Wavelog version before 3.2.6 causes no mass updates or permanent conflicts.
- **Station location on edits:** local edits send the station location ID only for a real location change; Wavelog 3.2.6 would otherwise overwrite the QSO's own locator and POTA/SOTA/WWFF references with the location's current values.
- **Stricter checks in Wavelog 3.2.6:** invalid locator, propagation mode (PROP_MODE) and satellite mode (SAT_MODE) values are not sent to Wavelog, so uploads and edits are not rejected; they are kept locally.

### Changed

- **Own notifications on Windows:** "New QSO logged" now appears as a Windows notification with the name and logo of the DA6IT.de Wavelog Offline Logger instead of "Python". At startup the logger registers its own app identity (AppUserModelID `DA6IT.WavelogOfflineLogger`) for the current user (no admin rights). If the notification cannot be shown, the balloon appears as before, now with the DA6IT icon. During fast logging notifications are shown one after another instead of all at once.

## 0.24.0 — 2026-11-21

### Added

- **WS (formerly WSJT-X Improved) in the file sync:** the tab is now called **WSJT-X / WS Sync** and automatically finds `%LOCALAPPDATA%\WS` and `WS - <rig-name>` (e.g. `WS - DA6IT`), listed before the WSJT-X folders. A log file path chosen in WS/WSJT-X itself and your callsign are read (read-only) from `WS.ini` / `WS - <rig-name>.ini`. A hint appears when an old WSJT-X folder with a WS counterpart is still selected.
- **Visible WSJT-X/WS sync button:** **Sync WSJT-X / WS** on **Logbook & Sync** and **Synchronize with WSJT-X / WS now** at the top of the settings tab (previously only at the bottom right). Time, file and result of the last sync (including failures) are shown below it; the result message names the synchronized file.
- **New Live DXpeditions page:** shows only DXpeditions spotted within the last 30 minutes (DA6IT.de DXpedition calendar and spot summary plus your own DX Cluster connection), per band and mode with frequency, spot age, country, heading/distance from your locator and end date. Status per band and mode from the local log: new country, new band/mode, country worked/new call, worked. Sortable by every column, newest spot first by default. Double-click tunes the radio. Data is fetched only while the page is open and can be switched off.
- **DX Cluster worked markers:** a QSO's country is now determined via CTY.DAT first, so imported QSOs with another spelling (e.g. "FEDERAL REPUBLIC OF GERMANY") count as a worked country again.
- **Calm DX spot list:** "Received DX spots" is now a table with fixed columns and a new "Worked" column (long country names used to push the following columns). New spots are inserted without jumping, selection and scroll position are kept, and Enter tunes the radio.
- **Logbook filters:** band, mode, period, country (DXCC), QSL status and sync status, combinable with the callsign search; "N of M QSOs", **Reset filters** and **Export filtered** (ADIF with only the QSOs shown).
- **Fewer backup copies from the WSJT-X/WS sync:** of the `wsjtx_log.adi.backup-<time>` copies the newest 10 and one per day of the last week are kept; older ones are removed only after a verified write. Other files in the folder are never touched.
- **Callsign search in the logbook:** a search field above the logbook table filters by callsign while typing (substring, case-insensitive, wildcards `*` and `?`). The number of matches is shown; Ctrl+F jumps to the search field, Esc clears it, arrow down moves into the results. Works on large logbooks without reloading data.

## 0.23.0 — 2026-11-08

### Added

- **Wavelog radio connection (replaces WaveLogGate):** frequency/mode are sent to the Wavelog API v2 (`radio`), QSY requests from Wavelog (`http://127.0.0.1:54321/{Hz}/{mode}`) tune the radio, a local WebSocket (`ws://127.0.0.1:54322`) provides live status for “Live - WebSocket” in Wavelog, and the rotor can follow `lookup_result`/`satellite_position` from Wavelog. Both local services listen on `127.0.0.1` only and accept browser requests only from the configured Wavelog address.

### Fixed

- ADIF fields without their own input field (e.g. `DARC_DOK`, `IOTA`, `SAT_NAME`, `SIG`, `QSL_VIA`, QSL status) were lost for **all** QSOs whenever the log file was rewritten (edit, delete, import, migration, sync); they are now preserved completely
- complete synchronization replaced local QSOs with Wavelog's shortened representation (TX power, QSO end, MY_* data were lost); Wavelog data is now merged, and the first sync restores lost DOK/IOTA/SAT data from Wavelog
- uploads and edits now also transfer propagation mode, satellite, DOK, IOTA, SIG, state/county, QSL via and QSO end
- a QSO missing from the Wavelog list is deleted locally only after a single 404 confirmation; with unusually many missing QSOs deletions are withheld until confirmed
- QSOs around 00:00 UTC are linked across the date boundary
- when an existing local QSO is linked to Wavelog for the first time, the local data is kept (Wavelog only fills empty fields) and sent to Wavelog right away
- a QSO's own data (MY_GRIDSQUARE, MY_CITY, MY_POTA/SOTA/WWFF) is no longer replaced by the current values of the Wavelog station profile
- fields cleared locally (comment, name, QTH, notes, locator, reports, references) are cleared in Wavelog as well; an edit no longer resets Wavelog's end time to the start time
- MODE/SUBMODE pairs such as MFSK/Q65, PSK/PSK63 or CW/PCW stay valid when the log is rewritten; ADIF field names containing `-` or `.` are preserved
- after the update, synchronized QSOs are no longer wrongly shown as “modified”
- club member tokens: QSOs without a recorded operator are not removed as “deleted in Wavelog”; only a genuine Wavelog 404 counts as deletion confirmation
- the API token is not forwarded as `X-API-Key` on redirects to another server
- “HTTP 401 Missing API token” with web servers that drop the `Authorization` header (issue #35): the token is also sent as `X-API-Key`

### Changed

- own ADIF files declare ADIF 3.1.8
- sync hash schema v3; sync baselines of older versions are adopted without mass conflicts
- Wavelog's ADIF export is downloaded by `since_id` instead of page numbers; export and confirmation downloads have a page limit and detect endless loops
- CI runs all tests (`unittest discover`)

## 0.22.0 — 2026-10-25

### Changed

- large logbooks are read much faster; the logbook view, single-QSO lookups, editing and deleting stay responsive even with many thousands of QSOs
- complete Wavelog synchronization processes new, changed, deleted and restored QSOs in batches and is therefore considerably faster for large logbooks, especially when an existing Wavelog logbook is downloaded for the first time
- complete synchronization downloads the QSO list and ADIF export for QSL status only once when no QSOs were uploaded or changed in the same run
- local synchronization information is reconciled in a single step when the logbook is loaded
- DX Cluster: faster country lookup and coalesced spot-list updates for busy clusters; worked-before evaluation runs in the background
- WSJT-X synchronization imports new QSOs in one batch
- startup: with large logbooks the window appears much sooner; the logbook is read in the background afterwards
- logbook view: after saving, editing or deleting, only the affected rows are updated instead of the whole list; deleted QSOs disappear immediately while the logbook file is written in the background
- resizing the window, opening statistics and background refreshes cause noticeably less stutter

### Reliability

- fully rewritten logbook files are flushed to disk before they replace the previous file
- an interrupted complete synchronization (e.g. power loss) is finished cleanly on the next start without duplicate uploads or unnecessary conflicts

### Security

- bundled libraries updated: Pillow 13.0.0 and certifi 2026.10.19

## 0.21.1 — 2026-09-18

### Changed

- automatic Wavelog synchronization at application startup and shutdown now uses a fast delta upload of new local QSOs instead of a full reconciliation
- the complete synchronization, including integrity reconciliation, remains an explicit manual action
- legacy automatic start/shutdown settings are migrated safely to their corresponding delta-sync settings without overwriting an explicitly selected new setting
- automatic delta synchronization provides progress, cancellation and a final result; a cancelled full synchronization retains its persisted checkpoint and journal for resume

### Reliability

- synchronization snapshots preserve local changes and conflict handling while the QSL status pipeline remains independent of QSO synchronization

## 0.21.0 — 2026-09-11

### Added

- direct **Open QRZ.com** action for the selected DX Cluster spot
- direct QRZ.com action for the currently entered callsign on the **Log QSO** page
- local QSL recommendations based on the eQSL member list
- a six-month eQSL activity rule so missing callsigns and accounts without recent log uploads can become email-QSL candidates
- pseudonymous usage statistics using a random installation ID, application version and operating-system family
- visible installation ID in Settings plus actions to copy the ID and delete the associated statistics

### Changed

- the QSL Card Manager is substantially more compact so the recommendation list receives much more space
- the eQSL member list is cached locally and refreshed in the background after the cache interval
- already sent and queued/pending QSL emails are excluded from recommendations
- the stable usage-statistics installation identifier is correctly described as pseudonymous rather than anonymous
- README, user-guide, architecture and privacy documentation now reflect the new functionality

### Privacy / Safety

- usage statistics do not send callsigns, QSOs, locators, email addresses, Wavelog URLs, credentials, profile names or detailed feature usage
- no statistics heartbeat is sent before the first-start notice has been acknowledged; the feature can be disabled later
- DA6IT.de stores only the SHA-256 hash of the random installation ID in the statistics tables; normal web-server/security logs may independently process connection metadata
- eQSL matching is performed locally and does not upload the local QSO or callsign list to eQSL
- QSL recommendations never trigger delivery automatically; every QSL email remains an explicit user action

### Security / Reliability

- the eQSL download is size-bounded and restricted to the intended HTTPS host
- a new eQSL cache is activated only after parsing and plausibility validation succeed
- eQSL refresh failures do not overwrite an already usable cache
- the new eQSL and usage-statistics tests also run in GitHub CI

## 0.20.2 — 2026-09-11

### Added

- profile-specific configurable delay for automatic Wavelog uploads with choices from 1 to 60 minutes; the default is 5 minutes
- multi-selection for QSO deletion with a combined safety prompt and a visible count of QSOs already linked to Wavelog
- shared duplicate matching for WSJT-X synchronization, ADIF import and UDP logging

### Changed

- automatic synchronization now uses batch semantics: the first new QSO starts the timer and later QSOs do not keep postponing the upload
- batch deletion reads and rewrites the local ADIF log only once, keeping deletion fast even for large logbooks
- after deletion, the view stays near the next useful QSO instead of jumping to the top of the log
- FT8/FT4 and other WSJT-family modes use tolerant matching for near-identical repeated contacts while other modes retain strict matching
- duplicates that already exist inside the same imported WSJT-X ADIF file are detected during that import

### Safety / Sync

- remote deletion remains exclusive to a full synchronization; the normal delayed automatic push never deletes QSOs from Wavelog
- deleting already synchronized QSOs now displays a clear warning that they will later be deleted from Wavelog
- the local ADIF log remains the authoritative QSO data source

### Thanks

- Many thanks to **DO1DX** for the helpful feedback and practical input behind these improvements.

## 0.20.1 — 2026-09-09

### Fixed

- QSL preview and delivery now use the same rendering path so the preview more reliably matches the PNG card that is actually sent
- horizontal `center` and `right` alignment of QSL fields is preserved correctly during rendering
- QSL background images are refreshed when a template revision changes even when the image URL stays the same

### Changed

- QSL synchronization forwards additional QSO/ADIF fields relevant to the Card Manager when they are available locally
- already mapped QSOs are synchronized again when their QSL-relevant content changes; mappings created by older versions are backfilled once
- periodic QSL status refresh is bounded for large logbooks and prioritizes missing and active states
- stable QSL states are refreshed much less often to avoid unnecessary server load
- **What's New** text is intentionally written for regular users while technical detail remains in the changelog and release notes

### Security / Reliability

- backup restore now validates ZIP paths more strictly across platforms and rejects traversal, Windows-path, symlink and path-collision cases
- backup manifest, profile registry, profile IDs and referenced ADIF files are cross-checked before restore
- GitHub CI now includes dedicated security checks using Bandit, `pip-audit` and `detect-secrets`
- Bandit: **0 Medium / 0 High**
- `pip-audit`: **no known vulnerabilities**

## 0.20.0 — 2026-09-08

### Added

- complete **DA6IT.de QSL Card Manager** integration in the Offline Logger
- per-profile QSL Client API connection key stored locally as a secret and never written to logs
- stable local mapping of synchronized QSOs through `qsoUid`; WordPress database IDs are never used as cross-system identities
- download and local caching of community motifs, personal templates and station-profile-specific field positions
- compact QSL preview in a separate window without making the main application unnecessarily large
- direct single-QSL sending from the logbook plus multi-selection through the server-side mail queue
- QSL mail status in the logbook for cards successfully handed to the configured mail transport
- server-side QRZ.com recipient resolution; QRZ credentials are never stored in the Offline Logger
- optional **private control copy** to a verified personal email address; the remote station never sees that address
- automatic QSL background synchronization on application startup, profile changes and shortly after a newly logged QSO
- automatic retries after temporary offline/server failures plus a lightweight periodic status and motif refresh
- automatic single-QSO synchronization immediately before sending when a new QSO does not yet have a `qsoUid`

### Changed

- manual QSL synchronization is no longer required during normal operation and remains available only as an explicit force refresh
- community motifs automatically use the personal field positions of the matching station profile
- new QSOs are added to the QSL system only when required; historic QSOs are not unnecessarily re-queried against QRZ
- QSL and queue status are refreshed in the background without introducing a permanent daemon or aggressive polling
- QSL integration remains modular in `feature_qsl.py` and small technical QSL modules while `app.py` stays composition-only

### Security

- final QSL mail delivery always runs through DA6IT.de/Postfix; the Offline Logger never sends QSL mail directly through SMTP
- the Logger cannot supply an arbitrary normal QSL recipient address; the remote recipient remains server-authoritative through QRZ.com
- the private control copy is server-limited to a verified personal address and is hidden from the remote station
- QSL assets are loaded only through the intended DA6IT.de endpoint and processed locally with size/image limits
- Bandit: **0 Medium / 0 High**
- `pip-audit`: **no known vulnerabilities**

### Safety / Offline-first

- local ADIF files remain the authoritative QSO data source
- missing Internet connectivity never blocks local logging; QSL work is retried later
- automatic background synchronization **never sends QSL email on its own**
- sending always remains an explicit user action
- server state `sent` still means handed to the mail transport, not delivered to or read by the recipient

## 0.19.4 — 2026-09-06

### Added

- Hamlib `rotctld` rotor control with profile-specific model, interface, baud rate, local port and live position polling
- compact rotor compass in the QSO form; the bearing calculated from station grids can be sent with **Turn rotor** and stopped immediately with **STOP**
- Hamlib Dummy [ID 1] as a hardware-free test path for movement, position display and STOP
- `rotctld` is shipped alongside `rigctld` in Windows, macOS and Linux packages

### Changed

- CAT Setup remains vertically scrollable on smaller windows and supports scrollbar, mouse wheel and trackpad input
- the callbook photo area uses a smaller fixed maximum size
- Hamlib update and rollback handle CAT and rotor control together
- on Az/El rotors, **Turn rotor** changes azimuth while preserving the last known elevation

### Security

- QRZ and FLRig XML responses are size-bounded and validated before parsing
- URL access is restricted to HTTP(S); HTTPS redirect downgrades are blocked and sensitive headers are removed on cross-origin redirects
- opening the local log directory no longer uses shell interpolation
- `rotctld` listens on `127.0.0.1` only

### Safety

- callsign lookup and bearing calculation never move the rotor automatically; movement begins only after an explicit click
- profile changes, Hamlib replacement and application shutdown stop the app-managed rotor runtime cleanly

## 0.19.3 — 2026-09-06

### Added

- bidirectional file-based **WSJT-X synchronization** between `wsjtx_log.adi` and the local Offline Logger, with the Offline Logger acting as the merge hub between WSJT-X and Wavelog
- dedicated **WSJT-X Sync** settings tab with profile/rig selection, manual path selection and independent startup, shutdown and manual synchronization options
- backups before changing the WSJT-X log, duplicate matching with time/band/mode tolerances and protection against importing clearly foreign `STATION_CALLSIGN` records
- architecture and regression tests for feature separation, WSJT-X synchronization and append-only QSO storage

### Changed

- split the former monolithic `app.py` into focused `feature_*.py` modules plus `dialogs.py`, `app_common.py` and `ui_theme.py`, with explicit feature dependencies
- Logbook, Fast Log/DXpedition and Statistics now reuse shared QSO caches and background workers so navigation no longer performs full ADIF/SQLite work on the Tk main thread
- normal new QSOs are appended to an existing canonical ADI log instead of rewriting the whole file for every save
- the Windows launcher automatically packages `feature_*.py` files and derives its versioned runtime directory dynamically from `appVersion`
- updated the Windows build validation for the dynamic runtime directory

### Safety

- an `.append-journal` protects fast ADI appends from partial writes and supports controlled recovery on the next scan
- editing, deletion, ADIF import and migration intentionally keep the full verified rewrite path
- WSJT-X synchronization never performs automatic deletions; missing QSOs are added to the other side only

## 0.19.2 — 2026-09-05

- fixed the automatic Windows updater by handing installation over to the Go launcher only after the desktop app exits
- replaces and restarts the exact EXE originally launched by the user regardless of filename or location
- made the PowerShell helper compatible with Windows PowerShell 5.1 path and process behavior
- added SHA-256 verification for staging and installed files plus rollback on replacement or restart failure
- logs the full update flow under `%LOCALAPPDATA%\AFU-Tools\WavelogOfflineLogger\updates\update.log`
- documented that upgrading from v0.19.1 to v0.19.2 may require one manual installation because the v0.19.1 updater itself is affected

## 0.19.1 — 2026-09-05

- unified dark-mode contrast for entries, combo boxes and their drop-down lists, tables, tabs, lists and disabled controls
- the TUNE button can start the saved CAT connection automatically when required
- the FTX-1 uses `AC003` through Hamlib's raw-command bridge because the current beta backend still maps generic `vfo_op TUNE` incorrectly to `AC002`
- manually triggered Windows Hamlib updater in CAT Setup using the official GitHub release, SHA-256 verification and a runtime test before activation
- the previously used Hamlib version is retained for rollback; Linux and macOS continue to receive Hamlib through the verified application packages

## 0.19.0 — 2026-09-04

- FLRig can be used from CAT Setup through a freely editable `IP/hostname:port` endpoint
- optional FLRig discovery on the local computer and bounded private IPv4 networks with positive XML-RPC identification
- ClubLog status in the existing logbook and statistics QSL displays
- Wavelog 3.2.0 confirmation requests are restricted to the permitted station locations
- structured Wavelog API error codes and details are retained in the visible failure reason
- existing `qsl_meta` tables gain the `clublog` column automatically without changing stored status values

## 0.18.4 — 2026-08-30

- automatic Windows updates now replace and restart the exact launched EXE regardless of its location or custom filename
- the downloaded package and rollback copy are managed outside the user's program folder after replacement
- the most recently saved QSO remains reliably available as a DX-spot candidate after the form is cleared

## 0.18.3 — 2026-08-30

- refined and unified German and English documentation screenshots
- regenerated every documentation image for a clean, consistent presentation

## 0.18.2 — 2026-08-29

- completed English localization for all main pages, dialogs, confirmations, errors and runtime status messages
- added a complete English user and maintainer documentation set
- added full English screenshots for every main page and Settings tab
- release packages now contain both language variants; language is selected under Settings → General

## 0.18.1

- added verified Windows `VERSIONINFO` metadata, complete uninstall instructions and SignPath-readiness documentation
- documented CPython and project roles; Windows release intentionally remained unsigned

## 0.18.0

- added WSJT-X live QSO preview, worked history, distance and bearing in the QSO form
- added verified in-app downloads and automatic Windows replacement updates
- added first-start “What's new?”, backup/restore and last-QSO DX spotting after clearing the form

## 0.17.x

- introduced one continuous ADI file per profile with safe migration, ADIF import/export and xOTA
- added POTA catalogue/radius candidates, boundary verification and multiple references
- added Wavelog contest-session synchronization and broad responsive-layout fixes
- improved profile-specific UDP autostart and external-QSO callbook enrichment

## 0.16.x

- introduced the modern responsive UI, English UI option and Light/Dark themes
- added QRZ/Wavelog callbook information, photos, automatic online push and startup/shutdown full sync
- added Windows, macOS and Linux release pipelines and detailed illustrated documentation

## 0.15.x and earlier

- established offline-first ADI logging, profiles, Wavelog API v2 synchronization and conflict safety
- added Fast Log, contest logging, statistics, CAT/Hamlib, DX Cluster, UDP/WSJT-X and QSL status
- added Windows bootstrap packaging and cross-platform build foundations

The detailed German historical changelog remains available in [CHANGELOG.md](CHANGELOG.md).
