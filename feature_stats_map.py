"""World map of worked locator fields for the statistics page (v0.26.0).

``StatsMapView`` is a plain ``tk.Frame`` (no LoggerApp mixin).  It draws the
embedded Natural Earth land outline (``feature_stats_mapdata``) on a canvas in
two projections:

* ``world``     – equirectangular / plate carrée world map,
* ``azimuthal`` – azimuthal equidistant map centred on the own QTH with
  distance rings and N/E/S/W marks (the classic "great-circle" map; straight
  lines from the centre are great circles, i.e. beam headings).

The projection math is kept in small pure functions so it can be tested
without a display.  All drawing happens on the Tk thread; land coordinates are
projected once per projection/home and only scaled on resize.
"""
from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Iterable, Sequence

import feature_stats_mapdata as mapdata
from ui_theme import theme

EARTH_RADIUS_KM = 6371.0088
HALF_CIRCUMFERENCE_KM = math.pi * EARTH_RADIUS_KM  # ~20015 km: antipode distance

PROJECTION_WORLD = "world"
PROJECTION_AZIMUTHAL = "azimuthal"

RESIZE_DEBOUNCE_MS = 120
DENSIFY_STEP_DEG = 2.0      # max lon/lat step before projecting into the azimuthal map
JUMP_LIMIT = 0.35           # projected step (rim radius = 1) treated as a jump across the antipode edge

BAND_ORDER = (
    "2190m", "630m", "560m", "160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m",
    "8m", "6m", "5m", "4m", "2m", "1.25m", "70cm", "33cm", "23cm", "13cm", "9cm", "6cm", "3cm",
)
# Mid-luminance colours: readable on the light and on the dark palette.
BAND_COLORS = {
    "2190m": "#6d4c41", "630m": "#795548", "560m": "#795548",
    "160m": "#8d6e63", "80m": "#8e44ad", "60m": "#5c6bc0", "40m": "#1e88e5", "30m": "#00acc1",
    "20m": "#43a047", "17m": "#9e9d24", "15m": "#fb8c00", "12m": "#d81b60", "10m": "#e53935",
    "8m": "#ff7043", "6m": "#f4b400", "5m": "#ffa726", "4m": "#a1887f", "2m": "#00897b",
    "1.25m": "#26a69a", "70cm": "#c0ca33", "33cm": "#7cb342", "23cm": "#ab47bc", "13cm": "#7e57c2",
}
FALLBACK_BAND_COLOR = "#78909c"

FONT_FAMILY = "Segoe UI"


# ---------------------------------------------------------------- projection math
def equirect_xy(lat: float, lon: float) -> tuple[float, float]:
    """Plate carrée in unit coordinates: x in [-1, 1] (east +), y in [-0.5, 0.5] (north +)."""
    return (max(-180.0, min(180.0, lon)) / 180.0, max(-90.0, min(90.0, lat)) / 180.0)


