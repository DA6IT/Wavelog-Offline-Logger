"""Generate feature_stats_mapdata.py from Natural Earth 110m land polygons.

Usage (from the repository root; the GeoJSON is downloaded beforehand, the
generator itself never touches the network):

    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_land.geojson
    python scripts/gen_stats_mapdata.py ne_110m_land.geojson feature_stats_mapdata.py

The source is pinned to the Natural Earth release tag ``SOURCE_TAG``; the
generator checks the file against ``SOURCE_SHA256`` and writes both into the
data header, so a regenerated module is byte-identical for the same input.
Pass ``--allow-other-source`` to build from a different file on purpose
(then update SOURCE_TAG / SOURCE_SHA256).

Natural Earth data is in the public domain (https://www.naturalearthdata.com/about/terms-of-use/).
Coordinates are quantised to 0.1 degree integers; consecutive points closer
than ``MIN_STEP`` tenths of a degree are dropped.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

SOURCE_TAG = "v5.1.2"
SOURCE_URL = (f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{SOURCE_TAG}"
              "/geojson/ne_110m_land.geojson")
SOURCE_SHA256 = "9e0729ee253ca7d7a5c4ae9395fb1902264c5377c52e224d13dd85010e2835d9"  # pragma: allowlist secret (public SHA-256 of the Natural Earth file)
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


def render(land: list[list[int]], holes: list[list[int]], source_sha256: str = SOURCE_SHA256) -> str:
    points = sum(len(ring) // 2 for ring in land + holes)
    header = [
        "# Generated file - do not edit by hand.",
        f"# Source: Natural Earth 1:110m land polygons, release {SOURCE_TAG}, {SOURCE_URL}",
        f"# Source SHA-256: {source_sha256}",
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
    allow_other = "--allow-other-source" in argv
    args = [arg for arg in argv[1:] if arg != "--allow-other-source"]
    if len(args) != 2:
        print(__doc__)
        return 2
    raw = Path(args[0]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SOURCE_SHA256 and not allow_other:
        print(f"{args[0]}: SHA-256 {digest} does not match Natural Earth {SOURCE_TAG} ({SOURCE_SHA256})")
        return 1
    geojson = json.loads(raw.decode("utf-8"))
    land, holes = collect(geojson)
    Path(args[1]).write_text(render(land, holes, digest), encoding="utf-8", newline="\n")
    print(f"{len(land)} land rings, {len(holes)} lakes -> {args[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
