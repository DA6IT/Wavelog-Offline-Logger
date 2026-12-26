from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from online_services import merge_statuses
from ui_theme import theme
from feature_stats_data import (
    CONFIRM_SERVICE_LABELS,
    CONFIRM_SERVICES,
    CONFIRM_SETTING_KEY,
    DEFAULT_CONFIRM_SERVICES,
    MODE_GROUPS,
    StatsCancelled,
    compute_extended_stats,
    format_confirm_services,
    parse_confirm_services,
    qso_operator,
    sort_bands,
)

try:  # world map (separate module, may be missing in older builds)
    from feature_stats_map import StatsMapView
except Exception:  # pragma: no cover - depends on the shipped modules
    StatsMapView = None


STATS_TABS = (
    ("overview", "Übersicht"),
    ("reach", "Reichweite"),
    ("awards", "DXCC & Diplome"),
    ("time", "Zeit"),
    ("signal", "Signal"),
    ("map", "Karte"),
)
STATS_PERIODS = ("Gesamt", "Dieses Jahr", "Dieser Monat", "Diese Woche", "Heute (UTC)")
STATS_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
STATS_MODE_GROUP_LABELS = {"PHONE": "Phone", "CW": "CW", "DIGI": "Digital"}
_SETTING_UNSET = "\x00unset"
# Quick checkbox clicks are collected into one recalculation.
STATS_CONFIRM_DEBOUNCE_MS = 250
# DXCC matrix column widths (px); entity gets the rest, at least the minimum.
_DXCC_ENTITY_MIN = 150
_DXCC_COLUMNS = {
    "entity": ("DXCC", 170, "w"), "prefix": ("Präfix", 58, "w"), "cont": ("Kont.", 50, "center"),
    "status": ("Status", 58, "center"), "count": ("QSOs", 54, "e"),
}
_DXCC_BAND_WIDTH = 44
_DXCC_TOTAL_FONT = ("Segoe UI Semibold", 9)


class _StatsWorker:
    """Book-keeping of one statistics worker thread (Tk thread owns it)."""

    __slots__ = ("token", "generation", "key", "cancel", "thread", "posted")

    def __init__(self, token: int, generation: int, key: tuple):
        self.token = token
        self.generation = generation
        self.key = key
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        # Set by the worker once its result callback reached Tk's queue.
        self.posted = False

    def lost(self) -> bool:
        """True when the thread ended without delivering its callback."""
        return self.thread is not None and not self.thread.is_alive() and not self.posted


