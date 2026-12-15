"""One visible notice for local ports that were busy when features autostarted.

UDP logging and the built-in WaveLogGate replacement open local ports on
their own at app start (and again after a profile switch).  Their autostart
paths show no dialog, so a busy port used to leave only a startup.log line
and a status-bar text that the next message overwrote.  Typical cause: a
second logger (older version still open) or JTAlert/GridTracker/WaveLogGate.

Design:

* The listeners detect "busy" with ``local_ports.is_address_in_use`` and attach
  ``busy_ports`` (``PortConflict``) to their start error.
* Autostart paths hand those to ``_report_autostart_port_conflicts``; a
  thread-safe collector de-duplicates them per (protocol, port).
* ~3 s after start (window up, both autostarts done) ONE non-blocking,
  dismissible banner in the page header lists every busy port, the function,
  the likely cause and where to change the port.  Conflicts from a later
  autostart (profile switch) get their own banner shortly after.
* Manual starts (buttons) keep their per-feature error dialogs and are never
  routed here, so nothing is reported twice.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
from typing import Iterable

from app_common import write_startup_log
from local_ports import PortConflict
from ui_preferences import translate_text
from ui_theme import theme

STARTUP_PORT_NOTICE_DELAY_MS = 3000
LATER_PORT_NOTICE_DELAY_MS = 600
# Window height below which the banner starts collapsed to its headline.
PORT_NOTICE_COMPACT_BELOW = 700

# Page (German nav title) where each feature's port is configured.
_FEATURE_PAGES = {"udp": ("udp_log", "UDP Logging"), "gate": ("cat", "CAT Setup")}
# Programs that typically hold the default ports of a feature.
_FEATURE_PROGRAMS = {"udp": "JTAlert/GridTracker", "gate": "WaveLogGate"}

TEXT_SINGLE = "Port {port} ({function}) ist bereits belegt."
TEXT_MULTI = "Diese lokalen Ports sind bereits belegt: {items}."
TEXT_CAUSE_SINGLE = "Läuft schon ein anderer Logger oder ein Programm wie {programs} auf diesem Port?"
TEXT_CAUSE_MULTI = "Läuft schon ein anderer Logger oder ein Programm wie {programs} auf diesen Ports?"
TEXT_EFFECT_SINGLE = (
    "Die Funktion ist deaktiviert, bis der Port frei ist oder in den Einstellungen ein anderer Port gewählt wird."
)
TEXT_EFFECT_MULTI = (
    "Diese Funktionen sind deaktiviert, bis die Ports frei sind oder in den Einstellungen andere Ports gewählt werden."
)
TEXT_WHERE = "Port ändern auf der Seite {pages}."
TEXT_UNGUARDED = (
    "Der Schutz gegen einen zweiten gleichzeitig laufenden Logger war beim Start nicht verfügbar. "
    "Bitte prüfen, ob der Logger zweimal geöffnet ist."
)
TEXT_ALL_FREE = "Alle Ports sind wieder frei · Funktionen gestartet"


class PortConflictCollector:
    """Thread-safe, de-duplicated list of busy ports (insertion order)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[tuple[str, int], PortConflict] = {}

    def add(self, conflicts: Iterable[PortConflict]) -> int:
        with self._lock:
            for conflict in conflicts:
                self._items.setdefault((conflict.protocol, int(conflict.port)), conflict)
            return len(self._items)

    def take(self) -> list[PortConflict]:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
            return items

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def port_conflict_notice_text(
    conflicts: Iterable[PortConflict], language: str = "de", *, unguarded: bool = False,
) -> tuple[str, str]:
    """(headline, explanation) of the notice, already translated."""
    items = list(conflicts)
    if not items:
        return "", ""

    def tr(text: str) -> str:
        return translate_text(text, language)

    def describe(conflict: PortConflict) -> str:
        return f"{conflict.port} ({tr(conflict.function)})"

    if len(items) == 1:
        conflict = items[0]
        headline = tr(TEXT_SINGLE).format(port=conflict.port, function=tr(conflict.function))
    else:
        headline = tr(TEXT_MULTI).format(items=", ".join(describe(conflict) for conflict in items))

    features = list(dict.fromkeys(conflict.feature for conflict in items))
    programs = "/".join(_FEATURE_PROGRAMS[name] for name in features if name in _FEATURE_PROGRAMS) or "WaveLogGate"
    pages = " / ".join(tr(_FEATURE_PAGES[name][1]) for name in features if name in _FEATURE_PAGES)
    plural = len(items) > 1
    sentences = [
        tr(TEXT_CAUSE_MULTI if plural else TEXT_CAUSE_SINGLE).format(programs=programs),
        tr(TEXT_EFFECT_MULTI if plural else TEXT_EFFECT_SINGLE),
    ]
    if pages:
        sentences.append(tr(TEXT_WHERE).format(pages=pages))
    if unguarded:
        sentences.append(tr(TEXT_UNGUARDED))
    return headline, " ".join(sentences)


