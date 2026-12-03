"""How places spread over a figure's range."""
from __future__ import annotations

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import ACCENT


def _num(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.1f}"


def histogram(bins: list[tuple[float, float, int]], unit: str, level_word: str) -> dict:
    """bins: (low, high, count); level_word: "districts" | "states"."""
    suffix = "%" if unit == "%" else ""
    data = []
    for lo, hi, n in bins:
        name = f"{_num(lo)}–{_num(hi)}{suffix}"
        data.append(point(name, n, tip=f"{name}: {n} {level_word}", text=str(n)))
    return option("bar", [{"name": level_word, "data": data}], labels=True, colors=[ACCENT],
                  plotOptions={"bar": {"horizontal": False, "columnWidth": "94%", "borderRadius": 4,
                                       "borderRadiusApplication": "end", "dataLabels": {"position": "top"}}},
                  xaxis={"labels": {"rotate": -30}}, yaxis={"title": {"text": level_word}, "decimalsInFloat": 0})
