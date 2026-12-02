"""Steps of a service path (registered -> 4+ check-ups -> delivered...)."""
from __future__ import annotations

from app.modules.dashboard.charts.palette import SEQUENTIAL, label_on


def funnel(steps: list[dict]) -> dict:
    """steps: {name (formatted, incl. value and share), value}; the caller guarantees
    non-increasing values (a growing path is drawn as bars instead)."""
    shades = list(reversed(SEQUENTIAL))
    data = []
    for i, s in enumerate(steps):
        fill = shades[min(i, len(shades) - 1)]
        data.append({"name": s["name"], "value": s["value"], "itemStyle": {"color": fill},
                     "label": {"color": label_on(fill)}})
    return {"tooltip": {"trigger": "item", "formatter": "{b}"},
            "series": [{"type": "funnel", "sort": "none", "left": "8%", "width": "84%", "top": 10,
                        "bottom": 10, "gap": 3, "minSize": "30%",
                        "label": {"show": True, "position": "inside", "formatter": "{b}", "fontSize": 13},
                        "data": data}]}
