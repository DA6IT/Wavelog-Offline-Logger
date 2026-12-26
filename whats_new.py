from __future__ import annotations


# User-facing release copy only: describe what improves for the user.
# Avoid internal implementation terms, module names, APIs and developer jargon.

WHATS_NEW: dict[str, tuple[str, ...]] = {

    "1.0.0": (
        "Neuer Name: Aus dem Wavelog Offline Logger wird DA6IT QSODesk, denn er ist längst ein vollwertiges Logbuch, mit und ohne Wavelog. Deine Profile, QSOs und Einstellungen bleiben, wie sie sind.",
        "Online-Logbücher auch ohne Wavelog: Der Logger lädt deine QSOs direkt zu LoTW (über TQSL), eQSL.cc, Club Log, QRZ.com und testweise QRZCQ hoch und holt Bestätigungen von LoTW, eQSL.cc, Club Log und QRZ.com ab. Standardmäßig ist alles aus.",
        "Neuer Menüpunkt „Schnittstellen“: Wavelog, Online-Logbücher, Callbook, QSL Card Manager, WSJT-X/WS und DX-Spotter richtest du jetzt an einer Stelle ein. Deine bisherigen Einstellungen bleiben erhalten.",
        "Keine doppelten Uploads: Nutzt du Wavelog, übernimmt Wavelog das Hochladen wie bisher. Der Logger holt dann nur Bestätigungen ab. Nur zu QRZCQ, das Wavelog nicht kennt, lädt der Logger auch dann selbst hoch.",
        "eQSL-Karten ansehen: Wähle im Logbuch ein QSO aus, und die Karte erscheint direkt daneben. Im neuen QSL-Album liegen alle Karten als Bilderwand, ungeöffnete als Umschlag zum Anklicken.",
        "Cabrillo für Conteste: Auf der Contest-Seite erzeugst du jetzt die Datei für die Auswertung, mit Vorschau und Prüfung. Für DARC-Conteste trägst du deinen DOK ein, er steht dann an der richtigen Stelle.",
    ),
    "0.26.0": (
        "Die Statistik hat jetzt Reiter: Reichweite (ODX, Entfernungen je Band), DXCC & Diplome (DXCC je Band, Kontinente, CQ-/ITU-Zonen, Locator-Felder, US-Staaten, IOTA), Zeit (Monate, Wochentage, Uhrzeit × Band), Signal (Rapporte) und eine Karte deiner QSOs – als Weltkarte oder als Großkreiskarte ab deinem QTH. Welche Dienste als Bestätigung zählen (LoTW, QRZ, eQSL, ClubLog, DCL), stellst du selbst ein.",
        "Funkwetter oben im Fenster: SFI, K- und A-Index und eine Ampel je Bandgruppe für Tag oder Nacht an deinem QTH, Details beim Überfahren (Daten: N0NBH · hamqsl.com). Neu geloggte QSOs bekommen SFI, A- und K-Index automatisch eingetragen. Beides lässt sich unter Einstellungen → Allgemein abschalten.",
        "WSJT-X/WS-Abgleich: Hat WS ein QSO mehrfach geloggt (z. B. nach einem wiederholten RR73), wird daraus kein zusätzliches QSO mehr – weder im Logbuch noch in Wavelog. Ein zweites, echtes QSO mit derselben Station, das einige Minuten später mit anderen Rapporten geloggt wurde, bleibt erhalten.",
        "Im Sync-Ergebnis heißt es jetzt „QSL-Status geprüft“: Die Zahl nennt die QSOs, deren QSL-Status abgefragt wurde, nicht zu übertragende Änderungen.",
    ),
    "0.25.0": (
        "DX-Alarm (standardmäßig aus): Systemhinweis bei neuem DXCC, neuem Band oder optional neuem Mode – aus deinem DX Cluster und den Live DXpeditionen, geprüft gegen dein Logbuch. Schalter unter Einstellungen → DX-Alarm und direkt auf den Seiten DX Cluster und Live DXpeditionen; offline gibt es keine Fehlermeldungen.",
        "Nur noch ein Logger gleichzeitig: Ein zweiter Start holt das offene Fenster nach vorne. Ist beim Start ein Port belegt (z. B. 2237 für UDP Logging), zeigt ein Hinweis oben, welcher und warum. Ein an die Taskleiste angeheftetes Fenster startet den Logger jetzt richtig.",
        "Bereit für Wavelog 3.2.6: Der Abgleich übernimmt die neuen Wavelog-Felder ohne Massen-Änderungen (nur abweichende Sendeleistungen landen zur Entscheidung im Konflikt), löscht keine lokalen Operator-, Contest- oder Leistungsangaben mehr und überschreibt beim Bearbeiten keine eigenen Referenzen (POTA/SOTA/WWFF, Locator) des QSOs in Wavelog.",
        "Benachrichtigungen über ein neu geloggtes QSO tragen unter Windows jetzt den Namen und das Logo des DA6IT.de Wavelog Offline Loggers statt „Python“.",
    ),
    "0.24.0": (
        "Neue Seite „Live DXpeditionen“: Sie zeigt nur DXpeditionen, die gerade aktiv sind (in den letzten 30 Minuten gespottet) – mit Band, Mode, Frequenz, Richtung und Entfernung und ob du sie auf diesem Band schon gearbeitet hast. Der aktuellste Spot steht oben, jede Spalte ist sortierbar; Doppelklick stimmt den TRX ab.",
        "WS (früher WSJT-X Improved) wird beim Datei-Abgleich automatisch gefunden, auch mehrere Instanzen wie „WS - DA6IT“. Abgleichen geht jetzt mit dem Knopf „WSJT-X / WS abgleichen“ unter Logbuch & Sync.",
        "Das Logbuch lässt sich jetzt filtern: nach Band, Mode, Zeitraum, Land, QSL-Status und Sync-Status – auch zusammen mit der Rufzeichensuche. Die gefilterten QSOs können direkt als ADIF exportiert werden.",
        "Beim WSJT-X/WS-Abgleich bleiben nur noch die letzten 10 Sicherungskopien der Logdatei (und je eine pro Tag der letzten Woche) erhalten.",
        "Die Liste der empfangenen DX-Spots ist jetzt eine ruhige Tabelle mit festen Spalten und der neuen Spalte „Gearbeitet“. Neue Spots verschieben weder Auswahl noch Scrollposition; Enter stimmt den TRX ab.",
        "Im Logbuch gibt es jetzt ein Suchfeld für Rufzeichen: Die Liste zeigt sofort nur noch passende QSOs, auch bei Teilen eines Rufzeichens wie „DL1“. Mit * und ? lassen sich Platzhalter verwenden, Strg+F springt ins Suchfeld und Esc leert die Suche.",
    ),
    "0.23.0": (
        "WaveLogGate wird nicht mehr gebraucht: Der Logger zeigt Wavelog Frequenz und Modus des Funkgeräts an, ein Klick auf einen DX-Spot oder die Bandmap in Wavelog stellt das Funkgerät ein, und der Rotor kann auf Wunsch der Peilung aus Wavelog folgen. Einschalten unter CAT → Wavelog-Verbindung für Funkgerät.",
        "Beim Bearbeiten, Löschen, Importieren und Abgleichen bleiben jetzt alle Angaben eines QSOs erhalten, auch Felder wie DOK, IOTA, Satellit, SIG oder QSL-Hinweise, die der Logger nicht selbst anzeigt.",
        "Der Wavelog-Abgleich ergänzt QSOs, statt sie zu ersetzen: Angaben, die Wavelog nicht mitliefert (zum Beispiel Sendeleistung oder QSO-Ende), gehen nicht mehr verloren. Früher verlorene Angaben wie DOK oder IOTA holt der erste Abgleich aus Wavelog zurück.",
        "Satelliten-QSOs, DOK, IOTA, SIG, Bundesland/County und das QSO-Ende werden jetzt mit nach Wavelog übertragen und von dort übernommen.",
        "Mehr Sicherheit beim Abgleich: Ein QSO wird lokal erst gelöscht, wenn Wavelog die Löschung einzeln bestätigt. Fehlen auf einmal ungewöhnlich viele QSOs, fragt der Logger nach, bevor er etwas löscht.",
        "QSOs kurz vor und nach Mitternacht UTC werden beim Abgleich zuverlässig wiedererkannt, statt doppelt angelegt zu werden.",
        "Die Verbindung zu Wavelog-Servern, die das API-Token nicht weiterreichen (Meldung „Missing API token“), funktioniert jetzt ebenfalls.",
    ),
    "0.22.0": (
        "Große Logbücher laden und aktualisieren deutlich schneller; das Bearbeiten und Löschen einzelner QSOs reagiert auch bei vielen tausend Einträgen sofort.",
        "Der vollständige Wavelog-Abgleich ist bei großen Logbüchern erheblich schneller, besonders beim ersten Herunterladen eines bestehenden Wavelog-Logbuchs.",
        "Beim vollständigen Abgleich werden die Daten von Wavelog nicht mehr unnötig doppelt geladen, wenn keine lokalen Änderungen übertragen wurden.",
        "Die DX-Cluster-Liste bleibt auch bei sehr vielen eingehenden Spots flüssig, und die Länderzuordnung von Rufzeichen ist spürbar schneller.",
        "Der WSJT-X-Abgleich übernimmt viele neue QSOs auf einmal schneller, und das Logbuch wird beim Speichern noch robuster gegen Stromausfälle geschützt.",
        "Das Programm startet bei großen Logbüchern schneller, und die Oberfläche bleibt beim Speichern, Löschen, Ändern der Fenstergröße und in der Statistik flüssiger.",
    ),
    "0.21.1": (
        "Der automatische Wavelog-Abgleich beim Start und Beenden überträgt jetzt nur neue lokale QSOs und ist dadurch schneller.",
        "Der vollständige Abgleich mit Integritätsprüfung bleibt jederzeit bewusst manuell verfügbar.",
        "Bestehende automatische Sync-Einstellungen werden sicher auf die neuen Schnellabgleiche übertragen.",
        "Fortschritt und Ergebnis des Schnellabgleichs werden angezeigt; ein abgebrochener vollständiger Abgleich kann mit seinem gespeicherten Stand fortgesetzt werden.",
        "Synchronisations-Snapshots schützen lokale Änderungen und Konflikte; QSL-Status bleibt vom QSO-Abgleich getrennt.",
    ),
    "0.21.0": (
        "Im DX-Cluster und beim QSO-Log lässt sich das aktuelle Rufzeichen jetzt direkt auf QRZ.com öffnen.",
        "Der QSL Card Manager zeigt E-Mail-QSL-Empfehlungen, wenn eine Gegenstation bei eQSL nicht gefunden wird oder dort seit mehr als sechs Monaten kein aktueller Log-Upload erkennbar ist und eine E-Mail-Adresse verfügbar ist.",
        "Die eQSL-Mitgliederliste wird lokal gecacht und ausgewertet; QSL-Empfehlungen lösen niemals automatisch einen Versand aus.",
        "Der QSL-Bereich wurde deutlich kompakter gestaltet, damit die Empfehlungsliste wesentlich mehr Platz erhält.",
        "Eine datensparsame pseudonyme Nutzungsstatistik kann höchstens einmal täglich Installations-ID, Version und Betriebssystem melden. Sie lässt sich abschalten und die gespeicherten Statistikdaten können direkt aus der App gelöscht werden.",
    ),
    "0.20.2": (
        "Der automatische Wavelog-Abgleich lässt sich jetzt verzögert ausführen; standardmäßig werden neue QSOs nach fünf Minuten gesammelt übertragen.",
        "Mehrere QSOs können gemeinsam ausgewählt und deutlich schneller gelöscht werden. Bei bereits synchronisierten QSOs warnt der Logger klar vor der späteren Löschung in Wavelog.",
        "Der Dublettenschutz für WSJT-X und externe digitale Logs wurde erweitert, damit wiederholte Abschlussmeldungen nicht unnötig doppelte oder dreifache QSOs erzeugen.",
        "Auch bereits doppelte Einträge in einer WSJT-X-Logdatei werden beim Import zuverlässiger erkannt und übersprungen.",
        "Vielen Dank an DO1DX für das hilfreiche Feedback und die Praxishinweise zu diesen Verbesserungen.",
    ),
    "0.20.1": (
        "Die Vorschau von QSL-Karten wurde verbessert, damit sie noch zuverlässiger der später versendeten Karte entspricht.",
        "Änderungen an bereits bekannten QSOs werden jetzt zuverlässiger mit dem QSL Card Manager abgeglichen.",
        "Die automatische Aktualisierung von QSL-Informationen wurde für große Logbücher optimiert.",
        "Sicherung und Wiederherstellung deiner Logger-Daten wurden sicherer und zuverlässiger gemacht.",
        "Zusätzlich wurden verschiedene kleinere Fehler behoben und die Stabilität verbessert.",
    ),
    "0.20.0": (
        "Neu: Der DA6IT.de QSL Card Manager ist direkt in den Offline Logger integriert – inklusive Motiven, persönlichem Layout, Vorschau und Versand aus dem Logbuch.",
        "Neue QSOs, QSL-Status und Motive werden nach der einmaligen Einrichtung automatisch im Hintergrund abgeglichen; Offline-Logging bleibt dabei jederzeit nutzbar.",
        "Einzelne QSLs können direkt versendet werden, mehrere ausgewählte QSOs laufen über die serverseitige Queue. Fehlende qsoUid-Zuordnungen werden vor dem Versand automatisch ergänzt.",
        "Optional kann eine private Kontrollkopie jeder versendeten QSL an eine bestätigte eigene E-Mail-Adresse geschickt werden, ohne diese der Gegenstation anzuzeigen.",
        "Der Logger versendet niemals selbstständig oder direkt per SMTP: QSL-Mail bleibt immer eine bewusste Benutzeraktion und läuft ausschließlich über DA6IT.de.",
    ),
    "0.19.4": (
        "Neu: Rotorsteuerung über Hamlib rotctld mit Live-Position, kompaktem Kompass und bewusster Peilungsübernahme aus dem QSO-Log.",
        "Hamlib Dummy ermöglicht einen vollständigen Test ohne echte Rotorhardware; STOP ist direkt im QSO-Log erreichbar.",
        "Netzwerk- und XML-Verarbeitung wurden weiter gehärtet, während CAT Setup und Callbook-Seitenleiste auf kleineren Fenstern kompakter bedienbar bleiben.",
    ),
    "0.19.3": (
        "Der neue WSJT-X Sync gleicht wsjtx_log.adi bidirektional mit dem lokalen Logbuch ab und kann gemeinsam mit Wavelog als sicherer Drei-Wege-Abgleich genutzt werden.",
        "Logbuch, Fast Log und Statistiken reagieren bei großen ADI-Logbüchern deutlich schneller; neue QSOs werden append-only mit Recovery-Journal gespeichert.",
        "Die Anwendung ist intern in klar getrennte Feature-Module aufgeteilt, wodurch neue Funktionen gezielter entwickelt und getestet werden können.",
    ),    "0.19.2": (
        "Der automatische Windows-Updater ersetzt und startet jetzt zuverlässig genau die ursprünglich gestartete EXE – unabhängig von Dateiname und Speicherort.",
        "Die Update-Übergabe erfolgt erst nach dem Beenden der Desktop-App über den Windows-Launcher, sodass der Update-Prozess nicht mehr vom internen Job Object beendet wird.",
        "Der Update-Helper ist vollständig mit Windows PowerShell 5.1 kompatibel und protokolliert den Ablauf inklusive Integritätsprüfung und Rollback.",
    ),
    "0.19.1": (
        "Der Dark Mode stellt Eingabefelder, Auswahllisten, Tabellen, Register und deaktivierte Bedienelemente kontrastreich dar.",
        "TUNE startet eine konfigurierte CAT-Verbindung bei Bedarf automatisch und verwendet beim FTX-1 den korrekten Tuner-Startbefehl.",
        "Hamlib kann unter Windows im CAT Setup sicher aktualisiert und auf die vorherige Version zurückgesetzt werden.",
    ),
    "0.19.0": (
        "FLRig lässt sich per IP/Hostname und Port verbinden und auf Wunsch automatisch im lokalen Netzwerk finden.",
        "Der Wavelog-3.2.0-Abgleich unterstützt ClubLog-Status und fragt Bestätigungen gezielt für das gewählte Stationsprofil ab.",
        "Wavelog-API-Fehler zeigen jetzt zusätzlich den maschinenlesbaren Fehlercode und vorhandene Details.",
    ),
    "0.18.4": (
        "Automatische Windows-Updates ersetzen und starten jetzt zuverlässig die tatsächlich gestartete Programmdatei – unabhängig von Speicherort und Dateiname.",
        "Das zuletzt gespeicherte QSO bleibt nach dem Leeren des Formulars zuverlässig für einen DX-Spot verfügbar.",
    ),
    "0.18.3": (
        "Screenshots und Darstellung der Dokumentation wurden angepasst.",
        "Die vollständige deutsche und englische Dokumentation ist enthalten.",
    ),
    "0.18.2": (
        "Die gesamte Oberfläche ist jetzt durchgängig auf Deutsch und Englisch verfügbar.",
        "Handbuch, Fehlerhilfe, Release-Dokumentation und Screenshot-Galerie liegen vollständig in beiden Sprachen bei.",
        "Die Sprache wird unter Einstellungen → Allgemein gewählt und gilt für alle Stationsprofile.",
    ),
    "0.18.0": (
        "WSJT-X zeigt Rufzeichen, Locator, Frequenz, Mode und Report bereits während des QSOs.",
        "Worked-Historie sowie Entfernung und Peilung stehen direkt im QSO-Formular bereit.",
        "Updates können nach Bestätigung automatisch geladen, geprüft und unter Windows installiert werden.",
        "Profile, Einstellungen und ADI-Logbücher lassen sich als ZIP sichern und wiederherstellen.",
        "Nach dem Leeren des Formulars kann das zuletzt geloggte QSO weiterhin gespottet werden.",
    ),
}

