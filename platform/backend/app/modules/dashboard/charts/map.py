"""Shaded map (choropleth). The portal registers the outlines under `map_name`
(GET /dashboards/maps/{name}); values go on a one-hue sequential scale."""
from __future__ import annotations

from app.modules.dashboard.charts import TIP
from app.modules.dashboard.charts.palette import HIGHLIGHT, SEQUENTIAL


def choropleth(map_name: str, items: list[dict], low: float, high: float,
               low_text: str, high_text: str) -> dict:
    """items: {name (outline name), value, tip, filter}."""
    data = [{"name": it["name"], "value": [it["value"], it.get("tip") or it["name"]],
             **({"filter": it["filter"]} if it.get("filter") else {})} for it in items]
    return {
        "tooltip": {"trigger": "item", "formatter": TIP},
        "visualMap": {"type": "continuous", "min": low, "max": high, "dimension": 0,
                      "calculable": False, "orient": "horizontal", "left": "left", "bottom": 0,
                      "itemHeight": 160, "text": [high_text, low_text],
                      "inRange": {"color": list(SEQUENTIAL)}},
        "series": [{"type": "map", "map": map_name, "roam": True, "aspectScale": 1,
                    "top": 10, "bottom": 50, "dimensions": ["value", "tip"],
                    "emphasis": {"label": {"show": True}, "itemStyle": {"areaColor": HIGHLIGHT}},
                    "select": {"disabled": True},
                    "itemStyle": {"borderColor": "rgba(255,255,255,0.25)", "borderWidth": 0.2},
                    "data": data}],
    }
