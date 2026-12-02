"""Heatmaps: places x indicators (scores), relationships (Spearman rho), places x periods."""
from __future__ import annotations

from app.modules.dashboard.charts import TIP, category_axis
from app.modules.dashboard.charts.palette import BAD, DIVERGING, SEQUENTIAL, label_on, sequential_at

BANDS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100.0001)]
BAND_COLOURS = [SEQUENTIAL[0], SEQUENTIAL[1], SEQUENTIAL[3], SEQUENTIAL[4], SEQUENTIAL[6]]


def _band_colour(score: float) -> str:
    for (lo, hi), colour in zip(BANDS, BAND_COLOURS):
        if lo <= score < hi:
            return colour
    return BAND_COLOURS[-1] if score >= 100 else BAND_COLOURS[0]


def _cell(c: dict, fill: str) -> dict:
    item = {"value": [c["x"], c["y"], c.get("score"), c.get("text") or "", c.get("tip") or ""],
            "label": {"color": label_on(fill)}}
    if c.get("filter"):
        item["filter"] = c["filter"]
    if c.get("flagged"):
        item["itemStyle"] = {"borderColor": BAD, "borderWidth": 2}
    return item


def place_indicator_heatmap(places: list[str], indicators: list[dict], cells: list[dict]) -> dict:
    """indicators: {label}; cells: {x (indicator index), y (place index), score 0-100
    (100 = best place), text, tip, filter, flagged}."""
    data = [_cell(c, _band_colour(c["score"]) if c.get("score") is not None else "#efefef") for c in cells]
    return {
        "grid": {"left": 150, "right": 10, "top": 70, "bottom": 50},
        "tooltip": {"trigger": "item", "formatter": TIP},
        "xAxis": category_axis([i["label"] for i in indicators], position="top",
                               axisLabel={"interval": 0, "width": 90, "overflow": "break", "fontSize": 11},
                               splitArea={"show": False}),
        "yAxis": category_axis(places, inverse=True),
        "visualMap": {"type": "piecewise", "dimension": 2, "orient": "horizontal", "left": "center",
                      "bottom": 0, "pieces": [{"min": lo, "max": min(hi, 100), "color": col,
                                               "label": f"{lo}-{min(int(hi), 100)}"}
                                              for (lo, hi), col in zip(BANDS, BAND_COLOURS)],
                      "text": ["best", "worst"]},
        "series": [{"type": "heatmap", "dimensions": ["x", "y", "score", "text", "tip"],
                    "encode": {"x": 0, "y": 1, "value": 2, "tooltip": 4},
                    "label": {"show": len(places) * len(indicators) <= 200, "formatter": "{@text}",
                              "fontSize": 11},
                    "itemStyle": {"borderColor": "#ffffff", "borderWidth": 1}, "data": data}],
    }


def relationship_heatmap(labels: list[str], cells: list[tuple[int, int, float]]) -> dict:
    """Spearman rho between indicators: (x, y, rho) with rho in -1..1."""
    def fill(rho):
        i = min(len(DIVERGING) - 1, max(0, int((rho + 1) / 2 * len(DIVERGING))))
        return DIVERGING[i]
    data = [{"value": [x, y, rho, f"{labels[y]} and {labels[x]}: ρ = {rho:.2f}"],
             "label": {"color": label_on(fill(rho))}} for x, y, rho in cells]
    return {
        "grid": {"left": 150, "right": 10, "top": 10, "bottom": 120},
        "tooltip": {"trigger": "item", "formatter": "{@tip}"},
        "xAxis": category_axis(labels, axisLabel={"rotate": 40, "interval": 0, "fontSize": 11}),
        "yAxis": category_axis(labels, axisLabel={"fontSize": 11}),
        "visualMap": {"min": -1, "max": 1, "dimension": 2, "calculable": False, "orient": "horizontal",
                      "left": "center", "bottom": 0, "itemHeight": 140,
                      "text": ["+1 together", "−1 opposite"], "inRange": {"color": list(DIVERGING)}},
        "series": [{"type": "heatmap", "dimensions": ["x", "y", "rho", "tip"],
                    "encode": {"x": 0, "y": 1, "value": 2, "tooltip": 3},
                    "label": {"show": len(labels) <= 8, "formatter": "{@rho}", "fontSize": 10},
                    "data": data}],
    }


def place_period_heatmap(places: list[str], periods: list[str], cells: list[dict]) -> dict:
    """cells: {x (period index), y (place index), score 0-100, text, tip, filter, flagged}."""
    data = [_cell(c, sequential_at(c["score"]) if c.get("score") is not None else "#efefef") for c in cells]
    return {
        "grid": {"left": 150, "right": 10, "top": 30, "bottom": 50},
        "tooltip": {"trigger": "item", "formatter": TIP},
        "xAxis": category_axis(periods, position="top", axisLabel={"interval": 0, "fontSize": 11}),
        "yAxis": category_axis(places, inverse=True),
        "visualMap": {"min": 0, "max": 100, "dimension": 2, "calculable": False, "show": False,
                      "inRange": {"color": list(SEQUENTIAL)}},
        "series": [{"type": "heatmap", "dimensions": ["x", "y", "score", "text", "tip"],
                    "encode": {"x": 0, "y": 1, "value": 2, "tooltip": 4},
                    "label": {"show": len(places) * len(periods) <= 200, "formatter": "{@text}",
                              "fontSize": 11},
                    "itemStyle": {"borderColor": "#ffffff", "borderWidth": 1}, "data": data}],
    }
