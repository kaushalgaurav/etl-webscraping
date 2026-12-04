"""Map outlines for the report: a state's districts, or India's states.

Shapes are Census 2011 district boundaries (`constants/district_shapes_2011.json`,
built by `scripts/build_district_shapes.py` from DataMeet's maps, CC BY 2.5
India), keyed by the district master's state + district code. Areas are named
the way the report names places (the master's spelling), so a place's value can
be looked up by name. India's map draws every district, named by its state.

Coordinates are projected to a flat picture `WIDTH` wide (longitude scaled by the
cosine of the middle latitude), simplified to about half a pixel and returned as
flat lists [x0, y0, x1, y1, ...] with y growing downwards, ready for SVG or PDF.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from app.constants import district_crosswalk

SHAPES = Path(__file__).resolve().parents[2] / "constants" / "district_shapes_2011.json"
WIDTH = 600.0
TOLERANCE = 0.5   # pixels
MIN_SPAN = 1.5    # pixels: smaller islets are dropped


@lru_cache(maxsize=1)
def _shapes() -> dict:
    try:
        return json.loads(SHAPES.read_text())
    except (OSError, ValueError):
        return {"districts": {}}


def _simplify(points: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker."""
    if len(points) < 4:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy)
        best, index = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i]
            d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm if norm else math.hypot(x - x1, y - y1)
            if d > best:
                best, index = d, i
        if index is not None and best > tol:
            keep[index] = True
            stack += [(a, index), (index, b)]
    return [p for p, k in zip(points, keep) if k]


def _centroid(ring: list[tuple[float, float]]) -> tuple[float, float, float]:
    """(area, cx, cy) of a ring (area unsigned)."""
    area = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(area) < 1e-9:
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        return 0.0, sum(xs) / len(xs), sum(ys) / len(ys)
    return abs(area) / 2, cx / (3 * area), cy / (3 * area)


@lru_cache(maxsize=64)
def outline(place: str | None) -> dict | None:
    """The map for a report scope: `place` = a state (its districts) or None (India's
    states). None when no shapes are known for it.

    {"width", "height", "level": "district"|"state",
     "areas": [{"name", "rings": [[x0, y0, x1, y1, ...], ...], "label": [x, y],
                "box": [min x, min y, max x, max y]}],
     "source"}"""
    shapes = _shapes()
    if place:
        state = district_crosswalk.lookup_state(place)
        if state is None:
            return None
        entries = [e for _, e in district_crosswalk._all_entries() if e["state_id"] == state["state_id"]]
        name_of = lambda e: e["district"]  # noqa: E731
    else:
        entries = [e for _, e in district_crosswalk._all_entries()]
        name_of = lambda e: e["state"]  # noqa: E731
    raw: dict[str, list[list[tuple[float, float]]]] = {}
    for e in entries:
        rings = shapes["districts"].get(f"{e['state_id']}-{e['district_id']}")
        if rings:
            raw.setdefault(name_of(e), []).extend([[tuple(p) for p in r] for r in rings])
    if len(raw) < 2:
        return None
    lons = [p[0] for rings in raw.values() for r in rings for p in r]
    lats = [p[1] for rings in raw.values() for r in rings for p in r]
    west, east, south, north = min(lons), max(lons), min(lats), max(lats)
    squash = math.cos(math.radians((north + south) / 2))
    scale = WIDTH / max((east - west) * squash, 1e-9)
    height = round((north - south) * scale, 1)

    areas = []
    for name, rings in sorted(raw.items()):
        flat, weight, lx, ly = [], 0.0, 0.0, 0.0
        for ring in rings:
            pts = [((lon - west) * squash * scale, (north - lat) * scale) for lon, lat in ring]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if max(max(xs) - min(xs), max(ys) - min(ys)) < MIN_SPAN:
                continue
            pts = _simplify(pts, TOLERANCE)
            if len(pts) < 4:
                continue
            area, cx, cy = _centroid(pts)
            weight, lx, ly = weight + area, lx + cx * area, ly + cy * area
            flat.append([round(v, 1) for p in pts for v in p])
        if flat:
            label = [round(lx / weight, 1), round(ly / weight, 1)] if weight else flat[0][:2]
            xs = [v for r in flat for v in r[0::2]]
            ys = [v for r in flat for v in r[1::2]]
            areas.append({"name": name, "rings": flat, "label": label,
                          "box": [min(xs), min(ys), max(xs), max(ys)]})
    return {"width": WIDTH, "height": height, "level": "district" if place else "state",
            "areas": areas, "source": shapes.get("source", "")}
