"""Online logbooks (v1.0.0): settings tab, manual/automatic runs, eQSL cards.

All network and duplicate rules live in ``online_services.py``; this mixin
only orchestrates them.  Runs use the shared ``sync_busy`` flag, so they never
overlap with a Wavelog or WSJT-X sync, a profile switch or the shutdown.
"""
from __future__ import annotations

import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from app_common import write_startup_log
from online_services import (
    CLUBLOG, DOWNLOAD_SERVICES, EQSL, LOTW, QRZ, QRZCQ, REJECTED, REPEAT_SAFE, SERVICE_LABELS, SERVICES, UNSURE,
    WAVELOG_SERVICES,
    Http, OnlineServiceEngine, OnlineServiceError, ServiceConfig, ServiceResult, ServiceStateStore, card_path,
    callsign_changed, fetch_eqsl_card, load_config, service_paused, profile_callsign, save_config, today_utc, tqsl_locations,
    wavelog_configured,
)
from ui_preferences import ENGLISH
from ui_theme import theme

try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover - Pillow is bundled
    Image = None
    ImageTk = None

AUTO_TICK_MS = 60_000
AUTO_UPLOAD_SECONDS = 15 * 60
AUTO_DOWNLOAD_SECONDS = 12 * 3600

# German text -> English text of this feature (panel, dialogs, results).
ONLINE_ENGLISH = {
    "Online-Logbücher": "Online logbooks",
    "Online-Logs abgleichen": "Sync online logs",
    "eQSL-Karte": "eQSL card",
    "Diesen Dienst verwenden": "Use this service",
    "QSOs hochladen ab (JJJJ-MM-TT, leer = alle)": "Upload QSOs from (YYYY-MM-DD, empty = all)",
    "Benutzername (Rufzeichen)": "Username (callsign)",
    "Benutzername": "Username",
    "Passwort": "Password",
    "QTH-Nickname (nur bei mehreren eQSL-Profilen)": "QTH nickname (only with several eQSL profiles)",
    "TQSL-Stationsstandort": "TQSL station location",
    "Pfad zu TQSL (leer = automatisch suchen)": "Path to TQSL (empty = find automatically)",
    "Logbook-API-Schlüssel (QRZ.com → Logbook → Settings)": "Logbook API key (QRZ.com → Logbook → Settings)",
    "API-Schlüssel (QRZCQ → Account)": "API key (QRZCQ → Account)",
    "Neue QSOs automatisch hochladen und Bestätigungen abholen": "Upload new QSOs and fetch confirmations automatically",
    "Speichern & abgleichen": "Save & sync",
    "Abgelehnte QSOs erneut versuchen": "Retry rejected QSOs",
    "Durchsuchen …": "Browse …",
    "Lädt neue QSOs über TQSL hoch und holt Bestätigungen ab. TQSL mit gültigem Zertifikat muss installiert sein. "
    "Benutzername und Passwort werden nur für den Abruf gebraucht.":
        "Uploads new QSOs through TQSL and fetches confirmations. TQSL with a valid certificate must be installed. "
        "Username and password are only needed for fetching.",
    "Lädt neue QSOs hoch, holt eingegangene eQSLs ab und zeigt die Karten im Logbuch an.":
        "Uploads new QSOs, fetches received eQSLs and shows the cards in the logbook.",
    "Lädt neue QSOs hoch und holt Übereinstimmungen ab, also QSOs, die auch im Log der Gegenstation stehen. "
    "Das Token erzeugst du in deinem Club-Log-Konto, ohne den Haken „Test mode“.":
        "Uploads new QSOs and fetches matches, i.e. QSOs that are also in the log of the other station. "
        "Create the token in your Club Log account without ticking “Test mode”.",
    "Persönliches Token (Club Log → Settings → API)": "Personal token (Club Log → Settings → API)",
    "Token fehlt": "Token is missing", "Das Token muss mit cl_ beginnen": "The token must start with cl_",
    "Club Log lehnt das Token ab": "Club Log rejects the token",
    "Club Log: Anfragelimit erreicht": "Club Log: request limit reached",
    "Club Log: Das ist ein Test-Token, die QSOs wurden nur geprüft und nicht gespeichert":
        "Club Log: this is a test token, the QSOs were only checked and not stored",
    "Club Log liefert unerwartet viele Seiten": "Club Log returns unexpectedly many pages",
    "Lädt neue QSOs hoch und holt Bestätigungen ab. Laut QRZ.com ist dafür ein Abo nötig.":
        "Uploads new QSOs and fetches confirmations. According to QRZ.com this requires a subscription.",
    "Experimentell: QRZCQ nimmt das Log nur in eine Warteschlange auf und meldet kein Ergebnis je QSO.":
        "Experimental: QRZCQ only queues the log and reports no result per QSO.",
    "Wavelog ist in diesem Profil eingerichtet und lädt selbst zu LoTW, eQSL.cc, Club Log und QRZ.com hoch. "
    "Damit nichts doppelt ankommt, holt der Logger dort nur Bestätigungen ab. QRZCQ kennt Wavelog nicht: "
    "Dorthin lädt der Logger auch zusammen mit Wavelog hoch.":
        "Wavelog is configured in this profile and uploads to LoTW, eQSL.cc, Club Log and QRZ.com itself. "
        "To avoid duplicates, the logger only fetches confirmations there. Wavelog does not support QRZCQ: "
        "the logger uploads there even together with Wavelog.",
    "Hochgeladen werden nur QSOs mit dem Stationsrufzeichen dieses Profils. Kommentare, Notizen, Name und QTH "
    "bleiben im Logger. Gelöscht oder geändert wird bei den Diensten nichts.":
        "Only QSOs with the station callsign of this profile are uploaded. Comments, notes, name and QTH stay in "
        "the logger. Nothing is deleted or changed at the services.",
    "Es läuft bereits eine Synchronisierung.": "A synchronization is already running.",
    "Bitte zuerst unter Schnittstellen → Online-Logbücher einen Dienst einschalten.":
        "Please enable a service under Interfaces → Online logbooks first.",
    "Online-Logbücher werden geprüft …": "Checking online logbooks …",
    "Folgende QSOs werden hochgeladen:": "The following QSOs will be uploaded:",
    "Hochladen?": "Upload?",
    "Bei „Nein“ werden nur Bestätigungen abgeholt.": "“No” only fetches confirmations.",
    "Datum bitte als JJJJ-MM-TT eingeben.": "Please enter the date as YYYY-MM-DD.",
    "Abgleich mit Online-Logbüchern fehlgeschlagen": "Online logbook sync failed",
    "Online-Logbücher abgeglichen": "Online logbooks synced",
    "Online-Logbücher mit Fehlern abgeglichen": "Online logbooks synced with errors",
    "Upload übernimmt Wavelog": "Wavelog handles the upload",
    "hochgeladen": "uploaded", "abgelehnt": "rejected", "unklar": "unclear", "warten": "waiting",
    "neue Bestätigungen": "new confirmations", "ohne passendes QSO": "without a matching QSO",
    "mit anderem Rufzeichen übersprungen": "skipped (other callsign)", "nichts Neues": "nothing new",
    "Bitte zuerst ein QSO im Logbuch auswählen.": "Please select a QSO in the logbook first.",
    "eQSL-Karte wird geladen …": "Loading eQSL card …",
    "Es wird bereits eine eQSL-Karte geladen.": "An eQSL card is already being loaded.",
    "Karte speichern …": "Save card …",
    "Schließen": "Close",
    "Das Bild kann nicht angezeigt werden.": "The image cannot be displayed.",
    "eQSL-Karte geladen": "eQSL card loaded",
    # messages of online_services.py
    "TQSL-Stationsstandort fehlt": "TQSL station location is missing",
    "Benutzername fehlt": "Username is missing",
    "API-Schlüssel fehlt": "API key is missing", "Passwort fehlt": "Password is missing",
    "Im Profil ist kein Stationsrufzeichen eingetragen": "No station callsign is set in the profile",
    "Zugangsdaten für den Abruf fehlen": "Credentials for fetching are missing",
    "Neues Stationsrufzeichen": "New station callsign",
    "Gehören die eingetragenen Zugangsdaten auch zu diesem Rufzeichen? Bei „Nein“ werden diese Dienste ausgeschaltet.":
        "Do the entered credentials also belong to this callsign? “No” switches these services off.",
    "QSOs ohne klare Antwort. Sie könnten dort schon angekommen sein und wären dann doppelt. "
    "Bitte erst beim Dienst nachsehen.\n\nTrotzdem noch einmal senden?":
        "QSOs without a clear reply. They may already have arrived and would then exist twice. "
        "Please check at the service first.\n\nSend them again anyway?",
    "Das Stationsrufzeichen wurde geändert, bitte die Online-Logbücher prüfen und neu speichern":
        "The station callsign was changed, please check the online logbooks and save them again",
    "eQSL.cc: Der QTH-Nickname darf keine Umlaute oder Sonderzeichen enthalten":
        "eQSL.cc: the QTH nickname must not contain umlauts or special characters",
    "pausiert, bitte Zugangsdaten prüfen und neu speichern": "paused, please check the credentials and save them again",
    "Übertragung ohne klare Antwort": "Transfer without a clear reply",
    "Datum oder Uhrzeit des QSOs ist ungültig": "Date or time of the QSO is invalid",
    "eQSL.cc hat kein gültiges Bild geliefert": "eQSL.cc did not return a valid image",
    "eQSL.cc verweist auf eine fremde Adresse": "eQSL.cc points to a foreign address",
    "eQSL.cc hat eine unvollständige ADIF-Datei geliefert": "eQSL.cc returned an incomplete ADIF file",
    "LoTW hat keine ADIF-Daten geliefert": "LoTW returned no ADIF data",
    "QRZ.com liefert unerwartet viele Seiten": "QRZ.com returns unexpectedly many pages",
    "Von eQSL.cc nicht angenommen": "Not accepted by eQSL.cc", "Von Club Log abgelehnt": "Rejected by Club Log",
    "Abgebrochen": "Cancelled",
    "TQSL wurde nicht gefunden. Bitte TQSL installieren oder den Pfad eintragen.":
        "TQSL was not found. Please install TQSL or enter its path.",
    "eQSL.cc: Benutzername oder Passwort falsch": "eQSL.cc: wrong username or password",
    "LoTW: Benutzername oder Passwort falsch": "LoTW: wrong username or password",
    "Für dieses QSO liegt bei eQSL.cc keine Karte vor.": "eQSL.cc has no card for this QSO.",
    "eQSL.cc hat keine Karte geliefert": "eQSL.cc did not return a card",
    "eQSL.cc ist gerade überlastet, bitte später erneut versuchen": "eQSL.cc is overloaded, please try again later",
    "eQSL.cc-Zugangsdaten fehlen (Schnittstellen → Online-Logbücher)":
        "eQSL.cc credentials are missing (Interfaces → Online logbooks)",
}

