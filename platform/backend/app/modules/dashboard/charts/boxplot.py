"""Spread of district values within each state."""
from __future__ import annotations

from app.modules.dashboard.charts import bar_height, option, point
from app.modules.dashboard.charts.palette import ACCENT, ACCENT_LIGHT


def boxplot(rows: list[tuple[str, list[float]]]) -> dict:
    """rows: (state, [min, q1, median, q3, max])."""
    data = [point(name, list(five), filter={"state": name}) for name, five in rows]
    return option("boxPlot", [{"name": "spread", "type": "boxPlot", "data": data}], tips=False,
                  plotOptions={"bar": {"horizontal": True, "barHeight": bar_height(len(rows))},
                               "boxPlot": {"colors": {"upper": ACCENT_LIGHT, "lower": ACCENT}}})
