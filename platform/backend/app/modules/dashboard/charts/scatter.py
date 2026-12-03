"""Two figures across the same places; bubbles when a count gives size."""
from __future__ import annotations

import math

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import ACCENT, NEUTRAL

MIN_SIZE, MAX_SIZE = 8, 40


def _sizes(points: list[dict]) -> dict[str, float]:
    sized = [p for p in points if p.get("size") is not None and p["size"] >= 0]
    if not sized:
        return {}
    top = max(p["size"] for p in sized) or 1
    return {p["name"]: MIN_SIZE + (MAX_SIZE - MIN_SIZE) * math.sqrt(p["size"] / top) for p in sized}


def scatter(points: list[dict], x_name: str, y_name: str, medians: tuple[float, float] | None) -> dict:
    """points: {name, x, y, size|None, tip, filter, label: bool (name shown)}."""
    sizes = _sizes(points)
    data = []
    for p in points:
        extra = {"z": round(sizes[p["name"]], 1)} if sizes else {}
        data.append(point(p["x"], p["y"], tip=p.get("tip") or p["name"], filter=p.get("filter"), **extra))
    annotations = {"points": [{"x": p["x"], "y": p["y"], "marker": {"size": 0},
                               "label": {"text": p["name"], "borderWidth": 0,
                                         "style": {"background": "transparent"}}}
                              for p in points if p.get("label")]}
    if medians:
        line = {"borderColor": NEUTRAL, "strokeDashArray": 4}
        annotations["xaxis"] = [{"x": medians[0], **line}]
        annotations["yaxis"] = [{"y": medians[1], **line}]
    xs, ys = [p["x"] for p in points], [p["y"] for p in points]

    def padded(vals, share=0.08):
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * share or abs(hi) * share or 1
        low = lo - pad if lo < 0 else max(0.0, lo - pad)
        return round(low, 4), round(hi + pad, 4)
    kind = "bubble" if sizes else "scatter"
    extra = {"plotOptions": {"bubble": {"minBubbleRadius": MIN_SIZE / 2, "maxBubbleRadius": MAX_SIZE / 2}}} \
        if sizes else {"markers": {"size": 6}}
    return option(kind, [{"name": y_name, "data": data}], axes={"x": "", "y": ""}, colors=[ACCENT],
                  fill={"opacity": 0.75},
                  annotations=annotations,
                  xaxis={"type": "numeric", "title": {"text": x_name}, "tickAmount": 6,
                         "min": padded(xs)[0], "max": padded(xs)[1]},
                  yaxis={"title": {"text": y_name}, "tickAmount": 5, "min": padded(ys)[0], "max": padded(ys)[1]},
                  **extra)
