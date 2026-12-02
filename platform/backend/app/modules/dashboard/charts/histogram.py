"""How places spread over a figure's range."""
from __future__ import annotations

from app.modules.dashboard.charts import category_axis
from app.modules.dashboard.charts.palette import ACCENT


def _num(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.1f}"


def histogram(bins: list[tuple[float, float, int]], unit: str, level_word: str) -> dict:
    """bins: (low, high, count); level_word: "districts" | "states"."""
    suffix = "%" if unit == "%" else ""
    names = [f"{_num(lo)}–{_num(hi)}{suffix}" for lo, hi, _ in bins]
    return {"grid": {"left": 48, "right": 16, "top": 24, "bottom": 48},
            "tooltip": {"trigger": "item", "formatter": "{b}: {c} " + level_word},
            "xAxis": category_axis(names, axisLabel={"interval": 0, "rotate": 30, "fontSize": 11}),
            "yAxis": {"type": "value", "name": level_word, "minInterval": 1},
            "series": [{"type": "bar", "data": [n for _, _, n in bins], "barCategoryGap": "6%",
                        "itemStyle": {"color": ACCENT, "borderRadius": [4, 4, 0, 0]},
                        "label": {"show": True, "position": "top", "fontSize": 11}}]}
