"""Heatmaps: places x indicators (scores), relationships (Spearman rho), places x periods.
ApexCharts heatmaps take one series per row and draw the first series at the bottom,
so rows are sent in reverse to read top-down."""
from __future__ import annotations

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import DIVERGING, EMPTY, SEQUENTIAL, label_on

BANDS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100.0001)]
BAND_COLOURS = [SEQUENTIAL[0], SEQUENTIAL[1], SEQUENTIAL[3], SEQUENTIAL[4], SEQUENTIAL[6]]
RHO_EDGES = [-1, -0.6, -0.2, 0.2, 0.6, 1]


def _band_colour(score: float | None) -> str:
    if score is None:
        return EMPTY
    for (lo, hi), colour in zip(BANDS, BAND_COLOURS):
        if lo <= score < hi:
            return colour
    return BAND_COLOURS[-1] if score >= 100 else BAND_COLOURS[0]


def _rows(rows: list[str], columns: list[str], cells: list[dict], colour) -> list[dict]:
    by = {(c["y"], c["x"]): c for c in cells}
    series = []
    for y, row in enumerate(rows):
        data = []
        for x, col in enumerate(columns):
            c = by.get((y, x))
            if c is None:
                data.append(point(col, None, tip="no value", text=""))
                continue
            fill = colour(c.get("score"))
            data.append(point(col, c.get("score"), tip=c.get("tip"), text=c.get("text") or "",
                              filter=c.get("filter"), label_color=label_on(fill)))
        series.append({"name": row, "data": data})
    return list(reversed(series))


def _heat(series: list[dict], ranges: list[dict], show_labels: bool, **extra) -> dict:
    return option("heatmap", series, labels=show_labels, label_colors=show_labels,
                  plotOptions={"heatmap": {"enableShades": False, "radius": 2,
                                           "colorScale": {"ranges": ranges}}},
                  stroke={"width": 1, "colors": ["#ffffff"]}, **extra)


def place_indicator_heatmap(places: list[str], indicators: list[dict], cells: list[dict]) -> dict:
    """indicators: {label}; cells: {x (indicator index), y (place index), score 0-100
    (100 = best place), text, tip, filter, flagged}."""
    labels = [i["label"] for i in indicators]
    ranges = [{"from": lo, "to": min(hi, 100), "color": col, "name": f"{lo}–{min(int(hi), 100)}"}
              for (lo, hi), col in zip(BANDS, BAND_COLOURS)]
    return _heat(_rows(places, labels, cells, _band_colour), ranges, len(places) * len(labels) <= 200,
                 legend={"show": True, "position": "bottom"},
                 xaxis={"position": "top", "labels": {"rotate": -45, "rotateAlways": True, "trim": True,
                                                       "maxHeight": 110, "hideOverlappingLabels": False}})


def relationship_heatmap(labels: list[str], cells: list[tuple[int, int, float]]) -> dict:
    """Spearman rho between indicators: (x, y, rho) with rho in -1..1."""
    rows = []
    for x, y, rho in cells:
        rows.append({"x": x, "y": y, "score": round(rho, 2), "text": f"{rho:.2f}",
                     "tip": f"{labels[y]} and {labels[x]}: ρ = {rho:.2f}"})

    def colour(rho):
        for (lo, hi), col in zip(zip(RHO_EDGES, RHO_EDGES[1:]), DIVERGING):
            if rho is not None and lo <= rho <= hi:
                return col
        return EMPTY
    names = ["strongly opposite", "opposite", "unrelated", "together", "strongly together"]
    ranges = [{"from": lo, "to": hi, "color": col, "name": name}
              for (lo, hi), col, name in zip(zip(RHO_EDGES, RHO_EDGES[1:]), DIVERGING, names)]
    return _heat(_rows(labels, labels, rows, colour), ranges, len(labels) <= 8,
                 legend={"show": True, "position": "bottom"},
                 xaxis={"labels": {"rotate": -40, "trim": True}})


def place_period_heatmap(places: list[str], periods: list[str], cells: list[dict]) -> dict:
    """cells: {x (period index), y (place index), score 0-100, text, tip, filter, flagged}."""
    edges = [i * 100 / len(SEQUENTIAL) for i in range(len(SEQUENTIAL) + 1)]
    ranges = [{"from": round(lo, 2), "to": round(hi, 2), "color": col}
              for lo, hi, col in zip(edges, edges[1:], SEQUENTIAL)]

    def colour(score):
        if score is None:
            return EMPTY
        return SEQUENTIAL[min(len(SEQUENTIAL) - 1, int(score / 100 * len(SEQUENTIAL)))]
    return _heat(_rows(places, periods, cells, colour), ranges, len(places) * len(periods) <= 200,
                 xaxis={"position": "top"})