def _mix_colour(low: str, high: str, fraction: float) -> str:
    fraction = max(0.0, min(1.0, float(fraction)))
    try:
        a = [int(low[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(high[i:i + 2], 16) for i in (1, 3, 5)]
    except (TypeError, ValueError, IndexError):
        return high
    return "#" + "".join(f"{round(x + (y - x) * fraction):02x}" for x, y in zip(a, b))


class StatsFeatureMixin:
    def _init_stats_feature(self) -> None:
        self._stats_refresh_running = False
        self._stats_request_generation = 0
        self._stats_rendered_key = None
        self._stats_pending_key = None
        self._stats_result = None
        self._stats_tab_rendered: dict[str, object] = {}
        self._stats_confirm_db = None
        self._stats_scroll_canvases: list[tuple[str, tk.Canvas]] = []
        self._stats_map_view = None
        self._stats_dxcc_sort = ("entity", False)
        self._stats_dxcc_columns: tuple = ()
        self._stats_dxcc_display: tuple = ()
        self._stats_canvas_jobs: dict[str, object] = {}
        # Only one worker runs at a time; a newer request waits in
        # _stats_queued_request and starts when the running one has ended.
        self._stats_worker: _StatsWorker | None = None
        self._stats_worker_token = 0
        self._stats_queued_request = None
        self._stats_confirm_job = None

    # ------------------------------------------------------------------ build
    def _build_stats_page(self):
        p = self._new_page("stats")
        p.columnconfigure(0, weight=1)
        p.rowconfigure(1, weight=1)

        controls = self._card(p, row=0, column=0, sticky="ew", pady=(0, 8))
        controls.columnconfigure(5, weight=1)
        ttk.Label(controls, text="Auswertung", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        tk.Label(controls, text="Zeitraum", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9)).grid(
            row=0, column=1, sticky="w", padx=(18, 6))
        self.stats_period_var = tk.StringVar(value=self._tr("Gesamt"))
        period = ttk.Combobox(controls, textvariable=self.stats_period_var, state="readonly", width=14,
                              values=tuple(self._tr(value) for value in STATS_PERIODS))
        period.grid(row=0, column=2, sticky="w")
        period.bind("<<ComboboxSelected>>", lambda e: self.refresh_stats())
        tk.Label(controls, text="Operator:", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9)).grid(
            row=0, column=3, sticky="w", padx=(14, 6))
        self.stats_operator_var = tk.StringVar(value=self._tr("Alle Operatoren"))
        self.stats_operator_combo = ttk.Combobox(controls, textvariable=self.stats_operator_var, state="readonly", width=14,
                                                  values=(self._tr("Alle Operatoren"),))
        self.stats_operator_combo.grid(row=0, column=4, sticky="w")
        self.stats_operator_combo.bind("<<ComboboxSelected>>", lambda e: self.refresh_stats())
        self.stats_hint = tk.Label(controls, text="", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9), anchor="e")
        self.stats_hint.grid(row=0, column=5, sticky="e", padx=(12, 0))

        confirm_row = tk.Frame(controls, bg=theme.CARD)
        confirm_row.grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        tk.Label(confirm_row, text="Bestätigt durch:", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9)).grid(
            row=0, column=0, sticky="w", padx=(0, 8))
        self.stats_confirm_vars: dict[str, tk.BooleanVar] = {}
        for index, service in enumerate(CONFIRM_SERVICES, start=1):
            var = tk.BooleanVar(value=service in DEFAULT_CONFIRM_SERVICES)
            self.stats_confirm_vars[service] = var
            ttk.Checkbutton(
                confirm_row, text=CONFIRM_SERVICE_LABELS[service], variable=var,
                command=lambda name=service: self._stats_confirm_changed(name),
            ).grid(row=0, column=index, sticky="w", padx=(0, 10))

        self.stats_notebook = ttk.Notebook(p)
        self.stats_notebook.grid(row=1, column=0, sticky="nsew")
        self.stats_tabs: dict[str, ttk.Frame] = {}
        for key, title in STATS_TABS:
            frame = ttk.Frame(self.stats_notebook, style="TFrame", padding=(0, 8, 0, 0))
            self.stats_notebook.add(frame, text=title)
            self.stats_tabs[key] = frame
        self.stats_notebook.bind("<<NotebookTabChanged>>", self._stats_tab_changed, add="+")
        p.bind("<Destroy>", lambda event, page=p: self._stats_page_destroyed(event, page), add="+")

        self._build_stats_overview_tab(self._stats_scroll_area("overview"))
        self._build_stats_reach_tab(self._stats_scroll_area("reach"))
        self._build_stats_awards_tab(self.stats_tabs["awards"])
        self._build_stats_time_tab(self._stats_scroll_area("time"))
        self._build_stats_signal_tab(self._stats_scroll_area("signal"))
        self._build_stats_map_tab(self.stats_tabs["map"])

        # Windows/macOS send <MouseWheel>, X11 buttons 4/5.
        self.bind_all("<MouseWheel>", self._stats_mousewheel, add="+")
        self.bind_all("<Button-4>", self._stats_mousewheel, add="+")
        self.bind_all("<Button-5>", self._stats_mousewheel, add="+")

    def _stats_scroll_area(self, tab_key: str) -> ttk.Frame:
        parent = self.stats_tabs[tab_key]
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        canvas = tk.Canvas(parent, bg=theme.BG, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        inner = ttk.Frame(canvas, style="TFrame")
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def inner_configured(_event=None):
            try:
                canvas.configure(scrollregion=canvas.bbox("all"))
            except tk.TclError:
                pass

        def canvas_configured(event):
            try:
                canvas.itemconfigure(window, width=event.width)
                canvas.configure(scrollregion=canvas.bbox("all"))
            except tk.TclError:
                pass

        inner.bind("<Configure>", inner_configured, add="+")
        canvas.bind("<Configure>", canvas_configured, add="+")
        self._stats_scroll_canvases.append((tab_key, canvas))
        for column in range(4):
            inner.columnconfigure(column, weight=1, uniform=f"stats_{tab_key}")
        return inner

    def _stats_mousewheel(self, event):
        if getattr(self, "current_page", "") != "stats" or not hasattr(self, "stats_notebook"):
            return None
        tab = self._stats_selected_tab()
        for tab_key, canvas in self._stats_scroll_canvases:
            if tab_key != tab:
                continue
            try:
                x = event.x_root - canvas.winfo_rootx()
                y = event.y_root - canvas.winfo_rooty()
                if not (0 <= x < canvas.winfo_width() and 0 <= y < canvas.winfo_height()):
                    return None
                bbox = canvas.bbox("all")
                if not bbox or (bbox[3] - bbox[1]) <= canvas.winfo_height():
                    return None
            except tk.TclError:
                return None
            if getattr(event, "num", None) == 4:
                steps = -1
            elif getattr(event, "num", None) == 5:
                steps = 1
            else:
                delta = int(getattr(event, "delta", 0) or 0)
                if delta == 0:
                    return None
                steps = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
                steps = max(-3, min(3, steps))
            canvas.yview_scroll(steps, "units")
            return "break"
        return None

    def _stats_card(self, parent, row, column, title, columnspan=1, **grid):
        padx = grid.pop("padx", (0 if column == 0 else 4, 0 if column + columnspan >= 4 else 4))
        card = self._card(parent, row=row, column=column, columnspan=columnspan, sticky="nsew",
                          padx=padx, pady=grid.pop("pady", (0, 8)), **grid)
        if title:
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w", pady=(0, 6))
        return card

    def _stats_tile(self, parent, row, column, title):
        card = self._stats_card(parent, row, column, None)
        value = tk.StringVar(value="–")
        sub = tk.StringVar(value="")
        tk.Label(card, text=self._tr(title).upper(), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI Semibold", 8)).pack(anchor="w")
        tk.Label(card, textvariable=value, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI Semibold", 17)).pack(anchor="w", pady=(2, 0))
        sub_label = tk.Label(card, textvariable=sub, bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8),
                             anchor="w", justify="left")
        sub_label.pack(anchor="w", fill="x")

        def rewrap(event, label=sub_label):
            wrap = max(60, int(event.width) - 2)
            try:
                if int(float(str(label.cget("wraplength")))) != wrap:
                    label.configure(wraplength=wrap)
            except tk.TclError:
                pass

        sub_label.bind("<Configure>", rewrap, add="+")
        return value, sub

    def _stats_body(self, card) -> ttk.Frame:
        body = ttk.Frame(card, style="Card.TFrame")
        body.pack(fill="both", expand=True)
        return body

    def _build_stats_overview_tab(self, p):
        self.stats_metric_vars = []
        for idx, title in enumerate(("QSOs", "DXCC-Entities", "Bänder", "Modes")):
            card = self._card(p, row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 5, 0 if idx == 3 else 5), pady=(0, 10))
            var = tk.StringVar(value="0")
            self.stats_metric_vars.append(var)
            tk.Label(card, text=title.upper(), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI Semibold", 8)).pack(anchor="w")
            tk.Label(card, textvariable=var, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI Semibold", 25)).pack(anchor="w", pady=(4, 0))

        bands = self._card(p, row=1, column=0, columnspan=2, sticky="nsew", padx=(0, 5), pady=(0, 10))
        modes = self._card(p, row=1, column=2, columnspan=2, sticky="nsew", padx=(5, 0), pady=(0, 10))
        ttk.Label(bands, text="QSOs nach Band", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(modes, text="QSOs nach Mode", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        self.stats_bands_frame = ttk.Frame(bands, style="Card.TFrame")
        self.stats_bands_frame.pack(fill="both", expand=True)
        self.stats_modes_frame = ttk.Frame(modes, style="Card.TFrame")
        self.stats_modes_frame.pack(fill="both", expand=True)

        countries = self._card(p, row=2, column=0, sticky="nsew", padx=(0, 4))
        calls = self._card(p, row=2, column=1, sticky="nsew", padx=4)
        operators = self._card(p, row=2, column=2, sticky="nsew", padx=4)
        sync = self._card(p, row=2, column=3, sticky="nsew", padx=(4, 0))
        ttk.Label(countries, text="Top Länder / DXCC", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(calls, text="Top Calls", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(operators, text="QSOs nach Operator", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(sync, text="Sync & QSL", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        self.stats_countries_frame = ttk.Frame(countries, style="Card.TFrame")
        self.stats_countries_frame.pack(fill="both", expand=True)
        self.stats_calls_frame = ttk.Frame(calls, style="Card.TFrame")
        self.stats_calls_frame.pack(fill="both", expand=True)
        self.stats_operators_frame = ttk.Frame(operators, style="Card.TFrame")
        self.stats_operators_frame.pack(fill="both", expand=True)
        self.stats_sync_frame = ttk.Frame(sync, style="Card.TFrame")
        self.stats_sync_frame.pack(fill="both", expand=True)

    def _build_stats_reach_tab(self, p):
        self.stats_reach_tiles = {
            key: self._stats_tile(p, 0, column, title)
            for column, (key, title) in enumerate((
                ("odx", "ODX"), ("avg", "Ø Entfernung"), ("median", "Median"), ("share", "QSOs mit Entfernung"),
            ))
        }
        self.stats_reach_classes = self._stats_body(self._stats_card(p, 1, 0, "Entfernungsklassen", 2))
        self.stats_reach_odx_band = self._stats_body(self._stats_card(p, 1, 2, "ODX je Band", 2))
        self.stats_reach_per_band = self._stats_body(self._stats_card(p, 2, 0, "Entfernung je Band", 2))
        self.stats_reach_odx_group = self._stats_body(self._stats_card(p, 2, 2, "ODX je Betriebsart", 2))
        self.stats_reach_top = self._stats_body(self._stats_card(p, 3, 0, "Weiteste QSOs", 4))

    def _build_stats_awards_tab(self, tab):
        tab.columnconfigure(0, weight=0)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)

        left_outer = ttk.Frame(tab, style="TFrame")
        left_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left_outer.rowconfigure(0, weight=1)
        left_outer.columnconfigure(0, weight=1)
        canvas = tk.Canvas(left_outer, bg=theme.BG, highlightthickness=0, borderwidth=0, width=228)
        scrollbar = ttk.Scrollbar(left_outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        inner = ttk.Frame(canvas, style="TFrame")
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")), add="+")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width), add="+")
        self._stats_scroll_canvases.append(("awards", canvas))
        inner.columnconfigure(0, weight=1)
        summary = self._card(inner, row=0, column=0, sticky="nsew")
        ttk.Label(summary, text="Diplome", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 6))
        self.stats_awards_summary = self._stats_body(summary)

        matrix = self._card(tab, row=0, column=1, sticky="nsew")
        head = tk.Frame(matrix, bg=theme.CARD)
        head.pack(fill="x", pady=(0, 6))
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="DXCC je Band", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        tk.Label(head, text="✓ bestätigt · ● gearbeitet", bg=theme.CARD, fg=theme.MUTED,
                 font=("Segoe UI", 8)).grid(row=0, column=1, sticky="e")
        tree_frame = ttk.Frame(matrix, style="Card.TFrame")
        tree_frame.pack(fill="both", expand=True)
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.stats_dxcc_tree = ttk.Treeview(tree_frame, show="headings", selectmode="browse", height=8)
        vscroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.stats_dxcc_tree.yview)
        hscroll = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.stats_dxcc_tree.xview)
        self.stats_dxcc_tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        self.stats_dxcc_tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        self.stats_dxcc_tree.bind("<Configure>", lambda _e: self._stats_fit_dxcc_columns(), add="+")
        self.stats_dxcc_tree.tag_configure("total", font=("Segoe UI Semibold", 9), foreground=theme.ACCENT)
        self.stats_dxcc_tree.tag_configure("confirmed", foreground=theme.OK)

    def _build_stats_time_tab(self, p):
        self.stats_time_tiles = {
            key: self._stats_tile(p, 0, column, title)
            for column, (key, title) in enumerate((
                ("days", "Aktive Tage"), ("busiest", "Stärkster Tag"), ("first", "Erstes QSO"), ("last", "Letztes QSO"),
            ))
        }
        months = self._stats_card(p, 1, 0, "QSOs pro Monat", 4)
        self.stats_months_canvas = tk.Canvas(months, height=150, bg=theme.CARD, highlightthickness=0, borderwidth=0)
        self.stats_months_canvas.pack(fill="x", expand=True)
        self.stats_months_canvas.bind("<Configure>", lambda _e: self._stats_schedule_canvas("months"), add="+")
        self.stats_months_canvas.bind("<Motion>", self._stats_months_motion, add="+")
        self.stats_months_canvas.bind("<Leave>", lambda _e: self.stats_months_canvas.delete("hover"), add="+")
        heat = self._stats_card(p, 2, 0, "Uhrzeit (UTC) × Band", 4)
        self.stats_heatmap_canvas = tk.Canvas(heat, height=120, bg=theme.CARD, highlightthickness=0, borderwidth=0)
        self.stats_heatmap_canvas.pack(fill="x", expand=True)
        self.stats_heatmap_canvas.bind("<Configure>", lambda _e: self._stats_schedule_canvas("heatmap"), add="+")
        self.stats_heatmap_canvas.bind("<Motion>", self._stats_heatmap_motion, add="+")
        self.stats_heatmap_canvas.bind("<Leave>", lambda _e: self._stats_heatmap_hover(None), add="+")
        self.stats_weekday_frame = self._stats_body(self._stats_card(p, 3, 0, "QSOs nach Wochentag", 2))
        self.stats_year_frame = self._stats_body(self._stats_card(p, 3, 2, "QSOs pro Jahr", 2))
        self._stats_time_data = None
        self._stats_heatmap_layout = None
        self._stats_months_layout = None

    def _build_stats_signal_tab(self, p):
        self.stats_signal_tiles = {
            key: self._stats_tile(p, 0, column, title)
            for column, (key, title) in enumerate((
                ("sent", "Ø gesendet"), ("rcvd", "Ø empfangen"), ("count", "Digitale Rapporte"), ("weakest", "Schwächstes QSO"),
            ))
        }
        dist = self._stats_card(p, 1, 0, None, 4)
        head = tk.Frame(dist, bg=theme.CARD)
        head.pack(fill="x", pady=(0, 6))
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Rapport-Verteilung (digitale Modes, dB)", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        tk.Label(head, text="Band", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9)).grid(row=0, column=2, sticky="e", padx=(8, 6))
        self.stats_signal_band_var = tk.StringVar(value=self._tr("Alle Bänder"))
        self.stats_signal_band_combo = ttk.Combobox(head, textvariable=self.stats_signal_band_var, state="readonly",
                                                    width=11, values=(self._tr("Alle Bänder"),))
        self.stats_signal_band_combo.grid(row=0, column=3, sticky="e")
        self.stats_signal_band_combo.bind("<<ComboboxSelected>>", lambda _e: self._render_stats_signal_distribution(), add="+")
        columns = tk.Frame(dist, bg=theme.CARD)
        columns.pack(fill="both", expand=True)
        columns.columnconfigure(0, weight=1, uniform="stats_signal_dist")
        columns.columnconfigure(1, weight=1, uniform="stats_signal_dist")
        for column, title, sub in (
            (0, "Gesendet", "wie ich die Gegenstation hörte"),
            (1, "Empfangen", "wie die Gegenstation mich hörte"),
        ):
            cell = tk.Frame(columns, bg=theme.CARD)
            cell.grid(row=0, column=column, sticky="nsew", padx=(0, 10) if column == 0 else (10, 0))
            tk.Label(cell, text=title, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI Semibold", 9)).pack(anchor="w")
            tk.Label(cell, text=sub, bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 4))
            body = ttk.Frame(cell, style="Card.TFrame")
            body.pack(fill="both", expand=True)
            if column == 0:
                self.stats_signal_sent_frame = body
            else:
                self.stats_signal_rcvd_frame = body
        self.stats_signal_per_band = self._stats_body(self._stats_card(p, 2, 0, "Rapporte je Band (dB)", 4))
        self.stats_signal_other = self._stats_body(self._stats_card(p, 3, 0, "Phone-/CW-Rapporte", 4))

    def _build_stats_map_tab(self, tab):
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        if StatsMapView is not None:
            try:
                self._stats_map_view = StatsMapView(tab, tr=self._tr, number_format=self._stats_number)
                self._stats_map_view.grid(row=0, column=0, sticky="nsew")
                return
            except Exception as exc:
                self._stats_map_view = None
                self._stats_log("Statistik-Weltkarte konnte nicht erstellt werden: " + repr(exc))
        card = self._card(tab, row=0, column=0, sticky="nsew")
        tk.Label(card, text="Die Weltkarte ist in dieser Version nicht verfügbar.", bg=theme.CARD,
                 fg=theme.MUTED, font=("Segoe UI", 10)).pack(anchor="center", expand=True)

    # ------------------------------------------------------------ filtering
    @staticmethod
    def _stats_filter_period(qsos: list[dict], period: str, now: datetime) -> list[dict]:
        if period == "Heute (UTC)":
            key = now.strftime("%Y-%m-%d")
            return [q for q in qsos if q.get("qso_date") == key]
        if period == "Dieser Monat":
            key = now.strftime("%Y-%m")
            return [
                q for q in qsos
                if str(q.get("qso_date", "")).startswith(key)
            ]
        if period == "Diese Woche":
            current_week = now.date().isocalendar()[:2]
            out = []
            for q in qsos:
                try:
                    d = datetime.strptime(
                        str(q.get("qso_date", "")), "%Y-%m-%d",
                    ).date()
                    if d.isocalendar()[:2] == current_week:
                        out.append(q)
                except Exception:
                    pass
            return out
        if period == "Dieses Jahr":
            key = now.strftime("%Y")
            return [
                q for q in qsos
                if str(q.get("qso_date", "")).startswith(key)
            ]
        return list(qsos)

    @staticmethod
    def _stats_filter_operator(
        qsos: list[dict],
        operator: str,
        all_operators_label: str,
    ) -> list[dict]:
        """Filter by OPERATOR; an empty OPERATOR counts as the station call."""
        if operator and operator not in {"Alle Operatoren", all_operators_label}:
            wanted = operator.strip().upper()
            return [q for q in qsos if qso_operator(q) == wanted]
        return list(qsos)

    # ------------------------------------------------- confirmation services
    def _stats_load_confirm_services(self):
        db = getattr(self, "db", None)
        if db is None or db is self._stats_confirm_db or not hasattr(self, "stats_confirm_vars"):
            return
        self._stats_confirm_db = db
        try:
            raw = db.get_setting(CONFIRM_SETTING_KEY, _SETTING_UNSET)
        except Exception:
            raw = _SETTING_UNSET
        services = parse_confirm_services(None if raw == _SETTING_UNSET else raw)
        for service, var in self.stats_confirm_vars.items():
            var.set(service in services)

    def _stats_selected_services(self) -> tuple[str, ...]:
        if not hasattr(self, "stats_confirm_vars"):
            return DEFAULT_CONFIRM_SERVICES
        return tuple(service for service in CONFIRM_SERVICES if self.stats_confirm_vars[service].get())

    def _stats_confirm_changed(self, service: str | None = None):
        db = getattr(self, "db", None)
        if db is not None and db is not self._stats_confirm_db:
            # The profile changed since the boxes were loaded: never write the
            # old profile's choice into the new one.  Keep only this click.
            clicked = self.stats_confirm_vars[service].get() if service in self.stats_confirm_vars else None
            self._stats_load_confirm_services()
            if clicked is not None:
                self.stats_confirm_vars[service].set(clicked)
        if db is not None:
            try:
                db.set_setting(CONFIRM_SETTING_KEY, format_confirm_services(self._stats_selected_services()))
            except Exception as exc:
                self._stats_log("Statistik-Einstellung konnte nicht gespeichert werden: " + repr(exc))
        job = self._stats_confirm_job
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        try:
            self._stats_confirm_job = self.after(STATS_CONFIRM_DEBOUNCE_MS, self._stats_confirm_refresh)
        except (tk.TclError, RuntimeError):
            self._stats_confirm_job = None
            self.refresh_stats()

    def _stats_page_destroyed(self, event, page):
        """Window closing: drop the pending recalculation and stop the worker."""
        if event.widget is not page:
            return
        job, self._stats_confirm_job = self._stats_confirm_job, None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        self._stats_queued_request = None
        worker = self._stats_worker
        if worker is not None:
            worker.cancel.set()

    def _stats_confirm_refresh(self):
        self._stats_confirm_job = None
        self.refresh_stats()

    # ------------------------------------------------------------- helpers
    def _stats_log(self, message: str):
        try:
            from app_common import write_startup_log
            write_startup_log(message)
        except Exception:
            pass

    def _stats_number(self, value, decimals: int = 0) -> str:
        try:
            text = f"{float(value):,.{decimals}f}"
        except (TypeError, ValueError):
            return "–"
        if getattr(self, "language", "de") != "en":
            text = text.replace(",", "_").replace(".", ",").replace("_", ".")
        return text

    def _stats_km(self, value) -> str:
        return f"{self._stats_number(value)} km"

    def _stats_db(self, value) -> str:
        if value is None:
            return "–"
        text = f"{value:+.1f}" if isinstance(value, float) else f"{int(value):+d}"
        if getattr(self, "language", "de") != "en":
            text = text.replace(".", ",")
        return f"{text} dB"

    def _stats_selected_tab(self) -> str:
        try:
            current = self.stats_notebook.select()
        except (tk.TclError, AttributeError):
            return "overview"
        for key, frame in self.stats_tabs.items():
            if str(frame) == str(current):
                return key
        return "overview"

    def _stats_clear(self, parent):
        for widget in parent.winfo_children():
            widget.destroy()

    def _stats_empty(self, parent, text="Noch keine Daten"):
        tk.Label(parent, text=self._tr(text), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=8)

    def _render_stat_bars(self, parent, counts: Counter, total: int, max_rows: int = 7):
        rows = [(str(k), int(v)) for k, v in counts.most_common(max_rows) if str(k).strip()]
        self._render_stats_bar_rows(parent, rows, total)

    def _render_stats_bar_rows(self, parent, rows, total: int, keep_zero: bool = False):
        for w in parent.winfo_children():
            w.destroy()
        rows = [(str(k), int(v)) for k, v in rows if str(k).strip() and (keep_zero or int(v))]
        if not rows or not any(v for _, v in rows):
            self._stats_empty(parent)
            return
        maximum = max(v for _, v in rows) or 1
        parent.columnconfigure(1, weight=1)
        for r, (name, count) in enumerate(rows):
            label = name if len(name) <= 24 else name[:22] + "…"
            tk.Label(parent, text=label, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI", 9), anchor="w", width=15).grid(row=r, column=0, sticky="w", pady=2)
            bar = ttk.Progressbar(parent, style="Stats.Horizontal.TProgressbar", orient="horizontal", mode="determinate", maximum=maximum, value=count)
            bar.grid(row=r, column=1, sticky="ew", padx=(7, 8), pady=4)
            pct = (count / total * 100.0) if total else 0.0
            tk.Label(parent, text=f"{count}  ·  {pct:.0f}%", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8), width=13, anchor="e").grid(row=r, column=2, sticky="e")

    def _render_stat_rank(self, parent, counts: Counter, max_rows: int = 8):
        for w in parent.winfo_children():
            w.destroy()
        rows = [(str(k), int(v)) for k, v in counts.most_common(max_rows) if str(k).strip()]
        if not rows:
            self._stats_empty(parent)
            return
        for i, (name, count) in enumerate(rows, 1):
            row = tk.Frame(parent, bg=theme.CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=f"{i}.", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8), width=3, anchor="w").pack(side="left")
            tk.Label(row, text=name if len(name) <= 23 else name[:21] + "…", bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI", 9), anchor="w").pack(side="left", fill="x", expand=True)
            tk.Label(row, text=str(count), bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI Semibold", 9), anchor="e").pack(side="right")

    def _render_stats_table(self, parent, headers, rows, anchors=None, stretch: int = 0):
        """Small grid table (header row + rows of strings) inside a card."""
        self._stats_clear(parent)
        if not rows:
            self._stats_empty(parent)
            return
        anchors = anchors or ["w"] * len(headers)
        for column in range(len(headers)):
            parent.columnconfigure(column, weight=1 if column == stretch else 0)
        for column, header in enumerate(headers):
            tk.Label(parent, text=self._tr(header), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI Semibold", 8),
                     anchor=anchors[column]).grid(row=0, column=column, sticky="ew", padx=(0, 10), pady=(0, 3))
        for r, values in enumerate(rows, start=1):
            for column, value in enumerate(values):
                tk.Label(parent, text=str(value), bg=theme.CARD, fg=theme.TEXT,
                         font=("Segoe UI Semibold", 9) if column == stretch else ("Segoe UI", 9),
                         anchor=anchors[column]).grid(row=r, column=column, sticky="ew", padx=(0, 10), pady=1)

    def _render_sync_stats(self, result: dict):
        parent = self.stats_sync_frame
        for w in parent.winfo_children():
            w.destroy()

        linked = int(result.get("linked") or 0)
        local = int(result.get("local") or 0)
        issues = int(result.get("issues") or 0)
        qsl = result.get("qsl") or {}
        pota = int(result.get("pota") or 0)
        sota = int(result.get("sota") or 0)
        wwff = int(result.get("wwff") or 0)

        def add_row(label, value, color=theme.TEXT):
            r = tk.Frame(parent, bg=theme.CARD)
            r.pack(fill="x", pady=2)
            tk.Label(
                r, text=label, bg=theme.CARD, fg=theme.MUTED,
                font=("Segoe UI", 9), anchor="w",
            ).pack(side="left")
            tk.Label(
                r, text=value, bg=theme.CARD, fg=color,
                font=("Segoe UI Semibold", 9), anchor="e",
            ).pack(side="right")

        add_row("WAVELOG", str(linked), theme.OK)
        add_row("LOCAL ONLY", str(local), theme.MUTED)
        if issues:
            add_row("Offene Sync-Themen", str(issues), theme.WARN)
        ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=6)

        for svc, label in (
            ("qrz", "QRZ"),
            ("lotw", "LoTW"),
            ("eqsl", "eQSL"),
            ("clublog", "ClubLog"),
            ("dcl", "DCL"),
        ):
            c = qsl.get(svc) or Counter()
            parts = []
            if c.get("confirmed"):
                parts.append(f"{c['confirmed']} ✓")
            if c.get("sent"):
                parts.append(f"{c['sent']} ↑")
            if c.get("pending"):
                parts.append(f"{c['pending']} …")
            if c.get("unknown"):
                parts.append(f"{c['unknown']} ?")
            if c.get("none"):
                parts.append(f"{c['none']} —")
            add_row(label, " · ".join(parts) if parts else "—")

        ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=6)
        add_row("Aktivitäten", f"POTA {pota}  ·  SOTA {sota}  ·  WWFF {wwff}")

    # ------------------------------------------------------------- refresh
    def _stats_current_key(self) -> tuple:
        """Request key of what the controls ask for right now."""
        period = self._canonical_choice(self.stats_period_var.get(), STATS_PERIODS)
        operator = self.stats_operator_var.get() or self._tr("Alle Operatoren")
        cache_generation = int(getattr(self, "_qso_cache_generation", 0))
        home_locator = ""
        db = getattr(self, "db", None)
        if db is not None:
            try:
                home_locator = str(db.get_setting("locator", "") or "").strip().upper()
            except Exception:
                home_locator = ""
        return (cache_generation, period, operator, self._stats_selected_services(), home_locator)

    def _stats_show_result_hint(self):
        result = self._stats_result
        if result is None:
            self.stats_hint.configure(text="")
            return
        count = int(result.get("count") or 0)
        self.stats_hint.configure(
            text=f"{self._tr('lokale ADI-Daten')} · {self._stats_number(count)} QSOs"
        )

    def _stats_abandon_request(self):
        """Drop the outstanding request: its result will be ignored."""
        self._stats_request_generation += 1
        self._stats_refresh_running = False
        self._stats_pending_key = None
        self._stats_queued_request = None
        worker = self._stats_worker
        if worker is not None:
            worker.cancel.set()

    def _stats_reap_lost_worker(self):
        """Forget a worker whose thread died without delivering a result.

        That only happens when ``after()`` failed in the thread (window
        closing); without this the page would wait for it forever.
        """
        worker = self._stats_worker
        if worker is None or not worker.lost():
            return
        self._stats_worker = None
        if worker.generation == self._stats_request_generation:
            self._stats_refresh_running = False
            self._stats_pending_key = None
        queued = self._stats_queued_request
        self._stats_queued_request = None
        if queued is not None and queued["generation"] == self._stats_request_generation \
                and self._stats_refresh_running:
            self._stats_start_worker(queued)

    def refresh_stats(self):
        if not hasattr(self, "stats_metric_vars"):
            return

        # A profile switch replaces self.db: show (and later persist) the new
        # profile's confirmation services before anything else.
        self._stats_load_confirm_services()
        self._stats_reap_lost_worker()

        # Statistics depend on the shared QSO cache. If it is still loading or
        # dirty, keep the page responsive and wait for the fresh snapshot; a
        # request for the old snapshot is obsolete.
        if (
            not getattr(self, "_qso_view_loaded", False)
            or getattr(self, "_qso_view_dirty", False)
        ):
            if self._stats_refresh_running:
                self._stats_abandon_request()
            self.stats_hint.configure(text="Statistiken werden im Hintergrund aktualisiert …")
            self.refresh_qsos(force=False, immediate=True)
            return

        key = self._stats_current_key()
        if self._stats_rendered_key == key:
            # Back at what is shown (e.g. LoTW off and on again): a running
            # request for another key must not overwrite it later.
            if self._stats_refresh_running:
                self._stats_abandon_request()
            self._stats_show_result_hint()
            return

        # If the exact same request is already outstanding, there is nothing
        # else to do. A changed filter increments the request generation so
        # the old worker result is discarded.
        if self._stats_refresh_running and self._stats_pending_key == key:
            return

        self._stats_request_generation += 1
        self._stats_refresh_running = True
        self._stats_pending_key = key
        self.stats_hint.configure(text="Statistiken werden berechnet …")

        # The shared cache lists/dicts are replaced (never mutated) on refresh
        # and the worker only reads them, so no copy of every QSO is needed on
        # the Tk thread.
        request = {
            "generation": self._stats_request_generation,
            "key": key,
            "qsos": getattr(self, "_qso_cached_qsos", []),
            "meta_by_id": getattr(self, "_qso_cached_meta_by_id", {}),
            "qsl_by_wid": getattr(self, "_qso_cached_qsl_by_wid", {}),
            "direct_qsl": getattr(self, "_qso_cached_direct_qsl", {}),
            "now": datetime.now(timezone.utc),
            "country_db": getattr(self, "country_db", None),
            "all_operators_label": self._tr("Alle Operatoren"),
        }
        if self._stats_worker is not None:
            # One worker at a time: stop the running one early and start the
            # latest request once it has ended.
            self._stats_worker.cancel.set()
            self._stats_queued_request = request
            return
        self._stats_start_worker(request)

    def _stats_start_worker(self, request: dict):
        self._stats_worker_token += 1
        worker = _StatsWorker(self._stats_worker_token, request["generation"], request["key"])
        self._stats_worker = worker

        def run():
            try:
                outcome = ("ready", self._stats_compute(request, worker.cancel.is_set))
            except StatsCancelled:
                outcome = ("cancelled", None)
            except Exception as exc:
                outcome = ("failed", repr(exc))
            # Outside the try: a failing after() must not trigger another one.
            self._stats_post(worker, lambda: self._stats_worker_finished(worker, *outcome))

        thread = threading.Thread(target=run, name="stats-refresh", daemon=True)
        worker.thread = thread
        try:
            thread.start()
        except RuntimeError as exc:
            self._stats_worker = None
            self._stats_refresh_failed(request["generation"], repr(exc))

    def _stats_post(self, worker: _StatsWorker, callback) -> bool:
        """Hand ``callback`` to the Tk thread (called from the worker)."""
        if getattr(self, "closing", False):
            return False
        try:
            self.after(0, callback)
        except Exception:
            # Window gone or Tk refuses: the Tk thread reaps the worker.
            return False
        worker.posted = True
        return True

    def _stats_worker_finished(self, worker: _StatsWorker, kind: str, payload):
        if self._stats_worker is worker:
            self._stats_worker = None
        if kind == "ready":
            self._stats_refresh_ready(worker.generation, payload)
        elif kind == "failed":
            self._stats_refresh_failed(worker.generation, payload)
        elif worker.generation == self._stats_request_generation:
            # Cancelled although still wanted (should not happen): recover.
            self._stats_refresh_running = False
            self._stats_pending_key = None
            self._stats_show_result_hint()
        queued = self._stats_queued_request
        if queued is not None and self._stats_worker is None:
            self._stats_queued_request = None
            if queued["generation"] == self._stats_request_generation and self._stats_refresh_running:
                self._stats_start_worker(queued)

    def _stats_compute(self, request: dict, cancelled) -> dict:
        """Worker thread: build the complete statistics result (no Tk)."""
        qsos = request["qsos"]
        meta_by_id = request["meta_by_id"]
        qsl_by_wid = request["qsl_by_wid"]
        direct_qsl = request.get("direct_qsl") or {}
        country_db = request["country_db"]
        key = request["key"]
        _generation, period, operator, services, home_locator = key

        def check():
            if cancelled():
                raise StatsCancelled()

        operators_all = sorted({op for op in map(qso_operator, qsos) if op})
        check()
        period_qsos = self._stats_filter_period(qsos, period, request["now"])
        operator_counts = Counter(qso_operator(q) or "Unbekannt" for q in period_qsos)
        filtered = self._stats_filter_operator(period_qsos, operator, request["all_operators_label"])
        check()

        # Everything per QSO (DXCC from CTY.DAT first, distances, zones,
        # times, reports, map points) in one pass.
        extended = compute_extended_stats(
            filtered,
            meta_by_id=meta_by_id,
            qsl_by_wid=qsl_by_wid,
            direct_qsl=direct_qsl,
            country_lookup=country_db.lookup if country_db is not None else None,
            services=services,
            home_locator=home_locator,
            cancel=cancelled,
        )
        bands = Counter(q.get("band", "") for q in filtered if q.get("band"))
        modes = Counter(q.get("mode", "") for q in filtered if q.get("mode"))
        calls = Counter(q.get("call", "") for q in filtered if q.get("call"))
        check()

        linked = local = issues = 0
        qsl = {name: Counter() for name in ("qrz", "lotw", "eqsl", "clublog", "dcl")}
        pota = sota = wwff = 0
        for q in filtered:
            local_id = str(q.get("local_id") or "")
            meta = meta_by_id.get(local_id)
            wid = meta.get("wavelog_id") if meta else None
            direct = direct_qsl.get(local_id)
            st = {}
            if wid is not None:
                linked += 1
                try:
                    st = qsl_by_wid.get(int(wid), {})
                except (TypeError, ValueError):
                    st = {}
            else:
                local += 1
            if direct:
                st = merge_statuses(st, direct)
            if wid is not None or direct:
                for svc in qsl:
                    qsl[svc][str(st.get(svc, "unknown"))] += 1
            if meta and meta.get("status") in ("modified", "conflict", "error", "pending_delete"):
                issues += 1
            pota += 1 if q.get("pota_ref") or q.get("my_pota_ref") else 0
            sota += 1 if q.get("sota_ref") or q.get("my_sota_ref") else 0
            wwff += 1 if q.get("wwff_ref") or q.get("my_wwff_ref") else 0

        return {
            "key": key,
            "operators_all": operators_all,
            "count": len(filtered),
            "countries": extended["entities"],
            "bands": bands,
            "modes": modes,
            "calls": calls,
            "operator_counts": operator_counts,
            "extended": extended,
            "sync": {
                "linked": linked,
                "local": local,
                "issues": issues,
                "qsl": qsl,
                "pota": pota,
                "sota": sota,
                "wwff": wwff,
            },
        }

    def _stats_refresh_ready(self, request_generation: int, result: dict):
        if request_generation != self._stats_request_generation:
            return

        self._stats_refresh_running = False
        self._stats_pending_key = None

        operators_all = list(result.get("operators_all") or [])
        all_operators = self._tr("Alle Operatoren")
        values = [all_operators] + operators_all
        if tuple(self.stats_operator_combo.cget("values") or ()) != tuple(values):
            self.stats_operator_combo.configure(values=values)
        if self.stats_operator_var.get() not in values:
            # The selected operator is gone (other profile/cache): show all.
            self.stats_operator_var.set(all_operators)

        # The QSO cache or a control may have changed while the worker ran
        # (including the operator reset above). Never render a result that
        # does not match the controls; compute the current key instead.
        if tuple(result.get("key") or ()) != self._stats_current_key():
            self._stats_show_result_hint()
            self.refresh_stats()
            return

        self._stats_result = result
        self._stats_tab_rendered = {}
        self._stats_rendered_key = result["key"]
        self._stats_show_result_hint()
        self._stats_render_tab(self._stats_selected_tab())

    def _stats_tab_changed(self, _event=None):
        if self._stats_result is not None:
            self._stats_render_tab(self._stats_selected_tab())

    def _stats_render_tab(self, tab: str):
        result = self._stats_result
        if result is None or self._stats_tab_rendered.get(tab) == result.get("key"):
            return
        renderer = {
            "overview": self._render_stats_overview,
            "reach": self._render_stats_reach,
            "awards": self._render_stats_awards,
            "time": self._render_stats_time,
            "signal": self._render_stats_signal,
            "map": self._render_stats_map,
        }.get(tab)
        if renderer is None:
            return
        try:
            renderer(result)
        except Exception as exc:  # keep the page usable, log quietly
            self._stats_log(f"Statistik-Reiter {tab} konnte nicht angezeigt werden: {exc!r}")
        self._stats_tab_rendered[tab] = result.get("key")

    # ------------------------------------------------------------ renderers
    def _render_stats_overview(self, result: dict):
        count = int(result.get("count") or 0)
        countries = result.get("countries") or Counter()
        bands = result.get("bands") or Counter()
        modes = result.get("modes") or Counter()
        calls = result.get("calls") or Counter()
        operator_counts = result.get("operator_counts") or Counter()

        self.stats_metric_vars[0].set(str(count))
        self.stats_metric_vars[1].set(str(len(countries)))
        self.stats_metric_vars[2].set(str(len(bands)))
        self.stats_metric_vars[3].set(str(len(modes)))

        self._render_stat_bars(self.stats_bands_frame, bands, count, 8)
        self._render_stat_bars(self.stats_modes_frame, modes, count, 8)
        self._render_stat_rank(self.stats_countries_frame, countries, 8)
        self._render_stat_rank(self.stats_calls_frame, calls, 8)
        self._render_stat_rank(self.stats_operators_frame, operator_counts, 8)
        self._render_sync_stats(result.get("sync") or {})

    def _stats_record_sub(self, record: dict | None, *, with_band=True) -> str:
        if not record:
            return ""
        parts = [record.get("call") or ""]
        if with_band and record.get("band"):
            parts.append(record["band"])
        if record.get("date"):
            parts.append(record["date"])
        return " · ".join(part for part in parts if part)

    def _render_stats_reach(self, result: dict):
        reach = (result.get("extended") or {}).get("reach") or {}
        tiles = self.stats_reach_tiles
        odx = reach.get("odx")
        tiles["odx"][0].set(self._stats_km(odx["km"]) if odx else "–")
        tiles["odx"][1].set(self._stats_record_sub(odx))
        has = bool(reach.get("with_distance"))
        tiles["avg"][0].set(self._stats_km(reach.get("avg")) if has else "–")
        tiles["avg"][1].set(self._tr("über alle QSOs mit Locator") if has else "")
        tiles["median"][0].set(self._stats_km(reach.get("median")) if has else "–")
        tiles["median"][1].set(self._tr("die Hälfte der QSOs war weiter") if has else "")
        tiles["share"][0].set(f"{self._stats_number((reach.get('share') or 0) * 100)} %")
        tiles["share"][1].set(
            self._tr("{n} von {total} QSOs").format(
                n=self._stats_number(reach.get("with_distance") or 0),
                total=self._stats_number(reach.get("total") or 0),
            )
        )

        rows = []
        for low, high, count in reach.get("classes") or []:
            if high is None:
                label = f"> {self._stats_number(low)} km"
            elif low == 0:
                label = f"< {self._stats_number(high)} km"
            else:
                label = f"{self._stats_number(low)}–{self._stats_number(high)} km"
            rows.append((label, count))
        self._render_stats_bar_rows(self.stats_reach_classes, rows, int(reach.get("with_distance") or 0), keep_zero=True)

        odx_band = reach.get("odx_band") or {}
        self._render_stats_table(
            self.stats_reach_odx_band, ("Band", "Call", "Entfernung", "Datum"),
            [(band, odx_band[band]["call"], self._stats_km(odx_band[band]["km"]), odx_band[band]["date"])
             for band in sort_bands(odx_band)],
            anchors=("w", "w", "e", "e"), stretch=1,
        )
        per_band = reach.get("per_band") or {}
        self._render_stats_table(
            self.stats_reach_per_band, ("Band", "QSOs", "Ø km", "Median", "Max"),
            [(band, self._stats_number(per_band[band]["count"]), self._stats_number(per_band[band]["avg"]),
              self._stats_number(per_band[band]["median"]), self._stats_number(per_band[band]["max"]))
             for band in sort_bands(per_band)],
            anchors=("w", "e", "e", "e", "e"), stretch=0,
        )
        odx_group = reach.get("odx_group") or {}
        self._render_stats_table(
            self.stats_reach_odx_group, ("Betriebsart", "Call", "Entfernung", "Band"),
            [(STATS_MODE_GROUP_LABELS.get(group, group), odx_group[group]["call"],
              self._stats_km(odx_group[group]["km"]), odx_group[group]["band"])
             for group in MODE_GROUPS if group in odx_group],
            anchors=("w", "w", "e", "e"), stretch=1,
        )
        self._render_stats_table(
            self.stats_reach_top, ("#", "Call", "Entfernung", "Locator", "Band", "Mode", "Datum"),
            [(f"{index}.", rec["call"], self._stats_km(rec["km"]), rec.get("grid", ""), rec.get("band", ""),
              rec.get("mode", ""), rec.get("date", ""))
             for index, rec in enumerate(reach.get("top") or [], start=1)],
            anchors=("w", "w", "e", "w", "w", "w", "e"), stretch=1,
        )

    def _render_stats_awards(self, result: dict):
        awards = (result.get("extended") or {}).get("awards") or {}
        parent = self.stats_awards_summary
        self._stats_clear(parent)
        dxcc = awards.get("dxcc") or {}
        services = awards.get("services") or ()

        def add_row(label, worked, confirmed, total=None):
            row = tk.Frame(parent, bg=theme.CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=self._tr(label), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9), anchor="w").pack(side="left")
            worked_text = f"{worked}/{total}" if total else str(worked)
            tk.Label(row, text=f"✓ {confirmed}", bg=theme.CARD, fg=theme.OK, font=("Segoe UI Semibold", 9),
                     width=6, anchor="e").pack(side="right")
            tk.Label(row, text=worked_text, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI Semibold", 9),
                     anchor="e").pack(side="right")

        if not services:
            tk.Label(parent, text=self._tr("Kein Bestätigungsdienst gewählt"), bg=theme.CARD, fg=theme.WARN,
                     font=("Segoe UI", 8), anchor="w", justify="left", wraplength=190).pack(fill="x", pady=(0, 2))
        tk.Label(parent, text=self._tr("gearbeitet · bestätigt"), bg=theme.CARD, fg=theme.MUTED,
                 font=("Segoe UI", 8), anchor="e").pack(fill="x", pady=(0, 2))
        add_row("DXCC", dxcc.get("worked", 0), dxcc.get("confirmed", 0))
        conts = awards.get("continents") or {}
        add_row("Kontinente", len(conts.get("worked") or []), len(conts.get("confirmed") or []), 6)
        cq = awards.get("cq_zones") or {}
        add_row("CQ-Zonen", len(cq.get("worked") or []), len(cq.get("confirmed") or []), 40)
        itu = awards.get("itu_zones") or {}
        add_row("ITU-Zonen", len(itu.get("worked") or []), len(itu.get("confirmed") or []))
        fields = awards.get("fields") or {}
        add_row("Locator-Felder", fields.get("worked", 0), fields.get("confirmed", 0))
        states = awards.get("us_states") or {}
        add_row("US-Staaten", len(states.get("worked") or []), len(states.get("confirmed") or []), 50)
        iota = awards.get("iota") or {}
        add_row("IOTA", iota.get("worked", 0), iota.get("confirmed", 0))

        ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=6)
        tk.Label(parent, text=self._tr("DXCC je Betriebsart"), bg=theme.CARD, fg=theme.TEXT,
                 font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x")
        per_group = dxcc.get("per_group") or {}
        for group in MODE_GROUPS:
            values = per_group.get(group) or {}
            add_row(STATS_MODE_GROUP_LABELS[group], values.get("worked", 0), values.get("confirmed", 0))

        missing_lines = []
        if conts.get("worked") and conts.get("missing"):
            missing_lines.append(f"{self._tr('Kontinente')}: {', '.join(conts['missing'])}")
        if cq.get("worked") and cq.get("missing"):
            missing_lines.append(f"{self._tr('CQ-Zonen')}: {', '.join(str(z) for z in cq['missing'])}")
        if missing_lines:
            ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=6)
            tk.Label(parent, text=self._tr("Noch nicht gearbeitet"), bg=theme.CARD, fg=theme.TEXT,
                     font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x")
            for line in missing_lines:
                tk.Label(parent, text=line, bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 8), anchor="w",
                         justify="left", wraplength=190).pack(fill="x", pady=1)

        self._stats_dxcc_data = dxcc
        self._render_stats_dxcc_tree()

    def _render_stats_dxcc_tree(self):
        dxcc = getattr(self, "_stats_dxcc_data", None) or {}
        tree = self.stats_dxcc_tree
        bands = list(dxcc.get("bands") or [])
        # Status and QSOs before the bands: they stay visible at 900x580.
        columns = ("entity", "prefix", "cont", "status", "count", *[f"band:{b}" for b in bands])
        if columns != self._stats_dxcc_columns:
            tree.configure(columns=columns, displaycolumns=columns)
            self._stats_dxcc_columns = columns
            self._stats_dxcc_display = columns
            for column in columns:
                if column.startswith("band:"):
                    text, width, anchor = column[5:], _DXCC_BAND_WIDTH, "center"
                else:
                    text, width, anchor = _DXCC_COLUMNS[column]
                tree.heading(column, text=self._tr(text), command=lambda c=column: self._stats_dxcc_sort_by(c))
                tree.column(column, width=width, minwidth=36, anchor=anchor, stretch=False)
            self._stats_fit_dxcc_columns()
        sort_column, reverse = self._stats_dxcc_sort
        if sort_column not in columns:
            sort_column, reverse = "entity", False
        rank = {"confirmed": 2, "worked": 1}

        def key(row):
            if sort_column == "entity":
                return row["entity"].lower()
            if sort_column == "prefix":
                return row.get("prefix") or ""
            if sort_column == "cont":
                return (row.get("cont") or "", row["entity"].lower())
            if sort_column == "count":
                return int(row.get("count") or 0)
            if sort_column == "status":
                return (2 if row.get("confirmed") else 1, int(row.get("count") or 0))
            return (rank.get(row["bands"].get(sort_column[5:]), 0), int(row.get("count") or 0))

        rows = sorted(dxcc.get("rows") or [], key=key, reverse=reverse)
        for column in columns:
            text = tree.heading(column, "text").rstrip(" ▲▼")
            if column == sort_column:
                text += " ▼" if reverse else " ▲"
            tree.heading(column, text=text)
        tree.delete(*tree.get_children())
        per_band = dxcc.get("per_band") or {}
        total_values = [
            "Σ", "", "",
            f"{dxcc.get('worked', 0)}/{dxcc.get('confirmed', 0)}",
            self._stats_number(sum(int(r.get("count") or 0) for r in rows)),
            *[f"{per_band.get(b, {}).get('worked', 0)}/{per_band.get(b, {}).get('confirmed', 0)}" for b in bands],
        ]
        tree.insert("", "end", iid="__total__", values=total_values, tags=("total",))
        self._stats_size_dxcc_band_columns(bands, total_values[5:])
        marks = {"confirmed": "✓", "worked": "●"}
        for index, row in enumerate(rows):
            values = [
                row["entity"], row.get("prefix") or "", row.get("cont") or "",
                "✓" if row.get("confirmed") else "●",
                str(row.get("count") or 0),
                *[marks.get(row["bands"].get(b), "") for b in bands],
            ]
            tree.insert("", "end", iid=f"e{index}", values=values,
                        tags=("confirmed",) if row.get("confirmed") else ())

    def _stats_size_dxcc_band_columns(self, bands, totals):
        """Band columns as wide as their total ("133/103"), not wider."""
        tree = self.stats_dxcc_tree
        try:
            measure = tkfont.Font(root=tree, font=_DXCC_TOTAL_FONT).measure
            changed = False
            for band, total in zip(bands, totals):
                width = max(_DXCC_BAND_WIDTH, measure(str(total)) + 12, measure(band) + 22)
                if int(tree.column(f"band:{band}", "width")) != width:
                    tree.column(f"band:{band}", width=width)
                    changed = True
        except (tk.TclError, ValueError):
            return
        if changed:
            self._stats_fit_dxcc_columns()

    def _stats_fit_dxcc_columns(self):
        """Give the DXCC column the free width, never less than 150 px.

        No column stretches: with stretch the entity names were squeezed to a
        few pixels at 900x580.  When the matrix does not fit, Präfix/Kont. are
        hidden first; a still too narrow window scrolls horizontally.
        """
        tree = getattr(self, "stats_dxcc_tree", None)
        columns = self._stats_dxcc_columns
        if tree is None or "entity" not in columns:
            return
        try:
            available = int(tree.winfo_width())
            if available <= 1:
                return
            widths = {c: int(tree.column(c, "width")) for c in columns if c != "entity"}
            full = sum(widths.values()) + _DXCC_ENTITY_MIN + 4
            display = columns if available >= full else tuple(c for c in columns if c not in ("prefix", "cont"))
            if display != getattr(self, "_stats_dxcc_display", None):
                tree.configure(displaycolumns=display)
                self._stats_dxcc_display = display
            fixed = sum(widths[c] for c in display if c != "entity")
            wanted = max(_DXCC_ENTITY_MIN, available - fixed - 4)
            if abs(int(tree.column("entity", "width")) - wanted) > 2:
                tree.column("entity", width=wanted)
        except (tk.TclError, ValueError):
            pass

    def _stats_dxcc_sort_by(self, column: str):
        current, reverse = self._stats_dxcc_sort
        if current == column:
            reverse = not reverse
        else:
            reverse = column not in ("entity", "prefix", "cont")
        self._stats_dxcc_sort = (column, reverse)
        self._render_stats_dxcc_tree()

    def _render_stats_time(self, result: dict):
        data = (result.get("extended") or {}).get("time") or {}
        self._stats_time_data = data
        tiles = self.stats_time_tiles
        days = int(data.get("active_days") or 0)
        tiles["days"][0].set(self._stats_number(days) if days else "–")
        tiles["days"][1].set(
            self._tr("Ø {n} QSOs pro aktivem Tag").format(n=self._stats_number(data.get("per_active_day") or 0, 1))
            if days else ""
        )
        busiest = data.get("busiest_day")
        tiles["busiest"][0].set(f"{self._stats_number(busiest['count'])} QSOs" if busiest else "–")
        tiles["busiest"][1].set(busiest["date"] if busiest else "")
        for key in ("first", "last"):
            record = data.get(key)
            tiles[key][0].set(record["date"] if record else "–")
            time_on = str(record.get("time") or "") if record else ""
            clock = f"{time_on[:2]}:{time_on[2:4]} UTC" if len(time_on) >= 4 else ""
            tiles[key][1].set(" · ".join(part for part in (record.get("call") if record else "", clock) if part))

        weekdays = data.get("weekdays") or [0] * 7
        total = sum(weekdays)
        self._render_stats_bar_rows(
            self.stats_weekday_frame,
            [(self._tr(name), weekdays[i]) for i, name in enumerate(STATS_WEEKDAYS)],
            total, keep_zero=True,
        )
        years = data.get("years") or []
        self._render_stats_bar_rows(self.stats_year_frame, list(reversed(years))[:8], sum(c for _y, c in years), keep_zero=True)
        bands = list((data.get("hour_band") or {}).keys())
        height = 28 + (len(bands) + 1) * 20 + 6 if bands else 60
        if int(self.stats_heatmap_canvas.cget("height")) != height:
            self.stats_heatmap_canvas.configure(height=height)
        self._stats_draw_months()
        self._stats_draw_heatmap()

    def _stats_schedule_canvas(self, which: str):
        if self._stats_canvas_jobs.get(which):
            return

        def run():
            self._stats_canvas_jobs[which] = None
            if which == "months":
                self._stats_draw_months()
            else:
                self._stats_draw_heatmap()

        self._stats_canvas_jobs[which] = self.after_idle(run)

    def _stats_draw_months(self):
        canvas = self.stats_months_canvas
        canvas.delete("all")
        self._stats_months_layout = None
        data = self._stats_time_data or {}
        months = list(data.get("months") or [])
        width = max(canvas.winfo_width(), 200)
        height = max(int(canvas.cget("height")), 80)
        if not months:
            canvas.create_text(4, 14, text=self._tr("Noch keine Daten"), anchor="w", fill=theme.MUTED, font=("Segoe UI", 9))
            return
        left, right, top, bottom = 40, 8, 14, 22
        plot_w = max(10, width - left - right)
        plot_h = max(10, height - top - bottom)
        maximum = max(count for _m, count in months) or 1
        step = plot_w / len(months)
        bar_w = max(1.0, step * 0.78)
        canvas.create_line(left, top + plot_h, left + plot_w, top + plot_h, fill=theme.BORDER)
        for fraction in (0.5, 1.0):
            y = top + plot_h * (1 - fraction)
            canvas.create_line(left, y, left + plot_w, y, fill=theme.BORDER, dash=(2, 3))
            canvas.create_text(left - 6, y, text=self._stats_number(maximum * fraction), anchor="e",
                               fill=theme.MUTED, font=("Segoe UI", 8))
        label_every = max(1, math.ceil(56 / step))
        for index, (month, count) in enumerate(months):
            x0 = left + index * step + (step - bar_w) / 2
            bar_h = plot_h * count / maximum
            if count:
                canvas.create_rectangle(x0, top + plot_h - bar_h, x0 + bar_w, top + plot_h, fill=theme.ACCENT, width=0)
            if index % label_every == 0:
                canvas.create_text(left + index * step + step / 2, top + plot_h + 4, text=month, anchor="n",
                                   fill=theme.MUTED, font=("Segoe UI", 8))
        self._stats_months_layout = (left, step, months, top)

    def _stats_months_motion(self, event):
        canvas = self.stats_months_canvas
        canvas.delete("hover")
        layout = self._stats_months_layout
        if not layout:
            return
        left, step, months, top = layout
        index = int((event.x - left) // step) if step else -1
        if 0 <= index < len(months):
            month, count = months[index]
            canvas.create_text(canvas.winfo_width() - 6, 2, text=f"{month}: {self._stats_number(count)} QSOs",
                               anchor="ne", fill=theme.TEXT, font=("Segoe UI Semibold", 8), tags="hover")

    def _stats_draw_heatmap(self):
        canvas = self.stats_heatmap_canvas
        canvas.delete("all")
        self._stats_heatmap_layout = None
        data = self._stats_time_data or {}
        hour_band = dict(data.get("hour_band") or {})
        width = max(canvas.winfo_width(), 200)
        if not hour_band:
            canvas.create_text(4, 14, text=self._tr("Noch keine Daten"), anchor="w", fill=theme.MUTED, font=("Segoe UI", 9))
            return
        rows = list(hour_band.items()) + [("Σ", list(data.get("hours") or [0] * 24))]
        left, top, row_h = 44, 20, 20
        cell_w = max(6.0, (width - left - 4) / 24)
        label_every = 1 if cell_w >= 22 else (2 if cell_w >= 12 else 3)
        for hour in range(0, 24, label_every):
            canvas.create_text(left + hour * cell_w + cell_w / 2, top - 4, text=f"{hour:02d}", anchor="s",
                               fill=theme.MUTED, font=("Segoe UI", 8))
        band_max = max((max(values) for _b, values in rows[:-1]), default=0) or 1
        total_max = max(rows[-1][1]) or 1
        for r, (band, values) in enumerate(rows):
            y = top + r * row_h
            if band == "Σ":
                y += 6
            canvas.create_text(left - 6, y + row_h / 2, text=band, anchor="e",
                               fill=theme.TEXT, font=("Segoe UI Semibold", 8) if band == "Σ" else ("Segoe UI", 8))
            maximum = total_max if band == "Σ" else band_max
            for hour in range(24):
                value = values[hour] if hour < len(values) else 0
                if value:
                    colour = _mix_colour(theme.PROGRESS_BG, theme.ACCENT, 0.18 + 0.82 * math.sqrt(value / maximum))
                else:
                    colour = theme.PROGRESS_BG
                x = left + hour * cell_w
                canvas.create_rectangle(x + 1, y + 1, x + cell_w - 1, y + row_h - 1, fill=colour, width=0)
        self._stats_heatmap_layout = (left, top, row_h, cell_w, rows)

    def _stats_heatmap_motion(self, event):
        layout = self._stats_heatmap_layout
        if not layout:
            return
        left, top, row_h, cell_w, rows = layout
        hour = int((event.x - left) // cell_w)
        y = event.y - top
        r = int(y // row_h)
        if r >= len(rows) - 1 and y >= (len(rows) - 1) * row_h + 6:
            r = len(rows) - 1
        elif r >= len(rows) - 1:
            r = -1
        if 0 <= hour < 24 and 0 <= r < len(rows):
            band, values = rows[r]
            value = values[hour] if hour < len(values) else 0
            self._stats_heatmap_hover(f"{band} · {hour:02d}–{(hour + 1) % 24:02d} UTC: {self._stats_number(value)} QSOs")
        else:
            self._stats_heatmap_hover(None)

    def _stats_heatmap_hover(self, text):
        canvas = self.stats_heatmap_canvas
        canvas.delete("hover")
        if not text:
            return
        width = max(canvas.winfo_width(), 200)
        item = canvas.create_text(width - 6, 2, text=text, anchor="ne", fill=theme.TEXT,
                                  font=("Segoe UI Semibold", 8), tags="hover")
        bbox = canvas.bbox(item)
        if bbox:
            back = canvas.create_rectangle(bbox[0] - 4, bbox[1], bbox[2] + 2, bbox[3], fill=theme.CARD,
                                           outline=theme.CARD, tags="hover")
            canvas.tag_raise(item, back)

    def _render_stats_signal(self, result: dict):
        signal = (result.get("extended") or {}).get("signal") or {}
        self._stats_signal_data = signal
        overall = signal.get("all") or {}
        tiles = self.stats_signal_tiles
        tiles["sent"][0].set(self._stats_db(overall.get("avg_sent")))
        tiles["sent"][1].set(self._tr("{n} Rapporte").format(n=self._stats_number(overall.get("n_sent") or 0)))
        tiles["rcvd"][0].set(self._stats_db(overall.get("avg_rcvd")))
        tiles["rcvd"][1].set(self._tr("{n} Rapporte").format(n=self._stats_number(overall.get("n_rcvd") or 0)))
        digital = int(signal.get("digital_qsos") or 0)
        total = int(result.get("count") or 0)
        tiles["count"][0].set(self._stats_number(digital))
        tiles["count"][1].set(
            self._tr("{pct} % aller QSOs").format(pct=self._stats_number(digital / total * 100 if total else 0))
        )
        weakest = signal.get("weakest_rcvd")
        tiles["weakest"][0].set(self._stats_db(weakest["db"]) if weakest else "–")
        tiles["weakest"][1].set(self._stats_record_sub(weakest) if weakest else "")

        per_band = signal.get("per_band") or {}
        choices = [self._tr("Alle Bänder")] + list(per_band)
        if tuple(self.stats_signal_band_combo.cget("values") or ()) != tuple(choices):
            self.stats_signal_band_combo.configure(values=choices)
        if self.stats_signal_band_var.get() not in choices:
            self.stats_signal_band_var.set(choices[0])
        self._render_stats_signal_distribution()

        self._render_stats_table(
            self.stats_signal_per_band,
            ("Band", "QSOs", "Ø gesendet", "Ø empfangen", "Bester empf.", "Schwächster empf."),
            [(band, self._stats_number(values.get("qsos") or 0), self._stats_db(values.get("avg_sent")),
              self._stats_db(values.get("avg_rcvd")), self._stats_db(values.get("max_rcvd")),
              self._stats_db(values.get("min_rcvd")))
             for band, values in per_band.items()],
            anchors=("w", "e", "e", "e", "e", "e"), stretch=0,
        )

        parent = self.stats_signal_other
        self._stats_clear(parent)
        other_sent = signal.get("other_sent") or Counter()
        other_rcvd = signal.get("other_rcvd") or Counter()
        if not other_sent and not other_rcvd:
            self._stats_empty(parent, "Keine Phone-/CW-Rapporte im Zeitraum")
            return
        for label, counter in (("Gesendet", other_sent), ("Empfangen", other_rcvd)):
            parts = " · ".join(f"{report} × {count}" for report, count in counter.most_common(8)) or "–"
            row = tk.Frame(parent, bg=theme.CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=self._tr(label), bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9),
                     width=12, anchor="w").pack(side="left")
            tk.Label(row, text=parts, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI", 9), anchor="w").pack(side="left")

    def _render_stats_signal_distribution(self):
        signal = getattr(self, "_stats_signal_data", None) or {}
        labels = list(signal.get("bins") or [])
        choice = self.stats_signal_band_var.get()
        block = (signal.get("per_band") or {}).get(choice) or signal.get("all") or {}
        for kind, frame in (("sent", self.stats_signal_sent_frame), ("rcvd", self.stats_signal_rcvd_frame)):
            values = list(block.get(kind) or [0] * len(labels))
            rows = [(f"{label} dB", values[i] if i < len(values) else 0) for i, label in enumerate(labels)]
            self._render_stats_bar_rows(frame, rows, sum(values), keep_zero=True)

    def _render_stats_map(self, result: dict):
        view = self._stats_map_view
        if view is None:
            return
        data = (result.get("extended") or {}).get("map") or {}
        view.set_data(list(data.get("points") or []), data.get("home"))

    def _stats_refresh_failed(self, request_generation: int, message: str):
        if request_generation != self._stats_request_generation:
            return
        self._stats_refresh_running = False
        self._stats_queued_request = None
        self._stats_pending_key = None
        self.stats_hint.configure(text="Statistiken konnten nicht aktualisiert werden")
        self._stats_log("Statistik-Refresh fehlgeschlagen: " + message)