# Widgets outside the settings panel use the app-wide translation table.
for _german, _english in ONLINE_ENGLISH.items():
    ENGLISH.setdefault(_german, _english)
ENGLISH.setdefault("Beenden wartet auf den laufenden Online-Logbuch-Abgleich …", "Exit waits for the running online logbook sync …")

_HELP = {
    LOTW: "Lädt neue QSOs über TQSL hoch und holt Bestätigungen ab. TQSL mit gültigem Zertifikat muss installiert sein. "
          "Benutzername und Passwort werden nur für den Abruf gebraucht.",
    EQSL: "Lädt neue QSOs hoch, holt eingegangene eQSLs ab und zeigt die Karten im Logbuch an.",
    CLUBLOG: "Lädt neue QSOs hoch und holt Übereinstimmungen ab, also QSOs, die auch im Log der Gegenstation stehen. "
             "Das Token erzeugst du in deinem Club-Log-Konto, ohne den Haken „Test mode“.",
    QRZ: "Lädt neue QSOs hoch und holt Bestätigungen ab. Laut QRZ.com ist dafür ein Abo nötig.",
    QRZCQ: "Experimentell: QRZCQ nimmt das Log nur in eine Warteschlange auf und meldet kein Ergebnis je QSO.",
}
# (config attribute, label, hidden input)
_FIELDS = {
    LOTW: (("extra", "TQSL-Stationsstandort", False), ("username", "Benutzername", False), ("secret", "Passwort", True),
           ("tqsl_path", "Pfad zu TQSL (leer = automatisch suchen)", False)),
    EQSL: (("username", "Benutzername (Rufzeichen)", False), ("secret", "Passwort", True),
           ("extra", "QTH-Nickname (nur bei mehreren eQSL-Profilen)", False)),
    CLUBLOG: (("secret", "Persönliches Token (Club Log → Settings → API)", True),),
    QRZ: (("secret", "Logbook-API-Schlüssel (QRZ.com → Logbook → Settings)", True),),
    QRZCQ: (("secret", "API-Schlüssel (QRZCQ → Account)", True),),
}