def distance_bearing(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """Great-circle distance (km) and initial bearing (degrees, 0 = north, 90 = east)."""
    phi0, phi = math.radians(lat0), math.radians(lat)
    dlon = math.radians(lon - lon0)
    dphi = phi - phi0
    a = math.sin(dphi / 2) ** 2 + math.cos(phi0) * math.cos(phi) * math.sin(dlon / 2) ** 2
    a = min(1.0, max(0.0, a))
    central = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    y = math.sin(dlon) * math.cos(phi)
    x = math.cos(phi0) * math.sin(phi) - math.sin(phi0) * math.cos(phi) * math.cos(dlon)
    bearing = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0 if (abs(x) > 1e-15 or abs(y) > 1e-15) else 0.0
    return central * EARTH_RADIUS_KM, bearing


def azimuthal_xy(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    """Azimuthal equidistant projection centred on (lat0, lon0).

    Unit coordinates: the centre is (0, 0), the antipode lies on the rim
    (radius 1 = ~20015 km), x grows to the east (right), y to the north (up).
    """
    km, bearing = distance_bearing(lat0, lon0, lat, lon)
    radius = min(1.0, km / HALF_CIRCUMFERENCE_KM)
    angle = math.radians(bearing)
    return radius * math.sin(angle), radius * math.cos(angle)


def antipode(lat: float, lon: float) -> tuple[float, float]:
    other = lon + 180.0
    if other > 180.0:
        other -= 360.0
    return -lat, other


def densify_ring(flat: Sequence[float], max_step: float = DENSIFY_STEP_DEG) -> list[tuple[float, float]]:
    """Closed lon/lat ring (flat list) -> point list with no step longer than ``max_step`` degrees."""
    points = [(float(flat[i]), float(flat[i + 1])) for i in range(0, len(flat) - 1, 2)]
    if len(points) < 2:
        return points
    out: list[tuple[float, float]] = []
    for index, (lon1, lat1) in enumerate(points):
        lon2, lat2 = points[(index + 1) % len(points)]
        out.append((lon1, lat1))
        steps = int(max(abs(lon2 - lon1), abs(lat2 - lat1)) / max_step)
        for step in range(1, steps + 1):
            t = step / (steps + 1)
            out.append((lon1 + (lon2 - lon1) * t, lat1 + (lat2 - lat1) * t))
    return out


def split_at_jumps(points: Sequence[tuple[float, float]], limit: float = JUMP_LIMIT,
                   closed: bool = True) -> list[list[tuple[float, float]]]:
    """Split a projected polyline wherever two neighbours are farther apart than ``limit``.

    For a closed ring the closing edge is checked too, and the last piece is
    joined to the first when that edge is no jump.  Returns one piece (the
    whole input) when nothing jumps.
    """
    if not points:
        return []
    limit_sq = limit * limit
    pieces: list[list[tuple[float, float]]] = [[points[0]]]
    for prev, cur in zip(points, points[1:]):
        if (cur[0] - prev[0]) ** 2 + (cur[1] - prev[1]) ** 2 > limit_sq:
            pieces.append([cur])
        else:
            pieces[-1].append(cur)
    if closed and len(pieces) > 1:
        first, last = points[0], points[-1]
        if (first[0] - last[0]) ** 2 + (first[1] - last[1]) ** 2 <= limit_sq:
            pieces[0] = pieces.pop() + pieces[0]
    return pieces


def ring_has_jump(points: Sequence[tuple[float, float]], limit: float = JUMP_LIMIT) -> bool:
    limit_sq = limit * limit
    count = len(points)
    for index in range(count):
        ax, ay = points[index]
        bx, by = points[(index + 1) % count]
        if (bx - ax) ** 2 + (by - ay) ** 2 > limit_sq:
            return True
    return False


def point_in_ring(lon: float, lat: float, ring: Sequence[tuple[float, float]]) -> bool:
    """Even-odd test in plain lon/lat space (Natural Earth rings are cut at the dateline)."""
    inside = False
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        if (y1 > lat) != (y2 > lat):
            cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < cross:
                inside = not inside
    return inside


def _ring_lonlat(flat: Sequence[int]) -> list[float]:
    scale = float(mapdata.SCALE)
    return [value / scale for value in flat]


def project_land(projection: str, home: tuple[float, float] | None) -> list[tuple[str, list[float]]]:
    """Projected land shapes in unit coordinates: (kind, flat xy) with kind
    ``fill`` (land polygon), ``hole`` (lake polygon), ``inverse`` (land ring that
    encloses the map's antipode: fill the disc, then this ring as water) or
    ``line`` (coast piece split at the antipode edge, outline only)."""
    shapes: list[tuple[str, list[float]]] = []
    if projection != PROJECTION_AZIMUTHAL or home is None:
        for kind, rings in (("fill", mapdata.LAND), ("hole", mapdata.LAKES)):
            for ring in rings:
                lonlat = _ring_lonlat(ring)
                flat: list[float] = []
                for i in range(0, len(lonlat) - 1, 2):
                    x, y = equirect_xy(lonlat[i + 1], lonlat[i])
                    flat.extend((x, y))
                shapes.append((kind, flat))
        return shapes

    lat0, lon0 = home
    anti_lat, anti_lon = antipode(lat0, lon0)
    for kind, rings in (("fill", mapdata.LAND), ("hole", mapdata.LAKES)):
        for ring in rings:
            dense = densify_ring(_ring_lonlat(ring))
            projected = [azimuthal_xy(lat, lon, lat0, lon0) for lon, lat in dense]
            if ring_has_jump(projected):
                for piece in split_at_jumps(projected):
                    if len(piece) >= 2:
                        shapes.append(("line", [value for point in piece for value in point]))
                continue
            flat = [value for point in projected for value in point]
            if point_in_ring(anti_lon, anti_lat, dense):
                shapes.append(("inverse" if kind == "fill" else "line", flat))
            else:
                shapes.append((kind, flat))
    return shapes


# ---------------------------------------------------------------- colour helpers
def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def mix_color(first: str, second: str, amount: float) -> str:
    a, b = _hex_rgb(first), _hex_rgb(second)
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * amount)) for x, y in zip(a, b))