class PortConflictNoticeFeatureMixin:
    """Collect busy ports of autostarted listeners and show them once."""

    def _init_port_conflict_feature(self) -> None:
        self.port_conflicts = PortConflictCollector()
        self.port_conflict_banner = None
        self.port_conflict_shown: tuple[PortConflict, ...] = ()
        self._port_notice_texts = ("", "")
        self._port_notice_expanded = True
        self._port_notice_user_expanded = False
        self._port_notice_relayout = False
        self._port_notice_startup_pending = True
        self._port_notice_job = self.after(STARTUP_PORT_NOTICE_DELAY_MS, self._show_port_conflict_notice)

    def _report_autostart_port_conflicts(self, conflicts: Iterable[PortConflict]) -> None:
        """Called by autostart paths only (never by buttons): queue busy ports."""
        conflicts = tuple(conflicts)
        if not conflicts:
            return
        self.port_conflicts.add(conflicts)
        if self._port_notice_startup_pending or self._port_notice_job is not None:
            return  # the pending notice will include them
        self._port_notice_job = self.after(LATER_PORT_NOTICE_DELAY_MS, self._show_port_conflict_notice)

    def _port_notice_unguarded(self) -> bool:
        try:
            from feature_app_instance import instance_guard_unavailable
            return bool(instance_guard_unavailable())
        except Exception:
            return False

    def _show_port_conflict_notice(self) -> None:
        self._port_notice_job = None
        self._port_notice_startup_pending = False
        if self.closing:
            return
        conflicts = self.port_conflicts.take()
        if not conflicts:
            return
        unguarded = self._port_notice_unguarded()
        headline, details = port_conflict_notice_text(conflicts, getattr(self, "language", "de"), unguarded=unguarded)
        write_startup_log(
            "Hinweis angezeigt – lokale Ports belegt: "
            + ", ".join(f"{c.port}/{c.protocol} ({c.function})" for c in conflicts)
            + (" · Einzelinstanz-Schutz nicht verfügbar" if unguarded else "")
        )
        self.port_conflict_shown = tuple(conflicts)
        try:
            self.status_var.set(headline)
        except Exception:
            pass
        self._render_port_conflict_notice(headline, details)

    # -- banner ----------------------------------------------------------------
    def _render_port_conflict_notice(self, headline: str, details: str, *, expanded: bool | None = None) -> None:
        """Dismissible banner in header row 1 (all pages, never modal).

        Below PORT_NOTICE_COMPACT_BELOW px window height only the headline is
        shown ("Details" expands it): the full text would push the QSO form's
        save button out of a 900x580 window.
        """
        self._remove_port_conflict_banner()
        host = getattr(self, "shell_header", None)
        if host is None:
            return
        self._port_notice_user_expanded = bool(expanded)
        if expanded is None:
            expanded = self._port_notice_auto_expanded()
        self._port_notice_texts = (headline, details)
        self._port_notice_expanded = expanded
        if not getattr(self, "_port_notice_resize_bound", False):
            # One persistent handler (tkinter's unbind would drop other
            # handlers of the sequence); it does nothing without a banner.
            self.bind("<Configure>", self._port_notice_window_resized, add="+")
            self._port_notice_resize_bound = True
        background = theme.WARN_BADGE_BG
        banner = tk.Frame(host, bg=background, highlightbackground=theme.WARN, highlightthickness=1)
        banner.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8 if expanded else 4, 0))
        banner.columnconfigure(1, weight=1)
        tk.Label(
            banner, text="⚠", bg=background, fg=theme.WARN, font=("Segoe UI Semibold", 12),
        ).grid(row=0, column=0, rowspan=2, sticky="n", padx=(8, 4), pady=(3, 3))
        title = tk.Label(
            banner, text=headline, bg=background, fg=theme.TEXT, font=("Segoe UI Semibold", 9),
            justify="left", anchor="w", wraplength=480,
        )
        title.grid(row=0, column=1, sticky="ew", pady=(5, 0 if expanded else 5))
        labels = [title]
        if expanded:
            body = tk.Label(
                banner, text=details, bg=background, fg=theme.TEXT, font=("Segoe UI", 9),
                justify="left", anchor="w", wraplength=480,
            )
            body.grid(row=1, column=1, sticky="ew", pady=(2, 6))
            labels.append(body)
        buttons = tk.Frame(banner, bg=background)
        buttons.grid(row=0, column=2, rowspan=2, sticky="e", padx=(8, 8), pady=4)
        if expanded:
            actions = (("Erneut versuchen", self._retry_port_conflicts),
                       ("Ausblenden", self._dismiss_port_conflict_notice))
        else:
            actions = (("Details", lambda: self._render_port_conflict_notice(headline, details, expanded=True)),
                       ("Ausblenden", self._dismiss_port_conflict_notice))
        for index, (text, command) in enumerate(actions):
            button = ttk.Button(buttons, text=self._tr(text), style="Secondary.TButton", command=command)
            if expanded:
                button.pack(fill="x", pady=(4 if index else 0, 0))
            else:
                button.pack(side="left", padx=(6 if index else 0, 0))

        def rewrap(_event=None):
            try:
                width = banner.winfo_width() - buttons.winfo_reqwidth() - 50
            except tk.TclError:
                return
            if width > 120:
                for label in labels:
                    label.configure(wraplength=width)

        banner.bind("<Configure>", rewrap, add="+")
        self.port_conflict_banner = banner

    def _port_notice_auto_expanded(self) -> bool:
        try:
            return self.winfo_height() >= PORT_NOTICE_COMPACT_BELOW
        except tk.TclError:
            return True

    def _port_notice_window_resized(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if self.port_conflict_banner is None or self._port_notice_user_expanded:
            return
        if self._port_notice_auto_expanded() != self._port_notice_expanded and not self._port_notice_relayout:
            self._port_notice_relayout = True
            self.after_idle(self._port_notice_apply_layout)

    def _port_notice_apply_layout(self) -> None:
        self._port_notice_relayout = False
        if self.port_conflict_banner is None or self._port_notice_user_expanded or self.closing:
            return
        if self._port_notice_auto_expanded() != self._port_notice_expanded:
            self._render_port_conflict_notice(*self._port_notice_texts)

    def _remove_port_conflict_banner(self) -> None:
        banner, self.port_conflict_banner = self.port_conflict_banner, None
        if banner is not None:
            try:
                banner.destroy()
            except tk.TclError:
                pass

    def _dismiss_port_conflict_notice(self) -> None:
        self._remove_port_conflict_banner()
        self.port_conflict_shown = ()

    def _retry_port_conflicts(self) -> None:
        """Run the autostart of every affected feature again (user closed the other program)."""
        features = list(dict.fromkeys(conflict.feature for conflict in self.port_conflict_shown))
        self._remove_port_conflict_banner()
        self.port_conflict_shown = ()
        if self._port_notice_job is not None:
            try:
                self.after_cancel(self._port_notice_job)
            except Exception:
                pass
        # Keep reports of the retried starts in the collector; shown below.
        self._port_notice_job = "retry"
        try:
            if "udp" in features:
                self._autostart_udp_log()
            if "gate" in features:
                self._stop_wavelog_gate_runtime()
                self._autostart_wavelog_gate()
        finally:
            self._port_notice_job = None
        if len(self.port_conflicts):
            self._show_port_conflict_notice()
        else:
            self.status_var.set(self._tr(TEXT_ALL_FREE))
