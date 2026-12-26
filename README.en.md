# DA6IT QSODesk

[Deutsch](README.md) · **English**

An offline-first desktop logger for amateur radio: log contacts in the field even when Wavelog or the internet is unavailable. Every QSO is written to a local ADI logbook first and can later be synchronized with Wavelog manually or automatically.

*Offline logbook for Windows, macOS and Linux with Wavelog sync, formerly "DA6IT.de Wavelog Offline Logger".*

**Download:** [Latest release for Windows, macOS and Linux](https://github.com/DA6IT/Wavelog-Offline-Logger/releases/latest)

![QSO logging with callbook sidebar](docs/screenshots/en/qso-logging.png)

## Highlights

- normal, Fast/DXpedition and contest logging with Wavelog session synchronization
- Cabrillo export for contests with checks, preview and DOK for DARC contests
- FLRig CAT through an editable network endpoint with optional local discovery
- station-scoped Wavelog 3.2.0 synchronization with ClubLog status
- one continuous ADI file per profile as the primary local logbook
- validated ADIF import/export with backup and duplicate protection
- xOTA sessions combining POTA, SOTA, WWFF, IOTA and COTA/WCA references
- independent station profiles with profile-specific Wavelog API v2 synchronization
- optional online mode that pushes only new QSOs after a configurable delay; the default is five minutes
- optional fast delta synchronization at application startup and/or shutdown; full synchronization remains manual
- bidirectional Wavelog contest-session and QSO assignment synchronization
- Wavelog or direct QRZ.com callbook data, including station photos
- direct QRZ.com pages from the Log QSO form and selected DX Cluster spots
- integrated DA6IT.de QSL Card Manager with local eQSL matching for email-QSL recommendations
- optional desktop notification after a locally saved QSO
- built-in Wavelog connection for radio and rotator (replaces WaveLogGate): frequency/mode in Wavelog, QSY by clicking a DX spot or the bandmap, “Live - WebSocket”
- every ADIF field of a QSO (e.g. DOK, IOTA, satellite, SIG) is kept when editing, importing and synchronizing
- bundled Hamlib CAT control including TUNE/ATU and a manual Windows Hamlib updater with rollback
- Hamlib `rotctld` rotor control with live position, compass, bearing target, STOP and hardware-free Dummy testing
- Telnet DX Cluster, filters, worked markers and public spotting
- **DX alert** (optional, off by default): desktop notification for a new DXCC, a new band or (optionally) a new mode from DX Cluster spots and Live DXpeditions, with band and mode filters
- **Statistics with tabs**: distance (ODX, distance classes per band), DXCC & awards (DXCC per band worked/confirmed, continents, CQ/ITU zones, grid squares, US states, IOTA), time, signal and a **map** of your QSOs as a world map or a great-circle map centred on your QTH; choose which services count as a confirmation (LoTW, QRZ, eQSL, ClubLog, DCL)
- **Space weather** (on by default, can be switched off): compact line in the header with SFI, K and A index and a traffic light per HamQSL band group for day/night at your locator, details in the tooltip; writes SFI, A and K index into newly logged QSOs automatically (data: N0NBH, hamqsl.com, hourly)
- **Live DXpeditions** page: only DXpeditions spotted in the last 30 minutes, with band/mode/frequency, worked status per band and mode, heading and distance (data from the DA6IT.de DXpedition calendar)
- bidirectional WSJT-X file synchronization through `wsjtx_log.adi` with backup, duplicate protection and optional startup/shutdown synchronization
- WSJT-X live status and logged-contact reception remain available over UDP
- complete German and English UI, Light and Dark themes
- verified in-app updater; confirmed Windows updates install automatically
- ZIP backup and restore for profiles, settings, ADI logs and metadata
- fast even with large logbooks of many thousands of QSOs: loading, editing, deleting and complete Wavelog synchronization stay responsive
- responsive layouts with scrollable long device settings on small windows and release checks at several window sizes
- Windows x64 and 32-bit (x86), macOS Apple Silicon/Intel, Debian/Ubuntu, AppImage and Arch packages


### QSL Card Manager in v0.21.0

The integrated QSL Card Manager combines QSL synchronization, the active motif and locally evaluated eQSL-based recommendations in one view. Recommendations never send mail automatically; a QSL email is sent only after an explicit user action through the existing DA6IT.de QSL delivery path.

![QSL Card Manager with recommendations](docs/screenshots/en/qsl-card-manager.png)

## WSJT-X Sync

In addition to the existing UDP live integration, the logger can synchronize WSJT-X's `wsjtx_log.adi` directly. QSODesk acts as the local merge hub:

```text
Wavelog  → QSODesk ← WSJT-X
Wavelog  ← QSODesk → WSJT-X
```

Synchronization adds missing QSOs but never performs automatic deletions. The WSJT-X log is backed up before it is changed. Standard installations and `--rig-name` WSJT-X profiles can be selected, or the log path can be chosen manually. Startup, shutdown and manual synchronization are configured independently per Logger profile.
## Choose the language

Open **Settings → General → Language**, select **English** or **German**, save the settings and restart the application. The language is an application-wide preference and therefore applies to every station profile. Theme and QSO-notification settings are located on the same page.

## Installation

| System | Release file | Installation |
|---|---|---|
| Windows x64 | `*-windows-x64.exe` | Run directly; the verified private Python runtime is prepared on first start |
| Windows 32-bit (x86) | `*-windows-x86.exe` | For older 32-bit Windows PCs; otherwise like x64 |
| macOS Apple Silicon | `*-macos-arm64.zip` | Unzip and move the `.app` to Applications |
| macOS Intel | `*-macos-x64.zip` | Unzip; on first launch use Control-click → Open |
| Debian/Ubuntu | `*.deb` | `sudo apt install ./FILE.deb` |
| Linux generally | `*.AppImage` | Make executable and run |
| Arch Linux | `*.pkg.tar.zst` | `sudo pacman -U FILE.pkg.tar.zst` |

Python does not need to be installed system-wide on Windows. A vendor driver may still be required for a radio's CAT/USB interface.

## Quick start

1. Enter operator and station callsigns under **Settings → Station & log files**; Wavelog is optional under **Interfaces → Wavelog**.
2. Optionally configure and test Wavelog, QRZ.com, CAT, UDP or DX Cluster.
3. Enter the callsign and QSO data under **Logbook**.
4. Save the QSO. It is immediately present in the local ADI file.
5. Use **Logbook & Sync** later, or enable online push for new QSOs.

The logger complements Wavelog for portable operation, DXpeditions, pileups, contests and field days; it does not replace Wavelog.

## Data and safety

- ADI is the primary QSO logbook. SQLite contains settings, caches and synchronization metadata.
- Without internet, the app silently remains `LOCAL ONLY`.
- Space weather is on by default and loads the public HamQSL feed from `hamqsl.com` at most once per hour (a plain request with the app name and version, no callsigns or QSOs); switch it off under **Settings → General**. It stays silent when offline.
- Runtime online push transfers only new, unlinked QSOs.
- Changes, downloads, deletions and conflicts are handled by full synchronization.
- Deleting a logger profile is local-only and never deletes Wavelog data.
- Direct connection to LoTW (through TQSL), eQSL.cc, Club Log, QRZ.com and, experimentally, QRZCQ, even without Wavelog; off by default, configured under **Interfaces**. Independently, the eQSL member list is cached and evaluated locally for QSL recommendations.
- Privacy-conscious pseudonymous usage statistics can, after the first-start notice, report a random installation ID, version and operating-system family at most once per day. They can be disabled and the associated statistics can be deleted in the app; callsigns and QSO data are not transmitted.
- See the [privacy policy](PRIVACY.md) and [security policy](SECURITY.md).

## Uninstall

- **Windows:** close the app and delete the downloaded EXE or application folder and shortcuts. Optionally remove `%LOCALAPPDATA%\AFU-Tools\WavelogOfflineLogger\` (runtime, profiles, credentials, caches and sync metadata).
- **macOS:** close and move the app to Trash. Optionally remove `~/Library/Application Support/AFU-Tools/WavelogOfflineLogger/`.
- **Debian/Ubuntu:** `sudo apt remove wavelog-offline-logger`.
- **Arch Linux:** `sudo pacman -R wavelog-offline-logger`.
- **AppImage:** close the app and delete the AppImage.

ADI logs are normally stored separately below `Documents/DA6IT.de Wavelog Logger/Profiles/…/Logs` or in a user-selected directory. They are not removed automatically. Create a ZIP backup before deleting user data.

## Documentation

- [Detailed English user guide](docs/en/USER_GUIDE.md)
- [English screenshot gallery](docs/en/SCREENSHOTS.md)
- [Troubleshooting](docs/en/TROUBLESHOOTING.md)
- [Release notes](docs/en/RELEASE_NOTES.md)
- [Architecture](docs/en/ARCHITECTURE.md)
- [Contributing](CONTRIBUTING.en.md)
- [Changelog](CHANGELOG.en.md)
- [Privacy](PRIVACY.md) · [Security](SECURITY.md) · [Code signing](CODE_SIGNING_POLICY.md)

## Support my work

[☕ Buy Me a Coffee](https://buymeacoffee.com/da6it?new=1) · [PayPal](https://paypal.me/DA6IT)

## License

[MIT](LICENSE). Independent community project; not part of the Wavelog project.
