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
* ``_schedule_startup_port_notice`` is called by ``_schedule_startup_tasks``
  right after the autostart timers.  Tk runs due timers in time order, so the
  notice always comes after both autostarts, however long the window build
  took.  ONE non-blocking, dismissible banner in the page header lists every
  busy port, the function, the likely cause and where to change the port.
* Conflicts from a later autostart (profile switch) are MERGED into a banner
  that is still visible, never replace it (the retry must cover all of them).
* A port inside a Windows-reserved range (Hyper-V/WSL2/Docker) is reported
  with reason "reserved": own text, no retry (only another port helps).
* After "Erneut versuchen" the status line says "started" only when every
  retried function really runs again.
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
# Gate status key of each gate port (WavelogGate.status).
_GATE_STATUS_KEYS = {"Wavelog-Verbindung QSY": "qsy", "Wavelog-Verbindung WebSocket": "websocket"}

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
TEXT_RESERVED_SINGLE = (
    "Port {port} ({function}) ist von Windows reserviert (z. B. Hyper-V/WSL) – bitte einen anderen Port wählen."
)
TEXT_RESERVED_MULTI = (
    "Diese Ports sind von Windows reserviert (z. B. Hyper-V/WSL): {items} – bitte andere Ports wählen."
)
TEXT_RESERVED_HINT = (
    "Windows gibt reservierte Ports nicht frei (Liste: netsh int ipv4 show excludedportrange protocol=tcp)."
)
TEXT_ALL_FREE = "Alle Ports sind wieder frei · Funktionen gestartet"
TEXT_NOT_STARTED = "Nicht gestartet: {functions} · Details auf der Seite {pages}"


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

    busy = [conflict for conflict in items if conflict.reason != "reserved"]
    reserved = [conflict for conflict in items if conflict.reason == "reserved"]
    if len(reserved) == 1:
        reserved_text = tr(TEXT_RESERVED_SINGLE).format(port=reserved[0].port, function=tr(reserved[0].function))
    else:
        reserved_text = tr(TEXT_RESERVED_MULTI).format(items=", ".join(describe(conflict) for conflict in reserved))

    sentences = []
    if not busy:
        headline = reserved_text
        sentences.append(tr(TEXT_RESERVED_HINT))
    else:
        if len(busy) == 1:
            headline = tr(TEXT_SINGLE).format(port=busy[0].port, function=tr(busy[0].function))
        else:
            headline = tr(TEXT_MULTI).format(items=", ".join(describe(conflict) for conflict in busy))
        busy_features = list(dict.fromkeys(conflict.feature for conflict in busy))
        programs = (
            "/".join(_FEATURE_PROGRAMS[name] for name in busy_features if name in _FEATURE_PROGRAMS)
            or "WaveLogGate"
        )
        plural = len(busy) > 1
        sentences += [
            tr(TEXT_CAUSE_MULTI if plural else TEXT_CAUSE_SINGLE).format(programs=programs),
            tr(TEXT_EFFECT_MULTI if plural else TEXT_EFFECT_SINGLE),
        ]
        if reserved:
            sentences += [reserved_text, tr(TEXT_RESERVED_HINT)]

    features = list(dict.fromkeys(conflict.feature for conflict in items))
    pages = " / ".join(tr(_FEATURE_PAGES[name][1]) for name in features if name in _FEATURE_PAGES)
    if pages:
        sentences.append(tr(TEXT_WHERE).format(pages=pages))
    if unguarded:
        sentences.append(tr(TEXT_UNGUARDED))
    return headline, " ".join(sentences)


def merge_port_conflicts(shown: Iterable[PortConflict], new: Iterable[PortConflict]) -> list[PortConflict]:
    """Shown conflicts first, then new ones; one entry per (protocol, port), newest wins."""
    merged: dict[tuple[str, int], PortConflict] = {}
    for conflict in (*shown, *new):
        merged[(conflict.protocol, int(conflict.port))] = conflict
    return list(merged.values())


def port_conflict_pages(conflicts: Iterable[PortConflict], language: str = "de") -> str:
    features = list(dict.fromkeys(conflict.feature for conflict in conflicts))
    return " / ".join(
        translate_text(_FEATURE_PAGES[name][1], language) for name in features if name in _FEATURE_PAGES
    )


