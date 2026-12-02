"""Lines over periods: a figure's trend, and ranks over time (bump chart)."""
from __future__ import annotations

from app.modules.dashboard.charts import category_axis
from app.modules.dashboard.charts.palette import ACCENT, ACCENT_LIGHT, NEUTRAL

COLOURS = [ACCENT, "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def trend(categories: list[str], series: list[dict], unit: str, note: str | None) -> dict:
    """series: {name, values, filter_by_index?: [filter per point]}."""
    out = []
    for i, s in enumerate(series):
        data = []
        for j, v in enumerate(s["values"]):
            item = {"value": v}
            filters = s.get("filter_by_index")
            if filters and j < len(filters) and filters[j]:
                item["filter"] = filters[j]
            data.append(item)
        colour = COLOURS[i % len(COLOURS)] if len(series) > 1 else ACCENT
        out.append({"type": "line", "name": s["name"], "data": data, "symbolSize": 8,
                    "lineStyle": {"width": 2, "color": colour}, "itemStyle": {"color": colour},
                    "connectNulls": False})
    option = {"grid": {"left": 56, "right": 24, "top": 36, "bottom": 40},
              "tooltip": {"trigger": "axis"},
              "xAxis": category_axis(categories, boundaryGap=False),
              "yAxis": {"type": "value", "scale": True,
                        **({"axisLabel": {"formatter": "{value}%"}} if unit == "%" else {})},
              "series": out}
    if len(series) > 1:
        option["legend"] = {"top": 0}
    if note:
        option["title"] = {"subtext": note, "left": "right", "top": 0, "padding": 0}
    return option


def bump(periods: list[str], series: list[dict]) -> dict:
    """Ranks over periods (1 = best at the top). series: {name, ranks, filter?}."""
    out = []
    for i, s in enumerate(series):
        colour = COLOURS[i % len(COLOURS)] if i < len(COLOURS) else NEUTRAL
        data = [{"value": r, **({"filter": s["filter"]} if s.get("filter") else {})} for r in s["ranks"]]
        out.append({"type": "line", "name": s["name"], "data": data, "symbolSize": 10,
                    "lineStyle": {"width": 2, "color": colour}, "itemStyle": {"color": colour},
                    "endLabel": {"show": True, "formatter": "{a}"}, "emphasis": {"focus": "series"}})
    return {"grid": {"left": 40, "right": 140, "top": 20, "bottom": 30},
            "tooltip": {"trigger": "item", "formatter": "{a}: rank {c}"},
            "xAxis": category_axis(periods, boundaryGap=False),
            "yAxis": {"type": "value", "inverse": True, "min": 1, "interval": 1,
                      "splitLine": {"lineStyle": {"color": ACCENT_LIGHT, "opacity": 0.2}}},
            "series": out}