# Fixed parts of messages that also contain a service answer or a number.
_ENGLISH_PARTS = (  # longer phrases first
    ("TQSL hat QSOs übersprungen (schon gesendet, anderes Rufzeichen oder außerhalb des Zertifikatszeitraums). "
     "Der nächste LoTW-Abruf klärt es, dafür sind Benutzername und Passwort nötig",
     "TQSL skipped QSOs (already sent, other callsign or outside the certificate dates). "
     "The next LoTW download settles it, which needs username and password"),
    ("Zugriff verweigert (Schlüssel oder Abo prüfen)", "access denied (check key or subscription)"),
    ("Der TQSL-Stationsstandort gehört zu ", "The TQSL station location belongs to "), (", das Profil zu ", ", the profile to "),
    ("lehnt Rufzeichen oder API-Schlüssel ab", "refuses the callsign or API key"),
    ("hat kein auswertbares Ergebnis geliefert", "returned no usable result"),
    ("hat keine ADIF-Datei bereitgestellt", "provided no ADIF file"),
    ("TQSL hat nicht rechtzeitig geantwortet", "TQSL did not answer in time"),
    ("TQSL konnte nicht gestartet werden", "TQSL could not be started"),
    ("TQSL kennt den Stationsstandort nicht", "TQSL does not know the station location"),
    ("TQSL ist gerade belegt", "TQSL is busy"), ("Zertifikat braucht ein Passwort", "the certificate needs a password"),
    ("unerwartete Antwort des LoTW-Servers", "unexpected reply from the LoTW server"),
    ("TQSL-Bibliotheksfehler", "TQSL library error"), ("Logdatei nicht lesbar", "log file not readable"),
    ("Ausgabedatei nicht schreibbar", "output file not writable"), ("in TQSL abgebrochen", "cancelled in TQSL"),
    ("LoTW-Antwort ist unvollständig", "LoTW reply is incomplete"), ("keine Verbindung zu LoTW", "no connection to LoTW"),
    ("von LoTW abgelehnt", "rejected by LoTW"), ("Unerwarteter Fehler", "Unexpected error"),
    ("Anfragelimit erreicht, weiter ab", "request limit reached, continues at"),
    ("liefert unbekannte Felder", "returns unknown fields"),
    ("lehnt den Zugang ab", "refuses access"), ("antwortet mit HTTP", "answers with HTTP"),
    ("Antwort von ", "Reply from "), ("ist unerwartet groß", "is unexpectedly large"),
    ("fehlt oder ist ungültig", "missing or invalid"), ("Bestätigungen werden abgeholt", "fetching confirmations"),
    ("QSOs übertragen", "QSOs transferred"), ("Abruf fehlgeschlagen", "download failed"),
    ("unbekannter Fehler", "unknown error"), ("Rufzeichen", "Callsign"), ("Uhrzeit", "Time"), ("Datum", "Date"),
    ("Verbindung zu ", "Connection to "), (" nicht erreichbar", " not reachable"), (" abgebrochen", " interrupted"),
    ("TQSL-Fehler", "TQSL error"), (" von ", " of "),
)


