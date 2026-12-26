"""Cabrillo export of the contest page (v1.0.0): dialog, preview, saving."""
from __future__ import annotations

import json
import re
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cabrillo
from app_common import write_startup_log
from dialogs import configure_responsive_dialog
from logger_core import VERSION
from ui_theme import theme

SETTING = "cabrillo_settings"
PERSONAL = ("dok", "name", "email", "club", "location")          # the same for every contest
HABITS = ("sent_text", "assisted")                                # carried over to the next event
# Only for the same event: a new log decides mode, power and operators itself.
ONE_EVENT = ("exchange", "operator", "power", "band", "mode", "transmitter", "station", "overlay", "score", "soapbox", "operators")
CHOICES = {
    "exchange": cabrillo.EXCHANGES, "operator": cabrillo.OPERATORS, "power": cabrillo.POWERS, "assisted": cabrillo.ASSISTED,
    "band": cabrillo.BAND_CATEGORIES, "mode": cabrillo.MODE_CATEGORIES, "transmitter": cabrillo.TRANSMITTERS,
    "station": cabrillo.STATIONS, "overlay": cabrillo.OVERLAYS,
}


def load_settings(db) -> dict:
    try:
        value = json.loads(db.get_setting(SETTING, "{}") or "{}")
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def contest_qsos(preset: dict, qsos: list[dict]) -> list[dict]:
    """QSOs linked to the preset or logged with its contest id."""
    contest = cabrillo.cabrillo_name(preset.get("contest_id"))
    linked = {str(value) for value in preset.get("local_qso_ids") or []}
    return [q for q in qsos if str(q.get("local_id") or "") in linked
            or contest and cabrillo.cabrillo_name(q.get("contest_id")) == contest]


def initial_options(preset: dict, qsos: list[dict], saved: dict, profile: dict) -> cabrillo.Options:
    start, end = cabrillo.last_event(qsos, str(preset.get("time_start") or ""), str(preset.get("time_end") or ""))
    event = [q for q in qsos if start <= cabrillo.stamp(q) <= end] if start else []
    callsign = (cabrillo.most_common(q.get("station_call") for q in event)
                or str(profile.get("station_call") or profile.get("operator_call") or "").upper())
    event = [q for q in event if str(q.get("station_call") or "").strip().upper() in ("", callsign)]
    guess = cabrillo.guess_categories(event)
    contest = cabrillo.cabrillo_name(preset.get("contest_id"))
    sent = str(preset.get("sent_exchange") or "").strip().upper()
    parts = tuple(name for name, key in (("serial", "use_serial"), ("text", "use_text"), ("grid", "use_grid")) if preset.get(key))
    rebuilt = preset.get("session_source") == "qso_history"
    if rebuilt:  # any known locator set the grid flag there, so it proves nothing
        parts = tuple(p for p in parts if p != "grid")
    options = cabrillo.Options(
        contest=contest, start=start, end=end, preset_parts=parts or ("serial",),
        callsign=callsign, rebuilt=rebuilt,
        locator=cabrillo.most_common(q.get("my_gridsquare") for q in event) or str(profile.get("my_gridsquare") or "").upper(),
        sent_text="" if cabrillo.needs_dok(contest) else sent,
        **guess,
    )
    personal = saved.get("personal") if isinstance(saved.get("personal"), dict) else {}
    for key in PERSONAL:
        if personal.get(key):
            setattr(options, key, str(personal[key]))
    if not options.dok and cabrillo.needs_dok(contest) and cabrillo.is_german(options.callsign):
        logged = cabrillo.most_common(q.get("stx_string") for q in event) or sent
        options.dok = logged if re.fullmatch(r"[A-Z0-9]{2,10}", logged) else ""
    contests = saved.get("contests") if isinstance(saved.get("contests"), dict) else {}
    last = contests.get(contest) if isinstance(contests.get(contest), dict) else {}
    for key in HABITS + (ONE_EVENT if last.get("start") == start else ()):
        value = str(last.get(key) or "")
        if value and (key not in CHOICES or value in [code for code, _de, _en in CHOICES[key]]) \
                and not (key == "sent_text" and options.sent_text):
            setattr(options, key, value)
    return options


