"""eQSL cards (v1.0.0): preview next to the logbook, viewer and card album.

eQSL.cc asks loggers to fetch single cards on request, slower than six per
minute, and never whole inboxes.  So nothing is loaded in advance: a card that
was not opened yet is shown as an envelope, and exactly one loader serves the
preview, the viewer and the album.
"""
from __future__ import annotations

import shutil
import threading
import tkinter as tk
from collections import OrderedDict
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from app_common import write_startup_log
from online_services import (
    EQSL, Http, OnlineAuthError, OnlineServiceError, card_path, card_stem, card_wait_seconds, fetch_eqsl_card,
    load_config,
)
from ui_preferences import ENGLISH
from ui_theme import theme

try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover - Pillow is bundled
    Image = None
    ImageTk = None

ROW_EQSL = 13               # position of the eQSL status in a logbook row
SELECT_DELAY_MS = 700       # rest on a QSO before its card is requested
QUEUE_LIMIT = 10            # envelopes that may wait at the same time
PANEL_MIN, PANEL_MAX = 260, 400
# Hidden in this order while the preview needs the room; it shows them instead.
SPARE_COLUMNS = ("operator", "contest", "email_qsl", "dcl", "rst", "freq")
TILE_W, TILE_H, TILE_GAP, CAPTION_H = 216, 140, 16, 38
PAPER, PAPER_EDGE, PAPER_FOLD, INK, SEAL = "#f4ecd8", "#cdbf9c", "#e7dcc0", "#3b3527", "#b3352b"

QSL_ALBUM_ENGLISH = {
    "QSL-Album": "QSL album",
    "Deine empfangenen eQSL-Karten. Ungeöffnete liegen als Umschlag bereit.":
        "Your received eQSL cards. Unopened ones are waiting as envelopes.",
    "Vorschau ausblenden": "Hide preview", "Vorschau einblenden": "Show preview",
    "Karte groß ansehen": "View card large",
    "QSO auswählen, dann erscheint hier die eQSL-Karte.": "Select a QSO to see its eQSL card here.",
    "Für dieses QSO ist noch keine eQSL eingegangen.": "No eQSL received for this QSO yet.",
    "Zugang zu eQSL.cc fehlt.": "eQSL.cc access is not set up.",
    "eQSL.cc einrichten": "Set up eQSL.cc",
    "Erneut versuchen": "Try again",
    "Umschlag wird geöffnet …": "Opening the envelope …",
    "Öffnet in {n} s": "Opens in {n} s",
    "Wartet": "Waiting",
    "Alle": "All", "Geöffnet": "Opened", "Ungeöffnet": "Unopened",
    "{opened} von {total} Karten geöffnet": "{opened} of {total} cards opened",
    "Seite {page} von {pages}": "Page {page} of {pages}",
    "Noch keine eQSL-Bestätigungen im Logbuch. Richte eQSL.cc ein und gleiche ab.":
        "No eQSL confirmations in the logbook yet. Set up eQSL.cc and sync.",
    "Keine Karte passt zu dieser Auswahl.": "No card matches this selection.",
    "Umschlag anklicken, um die Karte zu öffnen. eQSL.cc erlaubt höchstens 6 Karten pro Minute.":
        "Click an envelope to open the card. eQSL.cc allows at most 6 cards per minute.",
    "Es warten schon genug Umschläge, bitte kurz Geduld.": "Enough envelopes are waiting already, please be patient.",
    "Zum QSO": "Go to QSO", "Karte speichern …": "Save card …", "Rufzeichen suchen": "Search callsign",
    "Operator": "Operator", "Contest": "Contest",
    "Keine eQSL-Karten in dieser Auswahl.": "No eQSL cards in this selection.",
}
ENGLISH.update(QSL_ALBUM_ENGLISH)


def confirmed_ids(rows) -> list[str]:
    """Local ids of the QSOs with a received eQSL, in logbook order."""
    return [str(row[0]) for row in rows if row[0] and len(row[2]) > ROW_EQSL and row[2][ROW_EQSL] == "✓"]


def preview_layout(available: int, widths: dict[str, int]) -> tuple[int, tuple[str, ...]]:
    """(panel width, hidden columns); width 0 when there is no room at all."""
    needed = sum(widths.values())
    hidden: list[str] = []
    for column in (None, *SPARE_COLUMNS):
        if column is not None:
            needed -= widths.get(column, 0)
            hidden.append(column)
        if available - needed >= PANEL_MIN:
            return min(PANEL_MAX, available - needed), tuple(hidden)
    return 0, ()