def online_text(text: str, language: str) -> str:
    if language != "en":
        return text
    if text in ONLINE_ENGLISH:
        return ONLINE_ENGLISH[text]
    for german, english in _ENGLISH_PARTS:
        text = text.replace(german, english)
    return text


def format_result(up: ServiceResult | None, down: ServiceResult | None, language: str) -> str:
    """One line per service for the result dialog."""
    tr = lambda text: online_text(text, language)  # noqa: E731
    service = (up or down).service
    parts: list[str] = []
    if up is not None:
        if up.blocked:
            parts.append(tr("Upload übernimmt Wavelog"))
        for count, label in ((up.uploaded, "hochgeladen"), (up.rejected, "abgelehnt"), (up.unsure, "unklar"),
                             (up.waiting, "warten"), (up.other_call, "mit anderem Rufzeichen übersprungen")):
            if count:
                parts.append(f"{count} {tr(label)}")
        if up.first_reason:
            parts.append(tr(up.first_reason))
    if down is not None and not down.error:
        parts.append(f"{down.confirmed_new} {tr('neue Bestätigungen')}")
        if down.unmatched:
            parts.append(f"{down.unmatched} {tr('ohne passendes QSO')}")
    for error in dict.fromkeys(r.error for r in (up, down) if r is not None and r.error):
        parts.append(f"⚠ {tr(error)}")
    return f"{SERVICE_LABELS[service]}: " + (" · ".join(parts) or tr("nichts Neues"))