class PortConflictNoticeFeatureMixin:
    """Collect busy ports of autostarted listeners and show them once."""

    def _init_port_conflict_feature(self) -> None:
        self.port_conflicts = PortConflictCollector()
        self.port_conflict_banner = None
        self.port_conflict_shown: tuple[PortConflict, ...] = ()
        self._port_notice_texts = ("", "")
        self._port_notice_expanded = True
        self._port_notice_user_expanded = False
        self._port_notice_layout = (True, False)
        self._port_notice_relayout = False
        # No timer here: the startup notice is scheduled by
        # _schedule_startup_tasks after the autostart timers (a timer started
        # before the window build could fire between the two autostarts).
        self._port_notice_job = None

    def _schedule_startup_port_notice(self) -> None:
        """Startup notice timer; call it AFTER scheduling both autostarts."""
        if self._port_notice_job is not None and self._port_notice_job != "retry":
            try:
                self.after_cancel(self._port_notice_job)
            except Exception:
                pass
        self._port_notice_job = self.after(STARTUP_PORT_NOTICE_DELAY_MS, self._show_port_conflict_notice)

    def _report_autostart_port_conflicts(self, conflicts: Iterable[PortConflict]) -> None:
        """Called by autostart paths only (never by buttons): queue busy ports."""
        conflicts = tuple(conflicts)
        if not conflicts:
            return
        self.port_conflicts.add(conflicts)
        if self._port_notice_job is not None:
            return  # the pending notice (startup timer or retry) will include them
        self._port_notice_job = self.after(LATER_PORT_NOTICE_DELAY_MS, self._show_port_conflict_notice)

    def _port_notice_unguarded(self) -> bool:
        try:
            from feature_app_instance import instance_guard_unavailable
            return bool(instance_guard_unavailable())
        except Exception:
            return False

    def _port_conflict_active(self, conflict: PortConflict) -> bool:
        """True when the feature now really listens on the conflict's port."""
        try:
            if conflict.feature == "udp":
                return bool(self.udp_log_receiver.running)
            if conflict.feature == "gate":
                if not self.wavelog_gate.running:
                    return False
                key = _GATE_STATUS_KEYS.get(conflict.function)
                if key is None:
                    return True
                status = str(self.wavelog_gate.status.get(key, ""))
                return status.startswith("aktiv") and status.endswith(f":{conflict.port}")
        except Exception:
            return False
        return False

    def _show_port_conflict_notice(self) -> None:
        self._port_notice_job = None
        if self.closing:
            return
        new = self.port_conflicts.take()
        if not new:
            return
        # A banner that is still visible keeps its conflicts (profile switch,
        # a late second autostart): merge, never replace, or "Erneut
        # versuchen" would forget the earlier ports.  Ports that run again in
        # the meantime are dropped.
        shown = [
            conflict for conflict in (self.port_conflict_shown if self.port_conflict_banner is not None else ())
            if not self._port_conflict_active(conflict)
        ]
        conflicts = merge_port_conflicts(shown, new)
        unguarded = self._port_notice_unguarded()
        headline, details = port_conflict_notice_text(conflicts, getattr(self, "language", "de"), unguarded=unguarded)
        write_startup_log(
            "Hinweis angezeigt – lokale Ports belegt: "
            + ", ".join(
                f"{c.port}/{c.protocol} ({c.function}{', von Windows reserviert' if c.reason == 'reserved' else ''})"
                for c in conflicts
            )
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
        shown ("Details" expands it, "Weniger" collapses it again): the full
        text would push the QSO form's save button out of a 900x580 window.
        """
        self._remove_port_conflict_banner()
        host = getattr(self, "shell_header", None)
        if host is None:
            return
        auto = self._port_notice_auto_expanded()
        if expanded is None:
            expanded = auto
        # "Details" in a small window: the user expanded it on purpose and
        # gets "Weniger" to collapse it again (the expanded banner can push
        # "QSO speichern" out of a 900x580 window).
        show_less = bool(expanded) and not auto
        self._port_notice_user_expanded = show_less
        self._port_notice_texts = (headline, details)
        self._port_notice_expanded = expanded
        self._port_notice_layout = (expanded, show_less)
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
            actions = []
            if any(conflict.reason != "reserved" for conflict in self.port_conflict_shown):
                actions.append(("Erneut versuchen", self._retry_port_conflicts))
            if show_less:
                actions.append(("Weniger", lambda: self._render_port_conflict_notice(headline, details)))
            actions.append(("Ausblenden", self._dismiss_port_conflict_notice))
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

    def _port_notice_wanted_layout(self) -> tuple[bool, bool]:
        """(expanded, offers "Weniger") for the current window height."""
        auto = self._port_notice_auto_expanded()
        expanded = auto or self._port_notice_user_expanded
        return expanded, expanded and not auto

    def _port_notice_window_resized(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if self.port_conflict_banner is None:
            return
        if self._port_notice_wanted_layout() != self._port_notice_layout and not self._port_notice_relayout:
            self._port_notice_relayout = True
            self.after_idle(self._port_notice_apply_layout)

    def _port_notice_apply_layout(self) -> None:
        self._port_notice_relayout = False
        if self.port_conflict_banner is None or self.closing:
            return
        expanded, _show_less = self._port_notice_wanted_layout()
        if (expanded, _show_less) != self._port_notice_layout:
            # A user-expanded banner stays expanded; in a tall window it
            # simply loses "Weniger" (and collapses again when made small).
            self._render_port_conflict_notice(*self._port_notice_texts, expanded=True if expanded else None)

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
        retried = [conflict for conflict in self.port_conflict_shown if conflict.reason != "reserved"]
        features = list(dict.fromkeys(conflict.feature for conflict in retried))
        # Reserved ports of a feature that is not restarted stay in the notice.
        kept = [conflict for conflict in self.port_conflict_shown
                if conflict.reason == "reserved" and conflict.feature not in features]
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
        self.port_conflicts.add(kept)
        if len(self.port_conflicts):
            self._show_port_conflict_notice()
            return
        # Only claim success for what really runs: a start can also fail with
        # another error, or autostart was switched off in the meantime.
        not_started = [conflict for conflict in retried if not self._port_conflict_active(conflict)]
        if not not_started:
            self.status_var.set(self._tr(TEXT_ALL_FREE))
            return
        language = getattr(self, "language", "de")
        functions = ", ".join(dict.fromkeys(translate_text(c.function, language) for c in not_started))
        text = translate_text(TEXT_NOT_STARTED, language).format(
            functions=functions, pages=port_conflict_pages(not_started, language),
        )
        write_startup_log("Erneut versuchen: nicht gestartet – " + ", ".join(
            f"{c.port}/{c.protocol} ({c.function})" for c in not_started))
        self.status_var.set(text)
