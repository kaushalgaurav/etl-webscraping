"""Steps of a service path (registered -> 4+ check-ups -> delivered...)."""
from __future__ import annotations

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import SEQUENTIAL, label_on


def funnel(steps: list[dict]) -> dict:
    """steps: {name (formatted, incl. value and share), value}; the caller guarantees
    non-increasing values (a growing path is drawn as bars instead)."""
    shades = list(reversed(SEQUENTIAL))
    data = []
    for i, s in enumerate(steps):
        fill = shades[min(i, len(shades) - 1)]
        data.append(point(s["name"], s["value"], tip=s["name"], text=s["name"], color=fill,
                          label_color=label_on(fill)))
    return option("bar", [{"name": "steps", "data": data}], labels=True, label_colors=True,
                  plotOptions={"bar": {"horizontal": True, "isFunnel": True, "barHeight": "80%",
                                       "borderRadius": 0}},
                  xaxis={"labels": {"show": False}}, yaxis={"labels": {"show": False}})