class OnlineServicesPanel(ttk.Frame):
    """Settings tab with one sub-tab per service."""

    def __init__(self, parent, db, *, language: str = "de", sync_callback=None, retry_callback=None):
        super().__init__(parent)
        self.language = "en" if language == "en" else "de"
        self.vars: dict[str, dict[str, tk.Variable]] = {}
        self.auto_var = tk.BooleanVar(value=False)
        self.result_var = tk.StringVar(value="")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        tr = self._t

        card = ttk.Frame(self, style="Card.TFrame", padding=16)
        card.grid(row=0, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1)
        ttk.Label(card, text=tr("Online-Logbücher"), style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.intro = ttk.Label(card, text=tr(
            "Hochgeladen werden nur QSOs mit dem Stationsrufzeichen dieses Profils. Kommentare, Notizen, Name und QTH "
            "bleiben im Logger. Gelöscht oder geändert wird bei den Diensten nichts."),
            style="Muted.Card.TLabel", wraplength=900)
        self.intro.grid(row=1, column=0, sticky="ew", pady=(3, 8))
        self.wavelog_note = tk.Label(card, text=tr(
            "Wavelog ist in diesem Profil eingerichtet und lädt selbst zu LoTW, eQSL.cc, Club Log und QRZ.com hoch. "
            "Damit nichts doppelt ankommt, holt der Logger dort nur Bestätigungen ab. QRZCQ kennt Wavelog nicht: "
            "Dorthin lädt der Logger auch zusammen mit Wavelog hoch."),
            bg=theme.WARN_BADGE_BG, fg=theme.WARN, font=("Segoe UI", 9), padx=10, pady=6, anchor="w", justify="left",
            wraplength=880)
        self.wavelog_note.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        self.notebook = ttk.Notebook(card, style="Settings.TNotebook")
        self.notebook.grid(row=3, column=0, sticky="nsew")
        card.rowconfigure(3, weight=1)
        self.location_box: ttk.Combobox | None = None
        for service in SERVICES:
            self._build_service(service)

        bottom = ttk.Frame(card, style="Card.TFrame")
        bottom.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        ttk.Checkbutton(bottom, text=tr("Neue QSOs automatisch hochladen und Bestätigungen abholen"),
                        variable=self.auto_var).pack(side="top", anchor="w", pady=(0, 6))
        ttk.Button(bottom, text=tr("Speichern & abgleichen"), style="Primary.TButton",
                   command=sync_callback or (lambda: None)).pack(side="right")
        ttk.Button(bottom, text=tr("Abgelehnte QSOs erneut versuchen"), style="Secondary.TButton",
                   command=retry_callback or (lambda: None)).pack(side="right", padx=8)
        self.result_label = tk.Label(card, textvariable=self.result_var, bg=theme.CARD, fg=theme.MUTED,
                                     font=("Segoe UI", 9), anchor="w", justify="left", wraplength=900)
        self.result_label.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        card.bind("<Configure>", self._resize_text, add="+")
        self.reload(db)

    def _t(self, text: str) -> str:
        return online_text(text, self.language)

    def _resize_text(self, event) -> None:
        width = max(300, event.width - 60)
        for label in (self.intro, self.wavelog_note, self.result_label):
            label.configure(wraplength=width)

    def _build_service(self, service: str) -> None:
        tr = self._t
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=12)
        self.notebook.add(tab, text=SERVICE_LABELS[service])
        tab.columnconfigure(0, weight=1, uniform="osv")
        tab.columnconfigure(1, weight=1, uniform="osv")
        values: dict[str, tk.Variable] = {"enabled": tk.BooleanVar(value=False), "since": tk.StringVar()}
        self.vars[service] = values
        # The start date shares the first line, so all LoTW fields fit into 900x580.
        head = ttk.Frame(tab, style="Card.TFrame")
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Checkbutton(head, text=tr("Diesen Dienst verwenden"), variable=values["enabled"]).pack(side="left")
        ttk.Entry(head, textvariable=values["since"], width=12).pack(side="right")
        ttk.Label(head, text=tr("QSOs hochladen ab (JJJJ-MM-TT, leer = alle)"), style="Card.TLabel").pack(
            side="right", padx=(12, 6))
        ttk.Label(tab, text=tr(_HELP[service]), style="Muted.Card.TLabel", wraplength=820).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 8))
        fields = list(_FIELDS[service])
        for index, (name, label, hidden) in enumerate(fields):
            variable = values.setdefault(name, tk.StringVar())
            column, row = index % 2, 2 + 2 * (index // 2)
            pad = (0, 6) if column == 0 else (6, 0)
            ttk.Label(tab, text=tr(label), style="Card.TLabel").grid(row=row, column=column, sticky="w", padx=pad, pady=(6, 2))
            if service == LOTW and name == "extra":
                self.location_box = ttk.Combobox(tab, textvariable=variable)
                self.location_box.grid(row=row + 1, column=column, sticky="ew", padx=pad)
            elif name == "tqsl_path":
                line = ttk.Frame(tab, style="Card.TFrame")
                line.grid(row=row + 1, column=column, sticky="ew", padx=pad)
                line.columnconfigure(0, weight=1)
                ttk.Entry(line, textvariable=variable).grid(row=0, column=0, sticky="ew")
                ttk.Button(line, text=tr("Durchsuchen …"), style="Secondary.TButton", command=self._browse_tqsl).grid(
                    row=0, column=1, padx=(6, 0))
            else:
                ttk.Entry(tab, textvariable=variable, show="●" if hidden else "").grid(
                    row=row + 1, column=column, sticky="ew", padx=pad)

    def _browse_tqsl(self) -> None:
        path = filedialog.askopenfilename(title="TQSL", parent=self)
        if path:
            self.vars[LOTW]["tqsl_path"].set(path)

    def reload(self, db) -> None:
        for service in SERVICES:
            cfg = load_config(db, service)
            first_time = db.get_setting(f"online_{service}_enabled", "") == ""
            for name, variable in self.vars[service].items():
                variable.set(getattr(cfg, name))
            if first_time:
                # Safe default: do not flood a service with an old log.
                self.vars[service]["since"].set(today_utc())
        if self.location_box is not None:
            call = profile_callsign(db)
            locations = tqsl_locations()
            names = [name for name, location_call in locations if not call or location_call == call]
            self.location_box.configure(values=names or [name for name, _call in locations])
        self.auto_var.set(db.get_setting("online_auto", "0") == "1")
        if wavelog_configured(db):
            self.wavelog_note.grid()
        else:
            self.wavelog_note.grid_remove()
        self.result_var.set(db.get_setting("online_last_result", ""))

    def configs(self) -> list[ServiceConfig]:
        out = []
        for service in SERVICES:
            values = {name: variable.get() for name, variable in self.vars[service].items()}
            cfg = ServiceConfig(service, **{
                name: value if name == "enabled" or name == "secret" else str(value).strip() for name, value in values.items()})
            if service in (QRZ, QRZCQ):
                cfg.secret = cfg.secret.strip()
            if cfg.since:
                try:
                    time.strptime(cfg.since, "%Y-%m-%d")
                except ValueError as exc:
                    raise ValueError(f"{SERVICE_LABELS[service]}: " + self._t("Datum bitte als JJJJ-MM-TT eingeben.")) from exc
            out.append(cfg)
        return out

    def save_to_db(self, db) -> None:
        configs = self.configs()
        call = profile_callsign(db)
        moved = [cfg for cfg in configs if cfg.enabled and callsign_changed(db, cfg.service)]
        if moved and not messagebox.askyesno(
            self._t("Online-Logbücher"),
            f"{self._t('Neues Stationsrufzeichen')}: {call}\n{', '.join(SERVICE_LABELS[c.service] for c in moved)}\n\n"
            + self._t("Gehören die eingetragenen Zugangsdaten auch zu diesem Rufzeichen? Bei „Nein“ werden diese Dienste ausgeschaltet."),
            default="no", parent=self,
        ):
            for cfg in moved:
                cfg.enabled = False
                self.vars[cfg.service]["enabled"].set(False)
        for cfg in configs:
            # An untouched service keeps its "never configured" state.
            untouched = db.get_setting(f"online_{cfg.service}_enabled", "") == "" and not (
                cfg.enabled or cfg.username or cfg.secret or cfg.extra or cfg.tqsl_path)
            if not untouched:
                save_config(db, cfg)
                if cfg.enabled:
                    db.set_setting(f"online_{cfg.service}_call", call)
        db.set_setting("online_auto", "1" if self.auto_var.get() else "0")


class OnlineServicesFeatureMixin:
    def _init_online_services_feature(self) -> None:
        self.online_cancel: threading.Event | None = None
        self.online_auto_job = None
        self.online_auto_last_upload = 0.0
        self.online_logged_problem = ""
        self.eqsl_card_busy = False
        self.eqsl_card_window: tk.Toplevel | None = None
        self.eqsl_card_photo = None

    def _online_t(self, text: str) -> str:
        return online_text(text, self.language)

    # -- settings ----------------------------------------------------------
    def _build_online_services_settings(self, tab) -> None:
        self.online_services_panel = OnlineServicesPanel(
            tab, self.db, language=self.language, sync_callback=self.save_and_sync_online_services,
            retry_callback=self.retry_rejected_online_qsos)
        self.online_services_panel.grid(row=0, column=0, columnspan=2, sticky="nsew")

    def configure_online_services(self) -> None:
        self._show_interface("settings_online_logs_tab")

    def _save_online_services_panel(self) -> bool:
        try:
            self.online_services_panel.save_to_db(self.db)
            return True
        except Exception as exc:
            messagebox.showerror(self._online_t("Online-Logbücher"), str(exc), parent=self)
            return False

    def save_and_sync_online_services(self) -> None:
        if self._save_online_services_panel():
            self.sync_online_services_now()

    def retry_rejected_online_qsos(self) -> None:
        if self.sync_busy or not self._save_online_services_panel():
            return
        states = ServiceStateStore(self.db)
        for service in self._enabled_online_services():
            states.reset_problems(service)
            unsure = 0 if service in REPEAT_SAFE else states.count(service, UNSURE)
            if unsure and messagebox.askyesno(
                self._online_t("Online-Logbücher"),
                f"{SERVICE_LABELS[service]}: {unsure} "
                + self._online_t("QSOs ohne klare Antwort. Sie könnten dort schon angekommen sein und wären dann doppelt. "
                                 "Bitte erst beim Dienst nachsehen.\n\nTrotzdem noch einmal senden?"),
                default="no", icon="warning", parent=self,
            ):
                states.reset_problems(service, include_unsure=True)
        self.sync_online_services_now()

    def _enabled_online_services(self) -> list[str]:
        return [service for service in SERVICES if load_config(self.db, service).enabled]

    # -- runs --------------------------------------------------------------
    def sync_online_services_now(self) -> None:
        title = self._online_t("Online-Logbücher")
        if self.sync_busy:
            messagebox.showwarning(title, self._online_t("Es läuft bereits eine Synchronisierung."), parent=self)
            return
        services = self._enabled_online_services()
        if not services:
            self.configure_online_services()
            messagebox.showinfo(
                title, self._online_t("Bitte zuerst unter Schnittstellen → Online-Logbücher einen Dienst einschalten."), parent=self)
            return

        def count(engine):
            return {service: len(engine.selection(service).qsos) for service in services}

        def ask(counts):
            upload = [service for service in services if counts.get(service)]
            if upload:
                lines = "\n".join(f"{SERVICE_LABELS[s]}: {counts[s]}" for s in upload)
                if not messagebox.askyesno(
                    title, f"{self._online_t('Folgende QSOs werden hochgeladen:')}\n\n{lines}\n\n{self._online_t('Hochladen?')}\n"
                           f"{self._online_t('Bei „Nein“ werden nur Bestätigungen abgeholt.')}", parent=self):
                    upload = []
            self._start_online_run(services, upload, services, manual=True)

        self._online_worker(count, ask, manual=True)

    def _online_worker(self, work, done, *, manual: bool) -> None:
        """Run ``work(engine)`` in a thread while holding the shared sync flag."""
        if self.sync_busy or self.closing or self.close_requested:
            return
        self.sync_busy = True
        self.sync_is_automatic = not manual
        self.sync_operation = "services"
        self.online_cancel = threading.Event()
        self._online_status(self._online_t("Online-Logbücher werden geprüft …"))
        store, db, cancel = self.store, self.db, self.online_cancel

        def progress(text: str) -> None:
            if not self.closing:
                self.after(0, lambda: self._online_status(self._online_t(text)))

        def worker():
            error, value = "", None
            try:
                self._wait_profile_index()
                value = work(OnlineServiceEngine(store, db, cancel=cancel, progress=progress, manual=manual))
            except Exception as exc:
                error = str(exc) or repr(exc)
            if not self.closing:
                self.after(0, lambda: self._online_worker_finished(done, value, error, manual))

        threading.Thread(target=worker, name="online-logbooks", daemon=True).start()

    def _online_worker_finished(self, done, value, error: str, manual: bool) -> None:
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.online_cancel = None
        if error:
            text = self._online_t("Abgleich mit Online-Logbüchern fehlgeschlagen")
            self._online_status(text)
            write_startup_log("Online-Logbücher: " + error)
            if manual and not self.close_requested:
                messagebox.showerror(self._online_t("Online-Logbücher"), f"{text}\n\n{error}", parent=self)
        elif not self.close_requested:
            done(value)
        if self.close_requested:
            self._begin_close_sequence()
        elif not self.sync_busy and hasattr(self, "_request_auto_sync"):
            # A Wavelog upload that became due meanwhile was skipped.
            self._request_auto_sync()

    def _online_status(self, text: str) -> None:
        self.status_var.set(text)

    def _start_online_run(self, services, upload, download, *, manual: bool) -> None:
        shared_upload = set(upload)
        if manual and wavelog_configured(self.db):
            # Shown as "Wavelog handles the upload" in the result.
            shared_upload |= set(services) & WAVELOG_SERVICES

        def work(engine):
            results = []
            for service in services:
                up = engine.upload(service) if service in shared_upload else None
                down = None
                if service in download and service in DOWNLOAD_SERVICES:
                    # LoTW upload works without the website login.
                    if service != LOTW or load_config(engine.db, LOTW).secret:
                        down = engine.download(service)
                if up is not None or down is not None:
                    results.append((up, down))
            return results

        self._online_worker(work, lambda results: self._online_run_finished(results, manual), manual=manual)

    def _online_run_finished(self, results, manual: bool) -> None:
        lines = [format_result(up, down, self.language) for up, down in results]
        text = "\n".join(lines)
        failed = any(r is not None and r.error for pair in results for r in pair)
        if text:
            self.db.set_setting("online_last_result", f"{time.strftime('%Y-%m-%d %H:%M')}\n{text}")
            if hasattr(self, "online_services_panel"):
                self.online_services_panel.result_var.set(self.db.get_setting("online_last_result", ""))
        log_line = " | ".join(lines) if failed else ""
        if log_line and (manual or log_line != self.online_logged_problem):
            write_startup_log("Online-Logbücher: " + log_line)  # not every 15 minutes while offline
        self.online_logged_problem = log_line
        downloads = [down for _up, down in results if down is not None and not down.paused]
        if downloads and not any(down.error for down in downloads):
            self.db.set_setting("online_last_download", f"{time.time():.0f}")
        changed = sum((up.uploaded + up.rejected + up.unsure if up else 0) + (down.confirmed_new + down.verified if down else 0)
                      for up, down in results)
        self._online_status(self._online_t(
            "Online-Logbücher mit Fehlern abgeglichen" if failed else "Online-Logbücher abgeglichen"))
        if changed:
            self.refresh_qsos()
        if manual and text:
            show = messagebox.showwarning if failed else messagebox.showinfo
            show(self._online_t("Online-Logbücher"), text, parent=self)

    # -- automatic runs ----------------------------------------------------
    def _start_online_auto_timer(self) -> None:
        if not self.closing:
            self.online_auto_job = self.after(AUTO_TICK_MS, self._online_auto_tick)

    def _online_auto_tick(self) -> None:
        self.online_auto_job = None
        if self.closing:
            return
        try:
            self._maybe_online_auto_run()
        except Exception as exc:
            write_startup_log("Online-Logbücher Automatik: " + repr(exc))
        self._start_online_auto_timer()

    def _maybe_online_auto_run(self) -> None:
        if self.sync_busy or self.close_requested or self.db.get_setting("online_auto", "0") != "1":
            return
        if any(profile_id == self.active_profile_id for profile_id, _lid in getattr(self, "external_enrichment_pending", ())):
            return
        if time.monotonic() - self.online_auto_last_upload < AUTO_UPLOAD_SECONDS and self.online_auto_last_upload:
            return
        services = [s for s in self._enabled_online_services()
                    if not (service_paused(self.db, s, "up") and (s not in DOWNLOAD_SERVICES or service_paused(self.db, s, "down")))]
        if not services:
            return
        self.online_auto_last_upload = time.monotonic()
        try:
            last_download = float(self.db.get_setting("online_last_download", "0") or 0)
        except ValueError:
            last_download = 0.0
        download = services if abs(time.time() - last_download) >= AUTO_DOWNLOAD_SECONDS else []
        self._start_online_run(services, services, download, manual=False)

    def _online_problem_text(self, local_id: str) -> str:
        """Why a service refused the selected QSO (detail line of the logbook)."""
        labels = {REJECTED: "abgelehnt", UNSURE: "unklar"}
        return " · ".join(
            f"{SERVICE_LABELS.get(service, service)} {self._online_t(labels[state])}: {self._online_t(reason)}"
            for service, state, reason in ServiceStateStore(self.db).problem(local_id))

    # -- eQSL cards --------------------------------------------------------
    def _eqsl_card_folder(self) -> Path:
        return Path(self.profile_manager.profile_dir(self.active_profile_id)) / "eqsl-cards"

    def _qso_tree_clicked(self, event) -> None:
        """A click on ✓ in the eQSL column opens the received card."""
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        column = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if row and self.tree.column(column, "id") == "eqsl" and self.tree.set(row, "eqsl") == "✓":
            self.show_eqsl_card(row)

    def show_eqsl_card(self, local_id: str | None = None) -> None:
        title = self._online_t("eQSL-Karte")
        local_id = local_id or self.selected_id()
        qso = self._cached_qso(local_id) if local_id else None
        if not qso:
            messagebox.showinfo(title, self._online_t("Bitte zuerst ein QSO im Logbuch auswählen."), parent=self)
            return
        folder = self._eqsl_card_folder()
        cached = card_path(folder, str(local_id))
        if cached:
            self._open_eqsl_card(cached, qso)
            return
        if self.eqsl_card_busy:
            self.status_var.set(self._online_t("Es wird bereits eine eQSL-Karte geladen."))
            return
        self.eqsl_card_busy = True
        self.status_var.set(self._online_t("eQSL-Karte wird geladen …"))
        cfg = load_config(self.db, EQSL)

        def worker():
            path, error = None, ""
            try:
                path = fetch_eqsl_card(cfg, qso, folder, Http())
            except OnlineServiceError as exc:
                error = str(exc)
            except Exception as exc:
                error = repr(exc)
            if not self.closing:
                self.after(0, lambda: self._eqsl_card_finished(path, error, qso))

        threading.Thread(target=worker, name="eqsl-card", daemon=True).start()

    def _eqsl_card_finished(self, path, error: str, qso: dict) -> None:
        self.eqsl_card_busy = False
        if path is None:
            text = self._online_t(error)
            self.status_var.set(text)
            messagebox.showwarning(self._online_t("eQSL-Karte"), text, parent=self)
            return
        self.status_var.set(self._online_t("eQSL-Karte geladen"))
        self._open_eqsl_card(path, qso)

    def _open_eqsl_card(self, path: Path, qso: dict) -> None:
        heading = " · ".join(str(qso.get(k) or "") for k in ("call", "qso_date", "band", "mode"))
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
            image.thumbnail((max(400, self.winfo_screenwidth() - 160), max(300, self.winfo_screenheight() - 260)))
            photo = ImageTk.PhotoImage(image)
        except Exception as exc:
            write_startup_log("eQSL-Karte: " + repr(exc))
            path.unlink(missing_ok=True)  # a damaged file must not stay cached
            messagebox.showerror(self._online_t("eQSL-Karte"), self._online_t("Das Bild kann nicht angezeigt werden."), parent=self)
            return
        if self.eqsl_card_window is not None and self.eqsl_card_window.winfo_exists():
            self.eqsl_card_window.destroy()
        window = tk.Toplevel(self)
        self.eqsl_card_window, self.eqsl_card_photo = window, photo
        window.title(f"{self._online_t('eQSL-Karte')} · {heading}")
        window.configure(bg=theme.BG)
        window.transient(self)
        frame = tk.Frame(window, bg=theme.BG, padx=14, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=heading, bg=theme.BG, fg=theme.TEXT, font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x", pady=(0, 8))
        tk.Label(frame, image=photo, bg=theme.PHOTO_BG, bd=1, relief="solid").pack()
        buttons = tk.Frame(frame, bg=theme.BG)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text=self._online_t("Schließen"), style="Secondary.TButton", command=window.destroy).pack(side="right")
        ttk.Button(buttons, text=self._online_t("Karte speichern …"), style="Primary.TButton",
                   command=lambda: self._save_eqsl_card(path, qso, window)).pack(side="right", padx=8)
        window.bind("<Escape>", lambda _e: window.destroy())

    def _save_eqsl_card(self, path: Path, qso: dict, parent) -> None:
        call = str(qso.get("call") or "QSO").replace("/", "-")
        target = filedialog.asksaveasfilename(
            title=self._online_t("Karte speichern …"), defaultextension=path.suffix, parent=parent,
            initialfile=f"eQSL_{call}_{qso.get('qso_date', '')}_{qso.get('band', '')}{path.suffix}")
        if not target:
            return
        try:
            shutil.copyfile(path, target)
        except OSError as exc:
            messagebox.showerror(self._online_t("eQSL-Karte"), str(exc), parent=parent)

