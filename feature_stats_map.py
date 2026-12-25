"""World map of worked locator fields for the statistics page (v0.26.0).

``StatsMapView`` is a plain ``tk.Frame`` (no LoggerApp mixin).  It draws the
embedded Natural Earth land outline (``feature_stats_mapdata``) on a canvas in
two projections:

* ``world``     – equirectangular / plate carrée world map,
* ``azimuthal`` – azimuthal equidistant map centred on the own QTH with
  distance rings and N/E/S/W marks (the classic "great-circle" map; straight
  lines from the centre are great circles, i.e. beam headings).

The projection math is kept in small pure functions so it can be tested
without a display.  In the azimuthal map every land ring stays one polygon:
segments are densified adaptively near the antipode (where the projection
stretches along the rim), a step that still jumps across the disc is joined
along the rim, and a ring that encloses the antipode is drawn "inverse"
(land disc with the ring as water).  All drawing happens on the Tk thread; land coordinates are
projected once per projection/home and only scaled on resize.
"""
from __future__ import annotations

import colorsys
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
REFINE_STEP = 0.025         # adaptive densification: target projected step near the antipode
REFINE_MIN_DEG = 0.05       # ... but never halve a lon/lat segment below this length
REFINE_MAX_DEPTH = 8
RIM_NEAR = 0.98             # both ends of a remaining jump must lie this close to the rim
RIM_ARC_STEP = math.radians(1.0)
HOME_LAT_LIMIT = 89.999     # a home exactly on a pole has no defined bearings

