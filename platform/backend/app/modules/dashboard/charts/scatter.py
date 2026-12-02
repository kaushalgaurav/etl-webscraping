"""Two figures across the same places; bubbles when a count gives size."""
from __future__ import annotations

import math

from app.modules.dashboard.charts import TIP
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
        item = {"name": p["name"], "value": [p["x"], p["y"], p.get("tip") or p["name"]],
                "symbolSize": round(sizes.get(p["name"], 10), 1),
                "label": {"show": bool(p.get("label")), "formatter": "{b}", "position": "top",
                          "fontSize": 11}}
        if p.get("filter"):
            item["filter"] = p["filter"]
        data.append(item)
    series = {"type": "scatter", "dimensions": ["x", "y", "tip"], "encode": {"x": 0, "y": 1, "tooltip": 2},
              "itemStyle": {"color": ACCENT, "opacity": 0.75, "borderColor": "#ffffff", "borderWidth": 1},
              "data": data}
    if medians:
        series["markLine"] = {"silent": True, "symbol": "none",
                              "lineStyle": {"type": "dashed", "color": NEUTRAL},
                              "label": {"show": False},
                              "data": [{"xAxis": medians[0]}, {"yAxis": medians[1]}]}
    return {"grid": {"left": 64, "right": 24, "top": 30, "bottom": 50},
            "tooltip": {"trigger": "item", "formatter": TIP},
            "xAxis": {"type": "value", "name": x_name, "nameLocation": "middle", "nameGap": 30, "scale": True},
            "yAxis": {"type": "value", "name": y_name, "nameLocation": "middle", "nameGap": 40, "scale": True},
            "series": [series]}