def remember(db, options: cabrillo.Options, event_start: str) -> None:
    saved = load_settings(db)
    saved["personal"] = {key: getattr(options, key).strip() for key in PERSONAL}
    contests = saved.get("contests") if isinstance(saved.get("contests"), dict) else {}
    contests[options.contest] = {**{key: getattr(options, key) for key in HABITS + ONE_EVENT}, "start": event_start}
    saved["contests"] = contests
    db.set_setting(SETTING, json.dumps(saved, ensure_ascii=False))


class CabrilloFeatureMixin:
    def export_cabrillo(self):
        en = self.language == "en"
        preset = self._selected_contest_preset()
        if not preset:
            messagebox.showinfo("Cabrillo", "Select a contest preset first." if en else
                                "Bitte zuerst ein Contest-Preset auswählen.", parent=self)
            return
        session = self._contest_session()
        if session.get("running") and session.get("preset_name") == preset.get("name"):
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")  # its period may still be last year's
            preset = {**preset, "time_end": max(str(preset.get("time_end") or ""), now)}
        qsos = contest_qsos(preset, self.store.scan())
        if not qsos:
            messagebox.showinfo("Cabrillo", "There are no QSOs for this contest yet." if en else
                                "Zu diesem Contest gibt es noch keine QSOs.", parent=self)
            return
        self._cabrillo_dialog = CabrilloDialog(self, preset, qsos)


