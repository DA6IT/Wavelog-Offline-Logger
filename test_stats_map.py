"""Tests for the statistics world map (feature_stats_map, v0.26.0)."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import tempfile
import time
import tkinter as tk
from unittest import TestCase, main, mock, skipIf

import feature_stats_map as fmap
import feature_stats_mapdata as mapdata
import ui_theme
import xota
from feature_stats_map import (
    HALF_CIRCUMFERENCE_KM, PROJECTION_AZIMUTHAL, PROJECTION_WORLD, StatsMapView, antipode, azimuthal_xy,
    clean_home, clean_point, densify_ring, distance_bearing, equirect_xy, marker_radius, point_in_ring,
    project_land, split_at_jumps,
)

HOME = (51.395833333333336, 6.375)  # JO31EJ (centre of the subsquare)

# Homes from the map review whose great-circle map lost whole continents (rings with a jump became lines).
REVIEW_HOMES = ("RF80", "RE78", "GF05", "FH17", "OM89", "OK03", "OJ03", "JQ68", "GP47", "CP19", "IQ50", "IN80")


def _poly_points(flat):
    return list(zip(flat[0::2], flat[1::2]))


def _inside_projected(x, y, flat, cache):
    entry = cache.get(id(flat))
    if entry is None:
        xs, ys = flat[0::2], flat[1::2]
        entry = cache[id(flat)] = ((min(xs), max(xs), min(ys), max(ys)), _poly_points(flat))
    (x1, x2, y1, y2), points = entry
    if not (x1 <= x <= x2 and y1 <= y <= y2):
        return False
    return point_in_ring(x, y, points)


def drawn_is_land(shapes, x, y, cache) -> bool:
    """Land/water at a projected point, following the drawing order of StatsMapView."""
    land = False
    for kind, flat in shapes:
        if kind == "inverse":
            land = not _inside_projected(x, y, flat, cache)
    for kind, flat in shapes:
        if kind == "fill" and _inside_projected(x, y, flat, cache):
            land = True
    for kind, flat in shapes:
        if kind == "hole" and _inside_projected(x, y, flat, cache):
            land = False
    return land


_LONLAT_LAND = [fmap._ring_points(ring) for ring in mapdata.LAND]
_LONLAT_LAKES = [fmap._ring_points(ring) for ring in mapdata.LAKES]


def lonlat_is_land(lat, lon) -> bool:
    land = any(point_in_ring(lon, lat, ring) for ring in _LONLAT_LAND)
    return land and not any(point_in_ring(lon, lat, ring) for ring in _LONLAT_LAKES)


def _near_coast(lat, lon, limit=0.5) -> bool:
    """True when (lat, lon) lies within ``limit`` degrees of a ring edge (densified edges differ there)."""
    for ring in _LONLAT_LAND + _LONLAT_LAKES:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if min(y1, y2) - limit > lat or max(y1, y2) + limit < lat:
                continue
            if min(x1, x2) - limit > lon or max(x1, x2) + limit < lon:
                continue
            dx, dy = x2 - x1, y2 - y1
            t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((lon - x1) * dx + (lat - y1) * dy) / (dx * dx + dy * dy)))
            if math.hypot(x1 + t * dx - lon, y1 + t * dy - lat) < limit:
                return True
    return False


_SAMPLES = [(lat + 0.37, lon + 0.21) for lat in range(-85, 86, 10) for lon in range(-180, 180, 20)
            if not _near_coast(lat + 0.37, lon + 0.21)]
_SAMPLE_TRUTH = [lonlat_is_land(lat, lon) for lat, lon in _SAMPLES]


def _display_available() -> bool:
    try:
        root = tk.Tk()
    except tk.TclError:
        return False
    root.destroy()
    return True


_HAS_DISPLAY = _display_available()


class ProjectionMathTests(TestCase):
    def test_equirect_corners_and_centre(self):
        self.assertEqual(equirect_xy(0, 0), (0.0, 0.0))
        self.assertEqual(equirect_xy(90, 180), (1.0, 0.5))
        self.assertEqual(equirect_xy(-90, -180), (-1.0, -0.5))
        x, y = equirect_xy(*HOME)
        self.assertAlmostEqual(x, 6.375 / 180)
        self.assertAlmostEqual(y, HOME[0] / 180)

    def test_home_constant_is_jo31ej(self):
        self.assertAlmostEqual(HOME[0], 51.396, places=3)
        self.assertEqual(HOME[1], 6.375)
        lat, lon = xota.maidenhead_coordinates("JO31EJ")
        self.assertAlmostEqual(lat, HOME[0], places=9)
        self.assertAlmostEqual(lon, HOME[1], places=9)

    def test_home_maps_to_centre(self):
        x, y = azimuthal_xy(*HOME, *HOME)
        self.assertAlmostEqual(x, 0.0, places=9)
        self.assertAlmostEqual(y, 0.0, places=9)

    def test_antipode_lies_on_rim(self):
        lat, lon = antipode(*HOME)
        self.assertAlmostEqual(lat, -HOME[0])
        self.assertAlmostEqual(lon, -173.625)
        km, _bearing = distance_bearing(*HOME, lat, lon)
        self.assertAlmostEqual(km, 20015, delta=5)
        self.assertAlmostEqual(HALF_CIRCUMFERENCE_KM, 20015, delta=5)
        x, y = azimuthal_xy(lat, lon, *HOME)
        self.assertAlmostEqual(math.hypot(x, y), 1.0, places=6)

    def test_bearings_and_directions(self):
        # Due east of home on the same parallel: right of centre (initial bearing a bit north of 90°).
        x, y = azimuthal_xy(HOME[0], HOME[1] + 20, *HOME)
        self.assertGreater(x, 0.05)
        self.assertGreater(x, abs(y))
        x, y = azimuthal_xy(HOME[0] + 10, HOME[1], *HOME)  # north: straight up
        self.assertAlmostEqual(x, 0.0, places=9)
        self.assertGreater(y, 0)
        x, y = azimuthal_xy(HOME[0] - 10, HOME[1], *HOME)  # south: straight down
        self.assertLess(y, 0)
        x, _y = azimuthal_xy(HOME[0], HOME[1] - 20, *HOME)  # west: left
        self.assertLess(x, 0)
        _km, bearing = distance_bearing(0, 0, 0, 10)
        self.assertAlmostEqual(bearing, 90.0, places=6)
        _km, bearing = distance_bearing(0, 0, -10, 0)
        self.assertAlmostEqual(bearing, 180.0, places=6)

    def test_known_distance_radius_is_linear(self):
        # JO31EJ -> Sydney (QF56) roughly 16 500 km; projected radius = distance / 20015 km.
        km, bearing = distance_bearing(*HOME, -33.87, 151.21)
        self.assertAlmostEqual(km, 16500, delta=250)
        self.assertTrue(40 < bearing < 90)
        x, y = azimuthal_xy(-33.87, 151.21, *HOME)
        self.assertAlmostEqual(math.hypot(x, y), km / HALF_CIRCUMFERENCE_KM, places=6)

    def test_marker_radius_grows_with_sqrt(self):
        self.assertLess(marker_radius(1), marker_radius(4))
        self.assertAlmostEqual(marker_radius(4) - marker_radius(1), 1.25, places=6)
        self.assertLessEqual(marker_radius(100000), 15.0)


class SegmentTests(TestCase):
    def test_split_without_jump_returns_one_piece(self):
        points = [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)]
        self.assertEqual(split_at_jumps(points, 0.35), [points])

    def test_split_at_rim_jump_and_join_closing_edge(self):
        points = [(0.9, 0.0), (0.95, 0.1), (-0.95, 0.1), (-0.9, 0.0), (-0.9, -0.1), (0.9, -0.1)]
        pieces = split_at_jumps(points, 0.35, closed=True)
        # Two jumps (0.95 -> -0.95 and -0.9 -> 0.9): closing edge (0.9,-0.1)->(0.9,0) is no jump, so the
        # last piece is joined to the first one.
        self.assertEqual(len(pieces), 2)
        self.assertEqual(pieces[0], [(0.9, -0.1), (0.9, 0.0), (0.95, 0.1)])
        self.assertEqual(pieces[1], [(-0.95, 0.1), (-0.9, 0.0), (-0.9, -0.1)])
        self.assertEqual(sum(len(piece) for piece in pieces), len(points))
        open_pieces = split_at_jumps(points, 0.35, closed=False)
        self.assertEqual(len(open_pieces), 3)

    def test_densify_limits_step(self):
        dense = densify_ring([0, 0, 10, 0, 10, 1], 2.0)
        self.assertEqual(dense[0], (0.0, 0.0))
        for (x1, y1), (x2, y2) in zip(dense, dense[1:] + dense[:1]):
            self.assertLessEqual(max(abs(x2 - x1), abs(y2 - y1)), 2.0 + 1e-9)

    def test_point_in_ring(self):
        square = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(point_in_ring(5, 5, square))
        self.assertFalse(point_in_ring(15, 5, square))

    def test_azimuthal_land_has_no_jumps_inside_polygons(self):
        # For JO31 the antipode is open sea: every land ring must project as a plain polygon.
        shapes = project_land(PROJECTION_AZIMUTHAL, HOME)
        kinds = {kind for kind, _flat in shapes}
        self.assertIn("fill", kinds)
        self.assertNotIn("inverse", kinds)
        for kind, flat in shapes:
            for value in flat:
                self.assertLessEqual(abs(value), 1.0 + 1e-9)
            if kind in ("fill", "hole"):
                points = list(zip(flat[0::2], flat[1::2]))
                self.assertFalse(fmap.ring_has_jump(points))

    def test_antipode_inside_land_is_drawn_inverse(self):
        # Home in the Pacific (KH6, BL11): the antipode lies in southern Africa (Botswana).  The
        # Afro-Eurasian ring must be the one 'inverse' polygon; no big ring may fall back to an outline.
        home = (21.3, -157.9)
        shapes = project_land(PROJECTION_AZIMUTHAL, home)
        polygons = [(kind, flat) for kind, flat in shapes if kind != "coast"]
        self.assertEqual(len(polygons), len(mapdata.LAND) + len(mapdata.LAKES))
        biggest = max(range(len(mapdata.LAND)), key=lambda i: len(mapdata.LAND[i]))
        self.assertEqual(polygons[biggest][0], "inverse")
        self.assertEqual([kind for kind, _flat in polygons].count("inverse"), 1)
        for kind, flat in polygons:
            self.assertNotEqual(kind, "line")
            self.assertFalse(fmap.ring_has_jump(_poly_points(flat)))
        # Home near the north pole: Antarctica encloses the antipode -> inverse, no polygon jumps across.
        north = clean_home({"lat": 90.0, "lon": 0.0})
        kinds = []
        for kind, flat in project_land(PROJECTION_AZIMUTHAL, north):
            kinds.append(kind)
            if kind in ("fill", "hole", "inverse"):
                self.assertFalse(fmap.ring_has_jump(_poly_points(flat)))
        self.assertEqual(kinds.count("inverse"), 1)
        self.assertNotIn("line", kinds)

    def test_review_homes_keep_every_fill(self):
        for grid in REVIEW_HOMES:
            home = xota.maidenhead_coordinates(grid)
            with self.subTest(home=grid):
                shapes = project_land(PROJECTION_AZIMUTHAL, home)
                polygons = [(kind, flat) for kind, flat in shapes if kind != "coast"]
                self.assertEqual(len(polygons), len(mapdata.LAND) + len(mapdata.LAKES))
                for index, (kind, flat) in enumerate(polygons):
                    if len(flat) // 2 > 100:
                        self.assertNotEqual(kind, "line", f"ring {index} lost its fill")
                    if kind in ("fill", "hole", "inverse"):
                        self.assertFalse(fmap.ring_has_jump(_poly_points(flat)))
                        for value in flat:
                            self.assertLessEqual(abs(value), 1.0 + 1e-9)

    def test_projected_land_matches_lonlat_land(self):
        # Every sample point of a 10°x20° grid is land on the map exactly when it is land in the data.
        homes = {"RF80": None, "GF05": None, "OM89": None, "OJ03": None, "JQ68": None, "BL11": None,
                 "JO31EJ": None, "NPOLE": (90.0, 0.0), "SPOLE": (-90.0, 0.0), "DATELINE": (0.0, 180.0)}
        for name, raw in homes.items():
            home = clean_home({"lat": raw[0], "lon": raw[1]}) if raw else xota.maidenhead_coordinates(name)
            shapes = project_land(PROJECTION_AZIMUTHAL, home)
            cache: dict = {}
            wrong = []
            for (lat, lon), truth in zip(_SAMPLES, _SAMPLE_TRUTH):
                x, y = azimuthal_xy(lat, lon, *home)
                if drawn_is_land(shapes, x, y, cache) != truth:
                    wrong.append((lat, lon, truth))
            with self.subTest(home=name):
                self.assertEqual(wrong, [])

    def test_adaptive_densify_keeps_steps_short_near_antipode(self):
        # RF80 (ZL): the antipode lies in central Spain, 1-3° from the coast of the big ring.
        home = xota.maidenhead_coordinates("RF80")
        biggest = max(mapdata.LAND, key=len)
        projected, flags, closed_ok = fmap.project_ring_azimuthal(biggest, *home)
        self.assertTrue(closed_ok)
        self.assertEqual(len(projected), len(flags))
        steps = [math.dist(a, b) for a, b in zip(projected, projected[1:] + projected[:1])]
        self.assertLess(max(steps), fmap.JUMP_LIMIT)
        self.assertLess(len(projected), 6 * len(biggest) // 2)

    def test_edge_through_the_antipode_is_joined_along_the_rim(self):
        # Home (0, 10): antipode (0, -170) lies exactly on the southern edge of this small ring.
        ring = (-1750, 0, -1650, 0, -1650, 50, -1750, 50)
        projected, _flags, closed_ok = fmap.project_ring_azimuthal(ring, 0.0, 10.0)
        self.assertTrue(closed_ok)
        self.assertFalse(fmap.ring_has_jump(projected))
        self.assertGreater(max(math.hypot(x, y) for x, y in projected), 0.999)
        arc = fmap._rim_arc((0.999, 0.0), (0.0, 0.999))
        self.assertTrue(arc)
        for x, y in arc:
            self.assertAlmostEqual(math.hypot(x, y), 0.999, places=6)
            self.assertGreater(x, 0)
            self.assertGreater(y, 0)
        self.assertIsNone(fmap._rim_arc((0.5, 0.0), (-0.999, 0.0)))

    def test_world_land_matches_embedded_rings(self):
        shapes = project_land(PROJECTION_WORLD, None)
        polygons = [kind for kind, _flat in shapes if kind != "coast"]
        self.assertEqual(len(polygons), len(mapdata.LAND) + len(mapdata.LAKES))
        self.assertGreater(len(shapes) - len(polygons), 100)

    def test_coastlines_skip_dateline_and_south_pole_cuts(self):
        self.assertTrue(fmap.is_cut_edge(180.0, 65.0, 180.0, 69.0))
        self.assertTrue(fmap.is_cut_edge(-180.0, -84.7, -180.0, -90.0))
        self.assertTrue(fmap.is_cut_edge(180.0, -90.0, -180.0, -90.0))
        self.assertFalse(fmap.is_cut_edge(179.4, -16.1, 180.0, -16.1))
        # World map: no coast segment may run along the map border (lon ±180 / lat -90).
        for kind, flat in project_land(PROJECTION_WORLD, None):
            if kind != "coast":
                continue
            points = _poly_points(flat)
            for (x1, y1), (x2, y2) in zip(points, points[1:]):
                self.assertFalse(abs(x1) >= 1.0 and abs(x2) >= 1.0)
                self.assertFalse(y1 <= -0.5 and y2 <= -0.5)
        # Great-circle map: the Antarctic ring has no spike to the south pole any more and the coast
        # pieces never contain the dateline cut of Chukotka (both halves end on 180°).
        home = HOME
        pole = azimuthal_xy(-90.0, 0.0, *home)
        for kind, flat in project_land(PROJECTION_AZIMUTHAL, home):
            for point in _poly_points(flat):
                self.assertGreater(math.dist(point, pole), 1e-6)
        chukotka = [ring for ring in mapdata.LAND if 1800 in ring[0::2] and min(ring[1::2]) > 600]
        self.assertTrue(chukotka)
        _projected, flags, _ok = fmap.project_ring_azimuthal(chukotka[0], *home)
        self.assertIn(False, flags)
        pieces = fmap._coast_pieces([(0, 0), (1, 0), (1, 1), (0, 1)], [True, False, True, True])
        self.assertEqual(pieces, [[1, 1, 0, 1, 0, 0, 1, 0]])


class MapDataTests(TestCase):
    def test_polygon_count_and_ranges(self):
        self.assertGreater(len(mapdata.LAND), 100)
        self.assertGreaterEqual(len(mapdata.LAKES), 1)
        self.assertEqual(mapdata.SCALE, 10)
        total = 0
        for ring in fmap.iter_land_rings():
            self.assertEqual(len(ring) % 2, 0)
            self.assertGreaterEqual(len(ring), 6)
            for lon in ring[0::2]:
                self.assertTrue(-1800 <= lon <= 1800)
            for lat in ring[1::2]:
                self.assertTrue(-900 <= lat <= 900)
            total += len(ring) // 2
        self.assertGreater(total, 3000)

    def test_module_is_small_and_documents_source(self):
        path = mapdata.__file__
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertLess(len(text.encode("utf-8")), 150_000)
        self.assertIn("naturalearth", text.lower().replace(" ", "").replace("-", ""))
        self.assertIn("public domain", text)
        self.assertIn("scripts/gen_stats_mapdata.py", text)

    def test_source_is_pinned_with_checksum(self):
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(mapdata.__file__)), "scripts", "gen_stats_mapdata.py")
        spec = importlib.util.spec_from_file_location("gen_stats_mapdata", path)
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        with open(mapdata.__file__, encoding="utf-8") as handle:
            header = "".join(handle.readline() for _ in range(6))
        self.assertRegex(gen.SOURCE_TAG, r"^v\d+\.\d+\.\d+$")
        self.assertIn(f"/natural-earth-vector/{gen.SOURCE_TAG}/geojson/", gen.SOURCE_URL)
        self.assertNotIn("/master/", gen.SOURCE_URL)
        self.assertIn(f"release {gen.SOURCE_TAG}, {gen.SOURCE_URL}", header)
        self.assertIn(f"# Source SHA-256: {gen.SOURCE_SHA256}", header)
        self.assertRegex(gen.SOURCE_SHA256, r"^[0-9a-f]{64}$")
        # The generator refuses an unexpected source file and is deterministic for a given input.
        geojson = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {
            "type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]}}]}
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "land.geojson")
            with open(src, "w", encoding="utf-8") as handle:
                json.dump(geojson, handle)
            out = os.path.join(tmp, "out.py")
            with mock.patch("builtins.print"):
                self.assertEqual(gen.main(["gen", src, out]), 1)
                self.assertFalse(os.path.exists(out))
                self.assertEqual(gen.main(["gen", src, out, "--allow-other-source"]), 0)
            with open(src, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            with open(out, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn(f"# Source SHA-256: {digest}", text)
            self.assertIn("LAND = (\n    (0,0,100,0,100,100,0,100,),\n)", text)

    def test_europe_is_land(self):
        # Sanity check of the data orientation: JO31 lies inside a land ring, the mid-Atlantic does not.
        rings = [[(r[i] / 10, r[i + 1] / 10) for i in range(0, len(r), 2)] for r in mapdata.LAND]
        self.assertTrue(any(point_in_ring(HOME[1], HOME[0], ring) for ring in rings))
        self.assertFalse(any(point_in_ring(-30.0, 30.0, ring) for ring in rings))


class InputValidationTests(TestCase):
    def test_clean_point_drops_or_repairs_bad_values(self):
        nan = float("nan")
        self.assertIsNone(clean_point(None))
        self.assertIsNone(clean_point("JO31"))
        self.assertIsNone(clean_point({"lat": nan, "lon": 10}))
        self.assertIsNone(clean_point({"lat": 10, "lon": float("inf")}))
        self.assertIsNone(clean_point({"lat": 95, "lon": 10}))
        self.assertIsNone(clean_point({"lat": "abc", "lon": 10}))
        self.assertIsNone(clean_point({"lat": 10, "lon": 10, "count": "x"}))
        self.assertIsNone(clean_point({"lat": 10, "lon": 10, "count": nan}))
        self.assertIsNone(clean_point({"lat": 10, "lon": 10, "count": [3]}))
        self.assertEqual(clean_point({"lat": 10, "lon": 10})["count"], 1)
        self.assertEqual(clean_point({"lat": "10.5", "lon": 10, "count": "7"})["count"], 7)
        self.assertEqual(clean_point({"lat": 10, "lon": 10, "count": -4})["count"], 1)
        point = clean_point({"lat": 10, "lon": 10, "count": 3, "bands": {"20m": "x", "40m": 2, "6m": nan},
                             "calls": "DL1ABC", "call_count": nan, "band": None})
        self.assertEqual(point["bands"], {"40m": 2})
        self.assertEqual(point["calls"], [])
        self.assertNotIn("call_count", point)
        self.assertEqual(point["band"], "")
        point = clean_point({"lat": 10, "lon": 10, "bands": ["20m"], "calls": ("DL1ABC", None, "", "DL1ABC", 5),
                             "call_count": "12"})
        self.assertEqual(point["bands"], {})
        self.assertEqual(point["calls"], ["DL1ABC", "5"])
        self.assertEqual(point["call_count"], 12)

    def test_clean_home_validates_clamps_and_normalises(self):
        self.assertIsNone(clean_home(None))
        self.assertIsNone(clean_home({"lat": float("nan"), "lon": 0}))
        self.assertIsNone(clean_home({"lat": 95, "lon": 0}))
        self.assertIsNone(clean_home({"lat": "abc", "lon": 1}))
        self.assertIsNone(clean_home({"lat": 1}))
        self.assertIsNone(clean_home({"lat": 1, "lon": float("inf")}))
        self.assertEqual(clean_home({"lat": 90, "lon": 0}), (fmap.HOME_LAT_LIMIT, 0.0))
        self.assertEqual(clean_home({"lat": -90, "lon": 0}), (-fmap.HOME_LAT_LIMIT, 0.0))
        self.assertEqual(clean_home({"lat": "51.5", "lon": 540}), (51.5, -180.0))
        self.assertEqual(clean_home({"lat": 10, "lon": -190}), (10.0, 170.0))

    def test_pole_home_is_not_all_land(self):
        # Before the clamp a home exactly on a pole coloured the whole disc as land.
        for lat in (90.0, -90.0):
            home = clean_home({"lat": lat, "lon": 0.0})
            shapes = project_land(PROJECTION_AZIMUTHAL, home)
            cache: dict = {}
            for sample_lat, sample_lon, truth in ((30.0, -40.0, False), (0.0, -150.0, False),
                                                  (52.0, 10.0, True), (-80.0, 30.0, True)):
                x, y = azimuthal_xy(sample_lat, sample_lon, *home)
                with self.subTest(home=lat, sample=(sample_lat, sample_lon)):
                    self.assertEqual(drawn_is_land(shapes, x, y, cache), truth)


class ColourTests(TestCase):
    def tearDown(self):
        ui_theme.set_theme("light")

    def test_every_band_has_its_own_colour(self):
        self.assertEqual(set(fmap.BAND_ORDER), set(fmap.BAND_COLORS))
        for band in ("9cm", "6cm", "3cm", "1.25cm", "6mm", "4mm", "2.5mm", "2mm", "1mm", "33cm", "23cm",
                     "13cm", "4m", "8m", "60m", "2190m", "630m", "560m"):
            self.assertIn(band, fmap.BAND_COLORS)
        colours = list(fmap.BAND_COLORS.values())
        self.assertEqual(len(colours), len(set(colours)))
        self.assertNotIn(fmap.FALLBACK_BAND_COLOR, colours)
        unknown = {fmap.band_color("11m"), fmap.band_color("xyz"), fmap.band_color("SUBMM2")}
        self.assertEqual(len(unknown), 3)
        self.assertEqual(fmap.band_color("11m"), fmap.band_color("11M"))
        self.assertNotIn(fmap.FALLBACK_BAND_COLOR, unknown)
        self.assertEqual(fmap.band_color(""), fmap.FALLBACK_BAND_COLOR)
        self.assertEqual(fmap.band_color("20M"), fmap.BAND_COLORS["20m"])

    def test_contrast_in_both_themes(self):
        for name in ("light", "dark"):
            ui_theme.set_theme(name)
            pal = fmap.map_palette()
            with self.subTest(theme=name):
                self.assertGreaterEqual(fmap.contrast_ratio(pal["land"], pal["water"]), 1.35)
                self.assertGreaterEqual(fmap.contrast_ratio(pal["coast"], pal["land"]), 1.8)
                for band, colour in fmap.BAND_COLORS.items():
                    ring = fmap.worked_ring_color(colour, pal)
                    for background in ("land", "water"):
                        self.assertGreaterEqual(fmap.contrast_ratio(colour, pal[background]), 1.8,
                                                f"{band} on {background}")
                        self.assertGreaterEqual(fmap.contrast_ratio(ring, pal[background]), 1.8,
                                                f"{band} ring on {background}")
        ui_theme.set_theme("light")
        pal = fmap.map_palette()
        colour = fmap.BAND_COLORS["20m"]
        self.assertLess(fmap.relative_luminance(fmap.worked_ring_color(colour, pal)),
                        fmap.relative_luminance(colour))


class TranslationTests(TestCase):
    def test_all_map_strings_have_english(self):
        from ui_preferences import ENGLISH
        with open(fmap.__file__, encoding="utf-8") as handle:
            source = handle.read()
        strings = set(re.findall(r'tr\("([^"]+)"\)', source))
        strings |= {"Weltkarte", "Großkreiskarte"}
        self.assertIn("{fields} Felder · {qsos} QSOs mit Locator", strings)
        self.assertIn("(+{n} weitere)", strings)
        strings.discard("{count} QSOs")  # identical in English
        self.assertGreaterEqual(len(strings), 10)
        missing = sorted(text for text in strings if text not in ENGLISH)
        self.assertEqual(missing, [])


def make_points(count: int, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    bands = ["160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m"]
    points = []
    seen = set()
    while len(points) < count:
        lon_field, lat_field = rng.randrange(18), rng.randrange(18)
        lon_sq, lat_sq = rng.randrange(10), rng.randrange(10)
        grid = f"{chr(65 + lon_field)}{chr(65 + lat_field)}{lon_sq}{lat_sq}"
        if grid in seen:
            continue
        seen.add(grid)
        n = rng.randint(1, 60)
        band = rng.choice(bands)
        points.append({
            "lat": -90 + lat_field * 10 + lat_sq + 0.5, "lon": -180 + lon_field * 20 + lon_sq * 2 + 1,
            "grid": grid, "count": n, "band": band, "bands": {band: n},
            "calls": [f"DL{i}ABC" for i in range(min(n, 5))], "confirmed": rng.random() < 0.5,
        })
    return points


@skipIf(not _HAS_DISPLAY, "no display for Tk")
class StatsMapViewTests(TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("1000x620+0+0")
        self.view = StatsMapView(self.root, tr=lambda s: s)
        self.view.pack(fill="both", expand=True)
        self.root.update()

    def tearDown(self):
        self.root.destroy()
        if getattr(tk, "_default_root", None) is self.root:
            tk._default_root = None

    def _count(self, tag: str) -> int:
        return len(self.view.canvas.find_withtag(tag))

    def test_empty_state_then_2000_points_both_projections(self):
        self.view.set_data([], None)
        self.root.update()
        self.assertEqual(self._count("empty"), 2)
        self.assertGreater(self._count("base"), 100)
        self.assertEqual(str(self.view.map_buttons[PROJECTION_AZIMUTHAL].cget("state")), "disabled")

        points = make_points(2000)
        home = {"lat": HOME[0], "lon": HOME[1], "grid": "JO31EJ"}
        started = time.perf_counter()
        self.view.set_data(points, home)
        self.root.update()
        elapsed = time.perf_counter() - started
        self.assertEqual(self._count("point"), 2000)
        self.assertEqual(self._count("empty"), 0)
        self.assertEqual(self._count("home"), 1)
        self.assertGreater(self._count("legend"), 10)
        self.assertLess(elapsed, 3.0)
        self.assertEqual(str(self.view.map_buttons[PROJECTION_AZIMUTHAL].cget("state")), "normal")

        self.view.map_projection.set(PROJECTION_AZIMUTHAL)
        self.view._map_on_projection()
        self.root.update()
        self.assertEqual(self.view._map_layout[0], PROJECTION_AZIMUTHAL)
        self.assertEqual(self._count("point"), 2000)
        self.assertGreater(self._count("rings"), 10)
        # The home marker sits at the canvas centre of the map disc.
        _proj, cx, cy, _radius, _bounds = self.view._map_layout
        x1, y1, x2, y2 = self.view.canvas.bbox("home")
        self.assertAlmostEqual((x1 + x2) / 2, cx, delta=2)
        self.assertAlmostEqual((y1 + y2) / 2, cy, delta=2)

        # Hover over the top-most marker shows the tooltip, leaving hides it.
        px, py, _r, index = self.view._map_hits[-1]
        self.view._map_on_motion(type("E", (), {"x": px, "y": py})())
        self.assertGreater(self._count("tip"), 0)
        text = " ".join(self.view.canvas.itemcget(item, "text") for item in self.view.canvas.find_withtag("tip")
                        if self.view.canvas.type(item) == "text")
        self.assertIn(points[index]["grid"], text)
        self.view._map_on_leave()
        self.assertEqual(self._count("tip"), 0)

        # Removing home falls back to the world map.
        self.view.set_data(points[:10], None)
        self.root.update()
        self.assertEqual(self.view.map_projection.get(), PROJECTION_WORLD)
        self.assertEqual(self.view._map_layout[0], PROJECTION_WORLD)
        self.assertEqual(self._count("point"), 10)
        self.assertEqual(self._count("home"), 0)

    def test_resize_redraw_is_debounced_and_keeps_aspect(self):
        self.view.set_data(make_points(50), {"lat": HOME[0], "lon": HOME[1], "grid": "JO31EJ"})
        self.root.update()
        _proj, _cx, _cy, scale, bounds = self.view._map_layout
        self.assertAlmostEqual((bounds[2] - bounds[0]) / (bounds[3] - bounds[1]), 2.0, places=3)
        self.root.geometry("700x500")
        self.root.update()
        self.assertIsNotNone(self.view._map_resize_job)
        time.sleep(0.2)
        self.root.update()
        self.assertIsNone(self.view._map_resize_job)
        _proj, _cx, _cy, new_scale, bounds = self.view._map_layout
        self.assertLess(new_scale, scale)
        self.assertLessEqual(bounds[2] - bounds[0], self.view.canvas.winfo_width())
        self.assertEqual(self._count("point"), 50)

    def _tip_text(self, view=None) -> str:
        view = view or self.view
        canvas = view.canvas
        return "\n".join(canvas.itemcget(item, "text") for item in canvas.find_withtag("tip")
                         if canvas.type(item) == "text")

    def _hover(self, index_in_hits=-1):
        px, py, _r, index = self.view._map_hits[index_in_hits]
        self.view._map_on_motion(type("E", (), {"x": px, "y": py})())
        return index

    def test_bad_inputs_never_raise(self):
        home = {"lat": HOME[0], "lon": HOME[1], "grid": "JO31EJ"}
        cases = {
            "count str": [{"lat": 10, "lon": 10, "count": "x"}],
            "count nan": [{"lat": 10, "lon": 10, "count": float("nan")}],
            "lat nan": [{"lat": float("nan"), "lon": 10}],
            "bands non-int": [{"lat": 10, "lon": 10, "bands": {"20m": "x"}}],
            "point None": [None],
            "calls str": [{"lat": 10, "lon": 10, "calls": "DL1ABC", "grid": "JK10"}],
        }
        expected_points = {"count str": 0, "count nan": 0, "lat nan": 0, "bands non-int": 1, "point None": 0,
                           "calls str": 1}
        errors = []
        self.root.report_callback_exception = lambda *args: errors.append(args)
        for name, data in cases.items():
            with self.subTest(case=name):
                self.view.set_data(data, home)
                self.root.update()
                self.assertEqual(len(self.view._map_points), expected_points[name])
                if self.view._map_hits:
                    self._hover()
                    text = self._tip_text()
                    self.assertNotIn("D, L, 1", text)
                    self.assertNotIn("Rufzeichen", text)
        for name, bad_home in {"home nan": {"lat": float("nan"), "lon": 0}, "home lat 95": {"lat": 95, "lon": 0},
                               "home str": {"lat": "abc", "lon": 1}, "home missing lon": {"lat": 1},
                               "home list": ["JO31"]}.items():
            with self.subTest(case=name):
                self.view.map_projection.set(PROJECTION_AZIMUTHAL)
                self.view.set_data(make_points(5), bad_home)
                self.view._map_on_projection()
                self.root.update()
                self.assertIsNone(self.view._map_home_key)
                self.assertEqual(self.view._map_layout[0], PROJECTION_WORLD)
        self.view.set_data("not a list", home)
        self.root.update()
        self.assertEqual(self.view._map_points, [])
        self.assertEqual(errors, [])

    def test_callback_errors_are_logged_quietly_and_changed_only(self):
        fmap._LAST_LOGGED.clear()
        self.view.set_data(make_points(5), {"lat": HOME[0], "lon": HOME[1]})
        self.root.update()
        with mock.patch("app_common.write_startup_log") as log, \
                mock.patch.object(self.view, "_map_redraw_unsafe", side_effect=ValueError("kaputt")), \
                mock.patch.object(self.view, "_map_on_motion_unsafe", side_effect=KeyError("lat")):
            for _ in range(3):
                self.view._map_redraw()
                self.view._map_on_motion(type("E", (), {"x": 5, "y": 5})())
            self.assertEqual(log.call_count, 2)
            lines = [call.args[0] for call in log.call_args_list]
            self.assertTrue(any("ValueError: kaputt" in line for line in lines))
            self.assertTrue(all(line.startswith("Statistik-Karte:") for line in lines))
        fmap._LAST_LOGGED.clear()

    def test_tooltip_counts_unique_calls_not_qsos(self):
        home = {"lat": HOME[0], "lon": HOME[1]}
        calls = [f"DL{i}ABC" for i in range(5)]
        base = {"lat": 40.0, "lon": -3.0, "grid": "IN80", "count": 60, "band": "20m", "bands": {"20m": 60},
                "calls": calls, "confirmed": True}
        self.view.set_data([dict(base)], home)
        self.root.update()
        self._hover()
        text = self._tip_text()
        self.assertIn("Rufzeichen: DL0ABC, DL1ABC, DL2ABC, DL3ABC, DL4ABC", text)
        self.assertNotIn("(+", text)  # no call_count: the QSO count (60) must not show up as "+55"
        self.view.set_data([{**base, "call_count": 17}], home)
        self.root.update()
        self._hover()
        self.assertIn("DL4ABC (+12 weitere)", self._tip_text())
        self.view.set_data([{**base, "call_count": 5}], home)
        self.root.update()
        self._hover()
        self.assertNotIn("weitere", self._tip_text())
        self.view.set_data([{**base, "calls": calls + ["DL5ABC", "DL6ABC"]}], home)
        self.root.update()
        self._hover()
        self.assertIn("DL4ABC (+2 weitere)", self._tip_text())

    def test_summary_and_numbers_use_page_thousands_separator(self):
        points = make_points(30)
        points[0]["count"] = 3443
        total = sum(point["count"] for point in points)
        self.view.set_data(points, {"lat": HOME[0], "lon": HOME[1]})
        self.root.update()
        german = f"{total:,}".replace(",", ".")
        self.assertEqual(self.view.map_summary.cget("text"), f"30 Felder · {german} QSOs mit Locator")
        index = next(i for i, p in enumerate(self.view._map_points) if p["count"] == 3443)
        self.assertIn("3.443 QSOs", "\n".join(self.view._map_tip_lines(self.view._map_points[index])))

        from ui_preferences import translate_text

        class App:
            language = "en"

            def _tr(self, value):
                return translate_text(value, self.language)

        view = StatsMapView(self.root, tr=App()._tr)
        view.set_data(points, {"lat": HOME[0], "lon": HOME[1]})
        self.root.update()
        self.assertEqual(view.map_summary.cget("text"), f"30 grids · {total:,} QSOs with a locator")
        tip = "\n".join(view._map_tip_lines(view._map_points[index]))
        self.assertIn("3,443 QSOs", tip)
        far = {"lat": -33.9, "lon": 151.2, "grid": "QF56", "count": 1}
        self.assertRegex("\n".join(view._map_tip_lines(clean_point(far))), r"Distance 16,\d{3} km")
        view.destroy()
        view = StatsMapView(self.root, tr=lambda s: s, number_format=lambda n: f"<{n}>")
        view.set_data(points[:2], None)
        self.assertTrue(view.map_summary.cget("text").startswith("<2> Felder"))
        view.destroy()

    def test_polygons_have_no_coast_outline(self):
        self.view.set_data([], {"lat": HOME[0], "lon": HOME[1]})
        for projection in (PROJECTION_WORLD, PROJECTION_AZIMUTHAL):
            self.view.map_projection.set(projection)
            self.view._map_on_projection()
            self.root.update()
            canvas, pal = self.view.canvas, self.view._map_pal
            polygons = [item for item in canvas.find_withtag("base") if canvas.type(item) == "polygon"]
            self.assertGreater(len(polygons), 100)
            for item in polygons:
                self.assertIn(canvas.itemcget(item, "outline"), ("", canvas.itemcget(item, "fill")))
            coasts = canvas.find_withtag("coast")
            self.assertGreater(len(coasts), 100)
            self.assertEqual({canvas.itemcget(item, "fill") for item in coasts}, {pal["coast"]})

    def test_madrid_is_land_on_the_zl_great_circle_map(self):
        # RF80 (ZL): the antipode is in central Spain, so Eurasia+Africa enclose it (inverse ring).
        self.root.geometry("1400x1000+0+0")
        self.root.update()
        lat0, lon0 = xota.maidenhead_coordinates("RF80")
        self.view.set_data([], {"lat": lat0, "lon": lon0, "grid": "RF80"})
        self.view.map_projection.set(PROJECTION_AZIMUTHAL)
        self.view._map_on_projection()
        self.root.update()
        canvas, pal = self.view.canvas, self.view._map_pal
        _proj, cx, cy, radius, _bounds = self.view._map_layout
        places = {"Madrid": (40.42, -3.70), "Moscow": (55.75, 37.62), "Cairo": (30.04, 31.24),
                  "Beijing": (39.9, 116.4), "Nairobi": (-1.29, 36.82)}
        pixels = {}
        for name, (lat, lon) in places.items():
            x, y = azimuthal_xy(lat, lon, lat0, lon0)
            px, py = cx + x * radius, cy - y * radius
            pixels[name] = (px, py)
            items = [item for item in canvas.find_overlapping(px, py, px, py)
                     if "base" in canvas.gettags(item) and canvas.type(item) in ("polygon", "oval")
                     and canvas.itemcget(item, "fill")]
            with self.subTest(place=name):
                self.assertTrue(items)
                self.assertEqual(canvas.itemcget(items[-1], "fill"), pal["land"])
        # Real pixels (when the display can be grabbed): rings, labels and points removed first.
        try:
            from PIL import ImageGrab
        except ImportError:
            return
        canvas.delete("rings", "legend", "empty", "home", "coast")
        self.root.update()
        time.sleep(0.05)
        self.root.update()
        try:
            image = ImageGrab.grab(bbox=(canvas.winfo_rootx(), canvas.winfo_rooty(),
                                         canvas.winfo_rootx() + canvas.winfo_width(),
                                         canvas.winfo_rooty() + canvas.winfo_height()))
        except OSError:
            return
        land = fmap._hex_rgb(pal["land"])
        for name, (px, py) in pixels.items():
            with self.subTest(pixel=name):
                rgb = image.getpixel((int(round(px)), int(round(py))))[:3]
                self.assertLessEqual(max(abs(a - b) for a, b in zip(rgb, land)), 6, f"{name} {rgb}")

    def test_translation_is_applied(self):
        english = {"Weltkarte": "World map", "Keine QSOs mit Locator im gewählten Zeitraum": "No QSOs"}
        self.view.destroy()
        view = StatsMapView(self.root, tr=lambda s: english.get(s, s))
        view.pack(fill="both", expand=True)
        view.set_data([], None)
        self.root.update()
        self.assertEqual(view.map_buttons[PROJECTION_WORLD].cget("text"), "World map")
        texts = [view.canvas.itemcget(item, "text") for item in view.canvas.find_withtag("empty")
                 if view.canvas.type(item) == "text"]
        self.assertEqual(texts, ["No QSOs"])


if __name__ == "__main__":
    main()
