"""Bar charts: ranking, movers (diverging), current vs previous, breakdowns, dot plot."""
from __future__ import annotations

from app.modules.dashboard.charts import category_axis, tip_tooltip, value_axis
from app.modules.dashboard.charts.palette import ACCENT, ACCENT_LIGHT, BAD, GOOD, HIGHLIGHT, NEUTRAL

VERDICT_COLOURS = {"better": GOOD, "worse": BAD}


def _item(it: dict, colour: str, radius: list[int]) -> dict:
    out = {"name": it["name"], "value": [it["value"], it["name"], it.get("tip") or it.get("text") or ""],
           "itemStyle": {"color": colour, "borderRadius": radius}}
    if it.get("filter"):
        out["filter"] = it["filter"]
    return out


def _reference_line(reference: tuple[str, float] | None) -> dict | None:
    if not reference:
        return None
    label, value = reference
    return {"silent": True, "symbol": "none", "lineStyle": {"type": "dashed", "color": NEUTRAL},
            "label": {"formatter": label, "position": "end"}, "data": [{"xAxis": value}]}


def ranked_bars(items: list[dict], unit: str, reference: tuple[str, float] | None,
                highlight: str | None = None) -> dict:
    """Horizontal bars, items in the order given (caller sorts ascending: best at the top)."""
    data = []
    for it in items:
        colour = HIGHLIGHT if it["name"] == highlight else ACCENT_LIGHT if it.get("flagged") else ACCENT
        data.append(_item(it, colour, [0, 4, 4, 0]))
    for it, d in zip(items, data):        # the label shows the formatted value ("82.8%")
        d["value"].append(it.get("text") or f"{it['value']}{'%' if unit == '%' else ''}")
    series = {"type": "bar", "barWidth": "62%", "dimensions": ["value", "name", "tip", "text"],
              "encode": {"x": 0, "y": 1, "tooltip": 2}, "data": data,
              "label": {"show": len(items) <= 20, "position": "right", "formatter": "{@text}"}}
    if (line := _reference_line(reference)):
        series["markLine"] = line
    return {"grid": {"left": 150, "right": 56, "top": 28, "bottom": 24, "containLabel": False},
            "tooltip": tip_tooltip(), "xAxis": value_axis(unit),
            "yAxis": category_axis([it["name"] for it in items]), "series": [series]}


def dot_plot(items: list[dict], unit: str, reference: tuple[str, float] | None) -> dict:
    """Ranking as dots (an alternative to bars when values sit far from zero)."""
    data = [{"name": it["name"], "value": [it["value"], it["name"], it.get("tip") or ""],
             **({"filter": it["filter"]} if it.get("filter") else {}),
             "itemStyle": {"color": ACCENT_LIGHT if it.get("flagged") else ACCENT}} for it in items]
    series = {"type": "scatter", "symbolSize": 10, "dimensions": ["value", "name", "tip"],
              "encode": {"x": 0, "y": 1, "tooltip": 2}, "data": data}
    if (line := _reference_line(reference)):
        series["markLine"] = line
    return {"grid": {"left": 150, "right": 40, "top": 28, "bottom": 24},
            "tooltip": tip_tooltip(), "xAxis": value_axis(unit, scale=True),
            "yAxis": category_axis([it["name"] for it in items], splitLine={"show": True}),
            "series": [series]}


def diverging_bars(items: list[dict], unit_text: str) -> dict:
    """Change since the previous period; colour by verdict (better / worse / neutral)."""
    data = []
    for it in items:
        colour = VERDICT_COLOURS.get(it.get("verdict"), NEUTRAL)
        radius = [0, 4, 4, 0] if it["value"] >= 0 else [4, 0, 0, 4]
        data.append(_item(it, colour, radius))
    return {"grid": {"left": 150, "right": 60, "top": 10, "bottom": 30},
            "tooltip": tip_tooltip(),
            "xAxis": {"type": "value", "axisLabel": {"formatter": "{value} " + unit_text} if unit_text else {}},
            "yAxis": category_axis([it["name"] for it in items]),
            "series": [{"type": "bar", "barWidth": "60%", "dimensions": ["value", "name", "tip"],
                        "encode": {"x": 0, "y": 1, "tooltip": 2}, "data": data}]}


def grouped_bars(categories: list[str], series: list[dict]) -> dict:
    """Current vs previous per category. series: {name, values, tips?, filters?}."""
    colours = [ACCENT, ACCENT_LIGHT, NEUTRAL]
    out = []
    for i, s in enumerate(series):
        data = []
        for j, v in enumerate(s["values"]):
            item = {"value": v}
            if s.get("filters"):
                item["filter"] = s["filters"][j]
            data.append(item)
        out.append({"type": "bar", "name": s["name"], "data": data,
                    "itemStyle": {"color": colours[i % len(colours)], "borderRadius": [4, 4, 0, 0]}})
    return {"grid": {"left": 56, "right": 16, "top": 36, "bottom": 60},
            "legend": {"top": 0}, "tooltip": {"trigger": "axis"},
            "xAxis": category_axis(categories, axisLabel={"interval": 0, "rotate": 30 if len(categories) > 6 else 0}),
            "yAxis": {"type": "value"}, "series": out}


def breakdown_bars(items: list[dict], unit: str, stacked: bool) -> dict:
    """Parts of a whole. items: {name, value, text, tip, filter} (one bar each), or with
    stacked=True, {name, parts: [{name, value}]} (one stacked bar per item)."""
    if not stacked:
        return {"grid": {"left": 150, "right": 56, "top": 10, "bottom": 24},
                "tooltip": tip_tooltip(), "xAxis": value_axis(unit),
                "yAxis": category_axis([it["name"] for it in items]),
                "series": [{"type": "bar", "barWidth": "60%", "dimensions": ["value", "name", "tip"],
                            "encode": {"x": 0, "y": 1, "tooltip": 2},
                            "data": [_item(it, ACCENT, [0, 4, 4, 0]) for it in items]}]}
    parts = []
    for it in items:
        for p in it["parts"]:
            if p["name"] not in parts:
                parts.append(p["name"])
    colours = [ACCENT, "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
    series = []
    for i, part in enumerate(parts):
        values = [next((p["value"] for p in it["parts"] if p["name"] == part), None) for it in items]
        series.append({"type": "bar", "name": part, "stack": "total", "data": values,
                       "itemStyle": {"color": colours[i % len(colours)], "borderColor": "#ffffff",
                                     "borderWidth": 1}})
    return {"grid": {"left": 150, "right": 24, "top": 36, "bottom": 24}, "legend": {"top": 0},
            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
            "xAxis": value_axis(unit), "yAxis": category_axis([it["name"] for it in items]),
            "series": series}