class CabrilloDialog(tk.Toplevel):
    def __init__(self, app, preset: dict, qsos: list[dict]):
        super().__init__(app)
        self.app, self.qsos, self.en = app, qsos, app.language == "en"
        self.options = initial_options(preset, qsos, load_settings(app.db), app._profile_values())
        self.result = cabrillo.Result()
        self._job = None
        self.vars: dict[str, tk.StringVar] = {}
        self.choices: dict[str, tuple] = {}
        self.title(self._t("Cabrillo exportieren", "Export Cabrillo"))
        configure_responsive_dialog(self, (940, 760), (640, 480))
        self.transient(app)
        self.configure(bg=theme.CARD)

        # Packed first, so the buttons stay visible however small the window gets.
        buttons = ttk.Frame(self, style="Card.TFrame", padding=(18, 8, 18, 14))
        buttons.pack(side="bottom", fill="x")
        ttk.Button(buttons, text=self._t("Schließen", "Close"), style="Secondary.TButton", command=self.destroy).pack(side="right")
        self.save_button = ttk.Button(buttons, text=self._t("Datei speichern …", "Save file …"), style="Primary.TButton", command=self.save)
        self.save_button.pack(side="right", padx=8)
        self.count_label = ttk.Label(buttons, text="", style="Muted.Card.TLabel")
        self.count_label.pack(side="left")

        form = ttk.Frame(self, style="Card.TFrame", padding=(18, 14, 18, 4))
        form.pack(side="top", fill="x")
        for column in range(4):
            form.columnconfigure(column, weight=1, uniform="cabrillo")
        self._entry(form, 0, 0, "contest", "Contest-Kürzel", "Contest name", cabrillo.KNOWN_NAMES)
        self._entry(form, 0, 1, "callsign", "Rufzeichen im Contest", "Contest callsign")
        self._entry(form, 0, 2, "dok", "DOK (ohne Mitgliedschaft: NM)", "DOK (non-members: NM)")
        self._entry(form, 0, 3, "score", "Punkte (optional)", "Claimed score (optional)")
        self._entry(form, 1, 0, "start", "Beginn UTC", "Start UTC")
        self._entry(form, 1, 1, "end", "Ende UTC", "End UTC")
        self._choice(form, 1, 2, "exchange", "Gesendeter Austausch", "Sent exchange", cabrillo.EXCHANGES)
        self._entry(form, 1, 3, "sent_text", "Gesendeter Text, z. B. CQ-Zone", "Sent text, e.g. CQ zone")
        self._choice(form, 2, 0, "operator", "Teilnahme", "Entry", cabrillo.OPERATORS)
        self._choice(form, 2, 1, "power", "Leistung", "Power", cabrillo.POWERS)
        self._choice(form, 2, 2, "assisted", "DX-Cluster oder Hilfe genutzt?", "DX cluster or help used?", cabrillo.ASSISTED)
        self._choice(form, 2, 3, "band", "Band", "Band", cabrillo.BAND_CATEGORIES)
        self._choice(form, 3, 0, "mode", "Betriebsart", "Mode", cabrillo.MODE_CATEGORIES)
        self._choice(form, 3, 1, "transmitter", "Sender", "Transmitters", cabrillo.TRANSMITTERS)
        self._choice(form, 3, 2, "station", "Standort", "Station", cabrillo.STATIONS)
        self._choice(form, 3, 3, "overlay", "Zusatzklasse", "Overlay", cabrillo.OVERLAYS)
        self._entry(form, 4, 0, "operators", "Operator-Rufzeichen", "Operator callsigns")
        self._entry(form, 4, 1, "name", "Name", "Name")
        self._entry(form, 4, 2, "email", "E-Mail (optional)", "E-mail (optional)")
        self._entry(form, 4, 3, "club", "Contest-Club (optional)", "Contest club (optional)")
        self._entry(form, 5, 0, "location", "LOCATION (außer USA/Kanada: DX)", "LOCATION (outside USA/Canada: DX)")
        self._entry(form, 5, 1, "locator", "Locator", "Locator")
        self._entry(form, 5, 2, "soapbox", "Kommentar (optional)", "Comment (optional)", span=2)

        body = ttk.Frame(self, style="Card.TFrame", padding=(18, 4, 18, 0))
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self.notes = tk.Text(body, height=4, wrap="word", font=("Segoe UI", 9), relief="flat", borderwidth=0,
                             bg=theme.CARD, fg=theme.TEXT, highlightthickness=0, takefocus=0)
        self.notes.grid(row=0, column=0, sticky="ew", pady=(4, 6))
        self.notes_scroll = ttk.Scrollbar(body, orient="vertical", command=self.notes.yview)
        self.notes.configure(yscrollcommand=self.notes_scroll.set)
        for level, colour in (("error", theme.ERR), ("warning", theme.WARN), ("info", theme.MUTED), ("ok", theme.OK)):
            self.notes.tag_configure(level, foreground=colour)
        self.preview = tk.Text(body, height=8, wrap="none", font=("Consolas", 9), relief="solid", borderwidth=1,
                               bg=theme.INPUT_BG, fg=theme.TEXT, takefocus=0)
        self.preview.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.preview.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.preview.configure(yscrollcommand=scroll.set)
        for variable in self.vars.values():
            variable.trace_add("write", self._changed)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.refresh()
        try:
            self.grab_set()
        except tk.TclError:  # not viewable yet on some Linux window managers
            self.after(150, lambda: self.winfo_exists() and self.grab_set())

    def _t(self, de: str, en: str) -> str:
        return en if self.en else de

    def _cell(self, form, row: int, column: int, label: str, span: int) -> ttk.Frame:
        cell = ttk.Frame(form, style="Card.TFrame")
        cell.grid(row=row, column=column, columnspan=span, sticky="nsew", pady=3,
                  padx=(0 if column == 0 else 5, 0 if column + span == 4 else 5))
        cell.columnconfigure(0, weight=1)
        ttk.Label(cell, text=label, style="Muted.Card.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 1))
        return cell

    def _entry(self, form, row, column, key, de, en, values=None, span=1) -> None:
        cell = self._cell(form, row, column, self._t(de, en), span)
        self.vars[key] = tk.StringVar(self, value=getattr(self.options, key))
        widget = (ttk.Combobox(cell, textvariable=self.vars[key], values=values, width=10) if values
                  else ttk.Entry(cell, textvariable=self.vars[key], width=10))
        widget.grid(row=1, column=0, sticky="ew")

    def _choice(self, form, row, column, key, de, en, options) -> None:
        cell = self._cell(form, row, column, self._t(de, en), 1)
        self.choices[key] = options
        labels = {code: self._t(german, english) for code, german, english in options}
        self.vars[key] = tk.StringVar(self, value=labels.get(getattr(self.options, key), ""))
        ttk.Combobox(cell, textvariable=self.vars[key], values=list(labels.values()), state="readonly", width=10).grid(row=1, column=0, sticky="ew")

    def collect(self) -> cabrillo.Options:
        values = {}
        for key, variable in self.vars.items():
            value = variable.get().strip()
            if key in self.choices:
                value = next((code for code, de, en in self.choices[key] if value in (de, en)), "")
            values[key] = value
        values["contest"] = cabrillo.cabrillo_name(values["contest"])
        return cabrillo.Options(preset_parts=self.options.preset_parts, rebuilt=self.options.rebuilt, **values)

    def destroy(self) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        super().destroy()

    def _changed(self, *_args) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
        self._job = self.after(250, self.refresh)

    def refresh(self) -> None:
        self._job = None
        self.result = cabrillo.build(self.qsos, self.collect(), f"DA6IT QSODesk {VERSION}")
        order = {"error": 0, "warning": 1, "info": 2}
        findings = sorted(self.result.findings, key=lambda f: order[f.level])
        self.notes.configure(state="normal")
        self.notes.delete("1.0", "end")
        for index, finding in enumerate(findings):
            self.notes.insert("end", ("\n" if index else "") + "• " + finding.text("en" if self.en else "de"), finding.level)
        if not findings:
            self.notes.insert("end", self._t("Alles vollständig.", "Everything complete."), "ok")
        self.notes.configure(state="disabled", height=min(6, max(2, len(findings))))
        if len(findings) > 3:
            self.notes_scroll.grid(row=0, column=1, sticky="ns", pady=(4, 6))
        else:
            self.notes_scroll.grid_remove()
        top = self.preview.yview()[0]
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", self.result.text.replace("\r\n", "\n"))
        self.preview.configure(state="disabled")
        self.preview.yview_moveto(top)
        self.count_label.configure(text=self._t(f"{self.result.count} QSOs in der Datei", f"{self.result.count} QSOs in the file"))
        self.save_button.state(["!disabled"] if self.result.ok else ["disabled"])

    def save(self) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        self.refresh()
        if not self.result.ok:
            return
        options = self.collect()
        target = filedialog.asksaveasfilename(
            parent=self, title=self._t("Cabrillo speichern", "Save Cabrillo"), defaultextension=".log",
            initialfile=re.sub(r"[^A-Z0-9-]", "-", options.callsign.upper()) + ".log",
            filetypes=(("Cabrillo", "*.log *.cbr"), (self._t("Alle Dateien", "All files"), "*.*")))
        if not target:
            return
        try:
            Path(target).write_bytes(self.result.text.encode("ascii"))
        except OSError as exc:
            write_startup_log("Cabrillo export failed: " + repr(exc))
            messagebox.showerror("Cabrillo", str(exc), parent=self)
            return
        remember(self.app.db, options, cabrillo.last_event(self.qsos, options.start, options.end)[0])
        self.app.status_var.set(self._t("Cabrillo-Datei gespeichert", "Cabrillo file saved"))
        messagebox.showinfo("Cabrillo", self._t(
            f"{self.result.count} QSOs gespeichert:\n{target}\n\nBitte lade die Datei beim Veranstalter hoch und lies "
            "die Antwort des Logroboters.",
            f"{self.result.count} QSOs saved:\n{target}\n\nUpload the file to the contest organizer and read the reply "
            "of the log robot."), parent=self)
        self.destroy()