def band_color(band: str) -> str:
    return BAND_COLORS.get(str(band or "").lower(), FALLBACK_BAND_COLOR)


def band_sort_key(band: str) -> tuple[int, str]:
    value = str(band or "").lower()
    try:
        return BAND_ORDER.index(value), value
    except ValueError:
        return len(BAND_ORDER) + (0 if value else 1), value


def marker_radius(count: int, size_factor: float = 1.0) -> float:
    """Marker radius in pixels, growing with sqrt(count)."""
    count = max(1, int(count or 1))
    return min(15.0, 2.6 + 1.25 * (math.sqrt(count) - 1.0)) * size_factor


def map_palette() -> dict[str, str]:
    card, text, accent = theme.CARD, theme.TEXT, theme.ACCENT
    water = mix_color(card, accent, 0.13)
    land = mix_color(mix_color(card, text, 0.10), "#a89a6a", 0.12)
    return {
        "bg": card, "water": water, "land": land,
        "coast": mix_color(land, text, 0.30),
        "grid": mix_color(water, text, 0.13),
        "ring": mix_color(water, text, 0.28),
        "text": text, "muted": theme.MUTED, "border": theme.BORDER,
        "home": text, "home_outline": card,
        "tip_bg": theme.CARD, "tip_border": theme.BORDER,
    }


