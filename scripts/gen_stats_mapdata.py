"""Generate feature_stats_mapdata.py from Natural Earth 110m land polygons.

Usage (from the repository root; the GeoJSON is downloaded beforehand, the
generator itself never touches the network):

    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson
    python scripts/gen_stats_mapdata.py ne_110m_land.geojson feature_stats_mapdata.py

Natural Earth data is in the public domain (https://www.naturalearthdata.com/about/terms-of-use/).
Coordinates are quantised to 0.1 degree integers; consecutive points closer
than ``MIN_STEP`` tenths of a degree are dropped.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SOURCE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson"
MIN_STEP = 2  # tenths of a degree (Chebyshev distance between kept points)
LINE_WIDTH = 116


def quantize_ring(ring: list[list[float]]) -> list[int]:
    points: list[tuple[int, int]] = []
    for lon, lat, *_rest in ring:
        q = (int(round(float(lon) * 10)), int(round(float(lat) * 10)))
        q = (max(-1800, min(1800, q[0])), max(-900, min(900, q[1])))
        if points and max(abs(q[0] - points[-1][0]), abs(q[1] - points[-1][1])) < MIN_STEP:
            continue
        points.append(q)
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3:
        return []
    return [value for point in points for value in point]


def collect(geojson: dict) -> tuple[list[list[int]], list[list[int]]]:
    land: list[list[int]] = []
    holes: list[list[int]] = []
    for feature in geojson.get("features", []):
        geometry = feature.get("geometry") or {}
        kind = geometry.get("type")
        if kind == "Polygon":
            polygons = [geometry["coordinates"]]
        elif kind == "MultiPolygon":
            polygons = geometry["coordinates"]
        else:
            continue
        for polygon in polygons:
            for index, ring in enumerate(polygon):
                flat = quantize_ring(ring)
                if flat:
                    (land if index == 0 else holes).append(flat)
    return land, holes


def format_rings(name: str, rings: list[list[int]]) -> list[str]:
    lines = [f"{name} = ("]
    for ring in rings:
        current = "    ("
        for value in ring:
            token = f"{value},"
            if len(current) + len(token) > LINE_WIDTH:
                lines.append(current.rstrip())
                current = "     "
            current += token
        lines.append(current + "),")
    lines.append(")")
    return lines


def render(land: list[list[int]], holes: list[list[int]]) -> str:
    points = sum(len(ring) // 2 for ring in land + holes)
    header = [
        "# Generated file - do not edit by hand.",
        f"# Source: Natural Earth 1:110m land polygons, {SOURCE_URL}",
        "# Licence: public domain (Natural Earth), https://www.naturalearthdata.com/about/terms-of-use/",
        "# Generator: curl -LO <source> && python scripts/gen_stats_mapdata.py ne_110m_land.geojson "
        "feature_stats_mapdata.py",
        f"# {len(land)} land rings, {len(holes)} lake rings, {points} points; values are tenths of a degree,",
        "# each ring is a flat (lon, lat, lon, lat, ...) tuple, implicitly closed.",
        '"""Embedded world land outline for the statistics map (no runtime network access)."""',
        "",
        "SCALE = 10",
        "",
    ]
    body = format_rings("LAND", land) + [""] + format_rings("LAKES", holes)
    return "\n".join(header + body) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    geojson = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    land, holes = collect(geojson)
    Path(argv[2]).write_text(render(land, holes), encoding="utf-8")
    print(f"{len(land)} land rings, {len(holes)} lakes -> {argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
