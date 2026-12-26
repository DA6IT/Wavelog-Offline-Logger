from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from app_common import write_startup_log
from dialogs import EditDialog, SyncProgressDialog
from dx_cluster import normalize_worked_mode
from logger_core import (
    ContestSyncEngine, SyncEngine, WavelogClient, merge_qso_records, merge_remote_into_local, qso_hash,
    utc_now_iso,
)
from online_services import ServiceStateStore, merge_statuses
from qsl_storage import QslStorage
from qso_tree_view import (
    NO_COUNTRY, PERIOD_CHOICES, QSL_CHOICES, SYNC_CHOICES, QsoFilter, apply_row_diff, filter_choices, filter_rows, insert_row,
    normalize_call_query, plan_row_diff,
)
from wsjtx_sync import format_wsjtx_result, load_wsjtx_settings, should_wsjtx_sync_for_reason, sync_wsjtx_with_local
from ui_theme import theme


class QsoSyncFeatureMixin:
    def _init_qso_sync_feature(self) -> None:
        self.sync_busy = False
        self.sync_withheld_deletions = 0
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_reason = ""
        self.sync_cancel_event: threading.Event | None = None
        self.sync_progress_dialog: SyncProgressDialog | None = None
        self.startup_full_sync_pending = True
        self.external_enrichment_pending: set[tuple[str, str]] = set()
        self.last_spottable_qso: dict | None = None

        # Logbook view/cache state. ADIF parsing and metadata collection are
        # intentionally kept off the Tk main thread so navigation stays fluid.
        self._qso_view_dirty = True
        self._qso_view_loaded = False
        self._qso_refresh_running = False
        self._qso_refresh_job = None
        self._qso_refresh_generation = 0
        self._qso_cache_generation = 0
        self._qso_tree_generation = -1
        self._qso_render_generation = 0
        self._qso_restore_selection: str | None = None
        self._qso_cached_qsos: list[dict] = []
        self._qso_cached_by_id: dict[str, dict] = {}
        self._qso_cached_meta_by_id: dict[str, dict] = {}
        self._qso_cached_qsl_by_wid: dict[int, dict] = {}
        self._qso_cached_direct_qsl: dict[str, dict[str, str]] = {}
        self._qso_cached_fastlog_worked_keys: set[tuple[str, str, str]] = set()
        self._qso_cached_rows: list[tuple[str, str, tuple]] = []
        # Rows currently shown in the Treeview (None while a full rebuild is
        # still running in batches). Enables incremental updates.
        self._qso_tree_rows: list[tuple[str, str, tuple]] | None = []
        self._qso_tree_render_rows: list[tuple[str, str, tuple]] = []
        self._qso_write_running = False
        self._qso_write_thread: threading.Thread | None = None
        # Rows removed from the view while their deletion is still written;
        # a refresh that scanned before the write must not show them again.
        self._qso_hidden_ids: set[str] = set()
        self._qso_cached_summary: dict[str, object] = {}
        # Callsign search and filters in the logbook view (v0.24.0).
        # ``_qso_tree_filter`` is the filter the Treeview currently shows.
        self._qso_filter = QsoFilter()
        self._qso_tree_filter = QsoFilter()
        self._qso_filter_job = None
        # DXCC country per local_id (not a visible column; for the filter).
        self._qso_cached_countries: dict[str, str] = {}
        self._qso_filter_maps: dict[str, dict[str, str]] = {}
        self._qso_render_source: list[tuple[str, str, tuple]] = []

    def _build_qsos_page(self):
        p = self._new_page("qsos")
        p.columnconfigure(0, weight=1)
        p.rowconfigure(1, weight=1)
        card_top = self._card(p, row=0, column=0, sticky="ew", pady=(0, 10))
        # Buttons on the first line, sync status on its own line below so a
        # long status text is never squeezed away by the buttons.
        top = ttk.Frame(card_top, style="Card.TFrame")
        top.pack(side="top", fill="x")
        ttk.Button(top, text="Synchronisieren", style="Primary.TButton", command=self.sync_now).pack(side="left")
        ttk.Button(top, text="ADI-Ordner öffnen", style="Secondary.TButton", command=self.open_log_dir).pack(side="left", padx=8)
        ttk.Button(top, text="ADIF importieren", style="Secondary.TButton", command=self.import_adif).pack(side="left")
        ttk.Button(top, text="ADIF exportieren", style="Secondary.TButton", command=self.export_adif).pack(side="left", padx=8)
        # v0.24.0: the WSJT-X/WS file sync used to be reachable only from the
        # bottom of its settings tab; give it its own visible button here.
        self.wsjtx_sync_button = ttk.Button(
            top, text="WSJT-X / WS abgleichen", style="Secondary.TButton", command=self.sync_wsjtx_now,
        )
        self.wsjtx_sync_button.pack(side="left")
        # Second line: the first one is already full in the smallest window.
        second = ttk.Frame(card_top, style="Card.TFrame")
        second.pack(side="top", fill="x", pady=(6, 0))
        self.online_logs_button = ttk.Button(
            second, text="Online-Logs abgleichen", style="Secondary.TButton", command=self.sync_online_services_now,
        )
        self.online_logs_button.pack(side="right")
        self.sync_label = tk.Label(second, text="", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9), anchor="w")
        self.sync_label.pack(side="left", fill="x", expand=True)

        card = self._card(p, row=1, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1)
        card.rowconfigure(1, weight=1)

        search = ttk.Frame(card, style="Card.TFrame")
        search.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        search_row = ttk.Frame(search, style="Card.TFrame")
        search_row.pack(side="top", fill="x")
        ttk.Label(search_row, text="Rufzeichen suchen", style="Card.TLabel").pack(side="left")
        self.qso_search_var = tk.StringVar()
        self.qso_search_entry = ttk.Entry(search_row, textvariable=self.qso_search_var, width=18)
        self.qso_search_entry.pack(side="left", padx=(8, 4))
        self.qso_search_clear_button = ttk.Button(
            search_row, text="✕", width=3, style="Secondary.TButton", command=self.clear_qso_search,
        )
        self.qso_search_clear_button.pack(side="left")
        self.qso_filter_reset_button = ttk.Button(
            search_row, text="Filter zurücksetzen", style="Secondary.TButton", command=self.reset_qso_filters,
        )
        self.qso_filter_reset_button.pack(side="left", padx=(10, 0))
        self.qso_export_filtered_button = ttk.Button(
            search_row, text="Gefilterte exportieren", style="Secondary.TButton", command=self.export_filtered_adif,
        )
        self.qso_export_filtered_button.pack(side="left", padx=(8, 0))
        self.qso_search_result_label = tk.Label(search_row, text="", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9))
        self.qso_search_result_label.pack(side="left", padx=(10, 0))
        self.qso_search_var.trace_add("write", lambda *_: self._qso_search_changed())
        self.qso_search_entry.bind("<Escape>", lambda _e: self.clear_qso_search())
        self.qso_search_entry.bind("<Return>", lambda _e: self._apply_qso_search_now())
        self.qso_search_entry.bind("<Down>", lambda _e: self._focus_first_qso_row())
        self.bind("<Control-f>", self._focus_qso_search, add="+")
        self.bind("<Control-F>", self._focus_qso_search, add="+")

        # Filters (v0.24.0): all combine with the callsign search (AND).
        filter_row = ttk.Frame(search, style="Card.TFrame")
        filter_row.pack(side="top", fill="x", pady=(8, 0))
        self.qso_filter_vars: dict[str, tk.StringVar] = {}
        self.qso_filter_combos: dict[str, ttk.Combobox] = {}
        self._qso_filter_cells: list[ttk.Frame] = []
        for key, label, width in (
            ("band", "Band", 10),
            ("mode", "Mode", 10),
            ("period", "Zeitraum", 15),
            ("country", "Land", 21),
            ("qsl", "QSL", 22),
            ("sync", "Sync", 18),
        ):
            cell = ttk.Frame(filter_row, style="Card.TFrame")
            ttk.Label(cell, text=label, style="Card.TLabel").pack(side="left", padx=(0, 4))
            var = tk.StringVar()
            combo = ttk.Combobox(cell, textvariable=var, state="readonly", width=width)
            combo.pack(side="left")
            combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_qso_search_now())
            self.qso_filter_vars[key] = var
            self.qso_filter_combos[key] = combo
            self._qso_filter_cells.append(cell)
        self._qso_filter_columns = 0
        filter_row.bind("<Configure>", lambda event: self._layout_qso_filter_cells(event.width), add="+")
        self._layout_qso_filter_cells(0)
        self._update_qso_filter_choices()

        cols = ("date", "time", "call", "operator", "contest", "band", "mode", "freq", "rst", "status", "email_qsl", "qrz", "lotw", "eqsl", "clublog", "dcl")
        self.tree = ttk.Treeview(card, columns=cols, show="headings", selectmode="extended")
        headings = {"date":"Datum UTC", "time":"Zeit", "call":"Call", "operator":"Operator", "contest":"Contest", "band":"Band", "mode":"Mode", "freq":"MHz", "rst":"RST", "status":"Sync", "email_qsl":"E-Mail QSL",
                    "qrz":"QRZ", "lotw":"LoTW", "eqsl":"eQSL", "clublog":"ClubLog", "dcl":"DCL"}
        widths = {"date":88,"time":62,"call":88,"operator":82,"contest":100,"band":52,"mode":60,"freq":80,"rst":62,"status":88,"email_qsl":78,
                  "qrz":52,"lotw":52,"eqsl":52,"clublog":62,"dcl":52}
        for c in cols:
            self.tree.heading(c, text=self._tr(headings[c]))
            self.tree.column(c, width=widths[c], minwidth=45, stretch=(c in ("call", "contest")))
        self.tree.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(card, orient="vertical", command=self.tree.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("local", foreground=theme.MUTED)
        self.tree.tag_configure("wavelog", foreground=theme.OK)
        self.tree.tag_configure("modified", foreground=theme.WARN)
        self.tree.tag_configure("conflict", foreground=theme.ERR)
        self.tree.tag_configure("error", foreground=theme.ERR)
        self.tree.bind("<Double-1>", lambda e: self.edit_selected_qso())
        self.tree.bind("<ButtonRelease-1>", self._qso_tree_clicked, add="+")
        self.tree.bind("<<TreeviewSelect>>", self._sync_selection_changed)

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="QSO bearbeiten", style="Secondary.TButton", command=self.edit_selected_qso).pack(side="left")
        self.delete_qso_button = ttk.Button(
            actions,
            text="QSO löschen",
            style="Secondary.TButton",
            command=self.delete_selected_qso,
        )
        self.delete_qso_button.pack(side="left", padx=8)
        self.qsl_mail_button = ttk.Button(
            actions,
            text="QSL E-Mail senden",
            style="Secondary.TButton",
            command=self.send_selected_qsl_email,
        )
        self.qsl_mail_button.pack(side="left")
        self.take_wavelog_button = ttk.Button(actions, text="Wavelog-Version übernehmen", style="Secondary.TButton", command=lambda: self.resolve_conflict(False))
        self.take_wavelog_button.pack(side="right")
        self.force_local_button = ttk.Button(actions, text="Lokale Version erzwingen", style="Secondary.TButton", command=lambda: self.resolve_conflict(True))
        self.force_local_button.pack(side="right", padx=8)

        detail_row = ttk.Frame(card, style="Card.TFrame")
        detail_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.eqsl_card_button = ttk.Button(
            detail_row, text="eQSL-Karte", style="Secondary.TButton", command=self.show_eqsl_card,
        )
        self.eqsl_card_button.pack(side="right", anchor="n")
        self.sync_detail_label = tk.Label(
            detail_row, text="Keine offenen Sync-Details.", bg=theme.CARD, fg=theme.MUTED,
            font=("Segoe UI", 9), anchor="w", justify="left", wraplength=1050,
        )
        self.sync_detail_label.pack(side="left", fill="x", expand=True)

        legend = tk.Label(card, text="QSL-Status: ✓ bestätigt · ↑ gesendet/hochgeladen · … wartet · — kein Status · ? nicht verfügbar · E-Mail QSL: ✅ versendet · — nicht versendet",
                          bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8), anchor="w")
        legend.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self._sync_selection_changed()

    # -- callsign search ------------------------------------------------------
    def _qso_search_changed(self):
        """Typing: filter after a short pause so large logbooks stay fluid."""
        if self._qso_filter_job is not None:
            try:
                self.after_cancel(self._qso_filter_job)
            except tk.TclError:
                pass
        self._qso_filter_job = self.after(200, self._apply_qso_search_now)

    def _apply_qso_search_now(self):
        self._qso_filter_job = None
        if self.closing:
            return
        criteria = self._current_qso_filter()
        if criteria == self._qso_filter:
            return
        self._qso_filter = criteria
        self._ensure_qso_tree_rendered()
        self._update_qso_search_result()

    def _current_qso_filter(self) -> QsoFilter:
        values: dict[str, str] = {}
        for key, var in getattr(self, "qso_filter_vars", {}).items():
            values[key] = self._qso_filter_maps.get(key, {}).get(var.get(), "")
        if values.get("period"):
            # Relative periods ("today", "7d") change at UTC midnight.
            values["day"] = datetime.now(timezone.utc).date().isoformat()
        return QsoFilter(call=normalize_call_query(self.qso_search_var.get()), **values)

    def _update_qso_filter_choices(self, found: dict | None = None):
        """Fill the filter lists from the current logbook; keep selections."""
        combos = getattr(self, "qso_filter_combos", None)
        if not combos:
            return
        if found is None:
            found = filter_choices(self._qso_cached_rows, self._qso_cached_countries)
        if found == getattr(self, "_qso_filter_choices_shown", None):
            return  # unchanged (the normal case after saving a QSO)
        self._qso_filter_choices_shown = found
        tr = self._tr
        maps: dict[str, list[tuple[str, str]]] = {
            "band": [(tr("Alle Bänder"), "")] + [(band, band) for band in found["bands"]],
            "mode": [(tr("Alle Modes"), "")] + [(mode, mode) for mode in found["modes"]],
            "period": [(tr(label), key) for key, label in PERIOD_CHOICES]
            + [(year, f"year:{year}") for year in found["years"]],
            "country": [(tr("Alle Länder"), "")] + [(name, name) for name in found["countries"]]
            + ([(tr("(ohne Land)"), NO_COUNTRY)] if found.get("no_country") else []),
            "qsl": [(tr(label), key) for key, label in QSL_CHOICES],
            "sync": [(tr(label), key) for key, label in SYNC_CHOICES],
        }
        for key, entries in maps.items():
            combo = combos[key]
            var = self.qso_filter_vars[key]
            previous_key = self._qso_filter_maps.get(key, {}).get(var.get(), "")
            self._qso_filter_maps[key] = {display: value for display, value in entries}
            combo.configure(values=[display for display, _value in entries])
            display = next((d for d, value in entries if value == previous_key), None)
            if display is None:
                # The selected value vanished from the logbook (e.g. last QSO
                # of that band deleted): keep filtering by it visibly.
                display = previous_key.split(":", 1)[-1] if previous_key else entries[0][0]
                if previous_key:
                    self._qso_filter_maps[key][display] = previous_key
            var.set(display)

    def _layout_qso_filter_cells(self, width: int):
        """One line when the window is wide enough, otherwise two lines of
        three filters, so no filter is ever cut off at the right edge."""
        cells = getattr(self, "_qso_filter_cells", [])
        if not cells:
            return
        gap = 12
        needed = sum(cell.winfo_reqwidth() for cell in cells) + gap * (len(cells) - 1)
        columns = len(cells) if width <= 1 or needed <= width else (len(cells) + 1) // 2
        if columns == self._qso_filter_columns:
            return
        self._qso_filter_columns = columns
        for index, cell in enumerate(cells):
            row, column = divmod(index, columns)
            cell.grid(
                row=row, column=column, sticky="w",
                padx=(0 if column == 0 else gap, 0), pady=(0 if row == 0 else 6, 0),
            )

    def reset_qso_filters(self):
        for key, var in getattr(self, "qso_filter_vars", {}).items():
            entries = list(self._qso_filter_maps.get(key, {}))
            var.set(entries[0] if entries else "")
        if self.qso_search_var.get():
            self.qso_search_var.set("")
        self._apply_qso_search_now()

    def export_filtered_adif(self):
        if not self._qso_filter.active:
            self.export_adif()
            return
        if self._qso_view_dirty or self._qso_write_running or self._qso_refresh_running:
            # The table may not yet show the latest edits/deletions; export
            # only what the user can actually see after the refresh.
            self.refresh_qsos(immediate=True)
            messagebox.showinfo(
                "ADIF exportieren",
                self._tr("Das Logbuch wird gerade aktualisiert. Bitte gleich noch einmal exportieren."),
                parent=self,
            )
            return
        rows = self._visible_qso_rows()
        if not rows:
            messagebox.showinfo(
                "ADIF exportieren", self._tr("Der aktuelle Filter zeigt keine QSOs."), parent=self,
            )
            return
        name = self._current_profile().get("name", "profil")
        target = filedialog.asksaveasfilename(
            title="ADIF exportieren", defaultextension=".adi",
            initialfile=f"wavelog-offline-{name}-filter.adi",
            filetypes=(("ADIF-Datei", "*.adi"), ("Alle Dateien", "*.*")), parent=self,
        )
        if not target:
            return
        local_ids = [row[0] for row in rows]
        store = self.store
        button = getattr(self, "qso_export_filtered_button", None)
        if button is not None:
            button.state(["disabled"])
        self.status_var.set(self._tr("ADIF-Export läuft …"))

        def finish(report=None, error=None):
            if self.closing:
                return
            self._update_qso_search_result()  # re-enables the button
            if error is not None:
                self.status_var.set(self._tr("ADIF-Export fehlgeschlagen"))
                messagebox.showerror("ADIF-Export fehlgeschlagen", error, parent=self)
                return
            self.status_var.set(f"ADIF-Export: {report['exported']} QSO(s)")
            messagebox.showinfo(
                "ADIF-Export abgeschlossen",
                f"{report['exported']} QSO(s) exportiert nach:\n{report['target']}", parent=self,
            )

        def worker():
            # Reading the ADIF store takes ~1 s for very large logbooks.
            try:
                report = store.export_adif(Path(target), local_ids=local_ids)
            except Exception as exc:
                message = str(exc)
                if not self.closing:
                    self.after(0, lambda: finish(error=message))
                return
            if not self.closing:
                self.after(0, lambda: finish(report=report))

        threading.Thread(target=worker, name="adif-export-filtered", daemon=True).start()

    def clear_qso_search(self):
        if self.qso_search_var.get():
            self.qso_search_var.set("")
        self._apply_qso_search_now()
        self.qso_search_entry.focus_set()

    def _focus_qso_search(self, _event=None):
        if getattr(self, "current_page", "") != "qsos":
            return None
        self.qso_search_entry.focus_set()
        self.qso_search_entry.select_range(0, "end")
        return "break"

    def _focus_first_qso_row(self):
        children = self.tree.get_children()
        if children:
            self.tree.focus_set()
            self.tree.selection_set(children[0])
            self.tree.focus(children[0])
            self.tree.see(children[0])
        return "break"

    def _visible_qso_rows(self) -> list[tuple[str, str, tuple]]:
        hidden = self._qso_hidden_ids
        rows = [row for row in self._qso_cached_rows if row[0] and row[0] not in hidden]
        return filter_rows(rows, self._qso_filter, self._qso_cached_countries)

    def _update_qso_search_result(self):
        label = getattr(self, "qso_search_result_label", None)
        if label is None:
            return
        criteria = self._qso_filter
        export_button = getattr(self, "qso_export_filtered_button", None)
        reset_button = getattr(self, "qso_filter_reset_button", None)
        for button in (export_button, reset_button):
            if button is not None:
                button.state(["!disabled"] if criteria.active else ["disabled"])
        if not criteria.active:
            label.configure(text="")
            return
        count = len(self._qso_tree_rows) if self._qso_tree_rows is not None else len(self._visible_qso_rows())
        if criteria.only_call:
            if count:
                text = f"{count} Treffer" if self.language != "en" else f"{count} match{'es' if count != 1 else ''}"
            else:
                text = self._tr("Kein QSO mit diesem Rufzeichen")
        else:
            total = sum(1 for row in self._qso_cached_rows if row[0] and row[0] not in self._qso_hidden_ids)
            if count:
                text = f"{count} von {total} QSOs" if self.language != "en" else f"{count} of {total} QSOs"
            else:
                text = self._tr("Keine QSOs für diesen Filter")
        label.configure(text=text, fg=theme.MUTED if count else theme.WARN)

    @staticmethod
    def _display_qsl_status(value: str | None) -> str:
        return {"confirmed":"✓", "sent":"↑", "pending":"…", "none":"—", "unknown":"?"}.get((value or "unknown").lower(), "?")

    @staticmethod
    def _display_email_qsl_status(
        payload: dict | None,
    ) -> str:
        if not isinstance(payload, dict):
            return "—"

        mail_status = str(
            payload.get("mailStatus")
            or payload.get("mail_status")
            or ""
        ).strip().lower()

        sent_at = str(
            payload.get("emailSentAt")
            or payload.get("email_sent_at")
            or ""
        ).strip()

        if mail_status == "sent" or sent_at:
            return "✅"

        return "—"

    @staticmethod
    def _display_sync_status(meta: dict | None) -> tuple[str, str]:
        if not meta or meta.get("wavelog_id") is None:
            status = (meta or {}).get("status", "local_only")
            if status == "error":
                return "SYNC-FEHLER", "error"
            return "LOCAL ONLY", "local"
        status = meta.get("status", "synced")
        if status == "synced":
            return "WAVELOG ✓", "wavelog"
        if status == "modified":
            return "GEÄNDERT", "modified"
        if status == "pending_delete":
            return "LÖSCHEN …", "modified"
        if status == "conflict":
            return "KONFLIKT", "conflict"
        if status == "error":
            return "SYNC-FEHLER", "error"
        return status.upper(), "modified"

    def refresh_qsos(self, *, force: bool = True, immediate: bool = False):
        """Invalidate/schedule the logbook view without blocking Tk.

        ``force`` means the underlying data may have changed. Normal page
        navigation uses ``force=False`` and therefore reuses the existing cache.
        """
        if not hasattr(self, "tree"):
            return

        if force:
            self._qso_view_dirty = True
            self._qso_refresh_generation += 1

        # Cached data is current: showing the page only needs a render if the
        # current Treeview has not yet seen this cache generation.
        if self._qso_view_loaded and not self._qso_view_dirty:
            self._apply_qso_summary()
            if getattr(self, "current_page", "") == "qsos":
                self._ensure_qso_tree_rendered()
            return

        # One worker at a time. A data change during a running worker bumps the
        # generation; the stale result is discarded and a new pass is queued.
        if self._qso_refresh_running:
            return

        if self._qso_refresh_job is not None:
            if not immediate:
                return
            try:
                self.after_cancel(self._qso_refresh_job)
            except tk.TclError:
                pass
            self._qso_refresh_job = None

        delay = 0 if immediate else (50 if getattr(self, "current_page", "") == "qsos" else 180)
        self._qso_refresh_job = self.after(delay, self._start_qso_refresh)

    def _start_qso_refresh(self):
        self._qso_refresh_job = None
        if self.closing or self._qso_refresh_running:
            return
        if self._qso_view_loaded and not self._qso_view_dirty:
            self._ensure_qso_tree_rendered()
            return

        self._qso_refresh_running = True
        generation = self._qso_refresh_generation
        store = self.store
        db = self.db
        try:
            profile_id = str(self._current_profile().get("id") or "")
        except Exception:
            profile_id = ""

        if getattr(self, "current_page", "") == "qsos" and not self._qso_view_loaded:
            self.sync_label.configure(text=self._tr("Logbuch wird geladen …"))

        def worker():
            try:
                self._wait_profile_index()
                scan_started = utc_now_iso()
                qsos = store.scan()

                # Keep sync metadata consistent, but do this away from the Tk
                # thread. MetadataDB uses check_same_thread=False + its own lock.
                db.reconcile_index(qsos, scan_started=scan_started)

                # One bulk query for sync_meta instead of get_meta() per QSO.
                metas = db.list_meta()
                meta_by_id = {
                    str(meta.get("local_id") or ""): meta
                    for meta in metas
                    if meta.get("local_id")
                }

                # QSL metadata is read in the worker as well. Even with many
                # linked QSOs this can no longer freeze navigation.
                # One bulk query instead of get_qsl_status() per linked QSO.
                all_qsl = db.qsl_status_map()
                # Uploads/confirmations of the direct online logbooks (v1.0).
                direct_qsl = ServiceStateStore(db).status_map()
                unknown_qsl = {
                    "qrz": "unknown", "lotw": "unknown", "eqsl": "unknown",
                    "clublog": "unknown", "dcl": "unknown",
                }
                qsl_by_wid: dict[int, dict] = {}
                for meta in metas:
                    wid = meta.get("wavelog_id")
                    if wid is None:
                        continue
                    try:
                        wid_int = int(wid)
                    except (TypeError, ValueError):
                        continue
                    if wid_int not in qsl_by_wid:
                        qsl_by_wid[wid_int] = all_qsl.get(wid_int) or dict(unknown_qsl)

                qsl_card_status_by_local = (
                    QslStorage(
                        db
                    ).list_status_snapshots_by_local()
                )

                rows: list[tuple[str, str, tuple]] = []
                countries: dict[str, str] = {}
                country_memo: dict[str, str] = {}
                country_db = getattr(self, "country_db", None)
                fastlog_worked_keys: set[tuple[str, str, str]] = set()
                # Formatting memos: identical inputs repeat thousands of times.
                mode_memo: dict[tuple[str, str], str] = {}
                qsl_display_memo: dict[int, tuple[str, ...]] = {}
                unknown_display = tuple(
                    self._display_qsl_status("unknown") for _service in range(5)
                )
                for q in qsos:
                    local_id = str(q.get("local_id") or "")
                    qso_call = str(q.get("call") or "").strip().upper()
                    qso_band = str(q.get("band") or "").strip()
                    raw_mode = str(q.get("mode") or "")
                    qso_mode = mode_memo.get((raw_mode, qso_band))
                    if qso_mode is None:
                        qso_mode = mode_memo[(raw_mode, qso_band)] = normalize_worked_mode(
                            raw_mode, band=qso_band,
                        )
                    if qso_call and qso_band and qso_mode:
                        fastlog_worked_keys.add((qso_call, qso_band, qso_mode))
                    meta = meta_by_id.get(local_id)
                    status_text, tag = self._display_sync_status(meta)

                    # One spelling per DXCC entity: the CTY.DAT name of the
                    # callsign wins over stored names ("FEDERAL REPUBLIC OF
                    # GERMANY" from Wavelog vs "Fed. Rep. of Germany").
                    country = country_memo.get(qso_call, "") if qso_call else ""
                    if qso_call and qso_call not in country_memo:
                        try:
                            info = country_db.lookup(qso_call) if country_db is not None else None
                        except Exception:
                            info = None
                        country = country_memo[qso_call] = info.country if info else ""
                    if not country:
                        country = str(q.get("country") or "").strip()
                    if country:
                        countries[local_id] = country

                    tm = str(q.get("time_on") or "")
                    if len(tm) >= 6:
                        tm = f"{tm[:2]}:{tm[2:4]}:{tm[4:6]}"

                    wid = meta.get("wavelog_id") if meta else None
                    qsl_display = unknown_display
                    if wid is not None:
                        try:
                            wid_int = int(wid)
                        except (TypeError, ValueError):
                            wid_int = None
                        if wid_int is not None:
                            qsl_display = qsl_display_memo.get(wid_int)
                            if qsl_display is None:
                                qsl = qsl_by_wid.get(wid_int) or {}
                                qsl_display = qsl_display_memo[wid_int] = tuple(
                                    self._display_qsl_status(qsl.get(service) if qsl else "unknown")
                                    for service in ("qrz", "lotw", "eqsl", "clublog", "dcl")
                                )
                    if local_id in direct_qsl:
                        merged = merge_statuses(
                            qsl_by_wid.get(int(wid)) if str(wid or "").isdigit() else None, direct_qsl[local_id],
                        )
                        qsl_display = tuple(
                            self._display_qsl_status(merged.get(service))
                            for service in ("qrz", "lotw", "eqsl", "clublog", "dcl")
                        )

                    rows.append((
                        local_id,
                        tag,
                        (
                            q.get("qso_date", ""),
                            tm,
                            q.get("call", ""),
                            q.get("operator_call", "") or "—",
                            q.get("contest_id", "") or "—",
                            q.get("band", ""),
                            q.get("mode", ""),
                            q.get("freq", ""),
                            f"{q.get('rst_sent','')}/{q.get('rst_rcvd','')}",
                            status_text,
                            self._display_email_qsl_status(
                                (
                                    qsl_card_status_by_local.get(
                                        local_id
                                    )
                                    or {}
                                ).get("payload")
                            ),
                            *qsl_display,
                        ),
                    ))

                local_only = sum(
                    1 for meta in metas
                    if meta.get("wavelog_id") is None
                    and meta.get("status") not in ("pending_delete",)
                )
                wavelog = sum(
                    1 for meta in metas
                    if meta.get("wavelog_id") is not None
                    and meta.get("status") == "synced"
                )
                issues = sum(
                    1 for meta in metas
                    if meta.get("status") in ("modified", "conflict", "error", "pending_delete")
                )
                last = db.get_setting("last_sync_at", "")
                # Worked-before caches for logging/DX cluster are computed
                # here instead of on the Tk thread.
                worked_cache = self._compute_dx_cluster_worked_cache(qsos)

                result = {
                    "qsos": qsos,
                    "rows": rows,
                    "countries": countries,
                    # Built here, not on the Tk thread (~0.2 s for 30k QSOs).
                    "filter_choices": filter_choices(rows, countries),
                    "meta_by_id": meta_by_id,
                    "qsl_by_wid": qsl_by_wid,
                    "direct_qsl": direct_qsl,
                    "fastlog_worked_keys": fastlog_worked_keys,
                    "local_only": local_only,
                    "wavelog": wavelog,
                    "issues": issues,
                    "last_sync": last,
                    "profile_id": profile_id,
                    "db": db,
                    "worked_cache": worked_cache,
                }
                if not self.closing:
                    self.after(0, lambda: self._qso_refresh_ready(generation, result))
            except Exception as exc:
                message = repr(exc)
                if not self.closing:
                    self.after(0, lambda: self._qso_refresh_failed(generation, message))

        threading.Thread(
            target=worker,
            name="logbook-view-refresh",
            daemon=True,
        ).start()

    def _qso_refresh_ready(self, generation: int, result: dict):
        self._qso_refresh_running = False
        if self.closing:
            return

        # Profile changed or data changed while the worker was running.
        if (
            generation != self._qso_refresh_generation
            or result.get("db") is not self.db
            or str(result.get("profile_id") or "") != str(self._current_profile().get("id") or "")
        ):
            self.refresh_qsos(force=False, immediate=getattr(self, "current_page", "") == "qsos")
            return

        qsos = list(result["qsos"])
        self._qso_cached_qsos = qsos
        self._qso_cached_by_id = {
            str(q.get("local_id") or ""): q
            for q in qsos
            if q.get("local_id")
        }
        self._qso_cached_rows = list(result["rows"])
        self._qso_cached_countries = dict(result.get("countries") or {})
        self._update_qso_filter_choices(result.get("filter_choices"))
        if self._qso_hidden_ids:
            self._qso_hidden_ids.intersection_update(self._qso_cached_by_id)
        self._qso_cached_meta_by_id = dict(result["meta_by_id"])
        self._qso_cached_qsl_by_wid = dict(result["qsl_by_wid"])
        self._qso_cached_direct_qsl = dict(result.get("direct_qsl") or {})
        self._qso_cached_fastlog_worked_keys = set(result["fastlog_worked_keys"])
        self._qso_cached_summary = {
            "count": len(qsos),
            "local_only": int(result["local_only"]),
            "wavelog": int(result["wavelog"]),
            "issues": int(result["issues"]),
            "last_sync": str(result["last_sync"] or ""),
        }
        self._qso_view_dirty = False
        self._qso_view_loaded = True
        self._qso_cache_generation += 1

        # These caches are useful to the logging/DX-cluster pages too. Updating
        # them from the already parsed QSO list avoids another ADIF scan.
        self._apply_dx_cluster_worked_cache(result["worked_cache"])
        self._remember_last_spottable_from_cache(qsos)
        self._apply_qso_summary()

        if hasattr(self, "_refresh_qsl_recommendations"):
            self._refresh_qsl_recommendations()

        current_page = getattr(self, "current_page", "")
        if current_page == "qsos":
            self._ensure_qso_tree_rendered()
        elif current_page == "fast_log":
            self.refresh_fast_log_page()
        elif current_page == "stats":
            self.refresh_stats()

    def _qso_refresh_failed(self, generation: int, message: str):
        self._qso_refresh_running = False
        write_startup_log("Logbuch-Refresh fehlgeschlagen: " + message)
        if generation != self._qso_refresh_generation:
            self.refresh_qsos(force=False)
            return
        if getattr(self, "current_page", "") == "qsos":
            self.sync_label.configure(text=self._tr("Logbuch konnte nicht aktualisiert werden"))

    def _remember_last_spottable_from_cache(self, qsos: list[dict]):
        latest = next(
            (
                q for q in qsos
                if q.get("call") and (q.get("freq") or q.get("frequency"))
            ),
            None,
        )
        self.last_spottable_qso = None
        self._remember_last_spottable_qso(latest)

    def _apply_qso_summary(self):
        if not self._qso_cached_summary:
            return
        summary = self._qso_cached_summary
        last = str(summary.get("last_sync") or "")
        suffix = f" · letzter Sync {last}" if last else " · noch nicht synchronisiert"
        issues = int(summary.get("issues") or 0)
        issue_text = f" · {issues} offen" if issues else ""
        count = int(summary.get("count") or 0)

        self.sync_label.configure(
            text=(
                f"{count} QSOs · {int(summary.get('wavelog') or 0)} WAVELOG · "
                f"{int(summary.get('local_only') or 0)} LOCAL ONLY"
                f"{issue_text}{suffix}"
            )
        )
        if hasattr(self, "footer_qso_var"):
            self.footer_qso_var.set(f"{count} QSOs")
            profile_name = self._current_profile().get("name", "Profil")
            self.footer_db_var.set(f"{profile_name} · {Path(self.db.path).name}")

    def _ensure_qso_tree_rendered(self):
        if not self._qso_view_loaded:
            return
        if (
            self._qso_tree_generation == self._qso_cache_generation
            and self._qso_tree_filter == self._qso_filter
        ):
            return

        rows = self._visible_qso_rows()
        if self._qso_tree_rows is not None and self._qso_tree_rows:
            ops = plan_row_diff(self._qso_tree_rows, rows)
            if ops is not None:
                # Add/edit/delete/status changes: touch only the changed rows
                # instead of rebuilding thousands of Treeview items.
                try:
                    apply_row_diff(self.tree, ops)
                except tk.TclError:
                    ops = None
                if ops is not None:
                    self._qso_tree_rows = rows
                    self._qso_tree_generation = self._qso_cache_generation
                    self._qso_tree_filter = self._qso_filter
                    self._update_qso_search_result()
                    restore = self._qso_restore_selection
                    if restore and self.tree.exists(restore):
                        self.tree.selection_set(restore)
                        self.tree.focus(restore)
                        self.tree.see(restore)
                    self._qso_restore_selection = None
                    self._sync_selection_changed()
                    return

        selected = self._qso_restore_selection or self.selected_id()
        try:
            yview = self.tree.yview()
        except tk.TclError:
            yview = ()

        self._qso_render_generation += 1
        render_generation = self._qso_render_generation
        self._qso_tree_rows = None
        self._qso_render_source = rows
        self._qso_render_filter = self._qso_filter
        self.tree.delete(*self.tree.get_children())

        # Render in chunks. Tk gets control back between chunks, so even a
        # very large logbook does not turn the window "Not responding".
        self._render_qso_tree_batch(
            render_generation,
            0,
            selected,
            yview,
        )

    def _render_qso_tree_batch(
        self,
        render_generation: int,
        start: int,
        selected: str | None,
        yview: tuple,
    ):
        if self.closing or render_generation != self._qso_render_generation:
            return

        rows = self._qso_render_source
        batch_size = 400
        end = min(len(rows), start + batch_size)
        if start == 0:
            self._qso_tree_render_rows = []
        rendered = self._qso_tree_render_rows

        hidden = self._qso_hidden_ids
        for row in rows[start:end]:
            if not row[0] or row[0] in hidden:
                continue
            try:
                insert_row(self.tree, "end", row)
                rendered.append(row)
            except tk.TclError:
                # A duplicate/corrupt id should not make the complete view fail.
                continue

        if end < len(rows):
            self.after_idle(
                lambda: self._render_qso_tree_batch(
                    render_generation,
                    end,
                    selected,
                    yview,
                )
            )
            return

        self._qso_tree_generation = self._qso_cache_generation
        self._qso_tree_filter = getattr(self, "_qso_render_filter", self._qso_filter)
        self._qso_tree_rows = list(rendered)
        self._update_qso_search_result()
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.focus(selected)
            self.tree.see(selected)
        elif yview:
            try:
                self.tree.yview_moveto(float(yview[0]))
            except (tk.TclError, ValueError, TypeError):
                pass
        self._qso_restore_selection = None
        self._sync_selection_changed()

    def _cached_qso(self, local_id: str | None) -> dict | None:
        if not local_id:
            return None
        cached = self._qso_cached_by_id.get(str(local_id))
        if cached is not None and not self._qso_view_dirty:
            return dict(cached)
        return self.store.find(str(local_id))

    def selected_ids(self) -> tuple[str, ...]:
        if not hasattr(self, "tree"):
            return ()
        return tuple(str(value) for value in self.tree.selection())

    def selected_id(self) -> str | None:
        selected = self.selected_ids()
        return selected[0] if selected else None

    def import_adif(self):
        source = filedialog.askopenfilename(
            title="ADIF importieren", filetypes=(("ADIF-Dateien", "*.adi *.adif"), ("Alle Dateien", "*.*")), parent=self,
        )
        if not source:
            return
        if not messagebox.askyesno(
            "ADIF importieren",
            "Die Datei wird geprüft und mit dem lokalen Profil-Logbuch zusammengeführt. "
            "Dubletten werden übersprungen und vorher wird automatisch ein ZIP-Backup erzeugt.\n\nFortfahren?",
            parent=self,
        ):
            return
        try:
            report = self.store.import_adif(Path(source))
            self.db.reconcile_index(self.store.scan()); self.refresh_qsos(); self.refresh_stats()
            invalid = f"\nUngültig: {len(report['invalid'])}" if report["invalid"] else ""
            messagebox.showinfo(
                "ADIF-Import abgeschlossen",
                f"Importiert: {report['imported']}\nDubletten übersprungen: {report['skipped']}{invalid}\n\nBackup: {report['backup']}",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("ADIF-Import fehlgeschlagen", str(exc), parent=self)

    def export_adif(self):
        initial = f"wavelog-offline-{self._current_profile().get('name','profil')}.adi"
        target = filedialog.asksaveasfilename(
            title="ADIF exportieren", defaultextension=".adi", initialfile=initial,
            filetypes=(("ADIF-Datei", "*.adi"), ("Alle Dateien", "*.*")), parent=self,
        )
        if not target:
            return
        try:
            report = self.store.export_adif(Path(target))
            messagebox.showinfo("ADIF-Export abgeschlossen", f"{report['exported']} QSO(s) exportiert nach:\n{report['target']}", parent=self)
        except Exception as exc:
            messagebox.showerror("ADIF-Export fehlgeschlagen", str(exc), parent=self)

    def _sync_selection_changed(self, _event=None):
        if not hasattr(self, "sync_detail_label"):
            return
        selection_count = len(self.selected_ids())
        if hasattr(self, "delete_qso_button"):
            self.delete_qso_button.configure(
                text=(
                    f"{selection_count} QSOs löschen"
                    if selection_count > 1
                    else "QSO löschen"
                ),
                state="disabled" if getattr(self, "_qso_write_running", False) else "normal",
            )
        local_id = self.selected_id()
        meta = self.db.get_meta(local_id) if local_id else None
        status = str((meta or {}).get("status") or "")
        is_conflict = status == "conflict"
        button_state = "normal" if is_conflict else "disabled"
        self.take_wavelog_button.configure(state=button_state)
        self.force_local_button.configure(state=button_state)
        if status == "error":
            detail = str((meta or {}).get("last_error") or "Kein technischer Fehlertext gespeichert.").strip()
            self.sync_detail_label.configure(text=self._tr("SYNC-FEHLER: ") + detail[:900], fg=theme.ERR)
        elif status == "conflict":
            reason = str((meta or {}).get("last_error") or "Lokale und Wavelog-Version unterscheiden sich.")
            explanations = {
                "both_changed": "Lokale und Wavelog-Version wurden seit dem letzten gemeinsamen Stand geändert.",
                "remote_deleted": "Das QSO wurde in Wavelog gelöscht, lokal aber anschließend verändert.",
            }
            self.sync_detail_label.configure(text=self._tr("KONFLIKT: ") + self._tr(explanations.get(reason, reason))[:900], fg=theme.ERR)
        elif local_id:
            problem = self._online_problem_text(local_id) if hasattr(self, "_online_problem_text") else ""
            self.sync_detail_label.configure(
                text=problem[:900] or self._tr("Keine offenen Sync-Details."), fg=theme.WARN if problem else theme.MUTED)
        else:
            self.sync_detail_label.configure(text=self._tr("QSO auswählen, um Sync-Details anzuzeigen."), fg=theme.MUTED)

    def edit_selected_qso(self):
        if self._qso_write_running:
            # The previous change is still being written; the cached QSO
            # would be stale until the following refresh.
            self.status_var.set("Änderung wird noch gespeichert …")
            return
        lid = self.selected_id()
        if not lid:
            return
        q = self._cached_qso(lid)
        if not q:
            return
        EditDialog(self, q, self._save_edited_qso)

    def _save_edited_qso(self, local_id: str, q: dict):
        try:
            old = self._cached_qso(local_id)
            if not old:
                raise ValueError("QSO nicht mehr vorhanden")
            profile = {k: old.get(k, "") for k in ("operator_call","station_call","my_gridsquare","my_qth","my_pota_ref","my_sota_ref","my_wwff_ref",
                                                       "contest_id","stx","srx","stx_string","srx_string")}
            q.update(profile)
            q.update(self._country_fields_for_call(q.get("call", "")))
            # Only what the dialog changed; a sync may have updated the record
            # since the dialog was opened (restored IOTA, remote edits ...).
            changes = {k: v for k, v in q.items() if k != "_file" and old.get(k, "") != v}
        except Exception as e:
            messagebox.showerror("Bearbeiten fehlgeschlagen", str(e), parent=self)
            return
        store, db = self.store, self.db
        self.status_var.set(f"QSO {q.get('call', '')} wird gespeichert …")

        def write():
            current = store.find(local_id) or old
            updated = store.update(local_id, merge_qso_records(current, changes))
            db.ensure_local(local_id, qso_hash(updated))
            return updated

        def done(updated):
            self.refresh_qsos()
            self.status_var.set(f"QSO {updated['call']} geändert")
            self._local_sync_change()

        def failed(exc):
            self.refresh_qsos()
            messagebox.showerror("Bearbeiten fehlgeschlagen", str(exc), parent=self)

        self._run_qso_write("qso-edit", write, done, failed)

    def delete_selected_qso(self):
        if self._qso_write_running:
            return
        local_ids = list(self.selected_ids())
        if not local_ids:
            return

        cached = self._qso_cached_by_id
        qsos = [dict(cached[lid]) for lid in local_ids if lid in cached]
        if len(qsos) != len(local_ids):
            by_id = {
                str(row.get("local_id") or ""): row
                for row in self.store.scan()
                if row.get("local_id")
            }
            qsos = [dict(by_id[lid]) for lid in local_ids if lid in by_id]
        if not qsos:
            return

        meta_by_id = self._qso_cached_meta_by_id
        if not meta_by_id:
            meta_by_id = {
                str(meta.get("local_id") or ""): meta
                for meta in self.db.list_meta()
                if meta.get("local_id")
            }
        remote_count = sum(
            1
            for lid in local_ids
            if (meta_by_id.get(lid) or {}).get("wavelog_id") is not None
        )
        local_only_count = len(local_ids) - remote_count

        if len(local_ids) == 1:
            q = qsos[0]
            intro = f"{q.get('call', '')} vom {q.get('qso_date', '')} wirklich löschen?"
        else:
            intro = f"{len(local_ids)} ausgewählte QSOs wirklich löschen?"

        if remote_count:
            remote_warning = (
                f"ACHTUNG: {remote_count} QSO(s) sind bereits mit Wavelog verknüpft. "
                "Diese QSOs werden beim nächsten vollständigen Sync auch aus Wavelog gelöscht."
            )
        else:
            remote_warning = (
                "Die ausgewählten QSOs sind derzeit nicht mit Wavelog verknüpft "
                "und werden nur lokal gelöscht."
            )

        details = (
            f"{intro}\n\n{remote_warning}\n\n"
            f"Ausgewählt: {len(local_ids)} · Wavelog: {remote_count} · Nur lokal: {local_only_count}\n\n"
            "Diese Aktion bitte nur ausführen, wenn die QSOs tatsächlich gelöscht werden sollen."
        )
        if not messagebox.askokcancel(
            "QSOs löschen",
            details,
            icon="warning",
            parent=self,
        ):
            return

        children = list(self.tree.get_children())
        selected_set = set(local_ids)
        positions = [
            index for index, item_id in enumerate(children)
            if item_id in selected_set
        ]
        anchor = None
        if positions:
            for item_id in children[max(positions) + 1:]:
                if item_id not in selected_set:
                    anchor = item_id
                    break
            if anchor is None:
                for item_id in reversed(children[:min(positions)]):
                    if item_id not in selected_set:
                        anchor = item_id
                        break

        # The rows disappear immediately; the ADIF rewrite (seconds for very
        # large logs) runs in the background so the window stays responsive.
        self._remove_tree_rows_now(local_ids, anchor)
        self.status_var.set(f"{len(local_ids)} QSO(s) werden gelöscht …")
        store, db = self.store, self.db

        def write():
            # First persist the local ADIF removal. Only after that do linked
            # QSOs become explicit remote-delete candidates.
            deleted = store.delete_many(local_ids)
            db.mark_pending_delete_many(deleted)
            return deleted

        def done(deleted_ids):
            # Deleted ids stay hidden until a refresh without them arrives
            # (see _qso_refresh_ready); ids that were not deleted reappear.
            self._qso_hidden_ids.difference_update(set(local_ids) - set(deleted_ids or ()))
            self._qso_restore_selection = anchor
            self.refresh_qsos()
            if deleted_ids:
                self.status_var.set(f"{len(deleted_ids)} QSO(s) lokal gelöscht")
                self._local_sync_change()
            else:
                self.status_var.set("Keine QSOs gelöscht")

        def failed(exc):
            self._qso_hidden_ids.difference_update(local_ids)
            self.refresh_qsos()
            messagebox.showerror("QSOs löschen", str(exc), parent=self)

        self._run_qso_write("qso-delete", write, done, failed)

    def _remove_tree_rows_now(self, local_ids: list[str], anchor: str | None) -> None:
        wanted = set(local_ids)
        self._qso_hidden_ids.update(wanted)
        existing = [lid for lid in local_ids if self.tree.exists(lid)]
        if existing:
            self.tree.delete(*existing)
        if self._qso_tree_rows is not None:
            self._qso_tree_rows = [row for row in self._qso_tree_rows if row[0] not in wanted]
            self._update_qso_search_result()
        if anchor and self.tree.exists(anchor):
            self.tree.selection_set(anchor)
            self.tree.focus(anchor)
            self.tree.see(anchor)
        self._sync_selection_changed()

    def _run_qso_write(self, name: str, write, done, failed) -> None:
        """Run a local ADIF/metadata write off the Tk thread, then call back on Tk."""
        self._qso_write_running = True
        self._sync_selection_changed()

        def finish(callback, value):
            try:
                self._finish_qso_write()
            finally:
                callback(value)

        def worker():
            # Not a daemon thread: the interpreter must not end in the middle
            # of an ADIF rewrite. Closing waits for it (_wait_qso_write).
            try:
                result = write()
            except Exception as exc:
                error = exc
                if not self.closing:
                    self.after(0, lambda: finish(failed, error))
                return
            if not self.closing:
                self.after(0, lambda: finish(done, result))

        thread = threading.Thread(target=worker, name=name)
        self._qso_write_thread = thread
        thread.start()

    def _finish_qso_write(self) -> None:
        self._qso_write_running = False
        self._qso_write_thread = None
        try:
            self._sync_selection_changed()
        except tk.TclError:
            pass

    def _wait_qso_write(self, timeout: float = 120.0) -> None:
        """Block until a background ADIF write has finished (used on shutdown)."""
        thread = getattr(self, "_qso_write_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    def configure_wsjtx_sync(self):
        self._show_page("settings")
        if hasattr(self, "settings_notebook") and hasattr(self, "settings_wsjtx_tab"):
            self.settings_notebook.select(self.settings_wsjtx_tab)

    def _refresh_wsjtx_panel(self):
        panel = getattr(self, "wsjtx_settings_panel", None)
        if panel is not None:
            try:
                panel.refresh_last_result()
            except Exception:
                pass

    def _maybe_startup_wsjtx_sync(self):
        if self.closing or self.close_requested:
            return
        try:
            wsjtx_settings = load_wsjtx_settings(self.db)
        except Exception as exc:
            write_startup_log("WSJT-X Startup-Sync Einstellungen: " + repr(exc))
            return
        if (
            not should_wsjtx_sync_for_reason(wsjtx_settings, "startup")
            or wsjtx_settings.log_path is None
        ):
            return

        # A configured Wavelog startup delta runs first so its small upload is
        # not interleaved with the optional WSJT-X import.
        wavelog_settings = self._wavelog_online_settings()
        if wavelog_settings.configured and wavelog_settings.delta_sync_on_start:
            return

        if self.sync_busy:
            self.after(700, self._maybe_startup_wsjtx_sync)
            return
        self._start_wsjtx_only_sync(reason="startup")

    def sync_wsjtx_now(self):
        if self.sync_busy:
            messagebox.showwarning(
                "WSJT-X/WS Sync",
                self._tr("Es läuft bereits eine Synchronisierung."),
                parent=self,
            )
            return

        wsjtx_settings = load_wsjtx_settings(self.db)
        if wsjtx_settings.log_path is None:
            self.configure_wsjtx_sync()
            messagebox.showinfo(
                "WSJT-X/WS Sync",
                self._tr("Bitte zuerst unter Einstellungen → WSJT-X / WS Sync das Profil bzw. die Logdatei auswählen."),
                parent=self,
            )
            return

        # Wenn Wavelog verfügbar ist, führt "jetzt abgleichen" bewusst den
        # vollständigen Drei-Wege-Abgleich aus:
        # Wavelog -> LOCAL -> WSJT-X -> LOCAL -> Wavelog.
        wavelog_settings = self._wavelog_online_settings()
        if wavelog_settings.configured and self.wavelog_online:
            self._start_sync(
                automatic=False,
                reason="manual",
                force_wsjtx=True,
            )
            return

        # Offline bleibt der WSJT-X-Abgleich trotzdem lokal nutzbar.
        self._start_wsjtx_only_sync(reason="manual")

    def _start_wsjtx_only_sync(self, *, reason: str):
        if self.sync_busy or self.closing:
            return

        try:
            wsjtx_settings = load_wsjtx_settings(self.db)
            if wsjtx_settings.log_path is None:
                raise ValueError("Kein WSJT-X/WS Profil bzw. keine wsjtx_log.adi ausgewählt.")
        except Exception as exc:
            if reason == "manual":
                messagebox.showerror("WSJT-X/WS Sync", str(exc), parent=self)
            else:
                write_startup_log("WSJT-X/WS Sync konnte nicht gestartet werden: " + repr(exc))
            if reason == "shutdown" and self.close_requested:
                self._finalize_close()
            return

        self.sync_busy = True
        self.sync_is_automatic = reason != "manual"
        self.sync_operation = "wsjtx"
        self.sync_reason = reason

        if reason == "startup":
            progress_text = "WSJT-X/WS Start-Sync läuft …"
        elif reason == "shutdown":
            progress_text = "WSJT-X/WS Abschluss-Sync läuft …"
        else:
            progress_text = "WSJT-X/WS wird mit dem lokalen Logbuch abgeglichen …"

        self.status_var.set(progress_text)
        if hasattr(self, "sync_label"):
            self.sync_label.configure(text=progress_text)

        def worker():
            try:
                result = sync_wsjtx_with_local(
                    self.store,
                    self.db,
                    wsjtx_settings,
                )
                if not self.closing:
                    self.after(
                        0,
                        lambda: self._wsjtx_only_sync_finished(result, reason),
                    )
            except Exception as exc:
                if not self.closing:
                    message = str(exc)
                    self.after(
                        0,
                        lambda error=message: self._wsjtx_only_sync_failed(error, reason),
                    )

        threading.Thread(
            target=worker,
            name=f"wsjtx-sync-{reason}",
            daemon=True,
        ).start()

    def _wsjtx_only_sync_finished(self, result, reason: str):
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_reason = ""

        self.refresh_qsos()
        self.refresh_stats()
        self._refresh_wsjtx_panel()

        status_text = (
            f"WSJT-X/WS fertig · lokal +{result.imported_to_local} · "
            f"Datei +{result.appended_to_wsjtx}"
        )
        self.status_var.set(status_text)
        if hasattr(self, "sync_label"):
            self.sync_label.configure(text=status_text)

        # Neu aus WSJT-X übernommene QSOs dürfen den bestehenden Online-Push
        # nutzen, aber nur wenn der Nutzer diesen ohnehin aktiviert hat.
        if result.imported_to_local:
            self._local_sync_change()

        if reason == "manual" and not self.close_requested:
            messagebox.showinfo(
                "WSJT-X/WS Sync",
                format_wsjtx_result(result, self.language),
                parent=self,
            )

        if self.close_requested:
            if reason == "shutdown":
                self._finalize_close()
            else:
                self._begin_close_sequence()

    def _wsjtx_only_sync_failed(self, message: str, reason: str):
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_reason = ""
        self.status_var.set("WSJT-X/WS Sync fehlgeschlagen")
        self._refresh_wsjtx_panel()
        if hasattr(self, "sync_label"):
            self.sync_label.configure(text="WSJT-X/WS Sync fehlgeschlagen")
        write_startup_log("WSJT-X/WS Sync fehlgeschlagen: " + message)

        if reason == "manual" and not self.close_requested:
            messagebox.showerror("WSJT-X/WS Sync", message, parent=self)

        if self.close_requested:
            if reason == "shutdown":
                self._finalize_close()
            else:
                self._begin_close_sequence()

    def _client_from_settings(self) -> WavelogClient:
        return WavelogClient(self.db.get_setting("wavelog_url", ""), self.db.get_token())

    def sync_now(self):
        self._start_sync(automatic=False, reason="manual")

    def _start_shutdown_delta_sync(self):
        self._start_delta_sync(reason="shutdown")

    def _start_delta_sync(self, *, reason: str):
        """Upload only new QSOs automatically; never reconcile or inspect Wavelog."""
        if self.sync_busy or self.closing:
            return
        settings = self._wavelog_online_settings()
        self.sync_busy = True
        self.sync_is_automatic = True
        self.sync_operation = "delta"
        self.sync_reason = reason
        self.sync_cancel_event = threading.Event()
        progress_text = (
            "Delta-Abschluss-Sync läuft …"
            if reason == "shutdown" else "Delta-Start-Sync läuft …"
        )
        self.status_var.set(progress_text)
        self.sync_label.configure(text=progress_text)
        self._show_sync_progress(reason, progress_text)

        def progress(phase: str, current: int, total: int):
            if not self.closing:
                self.after(0, lambda: self._update_sync_progress(phase, current, total))

        def worker():
            try:
                self._wait_profile_index()
                summary = SyncEngine(
                    self.store, self.db, WavelogClient(settings.base_url, settings.token),
                ).push_new_only(
                    settings.station_id,
                    cancel_event=self.sync_cancel_event,
                    progress_callback=progress,
                )
                message = f"Delta-Sync: {summary.pushed} neue QSOs hochgeladen · Fehler {summary.errors}"
                if not self.closing:
                    self.after(0, lambda: self._delta_sync_finished(message, reason))
            except Exception as exc:
                message = str(exc)
                if not self.closing:
                    self.after(0, lambda: self._delta_sync_failed(message, reason))

        threading.Thread(target=worker, name="wavelog-shutdown-delta-sync", daemon=True).start()

    def _delta_sync_finished(self, message: str, reason: str):
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_cancel_event = None
        self.db.set_setting("last_sync_at", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))
        self.status_var.set(message)
        self.refresh_qsos()
        if self._complete_sync_progress(True, message):
            return
        self.sync_reason = ""
        if reason == "shutdown":
            self._finalize_close()

    def _delta_sync_failed(self, message: str, reason: str):
        cancelled = self.sync_cancel_event is not None and self.sync_cancel_event.is_set()
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_cancel_event = None
        if cancelled and reason == "shutdown":
            self.status_var.set("Delta-Abschluss-Sync abgebrochen; App wird geschlossen.")
            self._finalize_close()
            return
        self.status_var.set("Delta-Sync fehlgeschlagen; QSOs bleiben lokal gespeichert.")
        write_startup_log("Delta-Sync fehlgeschlagen: " + message)
        if reason == "shutdown":
            self._finalize_close()
        else:
            self._complete_sync_progress(False, message)

    def _show_sync_progress(self, reason: str, status_text: str):
        dialog = self.sync_progress_dialog
        if dialog is not None and dialog.winfo_exists():
            dialog.set_running(reason, status_text)
            dialog.lift()
            return
        self.sync_progress_dialog = SyncProgressDialog(self, reason, status_text)

    def _update_sync_progress(self, phase: str, current: int = 0, total: int = 0):
        dialog = self.sync_progress_dialog
        if dialog is not None and dialog.winfo_exists():
            dialog.set_progress(phase, current, total)
        suffix = f" ({current}/{total})" if total else ""
        self.status_var.set(phase + suffix)
        self.sync_label.configure(text=phase + suffix)

    def cancel_active_sync(self):
        """Request cancellation; the worker commits no new sync checkpoint."""
        if self.sync_cancel_event is not None:
            self.sync_cancel_event.set()
            self.status_var.set("Synchronisierung wird nach dem aktuellen Schritt abgebrochen …")

    def _complete_sync_progress(self, success: bool, details: str) -> bool:
        dialog = self.sync_progress_dialog
        if dialog is None or not dialog.winfo_exists():
            return False
        dialog.complete(success, details)
        return True

    def _sync_progress_acknowledged(self):
        dialog = self.sync_progress_dialog
        reason = dialog.reason if dialog is not None else self.sync_reason
        if dialog is not None:
            try:
                dialog.grab_release()
                dialog.destroy()
            except tk.TclError:
                pass
        self.sync_progress_dialog = None
        self.sync_reason = ""
        if self.close_requested or reason == "shutdown":
            self._finalize_close()
        elif reason == "startup":
            # The initial startup check deferred WSJT-X while the configured
            # Wavelog delta was running. Resume that optional local import
            # before scheduling ordinary online uploads.
            self._maybe_startup_wsjtx_sync()
            self._request_auto_sync(delay_ms=600)

    def _start_sync(
        self,
        *,
        automatic: bool,
        reason: str = "manual",
        force_wsjtx: bool = False,
        allow_mass_delete: bool = False,
    ):
        # Full reconciliation is intentionally available only through an
        # explicit user action.  Automatic start/exit paths use
        # ``_start_delta_sync`` and must not be able to reach this worker.
        if automatic or reason != "manual":
            return
        if self.sync_busy:
            return
        try:
            settings = self._wavelog_online_settings()
            station_id = settings.station_id
            if not settings.configured:
                raise ValueError("Bitte in den Einstellungen zuerst ein Wavelog-Stationsprofil auswählen")
            client = WavelogClient(settings.base_url, settings.token)
        except Exception as e:
            if not automatic:
                messagebox.showerror("Sync", str(e), parent=self)
            return
        self.sync_busy = True
        self.sync_is_automatic = automatic
        self.sync_operation = "full"
        self.sync_reason = reason
        self.sync_cancel_event = threading.Event()
        progress_text = "Synchronisierung läuft …"
        self.status_var.set(progress_text)
        self.sync_label.configure(text=progress_text)
        self._show_sync_progress(reason, progress_text)

        def worker():
            try:
                self._wait_profile_index()
                stations = client.stations()
                smap = {int(s.get("id")): s for s in stations if s.get("id") is not None}
                engine = SyncEngine(self.store, self.db, client)
                def progress(phase: str, current: int, total: int):
                    if not self.closing:
                        self.after(0, lambda: self._update_sync_progress(phase, current, total))
                summary = engine.sync(
                    station_id, smap, cancel_event=self.sync_cancel_event,
                    progress_callback=progress, allow_mass_delete=allow_mass_delete,
                )
                self.sync_withheld_deletions = summary.deletions_withheld
                contest_summary = ContestSyncEngine(self.store, self.db, client).sync(station_id)
                wsjtx_note = ""
                try:
                    wsjtx_settings = load_wsjtx_settings(self.db)
                    if (
                        force_wsjtx
                        or should_wsjtx_sync_for_reason(wsjtx_settings, reason)
                    ) and wsjtx_settings.log_path is not None:
                        wsjtx_result = sync_wsjtx_with_local(self.store, self.db, wsjtx_settings)
                        pushed_from_wsjtx = 0
                        push_errors = 0
                        if wsjtx_result.imported_to_local:
                            followup = engine.push_new_only(station_id)
                            pushed_from_wsjtx = followup.pushed
                            push_errors = followup.errors
                            ContestSyncEngine(self.store, self.db, client).link_pending()
                        wsjtx_note = (
                            f" · WSJT-X/WS: lokal +{wsjtx_result.imported_to_local}"
                            f" / WSJT-X/WS +{wsjtx_result.appended_to_wsjtx}"
                            f" / danach Wavelog +{pushed_from_wsjtx}"
                        )
                        if push_errors:
                            wsjtx_note += f" / Push-Fehler {push_errors}"
                except Exception as wsjtx_exc:
                    # WSJT-X darf einen ansonsten erfolgreichen Wavelog-Sync nicht kaputt machen.
                    wsjtx_note = f" · WSJT-X/WS Fehler: {wsjtx_exc}"
                msg = (f"Upload {summary.pushed} · zu Wavelog geändert {summary.patched} · "
                       f"neu aus Wavelog {summary.pulled} · aus Wavelog aktualisiert {summary.remote_updated} · "
                       f"remote gelöscht {summary.remote_deleted} · verknüpft {summary.linked} · "
                       f"lokal→Wavelog gelöscht {summary.deleted} · QSL-Status geprüft {summary.qsl_updated} · "
                       f"anderes Stationsprofil übersprungen {summary.scope_skipped} · "
                       f"Konflikte {summary.conflicts} · Fehler {summary.errors} · QSL-Statusfehler {summary.qsl_errors} · "
                       f"Contests neu {contest_summary.created} / geladen {contest_summary.pulled} / "
                       f"aus QSO-Historie {contest_summary.history_imported} / "
                       f"QSO-Links {contest_summary.linked} / Fehler {contest_summary.errors}")
                if summary.fields_restored:
                    msg += f" · Felder aus Wavelog wiederhergestellt {summary.fields_restored}"
                if summary.fields_adopted:
                    msg += f" · Sendeleistung/Operator/Contest aus Wavelog 3.2.6 übernommen {summary.fields_adopted}"
                if summary.deletion_false_alarms:
                    msg += f" · fälschlich als gelöscht erkannt und behalten {summary.deletion_false_alarms}"
                if summary.deletions_withheld:
                    msg += f" · Löschungen zurückgehalten {summary.deletions_withheld}"
                msg += wsjtx_note
                if not self.closing:
                    self.after(0, lambda: self._sync_finished(msg, automatic))
            except Exception as e:
                if not self.closing:
                    error_message = str(e)
                    self.after(0, lambda message=error_message: self._sync_failed(message, automatic))

        threading.Thread(target=worker, name="wavelog-sync", daemon=True).start()

    def _sync_finished(self, msg, automatic: bool = False):
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_cancel_event = None
        self.db.set_setting("last_sync_at", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))
        self._set_wavelog_mode_ui(True)
        self.status_var.set(("Auto-Sync fertig · " if automatic else "Sync fertig · ") + msg)
        self.refresh_qsos()
        self._refresh_wsjtx_panel()
        self.refresh_contest_page()
        self._schedule_wavelog_check(60_000)
        withheld = int(getattr(self, "sync_withheld_deletions", 0) or 0)
        self.sync_withheld_deletions = 0
        if withheld and not automatic and not self.close_requested:
            self.after(200, lambda count=withheld: self._ask_mass_delete(count))
        if self._complete_sync_progress(True, msg):
            return
        self.sync_reason = ""
        if self.close_requested:
            self._finalize_close()
        else:
            # Do not leave a QSO that was entered during the full sync behind.
            self._request_auto_sync(delay_ms=600)

    def _ask_mass_delete(self, count: int):
        if self.closing or self.sync_busy:
            return
        confirmed = messagebox.askyesno(
            "Viele QSOs in Wavelog gelöscht?",
            (f"{count} bereits synchronisierte QSOs fehlen in Wavelog.\n\n"
             "Das kann eine echte Löschung in Wavelog sein, aber auch ein falsches Stationsprofil, "
             "ein anderes API-Token oder eine unvollständige Antwort des Servers. Deshalb wurden diese "
             "QSOs lokal NICHT gelöscht.\n\n"
             "Jetzt einen vollständigen Abgleich starten, der jede Löschung einzeln bei Wavelog prüft "
             "und bestätigte Löschungen auch lokal übernimmt?\n\n"
             "Tipp: Vorher unter Datensicherung ein Backup anlegen."),
            icon="warning",
            parent=self,
        )
        if confirmed:
            self._start_sync(automatic=False, reason="manual", allow_mass_delete=True)

    def _sync_failed(self, msg, automatic: bool = False):
        self.sync_busy = False
        self.sync_is_automatic = False
        self.sync_operation = ""
        self.sync_cancel_event = None
        has_progress = self.sync_progress_dialog is not None
        if automatic or has_progress:
            self.status_var.set("Auto-Sync fehlgeschlagen · QSOs bleiben LOCAL ONLY")
            write_startup_log("Auto-Sync fehlgeschlagen: " + msg)
        else:
            self.status_var.set("Sync fehlgeschlagen")
            messagebox.showerror("Wavelog Sync", msg, parent=self)
        self.refresh_qsos()
        self._schedule_wavelog_check(1500)
        safe_message = self._tr(
            "Wavelog konnte nicht vollständig synchronisiert werden. Die lokalen QSOs bleiben sicher gespeichert."
        ) + "\n\n" + msg
        if self._complete_sync_progress(False, safe_message):
            return
        self.sync_reason = ""
        if self.close_requested:
            self._finalize_close()

    def resolve_conflict(self, force_local: bool):
        lid = self.selected_id()
        if not lid:
            return
        m = self.db.get_meta(lid)
        if not m or m.get("status") != "conflict" or not m.get("wavelog_id"):
            messagebox.showinfo("Konflikt", "Das ausgewählte QSO hat keinen Sync-Konflikt.", parent=self)
            return
        q = self._cached_qso(lid)
        if not q:
            return
        try:
            client = self._client_from_settings()
            wid = int(m["wavelog_id"])
            remote_deleted = m.get("last_error") == "remote_deleted"
            if remote_deleted:
                if force_local:
                    # Re-create the locally changed QSO in Wavelog and link the new id.
                    sid = self.db.xota_station_id_for_qso(lid) or int(self.db.get_setting("station_profile_id", "0"))
                    from logger_core import local_to_wavelog, remote_hash
                    remote = client.create_qso(local_to_wavelog(q, sid, include_operator=True))
                    new_wid = int(remote.get("id"))
                    self.db.set_status(lid, "synced", wavelog_id=new_wid,
                                       last_synced_hash=qso_hash(q), remote_hash=remote_hash(remote))
                else:
                    # Wavelog deletion wins.
                    self.store.delete(lid)
                    self.db.delete_meta(lid)
            elif force_local:
                sid = self.db.xota_station_id_for_qso(lid) or int(self.db.get_setting("station_profile_id", "0"))
                from logger_core import local_patch_payload, remote_hash, remote_hash_unmarked, split_remote_hash
                remote = client.patch_qso(wid, local_patch_payload(q, sid, client.get_qso(wid)))
                rh = remote_hash(remote)
                if not split_remote_hash(m.get("remote_hash"))[0]:
                    # Baseline from before Wavelog 3.2.6: stay unmarked like the
                    # sync's PATCH path, so the next sync still takes over
                    # Wavelog's operator/contest ID once (the PATCH cannot send
                    # them).
                    rh = remote_hash_unmarked(remote)
                self.db.set_status(lid, "synced", last_synced_hash=qso_hash(q), remote_hash=rh)
            else:
                from logger_core import remote_to_local, remote_hash, wavelog_power_cleared
                remote = client.get_qso(wid)
                stations = client.stations()
                smap = {int(s["id"]): s for s in stations if s.get("id") is not None}
                rq = remote_to_local(remote, smap.get(int(remote.get("station_id") or 0), {}))
                rq["local_id"] = lid
                current = self.store.find(lid)
                merged = merge_remote_into_local(current, rq)
                if wavelog_power_cleared(remote):
                    # "Take Wavelog's version" is an explicit choice: a TX power
                    # cleared in Wavelog (3.2.6+ sends the key) is cleared here too.
                    merged["tx_pwr"] = ""
                stored = self.store.update(lid, merged)
                self.db.set_status(lid, "synced", last_synced_hash=qso_hash(stored), remote_hash=remote_hash(remote))
            self.refresh_qsos()
        except Exception as e:
            messagebox.showerror("Konflikt konnte nicht aufgelöst werden", str(e), parent=self)

    def open_log_dir(self):
        p = str(self.store.log_dir)
        try:
            if sys.platform == "win32":
                os.startfile(p)
            else:
                command = "open" if sys.platform == "darwin" else "xdg-open"
                executable = shutil.which(command)
                if not executable:
                    raise RuntimeError(f"{command} wurde auf diesem System nicht gefunden")
                subprocess.Popen(
                    [executable, p],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except Exception as e:
            messagebox.showerror("Ordner öffnen", str(e), parent=self)