# ---------------------------------------------------------------- widget
class StatsMapView(tk.Frame):
    """World map of locator fields; see module docstring."""

    def __init__(self, master, *, tr: Callable[[str], str] = lambda s: s, **kw):
        kw.setdefault("bg", theme.CARD)
        super().__init__(master, **kw)
        self._map_tr = tr
        self._map_points: list[dict] = []
        self._map_home: dict | None = None
        self._map_home_key: tuple[float, float] | None = None
        self._map_land_cache: dict[tuple, list[tuple[str, list[float]]]] = {}
        self._map_point_cache: dict[tuple, list[tuple[float, float]]] = {}
        self._map_hits: list[tuple[float, float, float, int]] = []
        self._map_layout: tuple | None = None
        self._map_resize_job = None
        self._map_hover_index: int | None = None
        self._map_drawn_size = (0, 0)
        self._map_legend_count = -1
        self._map_pal = map_palette()
        self.map_projection = tk.StringVar(value=PROJECTION_WORLD)

        self._map_font = tkfont.Font(family=FONT_FAMILY, size=8)
        self._map_font_bold = tkfont.Font(family=FONT_FAMILY, size=9, weight="bold")
        self._map_font_label = tkfont.Font(family=FONT_FAMILY, size=9, weight="bold")

        bar = tk.Frame(self, bg=theme.CARD)
        bar.pack(side="top", fill="x", pady=(0, 6))
        self.map_buttons: dict[str, tk.Radiobutton] = {}
        for value, label in ((PROJECTION_WORLD, "Weltkarte"), (PROJECTION_AZIMUTHAL, "Großkreiskarte")):
            button = tk.Radiobutton(
                bar, text=tr(label), value=value, variable=self.map_projection, indicatoron=False,
                command=self._map_on_projection, bg=theme.CARD, fg=theme.TEXT, selectcolor=theme.ACTIVE_BG,
                activebackground=theme.NAV_HOVER, activeforeground=theme.TEXT,
                disabledforeground=theme.DISABLED, relief="flat", overrelief="flat", borderwidth=1,
                highlightthickness=1, highlightbackground=theme.BORDER, padx=10, pady=3, cursor="hand2",
                font=(FONT_FAMILY, 9), offrelief="flat",
            )
            button.pack(side="left", padx=(0, 4))
            self.map_buttons[value] = button
        self.map_summary = tk.Label(bar, text="", bg=theme.CARD, fg=theme.MUTED, font=(FONT_FAMILY, 9))
        self.map_summary.pack(side="right")

        self.canvas = tk.Canvas(self, bg=theme.CARD, highlightthickness=0, borderwidth=0, width=600, height=320)
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._map_on_configure, add="+")
        self.canvas.bind("<Motion>", self._map_on_motion, add="+")
        self.canvas.bind("<Leave>", self._map_on_leave, add="+")
        self.bind("<Destroy>", self._map_on_destroy, add="+")
        self._map_update_controls()

    # ------------------------------------------------------------ public API
    def set_data(self, points: list[dict], home: dict | None) -> None:
        clean: list[dict] = []
        for point in points or ():
            try:
                lat, lon = float(point["lat"]), float(point["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                continue
            clean.append({**point, "lat": lat, "lon": lon, "count": max(1, int(point.get("count") or 1))})
        self._map_points = clean
        self._map_point_cache.clear()
        home_key = None
        if home:
            try:
                home_key = (float(home["lat"]), float(home["lon"]))
            except (KeyError, TypeError, ValueError):
                home_key = None
        if home_key != self._map_home_key:
            self._map_land_cache = {
                key: value for key, value in self._map_land_cache.items() if key[0] == PROJECTION_WORLD
            }
            self._map_drawn_size = (0, 0)
        self._map_home = dict(home) if home_key else None
        self._map_home_key = home_key
        self._map_update_controls()
        if (self._map_layout is not None and self._map_drawn_size == self._map_canvas_size()
                and self._map_layout[0] == self._map_active_projection()):
            self._map_draw_overlay()
        else:
            self._map_redraw()

    # ------------------------------------------------------------ events
    def _map_on_projection(self) -> None:
        self._map_hide_tip()
        self._map_redraw()

    def _map_on_configure(self, _event=None) -> None:
        if self._map_resize_job is not None:
            try:
                self.after_cancel(self._map_resize_job)
            except tk.TclError:
                pass
        # First layout draws at once (no blank map for 120 ms), later resizes are debounced.
        delay = 1 if self._map_layout is None else RESIZE_DEBOUNCE_MS
        self._map_resize_job = self.after(delay, self._map_resize_done)

    def _map_resize_done(self) -> None:
        self._map_resize_job = None
        if self._map_drawn_size != self._map_canvas_size():
            self._map_redraw()

    def _map_on_destroy(self, event) -> None:
        if event.widget is self and self._map_resize_job is not None:
            try:
                self.after_cancel(self._map_resize_job)
            except tk.TclError:
                pass
            self._map_resize_job = None

    def _map_on_motion(self, event) -> None:
        index = self._map_hit_test(event.x, event.y)
        if index is None:
            self._map_hide_tip()
            return
        self._map_show_tip(index, event.x, event.y)
        self._map_hover_index = index

    def _map_on_leave(self, _event=None) -> None:
        self._map_hide_tip()

    # ------------------------------------------------------------ state helpers
    def _map_canvas_size(self) -> tuple[int, int]:
        try:
            return int(self.canvas.winfo_width()), int(self.canvas.winfo_height())
        except tk.TclError:
            return 0, 0

    def _map_active_projection(self) -> str:
        if self.map_projection.get() == PROJECTION_AZIMUTHAL and self._map_home_key is not None:
            return PROJECTION_AZIMUTHAL
        return PROJECTION_WORLD

    def _map_update_controls(self) -> None:
        tr = self._map_tr
        az_button = self.map_buttons[PROJECTION_AZIMUTHAL]
        if self._map_home_key is None:
            az_button.configure(state="disabled")
            if self.map_projection.get() == PROJECTION_AZIMUTHAL:
                self.map_projection.set(PROJECTION_WORLD)
        else:
            az_button.configure(state="normal")
        parts = []
        if self._map_points:
            parts.append(tr("{fields} Felder · {qsos} QSOs").format(
                fields=len(self._map_points), qsos=sum(point["count"] for point in self._map_points)))
        if self._map_home_key is None:
            parts.append(tr("Für die Großkreiskarte fehlt der eigene Locator"))
        self.map_summary.configure(text="  ·  ".join(parts))

    def _map_land(self, projection: str) -> list[tuple[str, list[float]]]:
        key = (projection, self._map_home_key if projection == PROJECTION_AZIMUTHAL else None)
        shapes = self._map_land_cache.get(key)
        if shapes is None:
            shapes = project_land(projection, self._map_home_key if projection == PROJECTION_AZIMUTHAL else None)
            self._map_land_cache[key] = shapes
        return shapes

    def _map_projected_points(self, projection: str) -> list[tuple[float, float]]:
        key = (projection, self._map_home_key if projection == PROJECTION_AZIMUTHAL else None)
        cached = self._map_point_cache.get(key)
        if cached is None:
            if projection == PROJECTION_AZIMUTHAL and self._map_home_key is not None:
                lat0, lon0 = self._map_home_key
                cached = [azimuthal_xy(p["lat"], p["lon"], lat0, lon0) for p in self._map_points]
            else:
                cached = [equirect_xy(p["lat"], p["lon"]) for p in self._map_points]
            self._map_point_cache[key] = cached
        return cached

    def _map_to_px(self, flat: Sequence[float]) -> list[float]:
        _projection, cx, cy, scale = self._map_layout[:4]
        out = [0.0] * len(flat)
        out[0::2] = [cx + x * scale for x in flat[0::2]]
        out[1::2] = [cy - y * scale for y in flat[1::2]]
        return out

    # ------------------------------------------------------------ legend
    def _map_legend_items(self) -> list[tuple[str, str, str]]:
        """(kind, colour, label) in display order."""
        tr = self._map_tr
        bands = sorted({str(point.get("band") or "") for point in self._map_points}, key=band_sort_key)
        items = [("band", band_color(band), band or tr("ohne Band")) for band in bands]
        if self._map_points:
            items.append(("confirmed", "", tr("Bestätigt")))
            items.append(("worked", "", tr("Nur gearbeitet")))
        if self._map_home_key is not None:
            items.append(("home", "", "QTH"))
        return items

    def _map_legend_rows(self, width: int) -> list[list[tuple[str, str, str, int]]]:
        rows: list[list[tuple[str, str, str, int]]] = [[]]
        used = 8
        for kind, color, label in self._map_legend_items():
            item_width = 16 + self._map_font.measure(label) + 12
            if rows[-1] and used + item_width > width - 8:
                rows.append([])
                used = 8
            rows[-1].append((kind, color, label, item_width))
            used += item_width
        return [row for row in rows if row]

    def _map_draw_legend(self, rows, top: float) -> None:
        canvas, pal = self.canvas, self._map_pal
        y = top
        for row in rows:
            x = 8.0
            for kind, color, label, item_width in row:
                cy = y + 8
                if kind == "band":
                    canvas.create_oval(x, cy - 5, x + 10, cy + 5, fill=color, outline=color, tags=("legend",))
                elif kind == "confirmed":
                    canvas.create_oval(x, cy - 5, x + 10, cy + 5, fill=pal["muted"], outline=pal["muted"],
                                       tags=("legend",))
                elif kind == "worked":
                    canvas.create_oval(x + 1, cy - 4, x + 9, cy + 4, fill="", outline=pal["muted"], width=2,
                                       tags=("legend",))
                else:
                    self._map_draw_home_marker(x + 5, cy, 5, tags=("legend",))
                canvas.create_text(x + 15, cy, text=label, anchor="w", fill=pal["text"], font=self._map_font,
                                   tags=("legend",))
                x += item_width
            y += 18

    def _map_draw_home_marker(self, x: float, y: float, size: float, tags=("home",)) -> None:
        pal = self._map_pal
        self.canvas.create_polygon(
            x, y - size - 1, x + size, y, x, y + size + 1, x - size, y,
            fill=pal["home"], outline=pal["home_outline"], width=1.5, tags=tags,
        )

    # ------------------------------------------------------------ drawing
    def _map_redraw(self) -> None:
        canvas = self.canvas
        width, height = self._map_canvas_size()
        self._map_hide_tip()
        canvas.delete("all")
        self._map_layout = None
        self._map_hits = []
        if width < 40 or height < 40:
            return
        self._map_pal = pal = map_palette()
        canvas.configure(bg=pal["bg"])
        projection = self._map_active_projection()
        legend_rows = self._map_legend_rows(width)
        legend_h = 18 * len(legend_rows) + (6 if legend_rows else 0)
        avail_h = max(30, height - legend_h)

        if projection == PROJECTION_AZIMUTHAL:
            margin = 20
            radius = max(10.0, min(width, avail_h) / 2.0 - margin)
            cx, cy = width / 2.0, avail_h / 2.0
            self._map_layout = (projection, cx, cy, radius, (cx - radius, cy - radius, cx + radius, cy + radius))
        else:
            margin = 4
            map_w = min(width - 2 * margin, 2.0 * (avail_h - 2 * margin))
            map_w = max(20.0, map_w)
            cx, cy = width / 2.0, avail_h / 2.0
            scale = map_w / 2.0
            self._map_layout = (projection, cx, cy, scale, (cx - scale, cy - scale / 2, cx + scale, cy + scale / 2))

        self._map_draw_base(projection)
        self._map_draw_overlay(legend_rows=legend_rows, legend_top=avail_h + 4)
        self._map_drawn_size = (width, height)

    def _map_draw_base(self, projection: str) -> None:
        canvas, pal = self.canvas, self._map_pal
        _proj, cx, cy, scale, bounds = self._map_layout
        tags = ("base",)
        if projection == PROJECTION_AZIMUTHAL:
            canvas.create_oval(*bounds, fill=pal["water"], outline="", tags=tags)
        else:
            canvas.create_rectangle(*bounds, fill=pal["water"], outline="", tags=tags)
            for lon in range(-150, 180, 30):
                x = cx + lon / 180.0 * scale
                canvas.create_line(x, bounds[1], x, bounds[3], fill=pal["grid"], tags=tags)
            for lat in range(-60, 90, 30):
                y = cy - lat / 180.0 * scale
                canvas.create_line(bounds[0], y, bounds[2], y, fill=pal["grid"], width=1, tags=tags)

        shapes = self._map_land(projection)
        for kind, flat in shapes:
            if kind == "inverse":
                canvas.create_oval(*bounds, fill=pal["land"], outline="", tags=tags)
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["water"], outline=pal["coast"], tags=tags)
        for kind, flat in shapes:
            if kind == "fill":
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["land"], outline=pal["coast"], tags=tags)
        for kind, flat in shapes:
            if kind == "hole":
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["water"], outline=pal["coast"], tags=tags)
            elif kind == "line":
                canvas.create_line(*self._map_to_px(flat), fill=pal["coast"], tags=tags)

        if projection == PROJECTION_AZIMUTHAL:
            self._map_draw_rings(cx, cy, scale)
        else:
            canvas.create_rectangle(*bounds, fill="", outline=pal["ring"], tags=tags)

    def _map_draw_rings(self, cx: float, cy: float, radius: float) -> None:
        canvas, pal, tr = self.canvas, self._map_pal, self._map_tr
        tags = ("base", "rings")
        for bearing in range(0, 360, 30):
            angle = math.radians(bearing)
            canvas.create_line(cx, cy, cx + radius * math.sin(angle), cy - radius * math.cos(angle),
                               fill=pal["grid"], tags=tags)
        step_km = 2500 if radius >= 260 else 5000
        km = step_km
        while km < HALF_CIRCUMFERENCE_KM - 400:
            r = radius * km / HALF_CIRCUMFERENCE_KM
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=pal["ring"], tags=tags)
            label_angle = math.radians(18)
            canvas.create_text(cx + r * math.sin(label_angle), cy - r * math.cos(label_angle),
                               text=f"{km} km", anchor="sw", fill=pal["muted"],
                               font=self._map_font, tags=tags)
            km += step_km
        canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, outline=pal["ring"], width=1.5,
                           tags=tags)
        east = (tr("Ost") or "E")[:1].upper()
        for letter, dx, dy, anchor in (("N", 0, -1, "s"), (east, 1, 0, "w"), ("S", 0, 1, "n"), ("W", -1, 0, "e")):
            canvas.create_text(cx + dx * (radius + 4), cy + dy * (radius + 3), text=letter, anchor=anchor,
                               fill=pal["text"], font=self._map_font_label, tags=tags)

    def _map_draw_overlay(self, legend_rows=None, legend_top: float | None = None) -> None:
        """Points, home marker, legend and empty state (everything that depends on the data)."""
        canvas = self.canvas
        if self._map_layout is None:
            return
        self._map_hide_tip()
        canvas.delete("point", "home", "legend", "empty")
        if legend_rows is None:
            width, height = self._map_canvas_size()
            legend_rows = self._map_legend_rows(width)
            legend_h = 18 * len(legend_rows) + (6 if legend_rows else 0)
            if self._map_drawn_size != (width, height) or len(legend_rows) != self._map_legend_count:
                self._map_redraw()
                return
            legend_top = max(30, height - legend_h) + 4
        self._map_legend_count = len(legend_rows)
        projection, cx, cy, scale, bounds = self._map_layout
        pal = self._map_pal
        size_factor = max(0.75, min(1.4, (bounds[2] - bounds[0]) / 1100.0))
        projected = self._map_projected_points(projection)
        order = sorted(range(len(self._map_points)), key=lambda i: -self._map_points[i]["count"])
        hits: list[tuple[float, float, float, int]] = []
        create_oval = canvas.create_oval
        for index in order:
            point = self._map_points[index]
            ux, uy = projected[index]
            x, y = cx + ux * scale, cy - uy * scale
            r = marker_radius(point["count"], size_factor)
            color = band_color(point.get("band", ""))
            if point.get("confirmed"):
                create_oval(x - r, y - r, x + r, y + r, fill=color, outline=mix_color(color, "#000000", 0.35),
                            tags=("point",))
            else:
                create_oval(x - r, y - r, x + r, y + r, fill="", outline=color, width=2, tags=("point",))
            hits.append((x, y, r, index))
        self._map_hits = hits

        if self._map_home_key is not None:
            if projection == PROJECTION_AZIMUTHAL:
                hx, hy = cx, cy
            else:
                ux, uy = equirect_xy(*self._map_home_key)
                hx, hy = cx + ux * scale, cy - uy * scale
            self._map_draw_home_marker(hx, hy, 6)

        if legend_rows and legend_top is not None:
            self._map_draw_legend(legend_rows, legend_top)

        if not self._map_points:
            text = self._map_tr("Keine QSOs mit Locator im gewählten Zeitraum")
            label = canvas.create_text(cx, cy, text=text, fill=pal["text"], font=self._map_font_bold,
                                       tags=("empty",))
            x1, y1, x2, y2 = canvas.bbox(label)
            box = canvas.create_rectangle(x1 - 12, y1 - 7, x2 + 12, y2 + 7, fill=pal["bg"], outline=pal["border"],
                                          tags=("empty",))
            canvas.tag_lower(box, label)

    # ------------------------------------------------------------ hover tooltip
    def _map_hit_test(self, x: float, y: float) -> int | None:
        for px, py, r, index in reversed(self._map_hits):
            reach = r + 2.5
            if abs(px - x) <= reach and abs(py - y) <= reach and (px - x) ** 2 + (py - y) ** 2 <= reach * reach:
                return index
        return None

    def _map_tip_lines(self, point: dict) -> list[str]:
        tr = self._map_tr
        count = int(point.get("count") or 1)
        lines = [str(point.get("grid") or "").upper() or "—",
                 "1 QSO" if count == 1 else tr("{count} QSOs").format(count=count)]
        bands = point.get("bands") or {}
        if bands:
            ordered = sorted(bands.items(), key=lambda item: (-int(item[1] or 0), band_sort_key(item[0])))
            text = " · ".join(f"{band or '?'} {num}" for band, num in ordered[:6])
            if len(ordered) > 6:
                text += f" (+{len(ordered) - 6})"
            lines.append(tr("Bänder: {bands}").format(bands=text))
        calls = [str(call) for call in (point.get("calls") or [])[:5] if call]
        if calls:
            more = f" (+{count - len(calls)})" if count > len(calls) else ""
            lines.append(tr("Rufzeichen: {calls}").format(calls=", ".join(calls) + more))
        lines.append(tr("Bestätigt") if point.get("confirmed") else tr("Nur gearbeitet"))
        if self._map_home_key is not None:
            km, bearing = distance_bearing(self._map_home_key[0], self._map_home_key[1], point["lat"], point["lon"])
            lines.append(tr("Entfernung {km} km · Richtung {deg}°").format(
                km=f"{km:.0f}", deg=f"{bearing:.0f}"))
        return lines

    def _map_show_tip(self, index: int, x: float, y: float) -> None:
        canvas, pal = self.canvas, self._map_pal
        canvas.delete("tip")
        lines = self._map_tip_lines(self._map_points[index])
        title = canvas.create_text(0, 0, text=lines[0], anchor="nw", fill=pal["text"], font=self._map_font_bold,
                                   tags=("tip",))
        body = canvas.create_text(0, 18, text="\n".join(lines[1:]), anchor="nw", fill=pal["text"],
                                  font=self._map_font, tags=("tip",))
        x1, y1, x2, y2 = canvas.bbox("tip")
        tip_w, tip_h = x2 - x1 + 16, y2 - y1 + 12
        width, height = self._map_canvas_size()
        left = x + 14 if x + 14 + tip_w <= width else max(0, x - 14 - tip_w)
        top = y + 12 if y + 12 + tip_h <= height else max(0, y - 12 - tip_h)
        canvas.move(title, left + 8 - x1, top + 6 - y1)
        canvas.move(body, left + 8 - x1, top + 6 - y1)
        box = canvas.create_rectangle(left, top, left + tip_w, top + tip_h, fill=pal["tip_bg"],
                                      outline=pal["tip_border"], tags=("tip",))
        canvas.tag_lower(box, title)
        canvas.tag_raise("tip")
        canvas.tag_raise(title)
        canvas.tag_raise(body)

    def _map_hide_tip(self) -> None:
        self._map_hover_index = None
        try:
            self.canvas.delete("tip")
        except (tk.TclError, AttributeError):
            pass


def iter_land_rings() -> Iterable[Sequence[int]]:
    """All embedded rings (land + lakes) in tenths of a degree (for tests/tools)."""
    yield from mapdata.LAND
    yield from mapdata.LAKES
