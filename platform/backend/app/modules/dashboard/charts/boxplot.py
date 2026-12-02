"""Spread of district values within each state."""
from __future__ import annotations

from app.modules.dashboard.charts import category_axis
from app.modules.dashboard.charts.palette import ACCENT


def boxplot(rows: list[tuple[str, list[float]]]) -> dict:
    """rows: (state, [min, q1, median, q3, max])."""
    data = [{"name": name, "value": list(five), "filter": {"state": name}} for name, five in rows]
    return {"grid": {"left": 150, "right": 20, "top": 10, "bottom": 30},
            "tooltip": {"trigger": "item"},
            "yAxis": category_axis([name for name, _ in rows]),
            "xAxis": {"type": "value", "scale": True},
            "series": [{"type": "boxplot", "data": data,
                        "itemStyle": {"color": "rgba(37,125,224,0.15)", "borderColor": ACCENT}}]}
