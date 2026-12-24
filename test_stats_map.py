"""Tests for the statistics world map (feature_stats_map, v0.26.0)."""
from __future__ import annotations

import math
import random
import time
import tkinter as tk
from unittest import TestCase, main, skipIf

import feature_stats_map as fmap
import feature_stats_mapdata as mapdata
from feature_stats_map import (
    HALF_CIRCUMFERENCE_KM, PROJECTION_AZIMUTHAL, PROJECTION_WORLD, StatsMapView, antipode, azimuthal_xy,
    densify_ring, distance_bearing, equirect_xy, marker_radius, point_in_ring, project_land, split_at_jumps,
)

HOME = (51.1875, 6.375)  # JO31EJ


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
        x, y = equirect_xy(51.1875, 6.375)
        self.assertAlmostEqual(x, 6.375 / 180)
        self.assertAlmostEqual(y, 51.1875 / 180)

    def test_home_maps_to_centre(self):
        x, y = azimuthal_xy(*HOME, *HOME)
        self.assertAlmostEqual(x, 0.0, places=9)
        self.assertAlmostEqual(y, 0.0, places=9)

    def test_antipode_lies_on_rim(self):
        lat, lon = antipode(*HOME)
        self.assertAlmostEqual(lat, -51.1875)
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

    def test_antipode_inside_land_is_drawn_inverse_or_split(self):
        # Home in the Pacific (KH6, BL11): the antipode lies in southern Africa (Botswana).
        shapes = project_land(PROJECTION_AZIMUTHAL, (21.3, -157.9))
        kinds = [kind for kind, _flat in shapes]
        self.assertTrue("inverse" in kinds or "line" in kinds)
        # Home near the north pole: Antarctica touches the antipode -> no polygon may span across the map.
        for kind, flat in project_land(PROJECTION_AZIMUTHAL, (89.9, 0.0)):
            if kind in ("fill", "hole", "inverse"):
                self.assertFalse(fmap.ring_has_jump(list(zip(flat[0::2], flat[1::2]))))

    def test_world_land_matches_embedded_rings(self):
        shapes = project_land(PROJECTION_WORLD, None)
        self.assertEqual(len(shapes), len(mapdata.LAND) + len(mapdata.LAKES))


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

    def test_europe_is_land(self):
        # Sanity check of the data orientation: JO31 lies inside a land ring, the mid-Atlantic does not.
        rings = [[(r[i] / 10, r[i + 1] / 10) for i in range(0, len(r), 2)] for r in mapdata.LAND]
        self.assertTrue(any(point_in_ring(HOME[1], HOME[0], ring) for ring in rings))
        self.assertFalse(any(point_in_ring(-30.0, 30.0, ring) for ring in rings))


class TranslationTests(TestCase):
    def test_all_map_strings_have_english(self):
        import re

        from ui_preferences import ENGLISH
        with open(fmap.__file__, encoding="utf-8") as handle:
            source = handle.read()
        strings = set(re.findall(r'tr\("([^"]+)"\)', source))
        strings |= {"Weltkarte", "Großkreiskarte"}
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
