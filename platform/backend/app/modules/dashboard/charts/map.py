"""Shaded map (choropleth) for Leaflet. Not an ApexCharts option: the portal loads the
outlines named `name` (GET /dashboards/maps/{name}.geojson) into `L.geoJSON` and
colours each area with its `color`. No background tiles (outlines only).

Colour steps hold about the same number of places each (quantiles of the ranked
values), so a figure where most places sit at 93-100% still shows differences."""
from __future__ import annotations

from bisect import bisect_left
from typing import Callable

from app.modules.dashboard.charts.palette import EMPTY, SEQUENTIAL

LEAFLET_VERSION = "1.9.4"


def _edges(values: list[float]) -> list[float]:
    """len(SEQUENTIAL) + 1 step edges at quantiles of `values` (low to high)."""
    xs = sorted(values)
    n, k = len(xs), len(SEQUENTIAL)
    return [xs[min(n - 1, round(i * (n - 1) / k))] for i in range(k + 1)]


def _step(value: float, ranked: list[float]) -> int:
    """By position among the scale's values: the lowest gets the first step, the highest the last."""
    below = bisect_left(ranked, value)
    position = below / max(1, len(ranked) - 1)
    return min(len(SEQUENTIAL) - 1, max(0, int(position * len(SEQUENTIAL))))


def choropleth(name: str, items: list[dict], scale: list[float], fmt: Callable[[float], str]) -> dict:
    """items: {name (outline name), value, tip, filter}; `scale`: the values that set the
    colour steps (the ranked ones: flagged values don't stretch the scale)."""
    ranked = sorted(scale)
    edges = _edges(scale) if scale else [0.0] * (len(SEQUENTIAL) + 1)
    flat = edges[0] == edges[-1]
    areas = []
    for it in items:
        v = it.get("value")
        if v is None:
            colour = EMPTY
        else:
            colour = SEQUENTIAL[len(SEQUENTIAL) // 2] if flat else SEQUENTIAL[_step(v, ranked)]
        area = {"name": it["name"], "value": v, "color": colour, "tip": it.get("tip") or it["name"]}
        if it.get("filter"):
            area["filter"] = it["filter"]
        areas.append(area)
    legend = [{"color": colour, "label": f"{fmt(lo)} – {fmt(hi)}"}
              for colour, lo, hi in zip(SEQUENTIAL, edges, edges[1:])]
    # India's states are drawn from their districts' outlines: lines in the area's own
    # colour hide the district borders inside a state ("none"); a state's districts keep
    # white borders ("areas").
    borders = "none" if name == "in-states" else "areas"
    return {"name": name, "areas": areas, "legend": legend, "empty_color": EMPTY, "borders": borders}
