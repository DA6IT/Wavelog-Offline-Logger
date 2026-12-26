# Troubleshooting

[Deutsch](../TROUBLESHOOTING.md) · **English**

## App does not start

On Windows keep the EXE in a writable user folder and allow the first-start runtime preparation to finish. Check `%LOCALAPPDATA%\AFU-Tools\WavelogOfflineLogger\startup.log`. Do not delete profile or ADI data while diagnosing. On macOS use Control-click → Open for the unsigned app. On Linux launch from a terminal once to see missing library messages.

## Wavelog or QRZ connection fails

Verify internet, URL, API token permissions and system date/time. Certificate errors normally indicate an outdated or intercepted trust chain; the app uses the operating-system trust store where supported. Direct QRZ lookup is independent from Wavelog and requires valid QRZ credentials and, where required by QRZ, XML access.

## Synchronization error or conflict

Select the QSO under **Logbook & Sync** and read **Sync details**. A sync error records the actual upload/API reason; it does not necessarily mean a content conflict. Never force a side before identifying the matching station profile and QSO. ADI remains safe locally.

## WSJT-X live preview is missing

Enable UDP, use the same free address and port in both apps, and point WSJT-X's primary UDP server to the logger. The secondary logged-contact ADIF broadcast does not send live status. Only one process can bind a given address/port.

## WSJT-X/WS sync finds no new QSOs

After its first start WS (formerly WSJT-X Improved) writes only to its own folder `%LOCALAPPDATA%\WS` or `WS - <rig name>`. Select the WS profile under **Interfaces → WSJT-X / WS Sync** (the tab warns when an old WSJT-X folder is still selected) and check with **Synchronize with WSJT-X / WS now**. File and result of the last sync are shown below the button.

## Live DXpeditions stays empty

Only DXpeditions spotted within the last 30 minutes are listed, so an empty list is often correct. The status line shows when data was last loaded, whether `da6it.de` was reachable and whether the spot data is outdated. Enter your locator in **Settings** for heading and distance.

## Wavelog radio connection does not start or QSY does not arrive

Port 54321/54322 in use: close WaveLogGate or a second Logger instance and enable the connection under **CAT** again. The radio does not appear in Wavelog: the API v2 token needs the `radio:write` permission. Clicking a spot does nothing: CAT must be running and Wavelog must be opened under exactly the configured Wavelog address. Safari does not support QSY and “Live - WebSocket”.

## CAT or TUNE fails

Install the radio's USB driver if needed, close competing CAT applications, verify model/port/baud and start CAT manually. TUNE availability depends on Hamlib, radio and firmware. The app does not activate PTT for tuning.

If a manual Windows Hamlib update fails, the previous runtime remains active. Check internet and GitHub access and try again later. If CAT became less reliable after a successful update, use **Restore previous version** in CAT Setup.

**FLRig** needs an `IP/hostname:port` endpoint instead of a COM port; the usual local endpoint is `127.0.0.1:12345`. If **Find FLRig** returns no result, verify FLRig's XML-RPC port and the firewall, then enter the endpoint manually. Automatic discovery is intentionally limited to the local computer and bounded private IPv4 networks; enter endpoints in other subnets or IPv6 endpoints manually.

## Layout or language looks stale

Save language/theme under **Settings → General**, close the app normally and restart it. If reporting a layout issue, include OS scaling, display resolution and app window size.

## Closing right after deleting takes a moment

Deleted or edited QSOs are written to the logbook in the background. The app closes only after that write has finished so that no change is lost. Switching profiles is locked until then and can be repeated a moment later.

## "Port … is already in use" at startup

Another program uses the port – usually a second logger, JTAlert/GridTracker (UDP 2237) or WaveLogGate (54321/54322). Close it or choose another port in the settings and press **Try again** in the notice. If the notice says "reserved by Windows", only another port helps (list: `netsh int ipv4 show excludedportrange protocol=tcp`).

## The logger does not start a second time

Since v0.25.0 the logger runs only once per user. Starting it again brings the open window to the front. If "The logger is already running" appears instead, the window may be on another virtual desktop or still closing – wait a moment and start again.

## DX alert stays silent

Under **Settings → DX alert** check that the alert is on and at least one source, one trigger and matching band/mode filters are active. Its status line shows the last check, whether DXpeditions are reachable and whether the DX cluster is connected. There are deliberately no error messages when offline. "PC clock off?" means cluster spots are dropped because of a wrong clock. The same station alerts at most every 30 minutes per band and mode.

## Space weather shows only dashes or grey values

Space weather is on by default and loads from `hamqsl.com` at most once per hour. Offline or when hamqsl.com does not answer there is deliberately no error message: the line keeps the last values (grey when older than 3 hours) or shows "SFI – · K – · A –" if nothing was ever loaded. The tooltip shows the state ("last updated … ago · offline"); `startup.log` gets a line when the error changes. Right-click → **Refresh space weather now** tries again. Grey (stale) values are not written into QSOs. Switch it off under **Settings → General → Show space weather**.

## Statistics show a different DXCC count than before

Since v0.26.0 the statistics derive the DXCC entity from the callsign (CTY.DAT); WAE areas such as Sicily or European Turkey count for their DXCC entity (Italy or Turkey), and different spellings of imported QSOs no longer count twice. The number can therefore be lower than in 0.25. Choose what counts as "confirmed" under **Confirmed by** at the top (LoTW, QRZ, eQSL, ClubLog, DCL). Distances need your own locator (Settings) and at least 4-character locators of the other stations.

## An online logbook does not accept QSOs

Open **Interfaces → Online logbooks** and read the message of the service. If a service rejects the login, QSODesk pauses it until you save the credentials again. LoTW needs TQSL on the same computer with a valid certificate for your callsign. If Wavelog is set up in the profile, QSODesk deliberately uploads nothing to LoTW, eQSL.cc, Club Log and QRZ.com, because Wavelog does that.

## The Cabrillo file cannot be saved

The button stays grey while there are red notes above the preview. Often the DOK (NM for non-members), the power or the DX cluster answer is missing. For CQ WW and IARU HF, enter your zone in the field **Sent text**.

## Reporting a problem

Include OS, app version, exact steps and exact error text. Remove API tokens, passwords, personal ADI records and profile databases before sharing logs or screenshots.