BAND_ORDER = (
    "2190m", "630m", "560m", "160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m",
    "8m", "6m", "5m", "4m", "2m", "1.25m", "70cm", "33cm", "23cm", "13cm", "9cm", "6cm", "3cm",
    "1.25cm", "6mm", "4mm", "2.5mm", "2mm", "1mm", "submm",
)
# One distinct colour per ADIF band; relative luminance kept between ~0.16 and ~0.27 so every marker
# keeps >= 1.8:1 contrast against land and water of both the light and the dark palette (tested).
BAND_COLORS = {
    "2190m": "#a36246", "630m": "#c4564e", "560m": "#a47e30", "160m": "#98745b", "80m": "#a44aca", "60m": "#646cd2",
    "40m": "#1879da", "30m": "#048ea3", "20m": "#298e32", "17m": "#7d8413", "15m": "#cb6f05", "12m": "#df2271",
    "10m": "#da211b", "8m": "#e54d0c", "6m": "#b18805", "5m": "#7c743c", "4m": "#bd37b8", "2m": "#078877",
    "1.25m": "#2d9b64", "70cm": "#729b21", "33cm": "#4b7f30", "23cm": "#b565c5", "13cm": "#7d59cf", "9cm": "#377792",
    "6cm": "#708bc9", "3cm": "#8374e6", "1.25cm": "#ca61ab", "6mm": "#c46373", "4mm": "#0e8134", "2.5mm": "#4a8a75",
    "2mm": "#a65a80", "1mm": "#9071b3", "submm": "#767676",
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


def _lon_step(lon1: float, lon2: float) -> float:
    """Signed longitude difference lon1 -> lon2 the short way round (across the dateline if shorter)."""
    delta = lon2 - lon1
    if delta > 180.0:
        delta -= 360.0
    elif delta < -180.0:
        delta += 360.0
    return delta


def densify_ring(flat: Sequence[float], max_step: float = DENSIFY_STEP_DEG) -> list[tuple[float, float]]:
    """Closed lon/lat ring (flat list) -> point list with no step longer than ``max_step`` degrees.

    Steps that cross the dateline are interpolated the short way round (the
    longitudes of those points may leave [-180, 180]; the projection does not care).
    """
    points = [(float(flat[i]), float(flat[i + 1])) for i in range(0, len(flat) - 1, 2)]
    if len(points) < 2:
        return points
    out: list[tuple[float, float]] = []
    for index, (lon1, lat1) in enumerate(points):
        lon2, lat2 = points[(index + 1) % len(points)]
        dlon = _lon_step(lon1, lon2)
        out.append((lon1, lat1))
        steps = int(max(abs(dlon), abs(lat2 - lat1)) / max_step)
        for step in range(1, steps + 1):
            t = step / (steps + 1)
            out.append((lon1 + dlon * t, lat1 + (lat2 - lat1) * t))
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


def antipode_in_ring(lat: float, lon: float, ring: Sequence[tuple[float, float]]) -> bool:
    """point_in_ring for the map antipode; a point on the dateline is tested on both sides of the cut."""
    if abs(lon) >= 180.0 - 1e-9:
        return point_in_ring(179.99999, lat, ring) or point_in_ring(-179.99999, lat, ring)
    return point_in_ring(lon, lat, ring)


def is_cut_edge(lon1: float, lat1: float, lon2: float, lat2: float) -> bool:
    """Artificial edge of the Natural Earth data: along the dateline cut or along the south pole."""
    return (abs(lon1) >= 180.0 and abs(lon2) >= 180.0) or (lat1 <= -90.0 and lat2 <= -90.0)


def _ring_lonlat(flat: Sequence[int]) -> list[float]:
    scale = float(mapdata.SCALE)
    return [value / scale for value in flat]


def _ring_points(flat: Sequence[int]) -> list[tuple[float, float]]:
    scale = float(mapdata.SCALE)
    return [(flat[i] / scale, flat[i + 1] / scale) for i in range(0, len(flat) - 1, 2)]


def _coast_pieces(points: Sequence[tuple[float, float]], coast: Sequence[bool]) -> list[list[float]]:
    """Closed ring + per-edge flags (edge i = point i -> i+1) -> flat polylines of the flagged edges."""
    count = len(points)
    if count < 2 or not any(coast):
        return []
    if all(coast):
        ring = list(points) + [points[0]]
        return [[value for point in ring for value in point]]
    start = next(index for index in range(count) if not coast[index]) + 1  # first edge after a gap
    pieces: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for offset in range(count):
        index = (start + offset) % count
        if coast[index]:
            if not current:
                current.append(points[index])
            current.append(points[(index + 1) % count])
        elif current:
            pieces.append(current)
            current = []
    if current:
        pieces.append(current)
    return [[value for point in piece for value in point] for piece in pieces if len(piece) >= 2]


def _refine(project, a, pa, b, pb, depth: int, out: list) -> None:
    """Recursively halve the lon/lat segment a-b while its projection is a long step (near the antipode)."""
    if depth >= REFINE_MAX_DEPTH:
        return
    dlon = _lon_step(a[0], b[0])
    if max(abs(dlon), abs(b[1] - a[1])) <= REFINE_MIN_DEG:
        return
    if (pb[0] - pa[0]) ** 2 + (pb[1] - pa[1]) ** 2 <= REFINE_STEP * REFINE_STEP:
        return
    mid = (a[0] + dlon / 2.0, (a[1] + b[1]) / 2.0)
    pm = project(mid)
    _refine(project, a, pa, mid, pm, depth + 1, out)
    out.append(pm)
    _refine(project, mid, pm, b, pb, depth + 1, out)


def _rim_arc(pa: tuple[float, float], pb: tuple[float, float]) -> list[tuple[float, float]] | None:
    """Points along the rim between two projected points that both lie next to it (short way round)."""
    ra, rb = math.hypot(*pa), math.hypot(*pb)
    if ra < RIM_NEAR or rb < RIM_NEAR:
        return None
    ta, tb = math.atan2(pa[1], pa[0]), math.atan2(pb[1], pb[0])
    delta = (tb - ta + math.pi) % (2.0 * math.pi) - math.pi
    steps = max(1, int(math.ceil(abs(delta) / RIM_ARC_STEP)))
    arc = []
    for step in range(1, steps):
        t = step / steps
        r = ra + (rb - ra) * t
        angle = ta + delta * t
        arc.append((r * math.cos(angle), r * math.sin(angle)))
    return arc


def project_ring_azimuthal(flat: Sequence[int], lat0: float, lon0: float
                           ) -> tuple[list[tuple[float, float]], list[bool], bool]:
    """One embedded ring -> (projected closed ring, per-edge coast flags, closed_ok).

    The ring is densified (2° steps, then adaptively near the antipode until the
    projected steps are short).  Steps that still jump across the disc (the
    segment passes within ~0.05° of the antipode) are joined along the rim, so
    the ring stays one closed polygon.  ``closed_ok`` is False only when a jump
    could not be joined (both ends not at the rim).
    """
    raw = _ring_points(flat)
    # South-pole edges (Antarctica) collapse to one point on the sphere: drop them, the ring then
    # closes across the dateline (the short-way interpolation joins 180° and -180°).
    points = [point for point in raw if point[1] > -90.0] or raw

    def project(point):
        return azimuthal_xy(point[1], point[0], lat0, lon0)

    projected: list[tuple[float, float]] = []
    coast: list[bool] = []
    count = len(points)
    for index in range(count):
        a = points[index]
        b = points[(index + 1) % count]
        flag = not is_cut_edge(a[0], a[1], b[0], b[1])
        dlon = _lon_step(a[0], b[0])
        steps = int(max(abs(dlon), abs(b[1] - a[1])) / DENSIFY_STEP_DEG)
        samples = [a] + [(a[0] + dlon * (s / (steps + 1)), a[1] + (b[1] - a[1]) * (s / (steps + 1)))
                         for s in range(1, steps + 1)] + [(a[0] + dlon, b[1])]
        prev, prev_p = samples[0], project(samples[0])
        projected.append(prev_p)
        coast.append(flag)
        for sample in samples[1:]:
            sample_p = project(sample)
            extra: list[tuple[float, float]] = []
            _refine(project, prev, prev_p, sample, sample_p, 0, extra)
            if sample is not samples[-1]:
                extra.append(sample_p)
            projected.extend(extra)
            coast.extend([flag] * len(extra))
            prev, prev_p = sample, sample_p

    closed_ok = True
    limit_sq = JUMP_LIMIT * JUMP_LIMIT
    if any((projected[(i + 1) % len(projected)][0] - projected[i][0]) ** 2
           + (projected[(i + 1) % len(projected)][1] - projected[i][1]) ** 2 > limit_sq
           for i in range(len(projected))):
        joined: list[tuple[float, float]] = []
        joined_coast: list[bool] = []
        total = len(projected)
        for index in range(total):
            pa, pb = projected[index], projected[(index + 1) % total]
            joined.append(pa)
            joined_coast.append(coast[index])
            if (pb[0] - pa[0]) ** 2 + (pb[1] - pa[1]) ** 2 > limit_sq:
                arc = _rim_arc(pa, pb)
                if arc is None:
                    closed_ok = False
                    continue
                joined.extend(arc)
                joined_coast.extend([coast[index]] * len(arc))
        projected, coast = joined, joined_coast
    return projected, coast, closed_ok


def project_land(projection: str, home: tuple[float, float] | None) -> list[tuple[str, list[float]]]:
    """Projected land shapes in unit coordinates: (kind, flat xy).

    Polygons (drawn without outline): ``fill`` (land), ``hole`` (lake),
    ``inverse`` (land ring that encloses the map's antipode: fill the disc,
    then this ring as water).  ``coast`` pieces are the real coastlines (the
    artificial dateline / south-pole edges of the data are left out).  ``line``
    marks a ring that could not be drawn as a polygon (outline only) - with the
    rim joining this only happens for a lake around the antipode.
    """
    shapes: list[tuple[str, list[float]]] = []
    coasts: list[tuple[str, list[float]]] = []
    if projection != PROJECTION_AZIMUTHAL or home is None:
        for kind, rings in (("fill", mapdata.LAND), ("hole", mapdata.LAKES)):
            for ring in rings:
                points = [equirect_xy(lat, lon) for lon, lat in _ring_points(ring)]
                raw = _ring_points(ring)
                flags = [not is_cut_edge(*raw[i], *raw[(i + 1) % len(raw)]) for i in range(len(raw))]
                shapes.append((kind, [value for point in points for value in point]))
                coasts.extend(("coast", piece) for piece in _coast_pieces(points, flags))
        return shapes + coasts

    lat0, lon0 = home
    anti_lat, anti_lon = antipode(lat0, lon0)
    for kind, rings in (("fill", mapdata.LAND), ("hole", mapdata.LAKES)):
        for ring in rings:
            projected, flags, closed_ok = project_ring_azimuthal(ring, lat0, lon0)
            if not closed_ok:
                for piece in _coast_pieces(projected, flags):
                    for part in split_at_jumps(list(zip(piece[0::2], piece[1::2])), closed=False):
                        if len(part) >= 2:
                            coasts.append(("coast", [value for point in part for value in point]))
                shapes.append(("line", [value for point in projected for value in point]))
                continue
            flat = [value for point in projected for value in point]
            if antipode_in_ring(anti_lat, anti_lon, _ring_points(ring)):
                shapes.append(("inverse" if kind == "fill" else "line", flat))
            else:
                shapes.append((kind, flat))
            coasts.extend(("coast", piece) for piece in _coast_pieces(projected, flags))
    return shapes + coasts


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
    key = str(band or "").strip().lower()
    color = BAND_COLORS.get(key)
    if color is not None:
        return color
    if not key:
        return FALLBACK_BAND_COLOR
    # Unknown band names get their own stable colour (no two legend entries share the grey fallback).
    hue = (sum((index + 1) * ord(ch) for index, ch in enumerate(key)) * 47) % 360
    return _hls_hex(hue / 360.0, 0.42, 0.45)


def _hls_hex(hue: float, light: float, sat: float) -> str:
    return "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in colorsys.hls_to_rgb(hue, light, sat))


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


def relative_luminance(color: str) -> float:
    """WCAG relative luminance of a #rrggbb colour."""
    def channel(value: int) -> float:
        c = value / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _hex_rgb(color)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(first: str, second: str) -> float:
    high, low = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def palette_is_dark() -> bool:
    return relative_luminance(theme.CARD) < 0.2


def map_palette() -> dict[str, str]:
    card, text, accent = theme.CARD, theme.TEXT, theme.ACCENT
    dark = palette_is_dark()
    if dark:
        water = mix_color(card, accent, 0.12)
        land = mix_color(mix_color(card, text, 0.08), "#b8a46a", 0.18)
    else:
        # Light theme: warm sand land, clearly darker than the pale blue water (>= 1.35:1).
        water = mix_color(card, accent, 0.12)
        land = mix_color(mix_color(card, text, 0.12), "#b9a36a", 0.50)
    return {
        "bg": card, "water": water, "land": land, "dark": "1" if dark else "",
        "coast": mix_color(land, text, 0.30 if dark else 0.35),
        "grid": mix_color(water, text, 0.13),
        "ring": mix_color(water, text, 0.28),
        "text": text, "muted": theme.MUTED, "border": theme.BORDER,
        "home": text, "home_outline": card,
        "tip_bg": theme.CARD, "tip_border": theme.BORDER,
    }


def worked_ring_color(color: str, pal: dict[str, str]) -> str:
    """Outline colour of a 'worked only' ring marker: darker on the light map, as is on the dark map."""
    return color if pal.get("dark") else mix_color(color, "#000000", 0.25)


# ---------------------------------------------------------------- input validation
def _finite(value) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def clean_home(home) -> tuple[float, float] | None:
    """Home dict -> (lat, lon) with lat clamped off the poles and lon in [-180, 180); None when unusable."""
    if not isinstance(home, dict):
        return None
    lat, lon = _finite(home.get("lat")), _finite(home.get("lon"))
    if lat is None or lon is None or not -90.0 <= lat <= 90.0:
        return None
    lat = max(-HOME_LAT_LIMIT, min(HOME_LAT_LIMIT, lat))
    lon = (lon + 180.0) % 360.0 - 180.0
    return lat, lon


def clean_point(point) -> dict | None:
    """Validated copy of one map point, or None when it cannot be drawn.

    ``lat``/``lon`` must be finite and in range, ``count`` a finite number
    (missing = 1), ``bands`` a dict of finite counts (bad entries dropped),
    ``calls`` a list/tuple (anything else is ignored), optional ``call_count``
    (number of unique calls) a finite number >= 0.
    """
    if not isinstance(point, dict):
        return None
    lat, lon = _finite(point.get("lat")), _finite(point.get("lon"))
    if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    raw_count = point.get("count")
    if raw_count is None or raw_count == "":
        count = 1
    else:
        number = _finite(raw_count)
        if number is None:
            return None
        count = max(1, int(number))
    bands: dict[str, int] = {}
    raw_bands = point.get("bands")
    if isinstance(raw_bands, dict):
        for band, value in raw_bands.items():
            number = _finite(value)
            if number is not None and number >= 0:
                bands[str(band or "")] = int(number)
    calls: list[str] = []
    raw_calls = point.get("calls")
    if isinstance(raw_calls, (list, tuple)):
        for call in raw_calls:
            text = str(call).strip() if call is not None else ""
            if text and text not in calls:
                calls.append(text)
    clean = {**point, "lat": lat, "lon": lon, "count": count, "bands": bands, "calls": calls,
             "band": str(point.get("band") or ""), "grid": str(point.get("grid") or ""),
             "confirmed": bool(point.get("confirmed"))}
    call_count = _finite(point.get("call_count")) if point.get("call_count") is not None else None
    if call_count is not None and call_count >= 0:
        clean["call_count"] = int(call_count)
    else:
        clean.pop("call_count", None)
    return clean


_LAST_LOGGED: dict[str, str] = {}


def _log_quietly(where: str, exc: BaseException) -> None:
    """One changed-only startup.log line per failing map callback; never raises."""
    line = f"Statistik-Karte: {where} fehlgeschlagen: {type(exc).__name__}: {exc}"
    if _LAST_LOGGED.get(where) == line:
        return
    _LAST_LOGGED[where] = line
    try:
        from app_common import write_startup_log
        write_startup_log(line)
    except Exception:  # noqa: BLE001 - logging must never break the UI
        return


# ---------------------------------------------------------------- widget
class StatsMapView(tk.Frame):
    """World map of locator fields; see module docstring."""

    def __init__(self, master, *, tr: Callable[[str], str] = lambda s: s,
                 number_format: Callable[[int], str] | None = None, **kw):
        kw.setdefault("bg", theme.CARD)
        super().__init__(master, **kw)
        self._map_tr = tr
        self._map_number_format = number_format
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
        """Replace the drawn points and home.  Bad points are dropped, never raised on."""
        if not isinstance(points, (list, tuple)):
            points = []
        clean: list[dict] = []
        for point in points:
            cleaned = clean_point(point)
            if cleaned is not None:
                clean.append(cleaned)
        self._map_points = clean
        self._map_point_cache.clear()
        home_key = clean_home(home)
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

    # ------------------------------------------------------------ number formatting
    def _map_language(self) -> str:
        owner = getattr(self._map_tr, "__self__", None)
        language = getattr(owner, "language", None)
        if isinstance(language, str) and language:
            return "en" if language == "en" else "de"
        try:
            return "en" if self._map_tr("Weltkarte") != "Weltkarte" else "de"
        except Exception:  # noqa: BLE001 - a broken translator must not break the map
            return "de"

    def _map_number(self, value) -> str:
        """Integer with the page's thousands separator (German '.', English ',')."""
        if self._map_number_format is not None:
            try:
                return str(self._map_number_format(value))
            except Exception:  # noqa: BLE001 - fall back to the built-in format
                pass
        text = f"{int(round(float(value))):,}"
        return text if self._map_language() == "en" else text.replace(",", ".")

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
        try:
            self._map_on_motion_unsafe(event)
        except Exception as exc:  # noqa: BLE001 - Tk callback: log quietly, keep the UI alive
            _log_quietly("Tooltip", exc)
            self._map_hide_tip()

    def _map_on_motion_unsafe(self, event) -> None:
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
            parts.append(tr("{fields} Felder · {qsos} QSOs mit Locator").format(
                fields=self._map_number(len(self._map_points)),
                qsos=self._map_number(sum(point["count"] for point in self._map_points))))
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
        try:
            self._map_redraw_unsafe()
        except Exception as exc:  # noqa: BLE001 - Tk callback: log quietly, keep the UI alive
            _log_quietly("Zeichnen", exc)

    def _map_redraw_unsafe(self) -> None:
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
        self._map_draw_overlay_unsafe(legend_rows=legend_rows, legend_top=avail_h + 4)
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

        # Polygons carry no coast outline (that would draw the dateline / south-pole cuts of the data as
        # seams); land polygons are outlined in their own colour so neighbours meet without a gap, and the
        # real coastlines are drawn on top as separate lines.
        shapes = self._map_land(projection)
        for kind, flat in shapes:
            if kind == "inverse":
                canvas.create_oval(*bounds, fill=pal["land"], outline="", tags=tags)
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["water"], outline="", tags=tags)
        for kind, flat in shapes:
            if kind == "fill":
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["land"], outline=pal["land"], tags=tags)
        for kind, flat in shapes:
            if kind == "hole":
                canvas.create_polygon(*self._map_to_px(flat), fill=pal["water"], outline=pal["water"], tags=tags)
        for kind, flat in shapes:
            if kind == "coast" and len(flat) >= 4:
                canvas.create_line(*self._map_to_px(flat), fill=pal["coast"], tags=tags + ("coast",))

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
        try:
            self._map_draw_overlay_unsafe(legend_rows, legend_top)
        except Exception as exc:  # noqa: BLE001 - never let bad data break the statistics page
            _log_quietly("Punkte", exc)

    def _map_draw_overlay_unsafe(self, legend_rows=None, legend_top: float | None = None) -> None:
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
                create_oval(x - r, y - r, x + r, y + r, fill="", outline=worked_ring_color(color, pal), width=2,
                            tags=("point",))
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
                 "1 QSO" if count == 1 else tr("{count} QSOs").format(count=self._map_number(count))]
        bands = point.get("bands") or {}
        if bands:
            ordered = sorted(bands.items(), key=lambda item: (-int(item[1] or 0), band_sort_key(item[0])))
            text = " · ".join(f"{band or '?'} {num}" for band, num in ordered[:6])
            if len(ordered) > 6:
                text += f" (+{len(ordered) - 6})"
            lines.append(tr("Bänder: {bands}").format(bands=text))
        all_calls = point.get("calls") if isinstance(point.get("calls"), (list, tuple)) else []
        calls = [str(call) for call in all_calls[:5] if call]
        if calls:
            # "+N" counts further unique calls: from call_count when the data provides it, else only the
            # extra entries of the list itself (the QSO count is no call count).
            total = point.get("call_count")
            unique = total if isinstance(total, int) and not isinstance(total, bool) else len(all_calls)
            text = ", ".join(calls)
            if unique > len(calls):
                text += " " + tr("(+{n} weitere)").format(n=self._map_number(unique - len(calls)))
            lines.append(tr("Rufzeichen: {calls}").format(calls=text))
        lines.append(tr("Bestätigt") if point.get("confirmed") else tr("Nur gearbeitet"))
        if self._map_home_key is not None:
            km, bearing = distance_bearing(self._map_home_key[0], self._map_home_key[1], point["lat"], point["lon"])
            lines.append(tr("Entfernung {km} km · Richtung {deg}°").format(
                km=self._map_number(km), deg=f"{bearing:.0f}"))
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