def draw_envelope(canvas: tk.Canvas, x: int, y: int, w: int, h: int, call: str, note: str = "", *, tags=()) -> None:
    canvas.create_rectangle(x, y, x + w, y + h, fill=PAPER, outline=PAPER_EDGE, tags=tags)
    middle, fold = x + w // 2, y + int(h * 0.46)
    canvas.create_line(x, y + h, x + int(w * 0.38), y + int(h * 0.52), fill=PAPER_EDGE, tags=tags)
    canvas.create_line(x + w, y + h, x + int(w * 0.62), y + int(h * 0.52), fill=PAPER_EDGE, tags=tags)
    canvas.create_polygon(x, y, x + w, y, middle, fold, fill=PAPER_FOLD, outline=PAPER_EDGE, tags=tags)
    radius = max(9, h // 12)
    canvas.create_oval(middle - radius, fold - radius, middle + radius, fold + radius, fill=SEAL, outline="", tags=tags)
    canvas.create_text(middle, y + int(h * 0.72), text=call, fill=INK, font=("Segoe UI Semibold", max(12, h // 11)), tags=tags)
    if note:
        canvas.create_text(middle, y + int(h * 0.89), text=note, fill=INK, font=("Segoe UI", max(8, h // 26)), width=w - 12, tags=tags)


class QslAlbumFeatureMixin:
    def _init_qsl_album_feature(self) -> None:
        self._card_busy_id = ""
        self._card_wanted = ""               # what preview/viewer show right now
        self._card_queue: list[str] = []     # envelopes clicked in the album
        self._card_errors: dict[tuple[str, str], str] = {}
        self._card_blocked = ""              # refused credentials: no automatic request
        self._card_tick_job = None
        self._card_select_job = None
        self._card_photos: OrderedDict = OrderedDict()
        self._preview_id = ""
        self._viewer: tk.Toplevel | None = None
        self._viewer_ids: list[str] = []
        self._viewer_index = 0
        self._viewer_job = None
        self._album_page = 0
        self._album_ids: list[str] = []
        self._album_tiles: dict[str, tuple[int, int]] = {}
        self._album_draw_job = None
        self._album_photo_job = None

    # -- one loader for all views -------------------------------------------
    def _card_folder(self) -> Path:
        return Path(self.profile_manager.profile_dir(self.active_profile_id)) / "eqsl-cards"

    def _card_file(self, local_id: str) -> Path | None:
        return card_path(self._card_folder(), str(local_id))

    def _card_error(self, local_id: str) -> str:
        return self._card_errors.get((str(self._card_folder()), local_id), "")

    def _card_ready_to_load(self) -> bool:
        cfg = load_config(self.db, EQSL)
        return bool(cfg.username and cfg.secret)

    def _card_request(self, local_id: str, *, queued: bool = False, explicit: bool = False) -> None:
        """Ask for one card; the preview/viewer wish replaces the previous one."""
        if not local_id or self._card_file(local_id) or not self._card_ready_to_load():
            return
        if explicit or queued:
            self._card_errors.pop((str(self._card_folder()), local_id), None)
            self._card_blocked = ""
        elif self._card_error(local_id) or self._card_blocked:
            return
        if queued:
            if local_id not in self._card_queue and local_id != self._card_busy_id:
                if len(self._card_queue) >= QUEUE_LIMIT:
                    self.status_var.set(self._tr("Es warten schon genug Umschläge, bitte kurz Geduld."))
                    return
                self._card_queue.append(local_id)
        else:
            self._card_wanted = local_id
        if self._card_tick_job is None and not self._card_busy_id:
            self._card_tick()

    def _card_next(self) -> str:
        if self._card_wanted and not self._card_file(self._card_wanted):
            return self._card_wanted
        return self._card_queue[0] if self._card_queue else ""

    def _card_tick(self) -> None:
        self._card_tick_job = None
        if self.closing or self._card_busy_id:
            return
        local_id = self._card_next()
        if not local_id:
            return
        if card_wait_seconds() > 0:
            self._card_views_changed()
            self._card_tick_job = self.after(500, self._card_tick)
            return
        self._card_forget_wish(local_id)
        qso = self._cached_qso(local_id)
        if not qso:
            self._card_tick_job = self.after(10, self._card_tick)
            return
        self._card_busy_id = local_id
        cfg, folder = load_config(self.db, EQSL), self._card_folder()
        self._card_views_changed()

        def worker():
            error, blocked = "", False
            try:
                fetch_eqsl_card(cfg, qso, folder, Http())
            except OnlineAuthError as exc:
                error, blocked = str(exc), True
            except OnlineServiceError as exc:
                error = str(exc)
            except Exception as exc:
                error = repr(exc)
            if not self.closing:
                self.after(0, lambda: self._card_finished(local_id, folder, error, blocked))

        threading.Thread(target=worker, name="eqsl-card", daemon=True).start()

    def _card_forget_wish(self, local_id: str) -> None:
        if self._card_wanted == local_id:
            self._card_wanted = ""
        if local_id in self._card_queue:
            self._card_queue.remove(local_id)

    def _card_finished(self, local_id: str, folder: Path, error: str, blocked: bool) -> None:
        self._card_busy_id = ""
        if error:
            self._card_errors[(str(folder), local_id)] = self._online_t(error)
            if blocked:  # wrong password: do not try the remaining envelopes
                self._card_blocked = self._online_t(error)
                self._card_wanted, self._card_queue = "", []
        if getattr(self, "current_page", "") == "qsl_album":
            self._refresh_qsl_album()  # counter and opened/unopened filter
        self._card_views_changed()
        if self._card_tick_job is None and self._card_next():
            self._card_tick()

    def _card_state_text(self, local_id: str) -> str:
        if local_id == self._card_busy_id:
            return self._tr("Umschlag wird geöffnet …")
        if local_id == self._card_next():
            return self._tr("Öffnet in {n} s").format(n=max(1, round(card_wait_seconds())))
        if local_id in self._card_queue:
            return self._tr("Wartet")
        return ""

    def _card_views_changed(self) -> None:
        self._preview_render()
        self._viewer_render()
        if getattr(self, "current_page", "") == "qsl_album":
            self._album_render()

    def _card_photo(self, local_id: str, width: int, height: int):
        """Scaled card image; None while the card is not on disk."""
        path = self._card_file(local_id)
        if path is None or Image is None or width < 20 or height < 20:
            return None
        key = (str(path), width, height)
        photo = self._card_photos.get(key)
        if photo is None:
            try:
                with Image.open(path) as source:
                    source.draft("RGB", (width, height))
                    image = source.convert("RGB")
                image.thumbnail((width, height), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(image)
            except Exception as exc:
                write_startup_log("eQSL-Karte: " + repr(exc))
                path.unlink(missing_ok=True)  # a damaged file must not stay cached
                self._card_errors[(str(path.parent), local_id)] = self._online_t("Das Bild kann nicht angezeigt werden.")
                return None
            self._card_photos[key] = photo
            while len(self._card_photos) > 160:
                self._card_photos.popitem(last=False)
        else:
            self._card_photos.move_to_end(key)
        return photo

    def _qsl_album_profile_changed(self) -> None:
        self._card_wanted, self._card_queue, self._card_blocked = "", [], ""
        self._card_errors.clear()
        self._card_photos.clear()
        self._preview_id, self._album_page = "", 0
        if self._viewer is not None and self._viewer.winfo_exists():
            self._viewer.destroy()
        self._viewer = None

    # -- preview next to the logbook ----------------------------------------
    def _build_card_preview(self, card, detail_row) -> None:
        self._preview_host = card
        self._preview_widths = {c: int(self.tree.column(c, "width")) for c in self.tree["columns"]}
        self.preview_panel = tk.Frame(card, bg=theme.SURFACE, highlightbackground=theme.BORDER, highlightthickness=1)
        self.preview_canvas = tk.Canvas(self.preview_panel, bg=theme.SURFACE, highlightthickness=0, height=180, cursor="hand2")
        self.preview_canvas.pack(fill="x", padx=10, pady=(10, 6))
        self.preview_canvas.bind("<Button-1>", lambda _e: self._preview_clicked())
        self.preview_title = tk.Label(self.preview_panel, bg=theme.SURFACE, fg=theme.TEXT, font=("Segoe UI Semibold", 14), anchor="w")
        self.preview_title.pack(fill="x", padx=12)
        self.preview_text = tk.Label(self.preview_panel, bg=theme.SURFACE, fg=theme.MUTED, font=("Segoe UI", 9), anchor="w", justify="left")
        self.preview_text.pack(fill="x", padx=12, pady=(2, 6))
        self.preview_action = ttk.Button(self.preview_panel, style="Secondary.TButton")
        self.preview_toggle = ttk.Button(detail_row, style="Secondary.TButton", command=self._toggle_card_preview)
        card.bind("<Configure>", lambda _e: self._layout_card_preview(), add="+")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._preview_selection_changed(), add="+")
        self._layout_card_preview()

    def _preview_enabled(self) -> bool:
        return self.db.get_setting("eqsl_preview", "1") == "1"

    def _toggle_card_preview(self) -> None:
        self.db.set_setting("eqsl_preview", "0" if self._preview_enabled() else "1")
        self._layout_card_preview()

    def _layout_card_preview(self) -> None:
        if not hasattr(self, "preview_panel"):
            return
        enabled = self._preview_enabled()
        available = self._preview_host.winfo_width() - 62  # card padding, scrollbar, gap
        width, hidden = preview_layout(available, self._preview_widths)
        self.preview_toggle.configure(text=self._tr("Vorschau ausblenden" if enabled else "Vorschau einblenden"))
        if width:
            self.preview_toggle.pack(side="right", anchor="n", padx=(0, 8), after=self.eqsl_card_button)
        else:  # window too small for the preview
            self.preview_toggle.pack_forget()
        if not enabled:
            width, hidden = 0, ()
        columns = tuple(c for c in self.tree["columns"] if c not in hidden)
        if tuple(self.tree["displaycolumns"]) != columns:
            self.tree.configure(displaycolumns=columns)
        if width:
            self.preview_panel.configure(width=width)
            self.preview_panel.pack_propagate(False)
            self.preview_panel.grid(row=1, column=2, rowspan=4, sticky="nsew", padx=(10, 0))
        else:
            self.preview_panel.grid_remove()
        if getattr(self, "_preview_width", None) != width:
            self._preview_width = width
            self._preview_selection_changed()

    def _preview_selection_changed(self) -> None:
        self._preview_id = self.selected_id() or ""
        if self._card_select_job is not None:
            self.after_cancel(self._card_select_job)
            self._card_select_job = None
        self._preview_render()
        if getattr(self, "_preview_width", 0) and len(self.selected_ids()) == 1 and self._has_eqsl(self._preview_id):
            self._card_select_job = self.after(SELECT_DELAY_MS, self._preview_load)

    def _preview_load(self) -> None:
        self._card_select_job = None
        self._card_request(self._preview_id)

    def _has_eqsl(self, local_id: str) -> bool:
        return bool(local_id) and self.tree.exists(local_id) and self.tree.set(local_id, "eqsl") == "✓"

    def _preview_clicked(self) -> None:
        if self._has_eqsl(self._preview_id):
            self.show_eqsl_card(self._preview_id)

    def _preview_render(self) -> None:
        if not getattr(self, "_preview_width", 0):
            return
        canvas, local_id = self.preview_canvas, self._preview_id
        width = self._preview_width - 24
        height = int(width * 0.65)
        canvas.delete("all")
        canvas.configure(height=height)
        self.preview_action.pack_forget()
        self.preview_title.configure(text="")
        self.preview_text.configure(text="", wraplength=width)

        def hint(text: str) -> None:
            canvas.create_rectangle(1, 1, width - 2, height - 2, outline=theme.BORDER, dash=(4, 4))
            canvas.create_text(width // 2, height // 2, text=text, fill=theme.MUTED, font=("Segoe UI", 10), width=width - 30, justify="center")

        def action(text: str, command) -> None:
            self.preview_action.configure(text=self._tr(text), command=command)
            self.preview_action.pack(anchor="w", padx=12, pady=(0, 10))

        if not local_id or not self.tree.exists(local_id):
            hint(self._tr("QSO auswählen, dann erscheint hier die eQSL-Karte."))
            return
        value = lambda column: str(self.tree.set(local_id, column))  # noqa: E731
        lines = [f"{value('date')}  {value('time')} UTC", " · ".join(v for v in (value("band"), value("mode"), value("freq") and value("freq") + " MHz") if v),
                 f"RST {value('rst')}"]
        lines += [f"{self._tr(label)}: {value(column)}" for column, label in (("operator", "Operator"), ("contest", "Contest")) if value(column) not in ("", "—")]
        lines.append("   ".join(f"{label} {value(column)}" for column, label in (("lotw", "LoTW"), ("eqsl", "eQSL"), ("qrz", "QRZ"))))
        lines.append("   ".join(f"{label} {value(column)}" for column, label in (("clublog", "Club Log"), ("dcl", "DCL"))))
        self.preview_title.configure(text=value("call"))
        self.preview_text.configure(text="\n".join(lines))
        if not self._has_eqsl(local_id):
            hint(self._tr("Für dieses QSO ist noch keine eQSL eingegangen."))
            return
        photo = self._card_photo(local_id, width, height)
        if photo is not None:
            canvas.create_image(width // 2, height // 2, image=photo)
            action("Karte groß ansehen", lambda: self.show_eqsl_card(local_id))
            return
        error = self._card_error(local_id) or self._card_blocked
        if not self._card_ready_to_load():
            draw_envelope(canvas, 1, 1, width - 3, height - 3, value("call"), self._tr("Zugang zu eQSL.cc fehlt."))
            action("eQSL.cc einrichten", self.configure_online_services)
        elif error and not self._card_state_text(local_id):
            draw_envelope(canvas, 1, 1, width - 3, height - 3, value("call"), error)
            action("Erneut versuchen", lambda: self._card_request(local_id, explicit=True))
        else:
            draw_envelope(canvas, 1, 1, width - 3, height - 3, value("call"),
                          self._card_state_text(local_id) or self._tr("Umschlag wird geöffnet …"))

    # -- large viewer --------------------------------------------------------
    def show_eqsl_card(self, local_id: str | None = None, ids: list[str] | None = None) -> None:
        """Open the viewer; ◀ ▶ walk through the cards of the current list."""
        local_id = local_id or self.selected_id() or ""
        if ids is None:
            ids = confirmed_ids(self._visible_qso_rows())
        if not ids or (local_id and local_id not in ids):
            text = "Für dieses QSO ist noch keine eQSL eingegangen." if local_id else "Keine eQSL-Karten in dieser Auswahl."
            messagebox.showinfo(self._online_t("eQSL-Karte"), self._tr(text), parent=self)
            return
        self._viewer_ids, self._viewer_index = list(ids), ids.index(local_id) if local_id else 0
        if self._viewer is None or not self._viewer.winfo_exists():
            self._build_viewer()
        self._viewer.deiconify()
        self._viewer.lift()
        self._viewer.focus_set()
        self._viewer_show(explicit=True)

    def _build_viewer(self) -> None:
        window = self._viewer = tk.Toplevel(self)
        window.configure(bg=theme.BG)
        window.transient(self)
        width, height = min(980, self.winfo_screenwidth() - 80), min(740, self.winfo_screenheight() - 120)
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.minsize(560, 420)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(1, weight=1)
        self.viewer_title = tk.Label(window, bg=theme.BG, fg=theme.TEXT, font=("Segoe UI Semibold", 13), anchor="w")
        self.viewer_title.grid(row=0, column=0, columnspan=3, sticky="ew", padx=16, pady=(12, 8))
        self.viewer_back = ttk.Button(window, text="◀", width=3, style="Secondary.TButton", command=lambda: self._viewer_step(-1))
        self.viewer_back.grid(row=1, column=0, sticky="ns", padx=(16, 8))
        self.viewer_canvas = tk.Canvas(window, bg=theme.BG, highlightthickness=0)
        self.viewer_canvas.grid(row=1, column=1, sticky="nsew")
        self.viewer_next = ttk.Button(window, text="▶", width=3, style="Secondary.TButton", command=lambda: self._viewer_step(1))
        self.viewer_next.grid(row=1, column=2, sticky="ns", padx=(8, 16))
        bottom = tk.Frame(window, bg=theme.BG)
        bottom.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=12)
        self.viewer_count = tk.Label(bottom, bg=theme.BG, fg=theme.MUTED, font=("Segoe UI", 9))
        self.viewer_count.pack(side="left")
        ttk.Button(bottom, text=self._online_t("Schließen"), style="Secondary.TButton", command=window.destroy).pack(side="right")
        self.viewer_save = ttk.Button(bottom, text=self._tr("Karte speichern …"), style="Primary.TButton", command=self._viewer_save_card)
        self.viewer_save.pack(side="right", padx=8)
        ttk.Button(bottom, text=self._tr("Zum QSO"), style="Secondary.TButton", command=self._viewer_goto_qso).pack(side="right")
        self.viewer_retry = ttk.Button(
            bottom, text=self._tr("Erneut versuchen"), style="Secondary.TButton",
            command=lambda: self._card_request(self._viewer_id(), explicit=True))
        window.bind("<Escape>", lambda _e: window.destroy())
        window.bind("<Left>", lambda _e: self._viewer_step(-1))
        window.bind("<Right>", lambda _e: self._viewer_step(1))
        self.viewer_canvas.bind("<Configure>", lambda _e: self._viewer_render())

    def _viewer_id(self) -> str:
        return self._viewer_ids[self._viewer_index] if self._viewer_ids else ""

    def _viewer_step(self, step: int) -> None:
        target = self._viewer_index + step
        if 0 <= target < len(self._viewer_ids):
            self._viewer_index = target
            self._viewer_show()

    def _viewer_show(self, explicit: bool = False) -> None:
        if self._viewer_job is not None:
            self.after_cancel(self._viewer_job)
        self._viewer_job = None
        self._viewer_render()
        # Leafing quickly must not request every card on the way.
        self._viewer_job = self.after(1 if explicit else SELECT_DELAY_MS, lambda: self._viewer_load(explicit))

    def _viewer_load(self, explicit: bool) -> None:
        self._viewer_job = None
        if self._viewer is not None and self._viewer.winfo_exists():
            self._card_request(self._viewer_id(), explicit=explicit)
            self._viewer_render()

    def _viewer_render(self) -> None:
        if self._viewer is None or not self._viewer.winfo_exists():
            return
        local_id, canvas = self._viewer_id(), self.viewer_canvas
        qso = self._cached_qso(local_id) or {}
        heading = " · ".join(str(qso.get(k) or "") for k in ("call", "qso_date", "band", "mode"))
        self._viewer.title(f"{self._online_t('eQSL-Karte')} · {heading}")
        self.viewer_title.configure(text=heading)
        self.viewer_count.configure(text=f"{self._viewer_index + 1} / {len(self._viewer_ids)}")
        self.viewer_back.state(["!disabled"] if self._viewer_index else ["disabled"])
        self.viewer_next.state(["!disabled"] if self._viewer_index + 1 < len(self._viewer_ids) else ["disabled"])
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.delete("all")
        photo = self._card_photo(local_id, width, height)
        self.viewer_save.state(["!disabled"] if photo is not None else ["disabled"])
        self.viewer_retry.pack_forget()
        if photo is not None:
            canvas.create_image(width // 2, height // 2, image=photo)
            return
        state = self._card_state_text(local_id)
        error = self._card_error(local_id) or self._card_blocked
        if not self._card_ready_to_load():
            state = self._tr("Zugang zu eQSL.cc fehlt.")
        elif error and not state:
            state = error
            self.viewer_retry.pack(side="right", padx=8)
        w = min(480, width - 40)
        h = int(w * 0.62)
        draw_envelope(canvas, (width - w) // 2, (height - h) // 2, w, h, str(qso.get("call") or ""), state)

    def _viewer_goto_qso(self) -> None:
        local_id = self._viewer_id()
        self._viewer.destroy()
        self._show_page("qsos")
        if not self.tree.exists(local_id):
            self.reset_qso_filters()
            self.clear_qso_search()
        self._select_logbook_row(local_id)

    def _select_logbook_row(self, local_id: str, attempts: int = 40) -> None:
        """The table is filled in steps, so the row may appear a little later."""
        if self.tree.exists(local_id):
            self.tree.selection_set(local_id)
            self.tree.focus(local_id)
            self.tree.see(local_id)
        elif attempts and not self.closing:
            self.after(100, lambda: self._select_logbook_row(local_id, attempts - 1))

    def _viewer_save_card(self) -> None:
        path, qso = self._card_file(self._viewer_id()), self._cached_qso(self._viewer_id()) or {}
        if path is None:
            return
        call = str(qso.get("call") or "QSO").replace("/", "-")
        target = filedialog.asksaveasfilename(
            title=self._tr("Karte speichern …"), defaultextension=path.suffix, parent=self._viewer,
            initialfile=f"eQSL_{call}_{qso.get('qso_date', '')}_{qso.get('band', '')}{path.suffix}")
        if not target:
            return
        try:
            shutil.copyfile(path, target)
        except OSError as exc:
            messagebox.showerror(self._online_t("eQSL-Karte"), str(exc), parent=self._viewer)

    # -- album page ------------------------------------------------------------
    def _build_qsl_album_page(self) -> None:
        page = self._new_page("qsl_album")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)
        card = self._card(page, row=0, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1)
        card.rowconfigure(1, weight=1)
        top = ttk.Frame(card, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(top, text=self._tr("Rufzeichen suchen"), style="Card.TLabel").pack(side="left")
        self.album_search = tk.StringVar()
        ttk.Entry(top, textvariable=self.album_search, width=14).pack(side="left", padx=(8, 12))
        self.album_filter = tk.StringVar(value="all")
        for value, label in (("all", "Alle"), ("opened", "Geöffnet"), ("unopened", "Ungeöffnet")):
            ttk.Radiobutton(top, text=self._tr(label), value=value, variable=self.album_filter,
                            command=self._album_filter_changed).pack(side="left", padx=(0, 8))
        self.album_count = tk.Label(top, bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9))
        self.album_count.pack(side="right")
        self.album_search.trace_add("write", lambda *_: self._album_filter_changed())
        self.album_canvas = tk.Canvas(card, bg=theme.CARD, highlightthickness=0)
        self.album_canvas.grid(row=1, column=0, sticky="nsew")
        self.album_canvas.bind("<Configure>", lambda _e: self._album_schedule())
        self.album_canvas.bind("<Button-1>", self._album_clicked)
        self.album_canvas.bind("<Motion>", self._album_hover)
        self.album_canvas.bind("<MouseWheel>", lambda e: self._album_turn(-1 if e.delta > 0 else 1))
        self.album_canvas.bind("<Button-4>", lambda _e: self._album_turn(-1))
        self.album_canvas.bind("<Button-5>", lambda _e: self._album_turn(1))
        bottom = ttk.Frame(card, style="Card.TFrame")
        bottom.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.album_next = ttk.Button(bottom, text="▶", width=3, style="Secondary.TButton", command=lambda: self._album_turn(1))
        self.album_next.pack(side="right")
        self.album_page_label = tk.Label(bottom, bg=theme.CARD, fg=theme.TEXT, font=("Segoe UI", 9))
        self.album_page_label.pack(side="right", padx=8)
        self.album_back = ttk.Button(bottom, text="◀", width=3, style="Secondary.TButton", command=lambda: self._album_turn(-1))
        self.album_back.pack(side="right")
        tk.Label(bottom, bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9), anchor="w", text=self._tr(
            "Umschlag anklicken, um die Karte zu öffnen. eQSL.cc erlaubt höchstens 6 Karten pro Minute.",
        )).pack(side="left", fill="x", expand=True)

    def _refresh_qsl_album(self) -> None:
        """Rebuild the list (page shown, logbook changed or filter changed)."""
        everything = confirmed_ids(row for row in self._qso_cached_rows if row[0] not in self._qso_hidden_ids)
        folder = self._card_folder()
        # One directory listing instead of three file checks for every QSO.
        stems = {p.stem for p in folder.iterdir() if p.suffix in (".jpg", ".png", ".gif")} if folder.is_dir() else set()
        opened = {lid for lid in everything if card_stem(lid) in stems}
        call = self.album_search.get().strip().upper()
        wanted = self.album_filter.get()
        moment = {}
        for lid in everything:
            qso = self._qso_cached_by_id.get(lid) or {}
            if call and call not in str(qso.get("call") or "").upper():
                continue
            if (wanted == "opened" and lid not in opened) or (wanted == "unopened" and lid in opened):
                continue
            moment[lid] = (str(qso.get("qso_date") or ""), str(qso.get("time_on") or ""))
        self._album_ids = sorted(moment, key=moment.get, reverse=True)
        self._album_total = len(everything)
        self.album_count.configure(text=self._tr("{opened} von {total} Karten geöffnet").format(opened=len(opened), total=len(everything)))
        self._album_render()

    def _album_filter_changed(self) -> None:
        self._album_page = 0
        self._refresh_qsl_album()

    def _album_schedule(self) -> None:
        if self._album_draw_job is None:
            self._album_draw_job = self.after(60, self._album_draw_now)

    def _album_draw_now(self) -> None:
        self._album_draw_job = None
        self._album_render()

    def _album_grid(self) -> tuple[int, int, int]:
        """(columns, rows, tile width) for the current canvas size."""
        width, height = self.album_canvas.winfo_width(), self.album_canvas.winfo_height()
        columns = max(1, (width + TILE_GAP) // (TILE_W + TILE_GAP))
        tile = min(300, (width - (columns - 1) * TILE_GAP) // columns)
        rows = max(1, (height + TILE_GAP) // (tile * TILE_H // TILE_W + CAPTION_H + TILE_GAP))
        return columns, rows, tile

    def _album_turn(self, step: int) -> None:
        columns, rows, _tile = self._album_grid()
        pages = max(1, -(-len(self._album_ids) // (columns * rows)))
        target = min(max(self._album_page + step, 0), pages - 1)
        if target != self._album_page:
            self._album_page = target
            self._album_render()

    def _album_render(self) -> None:
        canvas = getattr(self, "album_canvas", None)
        if canvas is None or canvas.winfo_width() < 50:
            return
        if self._album_photo_job is not None:
            self.after_cancel(self._album_photo_job)
            self._album_photo_job = None
        columns, rows, tile = self._album_grid()
        size, tile_h = columns * rows, tile * TILE_H // TILE_W
        pages = max(1, -(-len(self._album_ids) // size))
        self._album_page = min(self._album_page, pages - 1)
        self.album_page_label.configure(text=self._tr("Seite {page} von {pages}").format(page=self._album_page + 1, pages=pages))
        self.album_back.state(["!disabled"] if self._album_page else ["disabled"])
        self.album_next.state(["!disabled"] if self._album_page + 1 < pages else ["disabled"])
        canvas.delete("all")
        self._album_tiles, self._album_tile_size = {}, (tile, tile_h)
        shown = self._album_ids[self._album_page * size:(self._album_page + 1) * size]
        if not shown:
            text = ("Keine Karte passt zu dieser Auswahl." if getattr(self, "_album_total", 0) else
                    "Noch keine eQSL-Bestätigungen im Logbuch. Richte eQSL.cc ein und gleiche ab.")
            canvas.create_text(canvas.winfo_width() // 2, canvas.winfo_height() // 2, text=self._tr(text), fill=theme.MUTED,
                               font=("Segoe UI", 11), width=canvas.winfo_width() - 60, justify="center")
            return
        pictures = []
        for index, local_id in enumerate(shown):
            x, y = (index % columns) * (tile + TILE_GAP), (index // columns) * (tile_h + CAPTION_H + TILE_GAP)
            self._album_tiles[local_id] = (x, y)
            qso = self._qso_cached_by_id.get(local_id) or {}
            call = str(qso.get("call") or "")
            if self._card_file(local_id):
                canvas.create_rectangle(x, y, x + tile - 1, y + tile_h - 1, fill=theme.SURFACE, outline=theme.BORDER)
                pictures.append(local_id)
            else:
                draw_envelope(canvas, x, y, tile - 1, tile_h - 1, call, self._card_state_text(local_id) or self._card_error(local_id))
            canvas.create_text(x + 2, y + tile_h + 4, anchor="nw", text=call, fill=theme.TEXT, font=("Segoe UI Semibold", 10))
            canvas.create_text(x + 2, y + tile_h + 20, anchor="nw", fill=theme.MUTED, font=("Segoe UI", 8),
                               text=" · ".join(str(qso.get(k) or "") for k in ("qso_date", "band", "mode")))
        self._album_draw_pictures(pictures)

    def _album_draw_pictures(self, pending: list[str]) -> None:
        """One picture per step keeps the window responsive."""
        self._album_photo_job = None
        while pending:
            local_id = pending.pop(0)
            position = self._album_tiles.get(local_id)
            tile, tile_h = self._album_tile_size
            photo = self._card_photo(local_id, tile, tile_h) if position else None
            if photo is not None:
                self.album_canvas.create_image(position[0] + tile // 2, position[1] + tile_h // 2, image=photo)
            if pending:
                self._album_photo_job = self.after(1, lambda: self._album_draw_pictures(pending))
                return

    def _album_hit(self, event) -> str:
        tile, tile_h = getattr(self, "_album_tile_size", (0, 0))
        return next((lid for lid, (x, y) in self._album_tiles.items()
                     if x <= event.x < x + tile and y <= event.y < y + tile_h + CAPTION_H), "")

    def _album_hover(self, event) -> None:
        local_id = self._album_hit(event)
        self.album_canvas.configure(cursor="hand2" if local_id else "")
        self.album_canvas.delete("hover")
        if local_id:
            (x, y), (tile, tile_h) = self._album_tiles[local_id], self._album_tile_size
            self.album_canvas.create_rectangle(x + 1, y + 1, x + tile - 2, y + tile_h - 2, outline=theme.ACCENT, width=3, tags="hover")

    def _album_clicked(self, event) -> None:
        local_id = self._album_hit(event)
        if not local_id:
            return
        if self._card_file(local_id):
            self.show_eqsl_card(local_id, ids=self._album_ids)
        elif not self._card_ready_to_load():
            self.configure_online_services()
        else:
            self._card_request(local_id, queued=True)
            self._album_render()
