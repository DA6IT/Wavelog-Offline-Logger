# Benutzerhandbuch

**Deutsch** · [English](en/USER_GUIDE.md)

Dieses Handbuch beschreibt DA6IT QSODesk ab Version 0.22.0. Die Screenshots wurden automatisch mit isolierten Demo-Daten erzeugt. Sie enthalten keine privaten ADI-Dateien, API-Tokens oder echten Zugangsdaten.

## 1. Grundprinzip

Der Logger arbeitet **Offline-first**:

1. Jedes neue QSO wird zuerst als ADI auf dem eigenen Rechner gespeichert.
2. Ohne Internet oder ohne erreichbares Wavelog bleibt es als `LOCAL ONLY` erhalten.
3. Bei erreichbarem Wavelog kann die App neue QSOs automatisch pushen.
4. Ein vollständiger bidirektionaler Sync mit Integritätsprüfung bleibt jederzeit manuell möglich. Optionaler Delta-Sync beim Start und/oder Beenden überträgt nur neue lokale QSOs.

Damit ist das Logbuch nicht von einer dauerhaften Internetverbindung abhängig. Wavelog-Daten werden bei einer lokalen Profil-Löschung niemals automatisch gelöscht.

## 2. Installation

### Windows x64

1. Auf der [Release-Seite](https://github.com/DA6IT/Wavelog-Offline-Logger/releases) `DA6IT-QSODesk-v<VERSION>-windows-x64.exe` herunterladen.
2. Optional die Datei gegen `SHA256SUMS.txt` prüfen.
3. Die EXE starten.

Beim ersten Start wird einmalig eine geprüfte private Python-3.12-Laufzeit eingerichtet. Eine systemweite Python-Installation ist nicht nötig. Hamlib wird mitgeliefert; für den Funkgeräteanschluss kann der passende Hersteller- oder USB-Seriell-Treiber erforderlich sein.

Anwendungsdaten: `%LOCALAPPDATA%\AFU-Tools\WavelogOfflineLogger\`

### macOS

Das passende ZIP für Apple Silicon (`macos-arm64`) oder Intel (`macos-x64`) entpacken und die `.app` nach **Programme** verschieben. Die kostenlose App ist derzeit technisch signiert, aber nicht von Apple notarisiert. Beim ersten Start im Finder Rechtsklick auf die App und **Öffnen** wählen.

Anwendungsdaten: `~/Library/Application Support/AFU-Tools/WavelogOfflineLogger/`

### Debian und Ubuntu

```bash
sudo apt install ./DA6IT-QSODesk-*-linux-*.deb
```

Alternativ steht ein AppImage bereit. Dieses mit `chmod +x DATEI.AppImage` ausführbar machen und starten.

### Arch Linux

```bash
sudo pacman -U wavelog-offline-logger-*.pkg.tar.zst
```

Anwendungsdaten unter Linux: `~/.local/share/AFU-Tools/WavelogOfflineLogger/`

### Deinstallation

Vor der Deinstallation die App schließen. Ein ZIP-Backup unter **Einstellungen → Allgemein → Daten & Backup** bewahrt Profile, Einstellungen, Metadaten und ADI-Logbücher gemeinsam auf.

- **Windows:** Die heruntergeladene EXE beziehungsweise den entpackten Programmordner und eigene Verknüpfungen löschen. `%LOCALAPPDATA%\AFU-Tools\WavelogOfflineLogger\` bleibt zunächst erhalten, damit Profile und Einstellungen nicht versehentlich verloren gehen. Wer wirklich alle App-Daten entfernen möchte, kann diesen Ordner anschließend bewusst löschen.
- **macOS:** Die `.app` aus **Programme** löschen. Die optional zu entfernenden App-Daten liegen unter `~/Library/Application Support/AFU-Tools/WavelogOfflineLogger/`.
- **Debian/Ubuntu:** `sudo apt remove wavelog-offline-logger` ausführen.
- **Arch Linux:** `sudo pacman -R wavelog-offline-logger` ausführen.
- **AppImage:** Die AppImage-Datei löschen.
- **Linux-Benutzerdaten:** Bei vollständiger Entfernung zusätzlich `~/.local/share/AFU-Tools/WavelogOfflineLogger/` löschen.

Die eigentlichen ADI-Dateien liegen standardmäßig unter `~/Documents/DA6IT.de Wavelog Logger/Profiles/<Profil-ID>/Logs/` beziehungsweise unter Windows im entsprechenden Dokumente-Ordner. Falls kein Dokumente-Ordner vorhanden war oder ein eigener Speicherort gewählt wurde, kann der Pfad abweichen. Paket-Deinstallation und Löschen des App-Datenordners entfernen diese Logbücher nicht automatisch; sie dürfen nur nach eigener Prüfung bewusst gelöscht werden.

## 3. Oberfläche und Navigation

Die linke Navigation öffnet:

- **Logbuch** – vollständiges QSO-Formular
- **Fast Log / DXpedition** – Rufzeichen und Enter für schnelle Serien
- **Contest Logging** – Seriennummern, Exchanges und Contest-Sitzung
- **xOTA** – portable POTA-, SOTA-, WWFF-, IOTA-, COTA- und WCA-Aktivierungen vorbereiten
- **Logbuch & Sync** – lokale QSOs, Sync- und QSL-Status
- **QSL Card Manager** – QSL-Sync, Motivauswahl und lokale eQSL-basierte Empfehlungen
- **Statistiken** – lokale Auswertungen
- **DX Cluster** – Spots empfangen, filtern und übernehmen
- **CAT Setup** – Funkgerät und Rotor über Hamlib verbinden
- **UDP Logging** – QSOs von WSJT-X oder anderen Programmen empfangen
- **Einstellungen** – App, Station, Online-Dienste und Speicherorte

Das DA6IT.de-Logo oben links ist anklickbar und öffnet `https://da6it.de/`. Der Status unten und links zeigt `LOCAL ONLY` oder `WAVELOG ONLINE`.

Die Oberfläche passt Schrift, Karten, Tabellenzeilen, Abstände und Aktionsleisten gemeinsam an die Fenstergröße an. Bei geringer Höhe werden in den Einstellungen zusätzliche Erklärungstexte ausgeblendet; lange Geräteeinstellungen wie das CAT Setup können zusätzlich vertikal gescrollt werden, damit Eingabefelder und Schaltflächen erreichbar bleiben. Unterstützt werden Fenster ab 900 × 580 Pixel. Der Release-Prozess kontrolliert alle Hauptseiten und Einstellungs-Tabs automatisch in mehreren Größen.

## 4. Profile und Einstellungen

Einstellungen mit Zugangsdaten, Speicherort und Stationsrufzeichen gelten pro Logger-Profil. Sprache und Theme gelten für die gesamte App.

### 4.1 Allgemein

![Allgemeine Einstellungen](screenshots/settings-general.png)

- **Sprache:** Deutsch oder Englisch
- **Theme:** Hell oder Dunkel
- Änderungen an Sprache und Theme werden nach einem Neustart vollständig aktiv.
- **Was ist neu?** öffnet die Versionshinweise erneut. Nach dem ersten Start einer neuen Version erscheinen sie einmal automatisch.
- Unter **Daten & Backup** lassen sich alle Profile, Einstellungen, Sync-Metadaten und ADI-Logbücher in einem ZIP sichern und wiederherstellen.
- Unter **Nutzungsstatistik** kann die pseudonyme Statistik ein- oder ausgeschaltet werden. Die zufällige Installations-ID ist sichtbar, kann kopiert werden und die zugehörigen Statistikdaten können direkt aus der App gelöscht werden.

![Nutzungsstatistik in den Einstellungen](screenshots/settings-usage-statistics.png)

Beim ersten Start von v0.21.0 erscheint vor der ersten Statistikübertragung ein eigener Hinweis. Erst nachdem dieser Hinweis bestätigt wurde, darf der tägliche Heartbeat laufen. Wird der Hinweis geschlossen, ohne eine Auswahl zu treffen, wird dadurch keine Statistikübertragung ausgelöst.

![Erststart-Hinweis zur Nutzungsstatistik](screenshots/usage-statistics-notice.png)

![Englische Oberfläche im Dark-Theme](screenshots/qso-logging-english-dark.png)

### 4.2 Station & Logdateien

![Station und Logdateien](screenshots/settings-station.png)

Unter **Einstellungen → Station & Logdateien** stehen:

- Operator- und Stationsrufzeichen
- eigener Locator und QTH
- Standardleistung
- optionale eigene POTA-, SOTA- und WWFF-Referenzen
- der lokale ADI-Ordner, in dem das primäre Logbuch liegt

### 4.3 Schnittstellen

Seit v1.0.0 richtest du alle Verbindungen unter dem eigenen Menüpunkt **Schnittstellen** ein: Wavelog, Online-Logbücher (Kapitel 9.3), Callbook, QSL Card Manager, WSJT-X / WS Sync sowie DX-Spotter & xOTA. Über **Weitere** geht es zu UDP Logging, CAT Setup und DX Cluster. Beim Update bleiben alle gespeicherten Werte erhalten.

#### Wavelog

![Wavelog-Verbindung](screenshots/settings-wavelog.png)

- Wavelog-URL, zum Beispiel `https://log.example.org`
- API-v2-Token im Format `wl2_…`
- Wavelog-Stationsprofil
- automatischer Push neuer QSOs im Online-Modus
- schneller Delta-Sync beim App-Start
- schneller Delta-Sync beim Beenden

Für den Sync werden passende QSO- und Stationsrechte benötigt. Für Callbook-Abfragen über Wavelog wird zusätzlich `lookup:read` benötigt.

Die drei Sync-Optionen sind unabhängig voneinander und gelten nur für das aktive Profil. Die schnellen Start-/Beenden-Abgleiche übertragen nur neue lokale QSOs, zeigen Fortschritt und Ergebnis und führen keine Downloads, Änderungen, Löschungen, Integritätsprüfung oder Konfliktauflösung durch. Dafür bleibt **Jetzt vollständig abgleichen** verfügbar; ein Abbruch dieses vollständigen Abgleichs behält seinen gespeicherten Stand für die Fortsetzung. Ältere automatische Start-/Beenden-Einstellungen werden sicher in die passenden Delta-Sync-Optionen überführt. Jedes lokale Logger-Profil ist fest mit dem dort ausgewählten Wavelog-Stationsprofil verknüpft. Beim Download werden nur dessen QSOs übernommen; das aktive Logbuch muss dazu in der Wavelog-Weboberfläche nicht umgestellt werden.

#### Callbook

![Callbook- und Online-Einstellungen](screenshots/settings-callbook.png)

Als Rufzeichenquelle stehen zur Verfügung:

- **Wavelog:** Abfrage über die konfigurierte Wavelog-API
- **QRZ.com direkt:** eigene QRZ-XML-Zugangsdaten; je nach Konto kann ein XML-Abonnement nötig sein
- **Deaktiviert:** keine automatische Online-Abfrage

Der direkte QRZ-Modus arbeitet unabhängig von einer Wavelog-Konfiguration. Fehlen QRZ-Benutzername oder Passwort, zeigt der Verbindungstest dies als QRZ-Fehler an; es wird nicht unbemerkt auf Wavelog umgeschaltet. Erfolgreiche Ergebnisse werden lokal zwischengespeichert. Name, Locator und QTH werden nur in leere oder zuvor automatisch ausgefüllte Felder geschrieben; eigene Eingaben werden nicht überschrieben.

Die Zugangsdaten für eQSL.cc stehen seit v1.0.0 unter **Schnittstellen → Online-Logbücher** (Kapitel 9.3). Unabhängig davon nutzt der **QSL Card Manager** die eQSL-Mitgliederliste ohne persönliche eQSL-Zugangsdaten.

#### DX-Spotter & xOTA

![DX-Spotter und xOTA-Quellen](screenshots/settings-data-connections.png)

- Die getrennte DXSpider-Verbindung wird nur zum **eigenen Spotversand** verwendet.
- Standard: `dxcluster.afu-tools.de`, Port `7301`.
- Das Login-Rufzeichen wird automatisch aus dem aktiven Stationsprofil übernommen.

### 4.4 WSJT-X / WS Sync

![WSJT-X / WS Sync](screenshots/interfaces-wsjtx.png)

Unter **Schnittstellen** der Reiter **WSJT-X / WS Sync** verbindet das lokale Logger-Profil mit genau einer Logdatei von WSJT-X oder **WS** (WS – Digital Mode Suite, früher WSJT-X Improved). Unterstützt werden:

- WS: `%LOCALAPPDATA%\WS\wsjtx_log.adi`, mit `--rig-name` gestartet `%LOCALAPPDATA%\WS - <Rig-Name>\wsjtx_log.adi` (z. B. `WS - DA6IT`)
- WSJT-X: `%LOCALAPPDATA%\WSJT-X\wsjtx_log.adi` bzw. `%LOCALAPPDATA%\WSJT-X - <Rig-Name>\wsjtx_log.adi`
- ein in WS/WSJT-X unter *Settings → General → Log file* selbst gewählter Pfad: Der Logger liest ihn (nur lesend) aus `WS.ini` bzw. `WS - <Rig-Name>.ini`, ebenso das eigene Rufzeichen für die Anzeige
- ein manuell ausgewählter Dateipfad

WS-Profile stehen in der Auswahl vor WSJT-X-Profilen. WS übernimmt beim ersten Start einmalig eine Kopie des WSJT-X-Logs und schreibt danach nur noch in den eigenen Ordner. Ist noch ein WSJT-X-Ordner ausgewählt, zu dem es ein WS-Gegenstück gibt, weist der Tab darauf hin.

Abgeglichen wird jederzeit über **Jetzt mit WSJT-X / WS abgleichen** im Tab oder über **WSJT-X / WS abgleichen** unter **Logbuch & Sync**. Ist Wavelog eingerichtet und erreichbar, läuft dabei der vollständige Drei-Wege-Abgleich mit Wavelog, sonst nur der lokale Dateiabgleich. Unter dem Knopf steht, wann zuletzt abgeglichen wurde und mit welchem Ergebnis.

Für jedes Logger-Profil kann zusätzlich getrennt festgelegt werden, ob der Abgleich automatisch beim **Start**, beim **Beenden** und/oder beim **manuellen Gesamtsync** (Knopf **Synchronisieren**) ausgeführt wird.

QSODesk behandelt seine lokale ADI-Datei als Merge-Hub. Fehlende QSOs werden zwischen QSODesk und WSJT-X ergänzt; zusammen mit dem Wavelog-Vollsync entsteht bei vorhandener Wavelog-Konfiguration ein kontrollierter Drei-Wege-Abgleich. Es werden **keine automatischen Löschungen** aus einem bloßen Fehlen auf einer Seite abgeleitet.

Vor jeder Änderung an `wsjtx_log.adi` legt der Logger eine zeitgestempelte Sicherung an. Der Abgleich erkennt Dubletten anhand von Rufzeichen, Band, Mode und einer kleinen Zeittoleranz. Ein eindeutig fremdes `STATION_CALLSIGN` wird nicht in das aktive Logger-Profil importiert. Fehlt das Stationsrufzeichen in WSJT-X, werden Stationsdaten und verfügbare Profildefaults des aktiven Logger-Profils ergänzt.

Der dateibasierte Sync ist unabhängig vom **UDP Logging**. UDP liefert Live-Status und `QSO Logged`-Ereignisse während WSJT-X läuft; der Datei-Sync gleicht dagegen den dauerhaft gespeicherten WSJT-X-Bestand ab.
## 5. Normales QSO loggen

Beim Eingeben eines Rufzeichens prüft der Logger ausschließlich das lokale Logbuch des aktiven Profils. Wurde das Rufzeichen bereits auf demselben Band und im selben Mode gearbeitet, wird das Rufzeichenfeld grün und zeigt Anzahl, Band und Mode an. Existieren nur QSOs auf einem anderen Band oder in einem anderen Mode, erscheint stattdessen ein gelber Hinweis. Unterhalb des Formulars erscheinen zusätzlich die fünf neuesten QSOs mit diesem Rufzeichen einschließlich Datum, UTC-Zeit, Band und Mode; weitere Treffer werden als Anzahl zusammengefasst. CAT-, Frequenz-, Band- und Modeänderungen aktualisieren die Anzeige sofort. Die Markierung und Historie sind nur Hinweise und verhindern das Speichern eines weiteren QSOs nicht.

![Vollständiges QSO-Formular](screenshots/qso-logging.png)

Pflicht für ein übliches QSO sind mindestens Rufzeichen, Band und Mode. Datum und Zeit laufen standardmäßig live in UTC, können aber auf lokale Zeit oder manuelle Eingabe umgestellt werden.

Typischer Ablauf:

1. Rufzeichen eingeben.
2. Frequenz, Band und Mode prüfen; bei aktivem CAT werden diese Werte übernommen.
3. Rapporte, Leistung und optionale Aktivierungsreferenzen ergänzen.
4. **QSO speichern** wählen. Nach erfolgreichem Speichern wird das Formular automatisch für das nächste QSO zurückgesetzt.

Unter **Einstellungen → Allgemein** lässt sich die plattformübliche Desktop-Benachrichtigung nach einem erfolgreich lokal gespeicherten QSO ein- oder ausschalten. Ein fehlender Benachrichtigungsdienst beeinflusst die Speicherung nicht.

Rechts erscheinen, soweit verfügbar:

- Stationsfoto
- Name, QTH und Land
- Locator sowie CQ-/ITU-Zonen
- Offline-DXCC-Daten aus `CTY.DAT`

Neben **Callbook neu laden** öffnet **QRZ.com öffnen** die QRZ.com-Seite des aktuell eingegebenen Rufzeichens im Standardbrowser.

Kein Foto oder keine Internetverbindung vergrößert die Seitenleiste nicht. Der Logger bleibt vollständig benutzbar. **DX-Spot senden** verwendet die getrennte Spotter-Verbindung. **TUNE (ATU)** ist nur bei aktiver CAT-Verbindung verfügbar.

## 6. Fast Log / DXpedition

![Fast Log](screenshots/fast-log.png)

Fast Log ist für Pileups und Expeditionen gedacht:

1. Band, Mode, Frequenz, Rapporte und Leistung einmal festlegen.
2. Rufzeichen eingeben.
3. Enter drücken.
4. Das Feld ist sofort für das nächste Rufzeichen bereit.

Datum und UTC-Zeit werden automatisch gesetzt. Angezeigt werden Sitzungsanzahl, QSO-Rate, letzter Eintrag und die jüngsten QSOs. Die Dupe-Prüfung vergleicht Rufzeichen, Band und Mode. Das letzte ausschließlich lokale QSO der Sitzung kann kontrolliert zurückgenommen werden.

Auch im Online-Modus wird jedes Fast-Log-QSO zuerst lokal gespeichert. Nur der neue Datensatz wird danach automatisch zu Wavelog gepusht.

## 7. Contest Logging

![Contest Logging](screenshots/contest-logging.png)

Ein Contest-Preset enthält unter anderem:

- Name und ADIF Contest-ID aus dem lokal gespeicherten Wavelog-Katalog
- Start und Ende der Contest-Session in UTC
- Start-Seriennummer
- gesendeten Text-Exchange
- Standardfrequenz und Standard-RST

Mit **Mit Wavelog abgleichen** lädt der Logger die für das gewählte Stationsprofil vorhandenen Contest-Sessions und legt ein nur lokal erstelltes Preset bei Wavelog an, sofern die Wavelog-Instanz bereits `/api/v2/contest` anbietet. Die numerische Session-ID vergibt Wavelog; sie darf nicht als ADIF-Name eingetragen werden. Das lokale Profil kann gewechselt werden, ohne in der Wavelog-Weboberfläche ein aktives Logbuch oder Stationsprofil umzustellen.

Nach dem Start einer Sitzung werden Seriennummern und Exchanges in die entsprechenden ADIF-Felder geschrieben. Bereits zur exakten Session gehörende QSOs bestimmen automatisch die nächste freie gesendete Seriennummer. QSOs bleiben Teil des normalen lokalen ADI-Logbuchs: Ein Online-Push überträgt zunächst das QSO und ordnet es danach der passenden Wavelog-Contest-Session zu. Der vollständige Sync lädt Session, Einstellungen und QSO-Zuordnungen wieder zurück.

Für diesen Abgleich benötigt der API-v2-Token `contest:read` und `contest:write` zusätzlich zu den QSO- und Stationsrechten. Bei einer Clubstation darf jedes Mitglied eigene QSOs einer Session zuordnen; das Anlegen oder Ändern der Session verlangt in Wavelog Club-Officer-Rechte. Unterstützt die verwendete Wavelog-Version die Contest-API noch nicht, bleiben Logging und normaler QSO-Sync vollständig nutzbar: `CONTEST_ID`, STX/SRX und Exchanges werden weiterhin übertragen. Bereits synchronisierte QSOs werden anhand von ADIF-Contest-Name und Jahr als lokale Contest-Auswahl rekonstruiert. Nur der Eintrag im Wavelog-Bereich **Contest Management** kann dann noch nicht automatisch erzeugt oder verknüpft werden.

### Cabrillo-Datei für die Auswertung

![Cabrillo exportieren](screenshots/cabrillo-export.png)

Fast alle Kurzwellen-Conteste nehmen Logs im Format **Cabrillo** an. Wähle auf der Contest-Seite das Preset und klicke auf **Cabrillo exportieren …**. QSODesk nimmt alle QSOs dieses Contests vom letzten Termin, füllt die Felder so weit wie möglich aus und zeigt die fertige Datei als Vorschau.

1. Kürzel, Rufzeichen und Zeitraum prüfen.
2. **DOK** eintragen, bei DARC-Contesten ist er für deutsche Stationen Pflicht. Ohne Mitgliedschaft in DARC oder VFDB gilt **NM**.
3. Teilnahme, Leistung, Band und Betriebsart wählen und angeben, ob du ein DX-Cluster genutzt hast.
4. Hinweise über der Vorschau lesen. Rote Punkte müssen gelöst sein, erst dann lässt sich die Datei speichern.
5. **Datei speichern …** und die Datei beim Veranstalter hochladen. Lies danach die Antwort des Logroboters.

DOK, Name und Club merkt sich QSODesk für das nächste Mal. Leistung, Betriebsart und Operatoren liest es jedes Mal neu aus dem Log.

**Welchen Austausch QSODesk als gesendet einträgt** (Einstellung „Automatisch“):

| Contest | Deutsche Stationen | Andere Stationen |
|---|---|---|
| WAG, DARC-Weihnachts- und Ostercontest, CW-Trainee-Contest | Rapport + DOK | Rapport + Nummer |
| DARC 10-m-Contest | Rapport + Nummer + DOK | Rapport + Nummer |
| DARC FT4-Contest | Rapport + Locator (4 Stellen) | wie links |
| WW Digi | Locator (4 Stellen), kein Rapport | wie links |
| CQ WW, IARU HF | Rapport + Zone (Feld „Gesendeter Text“) | wie links |
| alle anderen | wie im Preset eingestellt | wie im Preset eingestellt |

Für WAG, Weihnachts- und Ostercontest kreuzt du als deutsche Station im Preset nur **Exchange (Text)** an und trägst deinen DOK bei **Gesendeter Text-Exchange** ein. Ins Textfeld kommt dann, was die Gegenstation gibt: ein DOK oder eine Nummer. Bei CQ WW gehört deine CQ-Zone in den gesendeten Text, in Deutschland ist das 14. Beim IARU HF ist es die ITU-Zone 28.

**Gut zu wissen**

- Doppelte QSOs bleiben in der Datei. Die Veranstalter verlangen das und werten sie mit 0 Punkten.
- Punkte rechnet QSODesk nicht aus. Du kannst sie selbst eintragen oder das Feld leer lassen.
- QTCs aus dem WAE-Contest speichert QSODesk nicht.
- UKW-Conteste des DARC verlangen das EDI-Format, das QSODesk nicht schreibt.

## 8. xOTA-Aktivierungen

![xOTA-Aktivierung](screenshots/xota.png)

Der xOTA-Bereich fasst mehrere portable Programme in einer Aktivierung zusammen. Eine Aktivierung kann gleichzeitig mehrere bestätigte Referenzen enthalten, etwa einen POTA-Park und ein WWFF-Gebiet oder mehrere überlappende POTA-Parks.

1. Rufzeichen und optional Leistung eintragen.
2. Den aktuellen Standort per GPS übernehmen oder Breiten- und Längengrad manuell eintragen. Der Locator wird lokal berechnet.
3. Optional Standortdaten online ergänzen.
4. **Mögliche Referenzen suchen** wählen.
5. Einen oder mehrere Treffer mit `Strg` beziehungsweise `Shift` markieren, bewusst prüfen und übernehmen.
6. Aktivierung starten. Danach gespeicherte QSOs werden der aktiven Aktivierung zugeordnet und bleiben zuerst lokal.

Für POTA lädt der Logger den offiziellen Gesamtkatalog in einen lokalen Cache. Kandidaten bis 10 km gelten als nahe Katalogmarker; Treffer bis 25 km werden zusätzlich angezeigt, weil der Mittelpunkt eines großen Parks deutlich vom eigenen Standort entfernt liegen kann. Die Koordinate beweist keine Zugehörigkeit zur Parkfläche. Mit **POTA-Grenze prüfen** öffnet der Logger deshalb den ausgewählten Park auf `pota-map.info`; die endgültige Bestätigung bleibt immer beim Benutzer.

GPS, Internet und Referenzdienste sind optional. Fällt GPS aus oder wird die Standortfreigabe verweigert, können alle Werte manuell erfasst werden. Eine fertige Aktivierung lässt sich später wiederholen oder einer vorhandenen Wavelog Station Location zuordnen. Eine neue Wavelog Location wird nur nach ausdrücklicher Bestätigung angelegt.

## 9. Logbuch und Synchronisierung

![Logbuch und Sync](screenshots/logbook-sync.png)

Die Tabelle zeigt lokale QSOs und deren Zustand:

- `LOCAL ONLY` – nur lokal vorhanden
- `WAVELOG ✓` – erfolgreich verknüpft
- `GEÄNDERT` – lokal nach dem letzten Sync geändert
- `KONFLIKT` – lokal und in Wavelog unterschiedlich geändert
- `SYNC-FEHLER` – Übertragung nicht eindeutig erfolgreich

**Rufzeichen suchen:** Das Suchfeld über der Tabelle zeigt beim Tippen nur noch QSOs, deren Rufzeichen den eingegebenen Text enthält – `dl1` findet zum Beispiel DL1AB und DL1XYZ/P. Groß-/Kleinschreibung spielt keine Rolle; `*` steht für beliebig viele Zeichen, `?` für genau ein Zeichen (`DL?AB`). Neben dem Feld steht die Trefferzahl. **Strg+F** springt ins Suchfeld, **Esc** oder **✕** leert die Suche, **Pfeil runter** wechselt in die Trefferliste. Bearbeiten, Löschen und QSL-Versand wirken wie gewohnt auf die ausgewählten Treffer; Abgleich, Statistik und der normale Knopf **ADIF exportieren** berücksichtigen immer das ganze Logbuch.

**Filter:** Unter dem Suchfeld lässt sich die Liste zusätzlich nach **Band**, **Mode**, **Zeitraum** (heute, letzte 7/30 Tage, letzte 12 Monate oder ein Jahr), **Land** (DXCC-Gebiet des Rufzeichens laut CTY.DAT, sonst der im QSO gespeicherte Name; „(ohne Land)“ für unbekannte), **QSL**-Status (bestätigt bei irgendeinem Dienst, nicht bestätigt, LoTW/QRZ/eQSL/ClubLog/DCL bestätigt, E-Mail-QSL versendet/nicht versendet) und **Sync**-Status (nur lokal, synchronisiert, offen/Konflikt/Fehler) eingrenzen. Alle Filter und die Rufzeichensuche gelten gemeinsam; neben dem Suchfeld steht „N von M QSOs“. Die Auswahllisten enthalten nur Werte, die im Logbuch vorkommen. **Filter zurücksetzen** zeigt wieder alles, **Gefilterte exportieren** schreibt genau die angezeigten QSOs in eine ADIF-Datei. In schmalen Fenstern verteilen sich die Filter auf zwei Zeilen.

Ein QSO kann lokal bearbeitet oder gelöscht werden. Gelöschte QSOs verschwinden sofort aus der Liste; das Logbuch wird im Hintergrund gespeichert. Bis dieser Speichervorgang abgeschlossen ist – bei großen Logbüchern meist unter einer Sekunde –, sind weiteres Löschen, Bearbeiten und der Profilwechsel kurz gesperrt, und beim Beenden wartet das Programm darauf. Bei einem Konflikt entscheidet der Benutzer ausdrücklich zwischen lokaler und Wavelog-Version. Ein außerhalb der App fehlendes lokales ADI-QSO ist kein automatischer Auftrag, es aus Wavelog zu löschen.

Bei `SYNC-FEHLER` zeigt die Detailzeile unter der Tabelle die gespeicherte technische Ursache des ausgewählten QSOs. Eine Stationsprofil-Abweichung wird dort ausdrücklich genannt. Sie wird nicht automatisch repariert oder gelöscht.

Die Spalten QRZ, LoTW, eQSL, ClubLog und DCL zeigen den von Wavelog gelieferten Bestätigungsstatus, sofern die API ihn bereitstellt. Seit v0.19.0 werden Confirmation-Abfragen auf die Station Locations des aktiven Logger-Profils begrenzt. ClubLog-Uploadstatus wird zusätzlich aus dem Wavelog-ADIF übernommen; empfangene Bestätigungen stammen bevorzugt aus der Confirmation-API.

### 9.1 Online-Modus

Die App prüft regelmäßig die konfigurierte Wavelog-API:

- erreichbar: `WAVELOG ONLINE`
- nicht erreichbar oder nicht konfiguriert: `LOCAL ONLY`

Bei aktivierter Option werden im laufenden Betrieb ausschließlich neue, noch nie verknüpfte `LOCAL ONLY`-QSOs gepusht. Ein fehlgeschlagener oder mehrdeutiger Upload wird nicht blind wiederholt. Änderungen, Downloads, Löschungen und Konflikte sind Aufgabe des vollständigen Syncs.

### 9.2 Delta-Sync beim Start oder Beenden

![Laufender automatischer Sync](screenshots/sync-progress-running.png)

Beim automatischen Delta-Sync werden ausschließlich neue lokale QSOs hochgeladen; Downloads, Änderungen, Löschungen, Konflikte und Integritätsabgleiche werden dabei nicht ausgeführt. Diese vollständigen Abgleichoperationen bleiben dem manuellen Sync vorbehalten. Ein Statusfenster sperrt die Bedienung. Beim Beenden werden CAT, DX-Cluster und UDP zuerst gestoppt, damit kein weiteres externes QSO eingeht.

![Abgeschlossener automatischer Sync](screenshots/sync-progress-complete.png)

Nach Abschluss zeigt das Fenster die Zusammenfassung. Erst **OK** gibt die App frei beziehungsweise beendet sie. Scheitert der Sync, bleiben die lokalen ADI-Daten erhalten und die Fehlermeldung wird im Fenster angezeigt. Ein Abbruch des Delta-Abschluss-Syncs setzt das Beenden unmittelbar fort.

### 9.3 Online-Logbücher (LoTW, eQSL.cc, Club Log, QRZ.com, QRZCQ)

![Online-Logbücher unter Schnittstellen](screenshots/interfaces-online-logbooks.png)

Unter **Schnittstellen → Online-Logbücher** verbindest du den Logger direkt mit deinen Online-Logbüchern, auch ganz ohne Wavelog. Jeder Dienst wird einzeln eingeschaltet, je Profil, und ist standardmäßig aus.

| Dienst | QSOs hochladen | Bestätigungen abholen | Du brauchst |
|---|---|---|---|
| LoTW | ja, über TQSL | ja | installiertes TQSL mit Zertifikat und Stationsstandort; für den Abruf Benutzername und Passwort |
| eQSL.cc | ja | ja, mit Karten | Benutzername und Passwort, bei mehreren Profilen den QTH-Nickname |
| Club Log | ja | ja, Übereinstimmungen mit dem Log der Gegenstation | persönliches Token |
| QRZ.com | ja | ja | API-Schlüssel des Logbuchs; laut QRZ.com ein Abo |
| QRZCQ | experimentell | nein | API-Schlüssel |

- **Club-Log-Token:** Auf clublog.org unter **Settings → API** eine Bezeichnung eintragen, **Test mode** nicht anhaken und **Create token** klicken. Das Token wird nur einmal angezeigt; kopiere es in den Logger. Gib es nicht weiter, jeder braucht sein eigenes.
- **Ab wann:** „QSOs hochladen ab“ steht beim ersten Einrichten auf heute. Für das ganze Logbuch das Feld leeren.
- **Von Hand:** **Logbuch & Sync → Online-Logs abgleichen** zeigt, wie viele QSOs je Dienst hochgeladen würden, und fragt nach. Bei „Nein“ werden nur Bestätigungen geholt.
- **Automatisch:** Auf Wunsch lädt der Logger alle 15 Minuten neue QSOs hoch und holt alle 12 Stunden Bestätigungen. Lehnt ein Dienst die Zugangsdaten ab, pausiert die Automatik für ihn, bis du die Zugangsdaten änderst oder ein Abgleich von Hand klappt. Bei Club Log hilft nur ein neues Token, weil Club Log wiederholte Fehlversuche sperrt.
- **Nur dein Rufzeichen:** Hochgeladen werden QSOs mit dem Stationsrufzeichen des Profils. Für DA6IT/P legst du ein eigenes Profil an.
- **Kein Voll-Sync:** Der Logger ändert und löscht bei den Diensten nichts. Änderst oder löschst du ein schon hochgeladenes QSO, musst du das beim Dienst selbst nachziehen.
- **Abgelehnte QSOs:** Markiere das QSO im Logbuch, der Grund steht darunter. „Abgelehnte QSOs erneut versuchen“ in den Einstellungen gibt sie wieder frei. „Unklar“ heißt: Die Antwort des Dienstes fehlte. Bei LoTW klärt das der nächste Abruf, dafür brauchst du dort Benutzername und Passwort.
- **QRZCQ** nimmt das Log nur in eine Warteschlange auf; ob jedes QSO angekommen ist, siehst du nur dort.

**Zusammen mit Wavelog:** Wavelog lädt selbst zu LoTW, eQSL.cc, Club Log und QRZ.com hoch. Damit nichts doppelt ankommt, lädt der Logger dort nichts hoch, solange im Profil Wavelog eingerichtet ist, und auch später keine QSOs, die einmal mit Wavelog verknüpft waren. Bestätigungen holt er trotzdem. **Ausnahme QRZCQ:** Diesen Dienst kennt Wavelog nicht, deshalb lädt der Logger dorthin auch zusammen mit Wavelog hoch. Richtest du Wavelog erst nachträglich ein, lädt Wavelog auch die schon vom Logger übertragenen QSOs hoch; die vier Dienste erkennen solche Dubletten.

**eQSL-Karten:** Wähle unter **Logbuch & Sync** ein QSO aus. Ist eine eQSL eingegangen, erscheint die Karte rechts in der Vorschau. Damit Platz dafür ist, blendet die Tabelle bei Bedarf einige Spalten aus; deren Inhalt steht dann in der Vorschau. **Vorschau ausblenden** schaltet sie ab. In kleinen Fenstern gibt es keine Vorschau, dort öffnet **eQSL-Karte** die große Ansicht. Darin blätterst du mit ◀ ▶ oder den Pfeiltasten.

**QSL-Album:** Der Menüpunkt zeigt alle empfangenen Karten als Bilderwand, neueste zuerst. Noch nicht geladene liegen als Umschlag bereit; ein Klick öffnet sie. eQSL.cc erlaubt höchstens sechs Karten pro Minute und keinen Abruf ganzer Eingänge, deshalb lädt der Logger nur Karten, die du auswählst. Jede Karte wird einmal geladen und bleibt offline verfügbar. Im Backup sind die Karten nicht enthalten, sie lassen sich neu laden.

![QSL-Album](screenshots/qsl-album.png)

### ADIF importieren und exportieren

Unter **Logbuch & Sync** kann ein ADIF-Log importiert oder das aktuelle Profil-Log exportiert werden. Vor einem Import legt die App eine Sicherung an, prüft Pflichtfelder, überspringt natürliche Dubletten und verifiziert die neu geschriebene Datei durch erneutes Einlesen.

Ab Version 0.17.0 verwendet jedes Profil genau eine fortlaufende ADI-Datei. Beim ersten Öffnen eines älteren Profils werden vorhandene Tagesdateien zuerst als ZIP gesichert, anschließend zusammengeführt und byte-semantisch geprüft. Erst nach erfolgreicher Prüfung verschiebt die App die alten Quelldateien in das Wiederherstellungsverzeichnis `.migration-backups`.

## 10. Statistiken

![Lokale Statistiken](screenshots/statistics.png)

![Statistik mit Weltkarte](screenshots/statistics-map.png)

Statistiken werden ausschließlich aus dem lokalen Logbuch berechnet. Filterbar sind Zeitraum und Operator. Unter **Bestätigt durch** legst du fest, welche Dienste als Bestätigung zählen (LoTW, QRZ, eQSL, ClubLog, optional DCL); die Auswahl gilt je Profil. Die Reiter:

- **Übersicht** – QSO-Anzahl, DXCC-Entities, Bänder, Modes, Länder, häufige Rufzeichen sowie Sync- und QSL-Status.
- **Reichweite** – Entfernung aus eigenem und fremdem Locator: ODX gesamt, je Band und je Betriebsart, Entfernungsklassen, Durchschnitt und Median je Band, die weitesten QSOs.
- **DXCC & Diplome** – DXCC gearbeitet/bestätigt je Band als sortierbare Tabelle, Kontinente, CQ- und ITU-Zonen, Locator-Felder, US-Staaten, IOTA und noch fehlende Zonen.
- **Zeit** – QSOs pro Monat und Jahr, nach Wochentag und als Uhrzeit-×-Band-Übersicht (UTC).
- **Signal** – Verteilung der gesendeten und empfangenen dB-Rapporte digitaler Modes, Durchschnitt je Band.
- **Karte** – alle Locator-Felder als Weltkarte oder als Großkreiskarte ab dem eigenen QTH mit Entfernungsringen; Farbe = Band, ausgefüllt = bestätigt. Beim Überfahren mit der Maus erscheinen Feld, Anzahl, Bänder und Rufzeichen.

Das DXCC-Land wird aus dem Rufzeichen (CTY.DAT) bestimmt, damit unterschiedliche Schreibweisen importierter QSOs ein Land nicht doppelt zählen.

## 11. CAT, Rotor und Hamlib

![CAT Setup](screenshots/cat-setup.png)

1. Funkgerätemodell auswählen.
2. Serielle Schnittstelle beziehungsweise Netzwerkziel und Baudrate eintragen.
3. Einstellungen speichern.
4. **CAT starten** oder zuerst **Verbindung testen**.

CAT startet nach jedem App-Start bewusst ausgeschaltet. Der Logger übernimmt Frequenz und Mode in normales Logging, Fast Log und Contest Logging. Ein Doppelklick auf einen DX-Spot stimmt den TRX ebenfalls ab.

Beim Stoppen von CAT, Profilwechsel und Programmende wird der von der App gestartete `rigctld`-Prozess beendet.


### Rotorsteuerung

Unter **Rotorsteuerung** im CAT Setup wird der Rotor separat über Hamlib `rotctld` verbunden. Zur Auswahl stehen die von Hamlib gelieferten Rotormodelle, eine Schnittstelle beziehungsweise ein COM-Port, Baudrate, lokaler `rotctld`-Port und Abfrageintervall. Der von der App gestartete Dienst lauscht nur auf `127.0.0.1`.

Zum Testen ohne Hardware kann **Hamlib Dummy [ID 1]** gewählt werden. Der Dummy simuliert Bewegung, sodass Live-Position, Ziel, Kompass und STOP geprüft werden können.

Sind eigener und fremder Locator bekannt, verwendet das QSO-Log die berechnete Peilung als Ziel. **Rotor drehen** startet die Bewegung erst nach einem ausdrücklichen Klick; **STOP** hält sie an. Ein Callbook-Lookup oder eine neu berechnete Peilung bewegt die Antenne niemals automatisch. Bei Az/El-Rotoren bleibt die zuletzt gelesene Elevation erhalten.

Beim Profilwechsel, Hamlib-Wechsel und Programmende wird die von der App gestartete Rotorsteuerung beendet.

### Wavelog-Verbindung für Funkgerät (ersetzt WaveLogGate)

Unter **CAT → Wavelog-Verbindung für Funkgerät** übernimmt der Logger die Aufgaben von WaveLogGate. **WaveLogGate vorher beenden**, weil beide dieselben Ports verwenden.

- **Frequenz und Modus an Wavelog senden:** Der Logger meldet nach jeder Änderung Frequenz, Modus und – falls im QSO-Formular eingetragen – die Sendeleistung an Wavelog. In Wavelog erscheint das Funkgerät unter dem eingetragenen Namen (Standard: „QSODesk“) in der Funkgeräteauswahl. Das API-v2-Token braucht dafür die Berechtigung **radio:write** (in Wavelog z. B. über die Vorlage „WaveLogGate“ erzeugen).
- **QSY aus Wavelog annehmen:** Ein Klick auf einen DX-Spot oder in die Bandmap von Wavelog stellt das Funkgerät über CAT ein (Port 54321). Optional wird auch der von Wavelog gemeldete Modus gesetzt (z. B. LSB/USB, CW, RTTY, Daten).
- **Live-Verbindung (WebSocket):** In Wavelog als Funkgerät **„Live - WebSocket“** wählen. Frequenz und Modus erscheinen dann ohne Verzögerung (Port 54322).
- **Rotor folgt der Peilung aus Wavelog:** Bei einer Rufzeichensuche bzw. Satellitenverfolgung in Wavelog dreht der Rotor auf die gemeldete Richtung. Voraussetzung: Rotor ist verbunden und die Live-Verbindung ist eingeschaltet.

Beide lokalen Dienste lauschen nur auf `127.0.0.1` und nehmen Anfragen ausschließlich von der in den Einstellungen eingetragenen Wavelog-Adresse an. Wird Wavelog im Browser auch unter einer anderen Adresse geöffnet (z. B. LAN-IP), diese unter **Weitere Wavelog-Adressen** ergänzen. Chrome und Edge fragen beim ersten Zugriff eventuell, ob die Seite auf Geräte im lokalen Netzwerk zugreifen darf – das bitte erlauben. Safari blockiert unverschlüsselte Verbindungen von HTTPS-Seiten zu `127.0.0.1`; dort funktionieren QSY und Live-WebSocket derzeit nicht, das Senden an Wavelog schon.

QSOs aus WSJT-X und anderen Programmen nimmt weiterhin **UDP Logging** entgegen und überträgt sie im Online-Modus an Wavelog.

### Hamlib aktualisieren

Unter Windows kann **Nach Update suchen** im CAT Setup jederzeit von Hand ausgeführt werden. Die App berücksichtigt ausschließlich stabile Hamlib-Versionen, lädt das offizielle Windows-x64-Paket aus dem Hamlib-GitHub-Release und prüft die von GitHub veröffentlichte SHA-256-Summe. Erst danach wird `rigctld --version` als Funktionstest ausgeführt und die neue Laufzeit aktiviert. Laufende CAT- und Rotorverbindungen werden vorher beendet.

Die zuvor verwendete Laufzeit bleibt als Rückfallkopie erhalten. Mit **Vorherige Version wiederherstellen** lassen sich aktuelle und vorige Version wieder tauschen, falls ein Funkgerät mit der neuen Hamlib-Version schlechter arbeitet. Logger-Profile, CAT-Einstellungen und QSOs werden dabei nicht verändert.

Unter Linux und macOS bleibt Hamlib Bestandteil des jeweiligen App-Pakets, weil dort plattform- und architekturspezifisch gebaut beziehungsweise signiert werden muss. Dort erfolgt das Hamlib-Update deshalb weiterhin mit einem normalen App-Update.

### FLRig im Netzwerk

![FLRig-Adresse und automatische Suche](screenshots/cat-flrig.png)

Wähle als Funkgerät **FLRig**. Das Feld für die serielle Schnittstelle wird dann zu **FLRig-Adresse (IP/Hostname:Port)**. Die Standardadresse ist `127.0.0.1:12345`, wenn FLRig auf demselben Rechner läuft.

- Die Adresse kann jederzeit direkt von Hand eingetragen oder geändert werden.
- **FLRig suchen** prüft zuerst den eigenen Rechner und danach begrenzt die privaten lokalen IPv4-Netze auf dem FLRig-Standardport sowie einem bereits manuell eingetragenen Port.
- Ein Treffer wird nur übernommen, wenn der XML-RPC-Dienst von FLRig tatsächlich antwortet; ein lediglich offener Port genügt nicht.
- Nach der Auswahl die CAT-Einstellungen speichern oder die Verbindung direkt testen.

Die Netzwerksuche startet nur durch einen Klick auf **FLRig suchen**. Wird nichts gefunden, bleibt die manuelle Eingabe vollständig nutzbar. Bei einer Firewall, einem anderen Subnetz, IPv6 oder einem ungewöhnlichen Port trage die Adresse daher direkt ein. FLRig muss seinen XML-RPC-Dienst für die gewünschte Netzwerkschnittstelle bereitstellen.

### TUNE / ATU

Der TUNE-Knopf im QSO-Fenster sendet nach einer Sicherheitsabfrage den Hamlib-Tunerbefehl. Während der Vorgang läuft, ist der Knopf rot und deaktiviert; danach wird er wieder neutral. Die App schaltet PTT nicht selbst ein. Ob und wie der Befehl arbeitet, hängt von Funkgerät, Firmware und Hamlib-Unterstützung ab.

## 12. DX Cluster

![DX Cluster](screenshots/dx-cluster.png)

Der Empfangsserver ist standardmäßig `dxcluster.afu-tools.de:7300`. Die Verbindung wird nach jedem App-Start manuell hergestellt und benötigt Internet.

Funktionen:

- Live-Spots ohne manuelles Neuladen
- Zeitraum standardmäßig 30 Minuten
- Filter nach Band, Mode und Spotter-Region
- Sortierung über jede Tabellenüberschrift
- Offline-Ländererkennung für DX und Spotter
- Tabelle mit festen Spalten (UTC, DX-Rufzeichen, DX-Land, Gearbeitet, MHz, Band, Mode, Spotter, Spotter-Land, Kommentar); neue Spots werden eingefügt, ohne dass Auswahl oder Scrollposition springen
- hellblaue Markierung neuer Spots (jünger als 2 Minuten)
- grüne Schrift für bereits gearbeitetes Rufzeichen oder Land; die Spalte **Gearbeitet** zeigt „✓ Call“ bzw. „✓ Land“

Worked-Markierungen vergleichen immer **Band und Mode**. Ein 20-m-FT8-QSO markiert daher keinen 20-m-USB-Spot und kein QSO auf 15 m.

Fehlt der Mode, wertet die App Kommentar, typische FT8-Frequenzen und eindeutige IARU-Region-1-Bandplanbereiche aus. Mehrdeutiges SSB wird bandabhängig als LSB oder USB behandelt.

- **Doppelklick oder Enter:** TRX auf Frequenz und Mode abstimmen; kein Seitenwechsel
- **QSO übernehmen:** ausgewählten Spot in das QSO-Formular übertragen
- **QRZ.com öffnen:** QRZ.com-Seite des ausgewählten Spot-Rufzeichens im Browser öffnen
- **DX-Spot senden:** aktuellen QSO-Kandidaten über die getrennte DXSpider-Verbindung melden. Nach dem Speichern und Leeren des Formulars bleibt das letzte QSO als eigener Spot-Kandidat erhalten.

### 12.1 Live DXpeditionen

Die Seite **Live DXpeditionen** zeigt nur DXpeditionen, die in den **letzten 30 Minuten** gespottet wurden – je aktivem Band und Mode eine Zeile mit Frequenz, „Spot vor“, Land, Richtung und Entfernung vom eigenen Locator (aus dem Grid der DXpedition, sonst ca. aus dem CTY.DAT-Mittelpunkt des Landes) und Enddatum.

Quellen: der DXpedition-Kalender von DA6IT.de (Rufzeichen, Varianten, Zeitraum, QSL-Weg, Infos) und dessen Spot-Übersicht (letzter Spot je Band der letzten Stunde), zusätzlich die Spots der eigenen DX-Cluster-Verbindung, falls verbunden. Abgerufen wird nur, solange die Seite offen ist: die Spots jede Minute, der Kalender alle drei Stunden; **Jede Minute automatisch aktualisieren** lässt sich abschalten. Ohne Internet bleibt der zuletzt geladene Kalender erhalten.

Die Spalte **Status** vergleicht mit dem lokalen Logbuch (Rufzeichen samt Varianten, DXCC-Land, je Band und Mode):

- **Neues DXCC!** (rot): Das DXCC ist noch auf keinem Band gearbeitet.
- **Neu auf Band/Mode** (orange): Das Land fehlt auf diesem Band in diesem Mode.
- **DXCC ✓, Call neu** (blau): Das DXCC ist auf Band und Mode schon gearbeitet, aber nicht diese DXpedition.
- **✓ gearbeitet** (grün): Diese DXpedition ist auf Band und Mode schon im Log.

**Gearbeitet** listet alle Bänder/Modes, auf denen die DXpedition schon im Log steht. **Nur noch nicht gearbeitete** blendet grüne Zeilen aus. Standardmäßig steht der aktuellste Spot oben; ein Klick auf eine Spaltenüberschrift sortiert danach, ein zweiter Klick dreht die Reihenfolge um. Doppelklick oder Enter stimmt den TRX per CAT ab, **QSO übernehmen** füllt das QSO-Formular, **QRZ.com öffnen** zeigt die QRZ-Seite. Unter der Tabelle stehen Zeitraum, IOTA, QSL-Weg und Infos der ausgewählten DXpedition.

### 12.2 DX-Alarm

![DX-Alarm einrichten](screenshots/settings-dx-alarm.png)

Der **DX-Alarm** meldet per Systemhinweis, wenn ein Spot etwas Neues für das Logbuch des aktiven Profils bringt. Er ist standardmäßig **aus** und wird unter **Einstellungen → DX-Alarm** oder direkt mit dem Schalter **DX-Alarm** unter der Spot-Tabelle (DX Cluster) bzw. unter der Tabelle der Live DXpeditionen eingeschaltet. Die Einstellungen gelten pro Profil und sofort.

- **Neues DXCC** (Standard an): Das DXCC ist noch auf keinem Band und in keinem Mode gearbeitet.
- **Neues Band** (Standard an): Das DXCC ist gearbeitet, aber nicht auf diesem Band.
- **Neuer Mode** (Standard aus): Das DXCC ist auf diesem Band gearbeitet, aber nicht in diesem Mode. SSB, USB und LSB zählen als ein Mode, FT8 und FT4 getrennt.

Das DXCC wird wie in der Spalte **Gearbeitet** per CTY.DAT aus dem Rufzeichen bestimmt (auch bei `EA8/DL1ABC`), das gespeicherte Land nur ersatzweise. Pro Spot gibt es höchstens einen Hinweis, z. B. „DX-Alarm: neues DXCC – 5H1LM · 20m CW · 14.025 MHz · Tanzania“.

Quellen: die Spots der eigenen DX-Cluster-Verbindung beim Eintreffen (ohne zusätzlichen Abruf) und die **Live DXpeditionen** – bei eingeschaltetem Alarm lädt der Logger die Spot-Übersicht von DA6IT.de alle 5 Minuten im Hintergrund, auch wenn die Seite nicht offen ist. Beide Quellen und die Filter für Bänder (160 m – 6 m) und Betriebsarten (CW, SSB, FT8/FT4, andere Digi) lassen sich einzeln abschalten.

Gleicher Call auf gleichem Band und Mode meldet sich höchstens alle 30 Minuten. Ignoriert werden Cluster-Spots älter als 10 Minuten (beim Verbinden liefert der Cluster ältere Spots nach), das eigene Rufzeichen und alle Spots, solange das Logbuch nach Start oder Profilwechsel noch lädt. Ohne Internet, bei getrenntem Cluster oder wenn DA6IT.de nicht antwortet, erscheint keine Fehlermeldung – es gibt dann einfach keine Alarme. Die Statuszeile in der DX-Alarm-Karte zeigt, wann zuletzt geprüft wurde, ob die DXpeditionen erreichbar sind und den letzten Alarm.

### 12.3 Funkwetter (HamQSL)

Rechts oben unter der Profilauswahl zeigt eine kompakte Zeile das aktuelle Funkwetter auf jeder Seite: **SFI · K · A** (K ab 4 gelb, ab 5 rot) und je einen Ampelpunkt für die HamQSL-Bandgruppen **80-40, 30-20, 17-15 und 12-10** (grün = gut, gelb = mittel, rot = schlecht, grau = unbekannt). Ob die Tag- oder die Nachtwerte gelten, entscheidet der Sonnenstand am eigenen Locator des Profils (Tag bis 6° unter dem Horizont); ohne Locator gilt 06–18 UTC als Tag. In schmalen Fenstern entfallen zuerst die Bandbeschriftungen, dann die Punkte.

Der Tooltip (Maus über der Zeile) zeigt alle Werte: SFI, Sonnenflecken, A- und K-Index, Röntgen, Sonnenwind, Erdmagnetfeld, Rauschen, Polarlicht, die Bandbedingungen für Tag und Nacht, den HamQSL-Stand (GMT), wann zuletzt abgerufen wurde, und die Quelle „Daten: N0NBH · hamqsl.com“. Rechtsklick: **jetzt aktualisieren**, **ausblenden** oder die Einstellungen öffnen.

Das Funkwetter ist **standardmäßig an** und lädt höchstens **stündlich** den öffentlichen Feed von `hamqsl.com`. Abschalten unter **Einstellungen → Allgemein → Funkwetter anzeigen** – dann gibt es keinen Abruf und keinen Timer mehr. Ohne Internet erscheint keine Meldung: Die Zeile zeigt die zuletzt geladenen Werte (grau, wenn älter als 3 Stunden), der Tooltip „zuletzt aktualisiert vor … · offline“.

**SFI, A- und K-Index in neue QSOs eintragen** (standardmäßig an, nur bei eingeschaltetem Funkwetter): Beim Speichern im QSO-Formular, im Fast Log, im Contest Logging und bei UDP-QSOs von WSJT-X/WS werden die ADIF-Felder `SFI`, `A_INDEX` und `K_INDEX` eingetragen – nur wenn die Daten frisch sind (höchstens 3 Stunden alt) und die QSO-Zeit höchstens 3 Stunden von jetzt abweicht. Vorhandene Werte werden nie überschrieben; ADIF-Import, Wavelog-Abgleich und WSJT-X/WS-Dateisync tragen nichts ein. Die Werte bleiben in der ADI-Datei und im Export erhalten und werden beim Hochladen eines neuen QSOs an Wavelog mitgeschickt (eine spätere Bearbeitung ändert sie in Wavelog nicht).

## 13. UDP Logging / WSJT-X

![UDP Logging](screenshots/udp-logging.png)

Unterstützt werden:

- das native WSJT-X-Protokoll für geloggte Kontakte
- vollständige ADIF-Datensätze mit `<EOR>` per UDP
- Duplikatschutz bei mehrfach gesendeten identischen QSOs

Empfohlene lokale Bind-Adresse ist `127.0.0.1`. Der Port ist frei wählbar und muss im sendenden Programm identisch sein. Ist der primäre WSJT-X-Port bereits belegt, kann der sekundäre „logged contact ADIF broadcast“ auf einen anderen freien Port zeigen.

**UDP Logging beim App-Start und Profilwechsel automatisch starten** ist profilbezogen. Beim Profilwechsel beendet der Logger zuerst den Listener des bisherigen Profils und startet anschließend den Listener des neuen Profils mit dessen eigener Bind-Adresse und Portnummer, sofern die Option dort aktiviert ist. Eingehende QSOs werden sofort lokal gespeichert und erscheinen als `LOCAL ONLY`; der normale Online-Modus beziehungsweise Sync übernimmt die spätere Übertragung.

Beim nativen WSJT-X-Protokoll verarbeitet der Logger zusätzlich die laufenden Statuspakete. Dafür muss der **primäre UDP-Server** von WSJT-X auf dieselbe Adresse und denselben Port wie der Logger zeigen; der sekundäre ADIF-Broadcast überträgt nur abgeschlossene QSOs und enthält keine Live-Statuspakete. Sobald in WSJT-X ein DX-Rufzeichen gewählt ist, werden Rufzeichen, Locator, Frequenz, Band, Mode und der aktuelle Report in das normale QSO-Formular gespiegelt. Dadurch stehen auch Callbook-Foto, Name, QTH und lokale Worked-Historie bereits während des QSOs zur Verfügung. Liegen sowohl der eigene Profil-Locator als auch der Locator der Gegenstation vor, zeigt der Callbook-Bereich zusätzlich die offline berechnete ungefähre Entfernung und Peilung an. Ein Statuspaket speichert ausdrücklich noch nichts: Erst die Bestätigung in WSJT-X und das danach gesendete `QSO Logged`-Paket erzeugen den lokalen ADI-Eintrag. Anschließend wird das Formular automatisch geleert. Eine gleichzeitig vorhandene manuelle Formulareingabe für ein anderes Rufzeichen wird nicht überschrieben.

Fehlen bei einem über WSJT-X oder den ADIF/UDP-Broadcast empfangenen QSO Name, Locator oder QTH, ergänzt der Logger diese Angaben im Hintergrund über die unter **Schnittstellen → Callbook** gewählte Quelle. Bereits vom sendenden Programm gelieferte Werte werden niemals überschrieben. Das QSO wird aus Sicherheitsgründen vor der Abfrage lokal gespeichert; ohne Internet oder bei einem Lookup-Fehler bleibt es unverändert erhalten. Die automatische Ergänzung folgt der Einstellung **Bei vollständigem Rufzeichen automatisch abfragen**. Ein Batch-ADIF-Import löst bewusst keine massenhaften Online-Abfragen aus.

## 14. Lokale Daten sichern und wiederherstellen

Unter **Einstellungen → Allgemein → Daten & Backup** erstellt **Backup erstellen** ein portables ZIP. Enthalten sind alle Logger-Profile, app-weiten Einstellungen, profilbezogenen Datenbanken und auch ADI-Dateien aus extern gewählten Logverzeichnissen. Weil gespeicherte Tokens und Passwörter enthalten sein können, muss das ZIP wie ein Zugangsschlüssel geschützt aufbewahrt werden.

**Backup wiederherstellen** prüft Inhalt, Format, Pfade und Größenlimits, zeigt Herkunft und Profilzahl an und verlangt eine ausdrückliche Bestätigung. Vor jeder Wiederherstellung erzeugt die App automatisch ein zweites Sicherheitsbackup des aktuellen Zustands. Die wiederhergestellten ADI-Dateien landen anschließend in sicheren profilbezogenen Logverzeichnissen. Nach erfolgreicher Wiederherstellung schließt sich die App und muss neu gestartet werden.

Eine einzelne ADI-Datei darf bei geschlossener App ersetzt oder aus einer Sicherung zurückkopiert werden. Niemals nur die SQLite-Datei als QSO-Sicherung behandeln – ADI ist das primäre Logbuch.

## 15. Updates

Beim Start prüft die App im Hintergrund, ob ein neueres GitHub-Release vorhanden ist. Ohne Internet erscheint keine Fehlermeldung. Nach Zustimmung lädt die App ausschließlich das zum System passende HTTPS-Paket und verifiziert es gegen die im Release veröffentlichte SHA-256-Prüfsumme. Unter Windows ermittelt der Bootstrapper den exakten Pfad und Dateinamen der tatsächlich gestarteten EXE. Ein Helfer ersetzt nach dem sauberen Beenden genau diese Datei und startet sie am selben Ort mit demselben individuellen Namen neu. Download und Rückfallkopie werden im geschützten Update-Ordner verwaltet. Auf macOS und Linux wird das geprüfte Paket gespeichert und anschließend mit dem üblichen Systemweg installiert.

Beim ersten Start einer neuen Version erscheint einmalig **Was ist neu?**. Die Hinweise können später unter **Einstellungen → Allgemein** erneut geöffnet werden.

## 16. Datenschutz und Netzwerkzugriffe

Offline verfügbar sind QSO-Erfassung, ADI-Speicherung, Profile, Statistiken, CTY.DAT-Ländererkennung und die lokale Logbuchansicht.

Netzwerk können aktivierte, konfigurierte oder ausdrücklich gestartete Funktionen verwenden:

- Wavelog-Erreichbarkeitsprüfung und Sync
- Wavelog- oder QRZ-Callbook
- DA6IT.de QSL Card Manager
- Download der eQSL-Mitgliederliste für lokale QSL-Empfehlungen
- eingeschaltete Online-Logbücher (LoTW, eQSL.cc, Club Log, QRZ.com, QRZCQ)
- pseudonyme Nutzungsstatistik nach Bestätigung des Erststart-Hinweises
- DX-Cluster-Empfang und Spotversand
- Seite **Live DXpeditionen**: Abruf des DXpedition-Kalenders und der Spot-Übersicht von `da6it.de` (nur solange die Seite offen ist, abschaltbar; es werden keine Profil- oder QSO-Daten gesendet)
- **DX-Alarm** (standardmäßig aus): bei eingeschaltetem Alarm derselbe Abruf von `da6it.de` alle 5 Minuten im Hintergrund, auch bei geschlossener Seite (Quelle „Live DXpeditionen“ abschaltbar)
- **Funkwetter** (standardmäßig an, abschaltbar unter **Einstellungen → Allgemein**): höchstens stündlich ein normaler Abruf des öffentlichen HamQSL-Feeds von `hamqsl.com` (N0NBH); es werden keine Rufzeichen, Locator-, Profil- oder QSO-Daten gesendet
- Release-Prüfung
- einmalige Windows-Runtime-Einrichtung

Zugangsdaten und Benutzerdaten gehören nicht in Git, Screenshots oder Fehlermeldungen. Das Dokumentations-Screenshot-Skript verwendet deshalb immer ein temporäres Demo-Profil.

## 17. Fehlerhilfe

Typische Ursachen und Diagnosepfade stehen in [TROUBLESHOOTING.md](TROUBLESHOOTING.md). Hilfreich sind Betriebssystem, App-Version, Funkgerät, Verbindungsart und der genaue Meldungstext. API-Tokens und Passwörter vor dem Teilen immer entfernen.

Die vollständige Bildübersicht steht in der [Screenshot-Galerie](SCREENSHOTS.md).

## DA6IT.de QSL Card Manager

![QSL Card Manager](screenshots/qsl-card-manager.png)


Unter **Schnittstellen → QSL Card Manager** wird der Connection Key hinterlegt. Im **QSL Card Manager** werden QSOs synchronisiert, Motive geladen und pro Stationsprofil ausgewählt. **Vorschau** rendert die Karte lokal.

Im Bereich **Logbuch & Sync** versendet **QSL E-Mail senden** ein einzelnes markiertes QSO direkt. Mehrere mit Strg/Shift markierte QSOs werden an die serverseitige DA6IT.de Mail-Queue übergeben.

Die Spalte **E-Mail QSL** zeigt `✅`, wenn der Server die Mail als versendet führt. Das bedeutet nicht, dass Zustellung oder Lesen bestätigt wurden.

### QSL-Empfehlungen

![QSL-Empfehlungen](screenshots/qsl-recommendations.png)


Der QSL Card Manager lädt die eQSL-Mitgliederliste lokal und zeigt E-Mail-QSL-Empfehlungen nur für QSOs, für die eine nutzbare E-Mail-Adresse bekannt ist. Ein eQSL-Eintrag mit einem Log-Upload innerhalb der letzten sechs Monate gilt als aktiv und wird nicht empfohlen. Fehlt der Eintrag oder liegt der letzte Upload länger zurück, kann das QSO als Empfehlung erscheinen. Bereits versendete oder laufende/queued QSL-Mails werden ausgeblendet.

Die Empfehlung versendet niemals automatisch. Erst **QSL per E-Mail senden** startet den bestehenden DA6IT.de-QSL-Versandweg mit serverseitiger QRZ-Empfängerprüfung.

### Private Kontrollkopie

Unter **Schnittstellen → QSL Card Manager** kann optional **Kontrollkopie an mich senden** aktiviert und eine E-Mail-Adresse hinterlegt werden. Die Kopie wird serverseitig privat per BCC mit derselben QSL-Karte versendet; die Gegenstation sieht die Kontrolladresse nicht.

Die bereits bestätigte QSL-Account-E-Mail kann direkt verwendet werden. Bei einer anderen Adresse sendet DA6IT.de eine Freigabemail an die QSL-Account-Adresse. Erst nach dieser Freigabe wird die neue Kontrolladresse aktiv.

### Automatischer QSL-Abgleich

Nach der einmaligen Einrichtung verwendet der Logger den lokalen QSL-Cache sofort und gleicht neue QSOs, QSL-Status sowie Motive automatisch im Hintergrund ab. Bei einem Profilwechsel wird das passende Motiv/Layout automatisch aktualisiert. Offline-Logging bleibt unabhängig davon nutzbar.

Unter **Schnittstellen → QSL Card Manager** kann optional eine private **Kontrollkopie** aktiviert und eine eigene bestätigte E-Mail-Adresse hinterlegt werden. Die Gegenstation sieht diese Kontrolladresse nicht.

Der automatische Hintergrundabgleich versendet niemals selbstständig QSL-Mails. Der Versand benötigt weiterhin eine ausdrückliche Benutzeraktion.

### QSL Card Manager – Workflow

Nach dem einmaligen Hinterlegen des QSL-Verbindungsschlüssels arbeitet die QSL-Integration im Normalbetrieb automatisch. Vorhandene lokale QSL-Daten und Motive werden sofort aus dem Cache verwendet; anschließend aktualisiert die App neue QSO-Zuordnungen, Status und Motive im Hintergrund.

Ein neu gespeichertes QSO wird automatisch zum QSL-System ergänzt und erhält seine `qsoUid`. Wird unmittelbar danach eine QSL versendet und die Zuordnung fehlt noch, synchronisiert der Logger genau dieses QSO automatisch vor dem Versand.

Bei einem Profilwechsel wird das passende QSL-Motiv samt persönlicher Feldpositionen automatisch aktualisiert. Der manuelle QSL-Sync bleibt als Force-Refresh verfügbar.

Optional kann unter **Schnittstellen → QSL Card Manager** eine private Kontrollkopie aktiviert werden. Die dort hinterlegte bestätigte eigene E-Mail-Adresse ist für die Gegenstation nicht sichtbar.

Der automatische Hintergrundabgleich versendet niemals QSL-Mails. Jede QSL-Mail erfordert weiterhin eine ausdrückliche Benutzeraktion.