WHATS_NEW_EN: dict[str, tuple[str, ...]] = {

    "1.0.0": (
        "New name: the Wavelog Offline Logger is now DA6IT QSODesk, because it has long been a complete logbook, with or without Wavelog. Your profiles, QSOs and settings stay as they are.",
        "Online logbooks without Wavelog: the logger uploads your QSOs directly to LoTW (through TQSL), eQSL.cc, Club Log, QRZ.com and, as a trial, QRZCQ, and fetches confirmations from LoTW, eQSL.cc, Club Log and QRZ.com. Everything is off by default.",
        "New menu entry “Interfaces”: Wavelog, online logbooks, callbook, QSL Card Manager, WSJT-X/WS and DX spotter are now configured in one place. Your existing settings are kept.",
        "No duplicate uploads: if you use Wavelog, Wavelog keeps doing the uploads. The logger then only fetches confirmations. Only to QRZCQ, which Wavelog does not support, the logger still uploads itself.",
        "View eQSL cards: select a QSO in the logbook and its card appears right next to it. The new QSL album shows all cards as a picture wall, unopened ones as envelopes to click.",
        "Cabrillo for contests: the contest page now creates the file for the contest organizer, with preview and checks. For DARC contests, enter your DOK and it is written in the right place.",
    ),
    "0.26.0": (
        "Statistics now have tabs: Distance (ODX, distances per band), DXCC & awards (DXCC per band, continents, CQ/ITU zones, grid squares, US states, IOTA), Time (months, weekdays, time × band), Signal (reports) and a map of your QSOs – as a world map or a great-circle map centred on your QTH. You choose which services count as a confirmation (LoTW, QRZ, eQSL, ClubLog, DCL).",
        "Space weather at the top of the window: SFI, K and A index and a traffic light per band group for day or night at your QTH, details on hover (data: N0NBH · hamqsl.com). Newly logged QSOs get SFI, A and K index filled in automatically. Both can be switched off under Settings → General.",
        "WSJT-X/WS sync: if WS logged one QSO several times (e.g. after a repeated RR73), no extra QSO is created any more – neither in the logbook nor in Wavelog. A second, genuine QSO with the same station that was logged a few minutes later with different reports is kept.",
        "The sync result now says \"QSL-Status geprüft\" (QSL status checked): the number counts the QSOs whose QSL status was queried, not changes to transfer.",
    ),
    "0.25.0": (
        "DX alert (off by default): desktop notification for a new DXCC, a new band or optionally a new mode – from your DX cluster and Live DXpeditions, checked against your logbook. Switch under Settings → DX alert and directly on the DX Cluster and Live DXpeditions pages; no error messages when offline.",
        "Only one logger at a time: starting it again brings the open window to the front. If a port is busy at startup (e.g. 2237 for UDP logging), a notice at the top says which one and why. A window pinned to the taskbar now starts the logger correctly.",
        "Ready for Wavelog 3.2.6: sync handles the new Wavelog fields without mass changes (only differing TX power values become a conflict for you to decide), no longer clears local operator, contest or power values, and editing no longer overwrites the QSO's own references (POTA/SOTA/WWFF, locator) in Wavelog.",
        "On Windows, notifications about a newly logged QSO now show the name and logo of the DA6IT.de Wavelog Offline Logger instead of \"Python\".",
    ),
    "0.24.0": (
        "New \"Live DXpeditions\" page: it shows only DXpeditions that are active right now (spotted in the last 30 minutes) with band, mode, frequency, heading and distance, and whether you have already worked them on that band. The newest spot is on top and every column can be sorted; double-click tunes the radio.",
        "WS (formerly WSJT-X Improved) is found automatically for the file sync, including several instances such as \"WS - DA6IT\". Sync now with the \"Sync WSJT-X / WS\" button on Logbook & Sync.",
        "The logbook can now be filtered by band, mode, period, country, QSL status and sync status, also together with the callsign search. The filtered QSOs can be exported directly as ADIF.",
        "The WSJT-X/WS sync now keeps only the newest 10 backup copies of the log file (plus one per day of the last week).",
        "The received DX spots list is now a calm table with fixed columns and a new \"Worked\" column. New spots no longer move the selection or scroll position; Enter tunes the radio.",
        "The logbook now has a callsign search field: the list immediately shows only matching QSOs, also for parts of a callsign such as \"DL1\". * and ? work as wildcards, Ctrl+F jumps to the search field and Esc clears it.",
    ),
    "0.22.0": (
        "Large logbooks load and refresh much faster; editing and deleting individual QSOs stays responsive even with many thousands of entries.",
        "Complete Wavelog synchronization is considerably faster for large logbooks, especially when an existing Wavelog logbook is downloaded for the first time.",
        "Complete synchronization no longer downloads Wavelog data twice when no local changes were uploaded.",
        "The DX Cluster list stays smooth even with many incoming spots, and callsign country lookup is noticeably faster.",
        "WSJT-X synchronization imports many new QSOs at once more quickly, and the logbook is protected even better against power loss while saving.",
        "The program starts faster with large logbooks, and the interface stays smoother when saving, deleting, resizing the window and in the statistics.",
    ),
    "0.21.1": (
        "Automatic Wavelog synchronization at startup and shutdown now uploads only new local QSOs, so it finishes faster.",
        "The complete synchronization with integrity checking remains available as an intentional manual action.",
        "Existing automatic synchronization settings are migrated safely to the new fast synchronization options.",
        "Fast synchronization shows progress and a result; a cancelled full synchronization can continue from its saved state.",
        "Synchronization snapshots protect local changes and conflicts, while QSL status remains separate from QSO synchronization.",
    ),
    "0.21.0": (
        "The DX Cluster and Log QSO pages can now open QRZ.com directly for the selected or currently entered callsign.",
        "The QSL Card Manager can recommend email QSLs when a station is missing from eQSL or has no recent log upload for more than six months and a usable email address is available.",
        "The eQSL member list is cached and evaluated locally, and QSL recommendations never trigger delivery automatically.",
        "The QSL area is substantially more compact so the recommendation list receives much more space.",
        "Privacy-conscious pseudonymous usage statistics can report the installation ID, version and operating system at most once per day. They can be disabled and the stored statistics can be deleted directly from the app.",
    ),
    "0.20.2": (
        "Automatic Wavelog synchronization can now be delayed; by default, new QSOs are collected and uploaded after five minutes.",
        "Multiple QSOs can be selected and deleted together much faster. The Logger clearly warns when synchronized QSOs will also be removed from Wavelog during a later full sync.",
        "Duplicate protection for WSJT-X and external digital logs has been improved so repeated final exchanges do not create unnecessary duplicate or triplicate QSOs.",
        "Duplicates that already exist inside a WSJT-X log file are also detected and skipped more reliably during import.",
        "Many thanks to DO1DX for the helpful feedback and practical input behind these improvements.",
    ),
    "0.20.1": (
        "QSL card preview has been improved so it more reliably matches the card that is later sent.",
        "Changes to existing QSOs are now kept in sync with the QSL Card Manager more reliably.",
        "Automatic QSL updates have been optimized for large logbooks.",
        "Backup and restore of your Logger data are now safer and more reliable.",
        "Several smaller issues have also been fixed to improve overall stability.",
    ),
    "0.20.0": (
        "New: the DA6IT.de QSL Card Manager is integrated directly into the Offline Logger, including motifs, personal layouts, preview and sending from the logbook.",
        "New QSOs, QSL status and motifs synchronize automatically in the background after the one-time setup while offline logging always remains available.",
        "Single QSLs can be sent directly while multiple selected QSOs use the server-side queue. Missing qsoUid mappings are created automatically before sending.",
        "An optional private control copy of each sent QSL can be delivered to a verified personal email address without exposing that address to the remote station.",
        "The Logger never sends mail automatically or directly through SMTP: QSL delivery always remains an explicit user action and runs exclusively through DA6IT.de.",
    ),
    "0.19.4": (
        "New Hamlib rotctld rotor control with live position, compact compass and explicit bearing control from the QSO form.",
        "Hamlib Dummy provides a complete hardware-free test path, with STOP available directly in the QSO form.",
        "Network and XML handling have been hardened further while CAT Setup and the callbook sidebar remain compact and usable on smaller windows.",
    ),
    "0.19.3": (
        "The new WSJT-X Sync merges wsjtx_log.adi bidirectionally with the local logbook and can participate in a safe three-way workflow with Wavelog.",
        "Logbook, Fast Log and Statistics remain responsive with large ADI logs, while new QSOs use append-only storage with recovery journaling.",
        "The application is now split into focused feature modules so future changes can be developed and tested more independently.",
    ),    "0.19.2": (
        "The automatic Windows updater now reliably replaces and restarts the exact EXE that was originally launched, regardless of its filename or location.",
        "The update hand-off now happens through the Windows launcher after the desktop app exits, preventing the updater process from being terminated by the internal Job Object.",
        "The update helper is fully compatible with Windows PowerShell 5.1 and logs the process including integrity verification and rollback.",
    ),
    "0.19.1": (
        "Dark mode now renders inputs, selection lists, tables, tabs and disabled controls with consistent contrast.",
        "TUNE starts a configured CAT connection when required and uses the correct tuner-start command on the FTX-1.",
        "On Windows, Hamlib can be securely updated and rolled back from CAT Setup.",
    ),
    "0.19.0": (
        "FLRig can be connected by IP/hostname and port and optionally discovered on the local network.",
        "Wavelog 3.2.0 synchronization supports ClubLog status and requests confirmations for the selected station profile.",
        "Wavelog API errors now include the machine-readable error code and available details.",
    ),
    "0.18.4": (
        "Automatic Windows updates now reliably replace and restart the exact launched program file, regardless of its location or filename.",
        "The most recently saved QSO remains reliably available for a DX spot after the form is cleared.",
    ),
    "0.18.3": (
        "Documentation screenshots and presentation have been refined.",
        "The complete German and English documentation is included.",
    ),
    "0.18.2": (
        "The complete user interface is now consistently available in German and English.",
        "The user guide, troubleshooting, release documentation and screenshot gallery are included in both languages.",
        "Choose the language under Settings → General; it applies to all station profiles.",
    ),
    "0.18.0": (
        "WSJT-X displays callsign, grid locator, frequency, mode and report while the QSO is in progress.",
        "Worked history, distance and bearing are available directly in the QSO form.",
        "After confirmation, updates can be downloaded, verified and installed automatically on Windows.",
        "Profiles, settings and ADI logbooks can be backed up to and restored from a ZIP file.",
        "After clearing the form, the most recently logged QSO can still be sent as a DX spot.",
    ),
}


# 1.0.0 did not start on Windows, so most users see its news with 1.0.1.
WHATS_NEW["1.0.1"] = WHATS_NEW["1.0.0"] + (
    "Behoben: Version 1.0.0 startete unter Windows nicht, weil eine Datei im Programmpaket fehlte.",
)
WHATS_NEW_EN["1.0.1"] = WHATS_NEW_EN["1.0.0"] + (
    "Fixed: version 1.0.0 did not start on Windows because a file was missing in the package.",
)


def notes_for_version(version: str, language: str = "de") -> tuple[str, ...]:
    table = WHATS_NEW_EN if language == "en" else WHATS_NEW
    return table.get(str(version or "").strip(), ())
