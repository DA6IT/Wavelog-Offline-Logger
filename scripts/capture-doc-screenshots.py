#!/usr/bin/env python3
"""Capture a complete documentation screenshot set from isolated demo data.

The real user profile, ADI files, API tokens, radios, sockets, and network are
never touched.  The script is intended to run from an interactive Windows
desktop because the Windows screen capture needs access to the visible Tk
window.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="QSODesk documentation screenshots")
    parser.add_argument("--output", type=Path, required=True, help="Target directory for PNG files")
    parser.add_argument("--warn-clipped", action="store_true", help="Report clipped buttons instead of stopping")
    parser.add_argument("--keep-demo-data", action="store_true", help="Keep and print the isolated demo directory")
    return parser.parse_args()


def set_isolated_environment(root: Path) -> None:
    for name, child in (
        ("LOCALAPPDATA", "LocalAppData"),
        ("APPDATA", "AppData"),
        ("USERPROFILE", "UserProfile"),
        ("HOME", "UserProfile"),
    ):
        path = root / child
        path.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(path)


# Invented stations (suffix DEMO) with their locator and country.
DEMO_STATIONS = (
    ("JA1DEMO", "PM95VQ", "Japan"), ("K1DEMO", "FN42HN", "United States"), ("VK3DEMO", "QF22LE", "Australia"),
    ("EA5DEMO", "IM99SL", "Spain"), ("SM0DEMO", "JO89XH", "Sweden"), ("G4DEMO", "IO91WM", "England"),
    ("PY2DEMO", "GG66QL", "Brazil"), ("ZS6DEMO", "KG33XU", "South Africa"), ("OH2DEMO", "KP20LE", "Finland"),
    ("I2DEMO", "JN45OL", "Italy"), ("LA1DEMO", "JO59JV", "Norway"), ("EI3DEMO", "IO63TI", "Ireland"),
    ("9A1DEMO", "JN75XT", "Croatia"), ("YO3DEMO", "KN34BK", "Romania"), ("SV1DEMO", "KM17UX", "Greece"),
    ("4X1DEMO", "KM72JB", "Israel"), ("A61DEMO", "LL75QG", "United Arab Emirates"), ("HS0DEMO", "OK03GR", "Thailand"),
    ("W6DEMO", "DM04SB", "United States"), ("VE3DEMO", "FN03GP", "Canada"), ("LU5DEMO", "GF05TJ", "Argentina"),
    ("ZL2DEMO", "RE78JR", "New Zealand"), ("OK1DEMO", "JO70FB", "Czech Republic"), ("F5DEMO", "JN18EU", "France"),
)
DEMO_SLOTS = (("20m", "FT8", "14.074"), ("15m", "SSB", "21.285"), ("40m", "CW", "7.025"), ("10m", "FT8", "28.074"), ("17m", "FT4", "18.104"))


def draw_demo_card(target: Path, call: str, country: str, qso: dict, variant: int) -> None:
    """A drawn eQSL card, so no real card of another operator is published."""
    from PIL import Image, ImageDraw, ImageFont

    def font(size: int):
        for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default(size)

    skies = (((22, 58, 112), (247, 160, 92)), ((13, 86, 125), (168, 222, 226)), ((64, 28, 92), (240, 130, 140)),
             ((10, 62, 58), (190, 226, 160)), ((20, 26, 58), (92, 128, 196)))
    top, bottom = skies[variant % len(skies)]
    width, height = 840, 540
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        share = y / height
        draw.line((0, y, width, y), fill=tuple(int(a + (b - a) * share) for a, b in zip(top, bottom)))
    sun = 270 + (variant * 47) % 150
    draw.ellipse((sun, 190, sun + 120, 310), fill=(255, 236, 178))
    for level, shade in ((330, 0.55), (365, 0.38)):
        points = [(0, height)]
        for x in range(0, width + 60, 60):
            points.append((x, level + ((x // 60 * 53 + variant * 31 + level) % 70) - 35))
        draw.polygon([*points, (width, height)], fill=tuple(int(c * shade) for c in top))
    mast = 90 + (variant * 71) % 120
    draw.line((mast, 380, mast, 190), fill=(235, 235, 235), width=5)
    for offset, half in ((190, 62), (214, 50), (238, 40)):
        draw.line((mast - half, offset, mast + half, offset), fill=(235, 235, 235), width=4)
    draw.text((width - 40, 36), call, font=font(76), fill="white", anchor="ra", stroke_width=3, stroke_fill=(20, 30, 50))
    draw.text((width - 42, 128), country, font=font(26), fill="white", anchor="ra", stroke_width=2, stroke_fill=(20, 30, 50))
    draw.rounded_rectangle((30, 418, width - 30, 516), 14, fill=(250, 250, 246))
    cells = (("To Radio", "DA6IT"), ("Date", qso["qso_date"]), ("UTC", f"{qso['time_on'][:2]}:{qso['time_on'][2:4]}"),
             ("Band", qso["band"]), ("Mode", qso["mode"]), ("RST", qso["rst_sent"]))
    for x, (label, value) in zip((52, 190, 376, 480, 584, 706), cells):
        draw.text((x, 430), label, font=font(16), fill=(110, 116, 128))
        draw.text((x, 458), str(value), font=font(20), fill=(24, 32, 48))
    draw.text((52, 490), "TNX QSO · 73 · documentation demo", font=font(14), fill=(110, 116, 128))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target)


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root))

    demo_root = Path(tempfile.mkdtemp(prefix="wavelog-doc-demo-"))
    set_isolated_environment(demo_root)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    # Keep Tk coordinates and ImageGrab pixels aligned on scaled Windows
    # desktops. Failure is harmless on older Windows versions.
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    # Imports intentionally happen after the isolated environment is active.
    import tkinter as tk
    from tkinter import messagebox, ttk

    # Screenshot-Demo muss unbeaufsichtigt durchlaufen.
    messagebox.showinfo = lambda *args, **kwargs: None
    from app import LoggerApp
    from dialogs import SyncProgressDialog
    from feature_cabrillo import CabrilloDialog
    from cat_control import DEFAULT_FLRIG_ENDPOINT, FLRIG_MODEL_ID
    from dx_cluster import DxSpot
    from logger_core import app_data_dir, qso_hash
    from ui_theme import theme
    from xota import ReferenceCandidate

    # The packaged app is not DPI aware: Windows lays it out at 96 dpi and
    # enlarges the finished window. This script is DPI aware for exact pixels,
    # so it has to use the same 96 dpi layout, or a scaled desktop shows
    # clipped fields that no user ever sees.
    original_tk_init = tk.Tk.__init__

    def tk_init_96_dpi(self, *tk_args, **tk_kwargs):
        original_tk_init(self, *tk_args, **tk_kwargs)
        self.tk.call("tk", "scaling", 96 / 72)

    tk.Tk.__init__ = tk_init_96_dpi

    # Scheduled callbacks that would contact the network or bind a socket are
    # replaced before LoggerApp is instantiated.  CAT is never started either.
    LoggerApp._schedule_startup_tasks = lambda self: self.after(0, self._present_main_window)
    LoggerApp._start_update_check = lambda self: None
    LoggerApp._start_wavelog_monitor = lambda self: None
    LoggerApp._autostart_udp_log = lambda self: None
    LoggerApp._load_cat_runtime_info = lambda self: None
    LoggerApp._load_rotor_runtime_info = lambda self: None
    LoggerApp._start_eqsl_member_refresh = lambda self, *args, **kwargs: None
    # The one-time release dialog is tested separately.  During the responsive
    # page sweep it would otherwise open on its timer and its buttons would be
    # mistaken for clipped controls belonging to the current main page.
    LoggerApp._show_whats_new_if_needed = lambda self: None
    LoggerApp._show_startup_notices = lambda self: None
    LoggerApp._reset_wavelog_monitor = lambda self, *args, **kwargs: None
    LoggerApp._schedule_qsl_background_sync = lambda self, *args, **kwargs: None
    # eQSL cards come from drawn demo files; envelopes stay closed.
    LoggerApp._card_request = lambda self, *args, **kwargs: None
    LoggerApp._card_ready_to_load = lambda self: True

    created: list[Path] = []
    card_ids: list[str] = []
    root: LoggerApp | None = None

    class Rect(ctypes.Structure):
        _fields_ = (
            ("left", ctypes.c_long), ("top", ctypes.c_long),
            ("right", ctypes.c_long), ("bottom", ctypes.c_long),
        )

    def windows_work_area() -> tuple[int, int, int, int]:
        """Return the desktop work area, explicitly excluding the taskbar."""
        if os.name != "nt":
            return (0, 0, 10000, 10000)
        rect = Rect()
        if not ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            raise ctypes.WinError()
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

    work_left, work_top, work_right, work_bottom = windows_work_area()

    def fit_window(widget: tk.Misc, width: int, height: int, x: int = 20, y: int = 8) -> None:
        """Place a window completely inside the taskbar-free work area."""
        x = max(work_left, min(int(x), work_right - 200))
        y = max(work_top, min(int(y), work_bottom - 150))
        # Tk geometry describes the client area. Windows adds the resize
        # border and title bar outside it (8 px per side and about 31 px at
        # the active DPI on a normal Windows 11 setup). Keep a deliberately
        # larger reserve so the complete top-level HWND remains inside the
        # taskbar-free work area at other DPI settings as well.
        decoration_width = 32
        decoration_height = 64
        safe_width = min(int(width), work_right - x - decoration_width)
        safe_height = min(int(height), work_bottom - y - decoration_height)
        if safe_width < 800 or safe_height < 540:
            raise RuntimeError(
                f"Desktop work area is too small for documentation capture: "
                f"{work_right - work_left}x{work_bottom - work_top}"
            )
        widget.geometry(f"{safe_width}x{safe_height}+{x}+{y}")

    def settle(widget: tk.Misc, delay: float = 0.22) -> None:
        # A real main loop: worker threads of the app hand their results over
        # with after(), which fails while Tk is only polled with update().
        widget.update_idletasks()
        widget.after(max(1, int(delay * 1000)), widget.quit)
        widget.mainloop()
        widget.update()

    def wait_for(widget: tk.Misc, ready, what: str, seconds: float = 15.0) -> None:
        end = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > end:
                raise RuntimeError(f"Timeout: {what}")
            settle(widget, 0.05)

    def cancel_all_after(widget: tk.Misc) -> None:
        """Cancel pending Tk timers before destroying a documentation window."""
        try:
            jobs = widget.tk.call("after", "info")
        except tk.TclError:
            return
        for job in jobs:
            try:
                widget.after_cancel(job)
            except tk.TclError:
                pass

    def capture(widget: tk.Misc, filename: str) -> None:
        # Windows needs a moment to finish painting after a page change.
        settle(widget, 0.7)
        if hasattr(widget, "_localize_widget_tree"):
            widget._localize_widget_tree(widget)  # texts set since the last periodic translation
        settle(widget, 0.2)
        x = widget.winfo_rootx()
        y = widget.winfo_rooty()
        width = widget.winfo_width()
        height = widget.winfo_height()
        if width < 10 or height < 10:
            raise RuntimeError(f"Widget for {filename} has no usable size: {width}x{height}")
        if x < work_left or y < work_top or x + width > work_right or y + height > work_bottom:
            raise RuntimeError(
                f"Screenshot {filename} would include non-work-area pixels "
                f"(window={x},{y},{width}x{height}; work area="
                f"{work_left},{work_top},{work_right},{work_bottom})."
            )
        target = output / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":  # only for checks of this script; the documentation uses Windows
            from PIL import ImageGrab
            ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"]).save(target)
            created.append(target)
            return
        # Copy exactly the Tk client rectangle. fit_window() keeps that
        # rectangle inside the taskbar-free work area and the documentation
        # window is topmost, so no desktop, taskbar, title bar or surrounding
        # pixels can enter the image. Avoid PrintWindow here: it sends a
        # synchronous paint request to Tk while this thread waits for the
        # helper and can therefore crash the Tcl/Tk process on Windows.
        capture_command = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$left = [int]$env:WAVELOG_CAPTURE_LEFT
$top = [int]$env:WAVELOG_CAPTURE_TOP
$width = [int]$env:WAVELOG_CAPTURE_WIDTH
$height = [int]$env:WAVELOG_CAPTURE_HEIGHT
$target = [string]$env:WAVELOG_CAPTURE_TARGET
$bitmap = New-Object System.Drawing.Bitmap($width, $height)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
try {
    $graphics.CopyFromScreen($left, $top, 0, 0, $bitmap.Size)
    $bitmap.Save($target, [System.Drawing.Imaging.ImageFormat]::Png)
} finally {
    $graphics.Dispose()
    $bitmap.Dispose()
}
"""
        capture_environment = os.environ.copy()
        capture_environment.update({
            "WAVELOG_CAPTURE_LEFT": str(x),
            "WAVELOG_CAPTURE_TOP": str(y),
            "WAVELOG_CAPTURE_WIDTH": str(width),
            "WAVELOG_CAPTURE_HEIGHT": str(height),
            "WAVELOG_CAPTURE_TARGET": str(target),
        })
        completed = subprocess.run(
            [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-Command", capture_command,
            ],
            check=False,
            capture_output=True,
            text=True,
            env=capture_environment,
        )
        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout or "Windows screen capture failed").strip()
            raise RuntimeError(f"Screenshot {filename} fehlgeschlagen: {message}")
        created.append(target)

    def notebook_below(widget: tk.Misc) -> ttk.Notebook | None:
        if isinstance(widget, ttk.Notebook):
            return widget
        for child in widget.winfo_children():
            found = notebook_below(child)
            if found is not None:
                return found
        return None

    def assert_actions_visible(window: LoggerApp, context: str) -> None:
        """Fail the release if a visible action is clipped by the app window."""
        settle(window, 0.03)
        left = window.winfo_rootx() - 2
        top = window.winfo_rooty() - 2
        right = left + window.winfo_width() + 4
        bottom = top + window.winfo_height() + 4
        clipped: list[str] = []

        def visit(widget: tk.Misc) -> None:
            for child in widget.winfo_children():
                # Toplevel dialogs are separate windows and must not be
                # evaluated as controls belonging to the main page.
                if isinstance(child, tk.Toplevel):
                    continue

                # Main pages are stacked with tkraise(). Hidden pages therefore
                # remain technically "mapped" even though they are covered by
                # the active page. Only inspect the page that is actually shown.
                if (
                    widget is window.page_container
                    and child is not window.pages.get(window.current_page)
                ):
                    continue

                visit(child)
                if not isinstance(child, (ttk.Button, tk.Button)) or not child.winfo_ismapped():
                    continue
                x = child.winfo_rootx()
                y = child.winfo_rooty()
                x2 = x + child.winfo_width()
                y2 = y + child.winfo_height()
                clip_left, clip_top, clip_right, clip_bottom = left, top, right, bottom
                ancestor = child.master
                while ancestor is not None and ancestor is not window:
                    if ancestor.winfo_ismapped():
                        ax = ancestor.winfo_rootx()
                        ay = ancestor.winfo_rooty()
                        clip_left = max(clip_left, ax)
                        clip_top = max(clip_top, ay)
                        clip_right = min(clip_right, ax + ancestor.winfo_width())
                        clip_bottom = min(clip_bottom, ay + ancestor.winfo_height())
                    ancestor = getattr(ancestor, "master", None)
                if x < clip_left or y < clip_top or x2 > clip_right or y2 > clip_bottom:
                    try:
                        label = str(child.cget("text"))
                    except tk.TclError:
                        label = child.winfo_name()
                    clipped.append(f"{label} [{x},{y},{x2},{y2}]")

        visit(window)
        if clipped:
            message = f"Responsive UI check failed ({context}): " + "; ".join(clipped)
            if not args.warn_clipped:
                raise RuntimeError(message)
            print("WARNING: " + message)

    def validate_responsive_pages(window: LoggerApp) -> None:
        """Exercise every main page at representative supported sizes."""
        page_names = ("log", "fast_log", "contest", "xota", "qsos", "qsl", "qsl_album", "stats", "cat", "dx_cluster", "udp_log", "interfaces", "settings")
        for width, height in ((900, 580), (1100, 680), (1355, 790), (1420, 820)):
            fit_window(window, width, height, 20, 8)
            settle(window, 0.04)
            for page_name in page_names:
                window._show_page(page_name)
                if page_name != "cat":
                    assert_actions_visible(window, f"{page_name} at {width}x{height}")
            for page_name in ("settings", "interfaces"):
                window._show_page(page_name)
                settings_notebook = notebook_below(window.pages[page_name])
                if settings_notebook is None:
                    raise RuntimeError(f"Notebook of {page_name} was not found during responsive UI check")
                for tab_index in range(len(settings_notebook.tabs())):
                    settings_notebook.select(tab_index)
                    assert_actions_visible(window, f"{page_name} tab {tab_index} at {width}x{height}")

    def find_widget_by_text(parent: tk.Misc, expected: str) -> tk.Misc | None:
        try:
            children = parent.winfo_children()
        except tk.TclError:
            return None
        for child in children:
            try:
                if str(child.cget("text")) == expected:
                    return child
            except (KeyError, tk.TclError):
                pass
            found = find_widget_by_text(child, expected)
            if found is not None:
                return found
        return None

    def prepare_qsl_demo(window: LoggerApp) -> None:
        # Populate the QSL page with local-only documentation data.
        window._show_page("qsl")

        english = window.language == "en"
        window.qsl_local_status_var.set(
            "6 local QSOs · 4 known recipients · 2 recommendations"
            if english
            else "6 lokale QSOs · 4 bekannte Empfänger · 2 Empfehlungen"
        )
        window.qsl_sync_status_var.set(
            "Documentation demo · no server connection used"
            if english
            else "Dokumentations-Demo · keine Serververbindung verwendet"
        )
        window.qsl_sync_status_label.configure(fg=theme.OK)
        window.qsl_server_status_var.set(
            "DA6IT.de QSL Card Manager · demo status · mail sending remains manual"
            if english
            else "DA6IT.de QSL Card Manager · Demo-Status · E-Mail-Versand bleibt manuell"
        )
        window.qsl_server_status_label.configure(fg=theme.OK)

        window.qsl_template_profile_var.set(
            "DA6IT Portable · profile 1"
            if english
            else "DA6IT Portable · Profil 1"
        )
        motifs = (
            "DA6IT.de · Portable Blue",
            "DA6IT.de · Classic White",
        ) if english else (
            "DA6IT.de · Portable Blau",
            "DA6IT.de · Klassisch Weiß",
        )
        window.qsl_template_combo.configure(values=motifs)
        window.qsl_template_var.set(motifs[0])
        window.qsl_template_detail_var.set(
            "Active motif for the selected station profile · preview available before sending"
            if english
            else "Aktives Motiv für das gewählte Stationsprofil · Vorschau vor dem Versand möglich"
        )

        window.qsl_eqsl_status_var.set(
            "eQSL cache: 187,432 calls · local documentation demo"
            if english
            else "eQSL-Cache: 187.432 Calls · lokale Dokumentations-Demo"
        )
        window.qsl_recommendation_summary_var.set(
            "2 recommendations · email available via QRZ.com · sending is never automatic"
            if english
            else "2 Empfehlungen · E-Mail über QRZ.com vorhanden · Versand erfolgt nie automatisch"
        )

        tree = window.qsl_recommendation_tree
        tree.delete(*tree.get_children())
        demo_rows = (
            ("DL1ABC", "12.09.2026", "20m", "USB"),
            ("F5RRS", "12.09.2026", "15m", "USB"),
            ("OK1DIX", "12.09.2026", "40m", "CW"),
            ("HB9JCL", "12.09.2026", "17m", "FT8"),
        )
        window.qsl_recommendation_by_id = {}
        for index, values in enumerate(demo_rows, 1):
            iid = f"doc-qsl-{index}"
            tree.insert("", "end", iid=iid, values=values)
            window.qsl_recommendation_by_id[iid] = {
                "call": values[0],
                "qso_date": values[1],
                "band": values[2],
                "mode": values[3],
            }
        tree.selection_set("doc-qsl-1")
        tree.focus("doc-qsl-1")
        window.qsl_recommendation_send_button.configure(state="normal")
        settle(window, 0.08)

    def capture_logbook(window: LoggerApp, filename: str) -> None:
        """Logbook with the received card of the selected QSO next to it."""
        window._show_page("qsos")
        wait_for(window, lambda: window.tree.exists(card_ids[0]) and window.tree.set(card_ids[0], "eqsl") == "✓", "logbook")
        window.tree.selection_set(card_ids[0])
        window.tree.see(card_ids[0])
        settle(window, 0.5)
        capture(window, filename)

    def capture_v100_pages(window: LoggerApp, prefix: str = "") -> None:
        """Pages added or rearranged with v1.0.0."""
        capture_logbook(window, prefix + "logbook-sync.png")
        window.show_eqsl_card(card_ids[1])
        window._viewer.attributes("-topmost", True)
        settle(window._viewer, 0.6)
        capture(window._viewer, prefix + "eqsl-card-viewer.png")
        window._viewer.destroy()
        window._show_page("qsl_album")
        wait_for(window, lambda: len(window._album_ids) >= len(DEMO_STATIONS), "album")
        settle(window, 0.8)
        capture(window, prefix + "qsl-album.png")
        window._show_page("stats")
        for tab in ("reach", "awards", "time", "signal", "map"):
            window.stats_notebook.select(window.stats_tabs[tab])
            settle(window, 1.2)
            capture(window, f"{prefix}statistics-{tab}.png")
        window.stats_notebook.select(window.stats_tabs["overview"])
        # Neither the Windows account nor the temporary demo folder belongs in public pictures.
        window.set_log_dir.set(r"C:\Users\DA6IT\Documents\DA6IT.de Wavelog Logger\Logs")
        for page_name, index, filename in (
            ("settings", 1, "settings-station.png"), ("settings", 2, "settings-dx-alarm.png"),
            ("interfaces", 1, "interfaces-online-logbooks.png"), ("interfaces", 3, "interfaces-qsl-card-manager.png"),
            ("interfaces", 4, "interfaces-wsjtx.png"),
        ):
            window._show_page(page_name)
            notebook_below(window.pages[page_name]).select(index)
            capture(window, prefix + filename)

    def capture_cabrillo(window: LoggerApp, filename: str) -> None:
        """Cabrillo export of an invented WAG log."""
        contacts = (
            ("UR7DEMO", "CW", "14.025", "599", "082"), ("DL1DEMO", "CW", "7.021", "599", "B10"),
            ("G4DEMO", "SSB", "7.155", "59", "113"), ("OK1DEMO", "CW", "3.531", "599", "047"),
            ("DB6DEMO", "SSB", "3.655", "59", "NM"), ("SM5DEMO", "SSB", "14.255", "59", "209"),
        )
        bands = {"14": "20m", "7": "40m", "3": "80m"}
        qsos = [{
            "local_id": f"wag{index}", "call": call, "mode": mode, "freq": freq, "band": bands[freq.split(".")[0]],
            "qso_date": "2026-10-17", "time_on": f"17{40 + 2 * index}00", "rst_sent": report, "rst_rcvd": report,
            "stx_string": "L17", "srx_string": received, "station_call": "DA6IT", "operator_call": "DA6IT",
            "my_gridsquare": "JO31EJ", "tx_pwr": "100", "contest_id": "DARC-WAG",
        } for index, (call, mode, freq, report, received) in enumerate(contacts)]
        dialog = CabrilloDialog(window, {"contest_id": "DARC-WAG", "use_text": True, "sent_exchange": "L17"}, qsos)
        dialog.vars["assisted"].set("No" if window.language == "en" else "Nein")
        dialog.vars["name"].set("Daniel Eschner")
        dialog.refresh()
        fit_window(dialog, 940, 760, 60, 30)
        dialog.attributes("-topmost", True)
        capture(dialog, filename)
        dialog.destroy()
        settle(window, 0.1)

    def capture_usage_settings(window: LoggerApp, filename: str) -> None:
        window._show_page("settings")
        notebook = notebook_below(window.pages["settings"])
        if notebook is None:
            raise RuntimeError("Settings notebook not found for usage-statistics screenshot")
        notebook.select(0)
        settle(window, 0.08)
        heading = "Usage statistics" if window.language == "en" else "Nutzungsstatistik"
        label = find_widget_by_text(window.pages["settings"], heading)
        if label is None:
            raise RuntimeError(f"Usage statistics card not found: {heading}")
        capture(label.master, filename)

    def capture_usage_notice(window: LoggerApp, filename: str) -> None:
        existing = getattr(window, "usage_stats_notice_dialog", None)
        if existing is not None:
            window._close_usage_stats_notice(existing)
        window._show_usage_stats_notice()
        dialog = getattr(window, "usage_stats_notice_dialog", None)
        if dialog is None:
            raise RuntimeError("Usage statistics notice did not open")
        try:
            dialog.attributes("-topmost", True)
        except tk.TclError:
            pass
        capture(dialog, filename)
        window._close_usage_stats_notice(dialog)
        settle(window, 0.05)

    def sample_qso(
        call: str,
        band: str,
        mode: str,
        freq: str,
        time_on: str,
        country: str,
        *,
        name: str = "",
        comment: str = "",
        power: str = "100",
    ) -> dict[str, str]:
        return {
            "call": call,
            "qso_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "time_on": time_on,
            "band": band,
            "mode": mode,
            "freq": freq,
            "rst_sent": "599" if mode == "CW" else "59",
            "rst_rcvd": "599" if mode == "CW" else "59",
            "gridsquare": "",
            "name": name,
            "qth": "",
            "country": country,
            "comment": comment,
            "notes": "Dokumentations-Demo",
            "pota_ref": "",
            "sota_ref": "",
            "wwff_ref": "",
            "tx_pwr": power,
            "operator_call": "DA6IT",
            "station_call": "DA6IT",
            "my_gridsquare": "JO31EJ",
            "my_qth": "Wachtendonk",
            "my_pota_ref": "",
            "my_sota_ref": "",
            "my_wwff_ref": "",
        }

    try:
        root = LoggerApp()
        fit_window(root, 1420, 820, 20, 8)
        root.attributes("-topmost", True)
        settle(root, 0.35)

        # Pure demo configuration.  Values are deliberately obvious and are
        # stored only below demo_root.
        settings = {
            "operator_call": "DA6IT",
            "station_call": "DA6IT",
            "locator": "JO31EJ",
            "qth": "Wachtendonk",
            "default_power": "100",
            "wavelog_url": "https://wavelog.example.invalid",
            "station_profile_id": "1",
            "auto_sync_online": "1",
            "delta_sync_on_start": "1",
            "full_sync_on_exit": "1",
            "udp_log_autostart": "1",
            "callbook_source": "wavelog",
            "callbook_auto_lookup": "1",
        }
        for key, value in settings.items():
            root.db.set_setting(key, value)
        root.db.set_token("wl2_documentation_demo_token")
        root._load_settings_to_ui()
        validate_responsive_pages(root)
        fit_window(root, 1420, 820, 20, 8)
        settle(root)
        root.set_station_profile.set("DA6IT Portable · Profil-ID 1")

        qsos = [
            sample_qso("DL1ABC", "20m", "USB", "14.205", "143210", "Fed. Rep. of Germany", name="Anna", comment="POTA DL-0123"),
            sample_qso("ON4XYZ", "20m", "USB", "14.223", "142856", "Belgium", name="Luc"),
            sample_qso("F5RRS", "15m", "USB", "21.285", "141945", "France"),
            sample_qso("HB9JCL", "17m", "FT8", "18.100", "140432", "Switzerland", power="25"),
            sample_qso("I0VCE", "30m", "CW", "10.125", "135118", "Italy"),
            sample_qso("OK1DIX", "40m", "CW", "7.0325", "133047", "Czech Republic"),
        ]
        stored = []
        for qso in qsos:
            row = root.store.add(qso)
            root.db.ensure_local(row["local_id"], qso_hash(row))
            stored.append(row)
        root.db.set_status(
            stored[1]["local_id"], "synced", wavelog_id=1001,
            last_synced_hash=qso_hash(stored[1]), remote_hash=qso_hash(stored[1]),
        )
        root.db.set_status(
            stored[4]["local_id"], "synced", wavelog_id=1002,
            last_synced_hash=qso_hash(stored[4]), remote_hash=qso_hash(stored[4]),
        )

        # A small worldwide log for statistics, map and the eQSL album.
        from online_services import EQSL, LOTW, ServiceStateStore, card_stem
        demo = []
        for index, (call, locator, country) in enumerate(DEMO_STATIONS * 2):
            band, mode, freq = DEMO_SLOTS[index % len(DEMO_SLOTS)]
            qso = sample_qso(call, band, mode, freq, f"{(index * 5) % 24:02d}{(index * 7) % 60:02d}00", country)
            qso["qso_date"] = (datetime.now(timezone.utc) - timedelta(days=1 + index * 5)).strftime("%Y-%m-%d")
            qso["gridsquare"] = locator
            if mode in ("FT8", "FT4"):
                qso["rst_sent"], qso["rst_rcvd"] = f"-{3 + index % 15:02d}", f"-{5 + index % 13:02d}"
            demo.append(root.store.add(qso))
        for row in demo:
            root.db.ensure_local(row["local_id"], qso_hash(row))
        states = ServiceStateStore(root.db)
        states.set_confirmed(EQSL, {row["local_id"]: row["qso_date"] for row in demo[:len(DEMO_STATIONS)]})
        states.set_confirmed(LOTW, {row["local_id"]: row["qso_date"] for row in demo[::2]})
        for index, row in enumerate(demo[:len(DEMO_STATIONS)]):
            if index in (3, 6, 10) or index > 13:
                continue  # these stay closed envelopes
            draw_demo_card(root._card_folder() / (card_stem(row["local_id"]) + ".png"), row["call"], DEMO_STATIONS[index][2], row, index)
            card_ids.append(row["local_id"])
        root.refresh_qsos()
        root.refresh_stats()

        # Main QSO page, including a stable callbook photo placeholder.
        root.call_var.set("DL1ABC")
        root.freq_var.set("14.205")
        root.band_var.set("20m")
        root.mode_var.set("USB")
        root.form_vars["tx_pwr"].set("100")
        root.form_vars["gridsquare"].set("JO31AA")
        root.form_vars["name"].set("Anna Beispiel")
        root.form_vars["qth"].set("Düsseldorf")
        root.form_vars["pota_ref"].set("DL-0123")
        root.form_vars["comment"].set("Portable-QSO · Demo-Daten")
        root.notes_text.delete("1.0", "end")
        root.notes_text.insert("1.0", "Callbook-Daten wurden automatisch übernommen.")
        root.current_country = root.country_db.lookup("DL1ABC")
        root._update_country_summary()
        root.callbook_source_label.configure(text="WAVELOG / QRZ", bg=theme.OK_BADGE_BG, fg=theme.OK)
        root.callbook_name_label.configure(text="DL1ABC · Anna Beispiel")
        root.callbook_details_label.configure(text="Düsseldorf, Germany\nLocator: JO31AA\nCQ / ITU: 14 / 28")
        root.callbook_status_label.configure(text="Daten automatisch übernommen · Dokumentations-Demo", fg=theme.OK)
        photo = tk.PhotoImage(width=330, height=150)
        photo.put("#dbeafe", to=(0, 0, 330, 150))
        photo.put("#0b65c2", to=(14, 14, 316, 17))
        photo.put("#0b65c2", to=(14, 133, 316, 136))
        photo.put("#0b65c2", to=(14, 14, 17, 136))
        photo.put("#0b65c2", to=(313, 14, 316, 136))
        root.callbook_photo = photo
        root.callbook_image_label.configure(
            image=photo, text="CALLBOOK PHOTO · DEMO", compound="center",
            fg="#0b315f", font=("Segoe UI Semibold", 11),
        )
        root.tune_button.configure(state="normal")
        root._set_wavelog_mode_ui(True)
        root.status_var.set("Bereit · Dokumentations-Demo ohne echte Online-Verbindung")
        root._show_page("log")
        capture(root, "qso-logging.png")

        # Fast Log / DXpedition.
        root._show_page("fast_log")
        root.fast_log_call_var.set("F5RRS")
        root.fast_log_band_var.set("15m")
        root.fast_log_mode_var.set("USB")
        root.fast_log_freq_var.set("21.285")
        root.fast_log_power_var.set("100")
        root.fast_log_session_ids = [row["local_id"] for row in stored[:4]]
        root.fast_log_session_started = datetime.now(timezone.utc) - timedelta(minutes=5)
        root.refresh_fast_log_page()
        root.fast_log_call_var.set("F5RRS")
        root._fast_log_call_changed()
        capture(root, "fast-log.png")

        # Contest Logging needs a little more vertical room than the other
        # pages so its header and complete session card remain visible.
        fit_window(root, 1420, 900, 20, 8)
        root._show_page("contest")
        root.contest_preset_var.set("Dokumentations-Contest")
        root.contest_call_var.set("OK1DIX")
        root.contest_freq_var.set("7.0325")
        root.contest_band_var.set("40m")
        root.contest_mode_var.set("CW")
        root.contest_power_var.set("100")
        root.contest_serial_sent_var.set("027")
        root.contest_serial_rcvd_var.set("114")
        root.contest_exchange_rx_var.set("JO70")
        root.contest_operator_var.set("DA6IT")
        root.contest_session_status.configure(text="Demo-Session · 26 QSOs", fg=theme.OK)
        root.contest_session_detail.configure(text="Station: DA6IT\nOperator: DA6IT\nStart: 13:00 UTC\nNächste Seriennummer: 027\nWavelog-Session: 17")
        root.contest_exchange_hint.configure(text="Gesendet: 027 · Exchange: JO31")
        root.contest_start_btn.configure(state="disabled")
        root.contest_stop_btn.configure(state="normal")
        root.contest_recent.delete(0, "end")
        for line in ("026  I0VCE      30m CW", "025  HB9JCL     17m FT8", "024  F5RRS      15m USB"):
            root.contest_recent.insert("end", line)
        capture(root, "contest-logging.png")
        capture_cabrillo(root, "cabrillo-export.png")
        fit_window(root, 1420, 820, 20, 8)

        # xOTA with several deliberately unconfirmed references. No GPS,
        # network service or real Wavelog station is contacted.
        root._show_page("xota")
        for key, value in {
            "callsign": "DA6IT/P", "latitude": "51.408725", "longitude": "6.334693",
            "locator": "JO31EJ", "city": "Wachtendonk", "state": "Nordrhein-Westfalen",
            "country": "Germany", "dxcc": "230", "cq": "14", "itu": "28",
            "accuracy": "12", "power": "25", "note": "Portable Aktivierung · Demo",
            "POTA": "DE-0055", "WWFF": "DLFF-0012",
        }.items():
            root.xota_vars[key].set(value)
        root.xota_candidates = [
            ReferenceCandidate("POTA", "POTA", "DE-0055", "Maas-Schwalm-Nette", 51.31, 6.21, distance_m=4200, warning="Naher POTA-Marker"),
            ReferenceCandidate("POTA", "POTA", "DE-0828", "Hülser Bruch Nature Reserve", 51.39, 6.48, distance_m=9600, warning="Naher POTA-Marker"),
            ReferenceCandidate("POTA", "POTA", "NL-0281", "Groote Heide (Venlo) Park", 51.37, 6.20, distance_m=11800, warning="Großer Park möglich; Grenze prüfen"),
            ReferenceCandidate("WWFF", "WWFF", "DLFF-0012", "Naturpark Demo", 51.41, 6.33, distance_m=750, warning="Benutzerbestätigung erforderlich"),
        ]
        root.xota_candidate_tree.delete(*root.xota_candidate_tree.get_children())
        for index, item in enumerate(root.xota_candidates):
            root.xota_candidate_tree.insert(
                "", "end", iid=str(index),
                values=(item.program, item.reference, item.name, f"{item.distance_m:.0f} m", item.warning),
            )
        root.xota_candidate_tree.selection_set(("0", "3"))
        root.xota_provider_label.configure(
            text="4 mögliche Treffer · Demo-Daten. Referenzen müssen bewusst geprüft und bestätigt werden."
        )
        root.status_var.set("xOTA: mehrere mögliche Referenzen gefunden · Dokumentations-Demo")
        capture(root, "xota.png")

        root.status_var.set("Bereit · Dokumentations-Demo ohne echte Online-Verbindung")
        capture_v100_pages(root)

        prepare_qsl_demo(root)
        capture(root, "qsl-card-manager.png")
        capture(root.qsl_recommendation_tree.master, "qsl-recommendations.png")

        root._show_page("stats")
        capture(root, "statistics.png")

        root._show_page("cat")
        root.cat_model_search_var.set("FTX-1")
        root.cat_model_var.set("Yaesu FTX-1 · Dokumentations-Demo")
        root.cat_device_var.set("COM5")
        root.cat_baud_var.set("38400")
        root.cat_poll_var.set("500")
        root.cat_hamlib_info.configure(
            text="✓ Hamlib lokal gebündelt\n300+ Funkgerätemodelle · keine separate Installation",
            fg=theme.OK,
        )
        root.cat_status_label.configure(
            text="CAT ist ausgeschaltet · zum Verbinden bitte CAT starten.",
            fg=theme.MUTED,
        )
        capture(root, "cat-setup.png")

        # Dedicated FLRig view: this documents the network endpoint and the
        # optional discovery action without contacting a real FLRig instance.
        root.cat_model_search_var.set("FLRig")
        root.cat_model_var.set("FLRig · XML-RPC [ID 4]")
        root.cat_saved_model_id = FLRIG_MODEL_ID
        root.cat_ui_model_id = FLRIG_MODEL_ID
        root.cat_flrig_endpoint = "192.168.1.25:12345"
        root.cat_device_var.set(root.cat_flrig_endpoint)
        root._update_cat_device_controls()
        root.cat_status_label.configure(
            text=(
                "FLRig-Netzwerkziel als Dokumentations-Demo eingetragen.\n"
                "Die Adresse bleibt manuell editierbar; FLRig suchen prüft den XML-RPC-Dienst."
            ),
            fg=theme.OK,
        )
        capture(root, "cat-flrig.png")

        # DX Cluster with realistic, local-only rows.
        now = datetime.now(timezone.utc)
        demo_spots = (
            DxSpot("ON5HQ", "DL1ABC", 14_205_000, "20m", "USB", "POTA DL-0123", "1432", now - timedelta(minutes=1)),
            DxSpot("F5RRS", "ON4XYZ", 14_223_000, "20m", "USB", "59 in Paris", "1431", now - timedelta(minutes=2)),
            DxSpot("HB9BOU", "HB9JCL", 18_100_000, "17m", "FT8", "CQ", "1430", now - timedelta(minutes=3)),
            DxSpot("I0KXB", "I0VCE", 10_125_000, "30m", "CW", "Calling CQ", "1428", now - timedelta(minutes=5)),
            DxSpot("G7RPH", "F6FHZ", 21_285_000, "15m", "USB", "Strong signal", "1426", now - timedelta(minutes=7)),
        )
        root.dx_cluster_spots = [(f"demo-{idx}", spot) for idx, spot in enumerate(demo_spots, 1)]
        root.dx_cluster_session_received = len(demo_spots)
        root.dx_cluster_status_label.configure(
            text="Dokumentations-Demo · Live-Empfang benötigt eine Internetverbindung.", fg=theme.OK,
        )
        root._update_dx_cluster_worked_cache(root.store.scan())
        root._show_page("dx_cluster")
        root._refresh_dx_cluster_spots()
        capture(root, "dx-cluster.png")

        root.udp_log_autostart_var.set(True)
        root.udp_log_status_label.configure(text="Bereit auf 127.0.0.1:2237 · Dokumentations-Demo", fg=theme.OK)
        root.udp_log_last_label.configure(text="Letztes Demo-QSO: HB9JCL · 17m · FT8")
        root._show_page("udp_log")
        capture(root, "udp-logging.png")

        root._show_page("settings")
        notebook = notebook_below(root.pages["settings"])
        if notebook is None:
            raise RuntimeError("Settings notebook not found")
        settings_files = (
            ("settings", 0, "settings-general.png"),
            ("interfaces", 0, "settings-wavelog.png"),
            ("interfaces", 2, "settings-callbook.png"),
            ("interfaces", 5, "settings-data-connections.png"),
        )
        for page_name, index, filename in settings_files:
            root._show_page(page_name)
            notebook_below(root.pages[page_name]).select(index)
            capture(root, filename)

        capture_usage_settings(root, "settings-usage-statistics.png")
        capture_usage_notice(root, "usage-statistics-notice.png")

        # Both automatic-sync dialog states are part of the documented flow.
        root._show_page("qsos")
        running = SyncProgressDialog(root, "startup", "Lokale und entfernte QSOs werden abgeglichen …")
        capture(running, "sync-progress-running.png")
        running.complete(True, "6 lokale QSOs geprüft\n4 neue QSOs übertragen\n2 Datensätze bereits aktuell\n0 Konflikte")
        capture(running, "sync-progress-complete.png")
        try:
            running.grab_release()
        except tk.TclError:
            pass
        running.destroy()

        # A complete English screenshot set proves that every main page and
        # every Settings tab is available in the selected language.  It
        # reuses only the isolated demo profile.
        cancel_all_after(root)
        root.shutdown()
        cancel_all_after(root)
        root.destroy()
        root = None
        preferences_file = app_data_dir() / "ui_preferences.json"
        preferences_file.parent.mkdir(parents=True, exist_ok=True)
        preferences_file.write_text(
            json.dumps({"language": "en", "theme": "light"}, indent=2) + "\n",
            encoding="utf-8",
        )
        root = LoggerApp()
        fit_window(root, 1420, 820, 20, 8)
        root.attributes("-topmost", True)
        root.call_var.set("DL1ABC")
        root.freq_var.set("14.205")
        root.band_var.set("20m")
        root.mode_var.set("USB")
        root.form_vars["tx_pwr"].set("100")
        root.form_vars["gridsquare"].set("JO31AA")
        root.form_vars["name"].set("Anna Example")
        root.form_vars["qth"].set("Düsseldorf")
        root.callbook_source_label.configure(text="WAVELOG / QRZ", bg=theme.OK_BADGE_BG, fg=theme.OK)
        root.callbook_name_label.configure(text="DL1ABC · Anna Example")
        root.callbook_details_label.configure(text="Düsseldorf, Germany\nGrid locator: JO31AA\nCQ / ITU: 14 / 28")
        root.callbook_status_label.configure(text="Data loaded automatically · documentation demo", fg=theme.OK)
        root.current_country = root.country_db.lookup("DL1ABC")
        root._update_country_summary()
        root._set_wavelog_mode_ui(True)
        root.status_var.set("Ready · documentation demo without a real online connection")
        root._show_page("log")
        capture(root, "en/qso-logging.png")

        english_pages = (
            ("fast_log", "en/fast-log.png"),
            ("contest", "en/contest-logging.png"),
            ("xota", "en/xota.png"),
            ("stats", "en/statistics.png"),
            ("cat", "en/cat-setup.png"),
            ("dx_cluster", "en/dx-cluster.png"),
            ("udp_log", "en/udp-logging.png"),
        )
        for page_name, filename in english_pages:
            root._show_page(page_name)
            capture(root, filename)
        capture_cabrillo(root, "en/cabrillo-export.png")

        capture_v100_pages(root, "en/")

        prepare_qsl_demo(root)
        capture(root, "en/qsl-card-manager.png")
        capture(root.qsl_recommendation_tree.master, "en/qsl-recommendations.png")

        root._show_page("cat")
        root.cat_model_search_var.set("FLRig")
        root.cat_model_var.set("FLRig · XML-RPC [ID 4]")
        root.cat_saved_model_id = FLRIG_MODEL_ID
        root.cat_ui_model_id = FLRIG_MODEL_ID
        root.cat_flrig_endpoint = "192.168.1.25:12345"
        root.cat_device_var.set(root.cat_flrig_endpoint or DEFAULT_FLRIG_ENDPOINT)
        root._update_cat_device_controls()
        root.cat_status_label.configure(
            text=(
                "FLRig network target entered for this documentation demo.\n"
                "The endpoint stays editable; Find FLRig verifies the XML-RPC service."
            ),
            fg=theme.OK,
        )
        capture(root, "en/cat-flrig.png")

        root._show_page("settings")
        notebook = notebook_below(root.pages["settings"])
        if notebook is None:
            raise RuntimeError("Settings notebook not found for English documentation")
        for page_name, index, filename in (
            ("settings", 0, "en/settings-general.png"),
            ("interfaces", 0, "en/settings-wavelog.png"),
            ("interfaces", 2, "en/settings-callbook.png"),
            ("interfaces", 5, "en/settings-data-connections.png"),
        ):
            root._show_page(page_name)
            notebook_below(root.pages[page_name]).select(index)
            capture(root, filename)

        capture_usage_settings(root, "en/settings-usage-statistics.png")
        capture_usage_notice(root, "en/usage-statistics-notice.png")

        root._show_page("qsos")
        running = SyncProgressDialog(root, "startup", "Comparing local and remote QSOs …")
        capture(running, "en/sync-progress-running.png")
        running.complete(True, "6 local QSOs checked\n4 new QSOs transferred\n2 records already current\n0 conflicts")
        capture(running, "en/sync-progress-complete.png")
        try:
            running.grab_release()
        except tk.TclError:
            pass
        running.destroy()

        # One current dark-theme view completes the appearance documentation.
        # Recreate the root because language and theme are intentionally
        # applied on application start, exactly as they are for users.
        root.attributes("-topmost", False)
        cancel_all_after(root)
        root.shutdown()
        cancel_all_after(root)
        root.destroy()
        root = None
        preferences_file.write_text(
            json.dumps({"language": "en", "theme": "dark"}, indent=2) + "\n",
            encoding="utf-8",
        )
        root = LoggerApp()
        fit_window(root, 1420, 820, 20, 8)
        root.attributes("-topmost", True)
        root.call_var.set("DL1ABC")
        root.freq_var.set("14.205")
        root.band_var.set("20m")
        root.mode_var.set("USB")
        root.form_vars["tx_pwr"].set("100")
        root.form_vars["gridsquare"].set("JO31AA")
        root.form_vars["name"].set("Anna Example")
        root.form_vars["qth"].set("Düsseldorf")
        root.callbook_source_label.configure(text="WAVELOG / QRZ", bg=theme.OK_BADGE_BG, fg=theme.OK)
        root.callbook_name_label.configure(text="DL1ABC · Anna Example")
        root.callbook_details_label.configure(text="Düsseldorf, Germany\nGrid locator: JO31AA\nCQ / ITU: 14 / 28")
        root.callbook_status_label.configure(text="Data loaded automatically · documentation demo", fg=theme.OK)
        root.current_country = root.country_db.lookup("DL1ABC")
        root._update_country_summary()
        root._set_wavelog_mode_ui(True)
        root.status_var.set("Ready · English dark-theme documentation demo")
        root._show_page("log")
        capture(root, "qso-logging-english-dark.png")
        root._show_page("qsl_album")
        wait_for(root, lambda: len(root._album_ids) >= len(DEMO_STATIONS), "dark album")
        settle(root, 0.8)
        capture(root, "qsl-album-english-dark.png")

        root.attributes("-topmost", False)

        print(f"Created {len(created)} documentation screenshots in {output}")
        for path in created:
            print(path.name)
        return 0
    finally:
        if root is not None:
            try:
                cancel_all_after(root)
            except Exception:
                pass
            try:
                root.shutdown()
            except Exception:
                pass
            try:
                cancel_all_after(root)
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass
        if args.keep_demo_data:
            print(f"Isolated demo data kept at: {demo_root}")
        else:
            shutil.rmtree(demo_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
