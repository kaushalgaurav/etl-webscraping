"""Bar charts: ranking, movers (diverging), current vs previous, breakdowns."""
from __future__ import annotations

from app.modules.dashboard.charts import bar_height, option, point, unit_suffix
from app.modules.dashboard.charts.palette import ACCENT, ACCENT_LIGHT, BAD, GOOD, HIGHLIGHT, NEUTRAL, PALETTE

VERDICT_COLOURS = {"better": GOOD, "worse": BAD}


def _reference(reference: tuple[str, float] | None) -> dict:
    if not reference:
        return {}
    label, value = reference
    return {"annotations": {"xaxis": [{"x": value, "borderColor": NEUTRAL, "strokeDashArray": 4,
                                       "label": {"text": label, "orientation": "horizontal",
                                                 "borderWidth": 0, "style": {"background": "transparent"}}}]}}


# Value labels just past the bar end; colour = the portal theme's text colour (no label_color).
OUTSIDE_LABELS = {"textAnchor": "start", "offsetX": 6}


def _horizontal(n: int, **bar) -> dict:
    return {"bar": {"horizontal": True, "barHeight": bar_height(n), "borderRadius": 4,
                    "borderRadiusApplication": "end", **bar}}


def ranked_bars(items: list[dict], unit: str, reference: tuple[str, float] | None,
                highlight: str | None = None) -> dict:
    """Horizontal bars in the order given (best first: ApexCharts draws the first at the top).
    items: {name, value, text, tip, filter, flagged?}."""
    data = [point(it["name"], it["value"], tip=it.get("tip"), text=it.get("text"), filter=it.get("filter"),
                  color=HIGHLIGHT if it["name"] == highlight else ACCENT_LIGHT if it.get("flagged") else ACCENT)
            for it in items]
    shown = len(items) <= 20
    return option("bar", [{"name": "value", "data": data}], labels=shown, label_colors=shown, value_axis="x",
                  unit=unit_suffix(unit), plotOptions=_horizontal(len(items), dataLabels={"position": "top"}),
                  dataLabels={"enabled": shown, **OUTSIDE_LABELS}, **_reference(reference))


def diverging_bars(items: list[dict], unit_text: str) -> dict:
    """Change since the previous period, either side of zero; colour by verdict."""
    data = [point(it["name"], it["value"], tip=it.get("tip"), text=it.get("text"), filter=it.get("filter"),
                  color=VERDICT_COLOURS.get(it.get("verdict"), NEUTRAL)) for it in items]
    return option("bar", [{"name": "change", "data": data}], value_axis="x",
                  unit=f" {unit_text}" if unit_text else "", plotOptions=_horizontal(len(items)))


def grouped_bars(categories: list[str], series: list[dict]) -> dict:
    """Current vs previous per category. series: {name, values, tips?, filters?}."""
    colours = [ACCENT, ACCENT_LIGHT, NEUTRAL]
    out = []
    for s in series:
        data = []
        for j, (cat, v) in enumerate(zip(categories, s["values"])):
            tips, filters = s.get("tips"), s.get("filters")
            data.append(point(cat, v, tip=tips[j] if tips else None, filter=filters[j] if filters else None))
        out.append({"name": s["name"], "data": data})
    return option("bar", out, tips=any(s.get("tips") for s in series), value_axis="y",
                  colors=[colours[i % len(colours)] for i in range(len(series))],
                  legend={"show": True, "position": "top"},
                  plotOptions={"bar": {"horizontal": False, "columnWidth": "60%", "borderRadius": 4,
                                       "borderRadiusApplication": "end"}},
                  xaxis={"labels": {"rotate": -30, "trim": True}})


def breakdown_bars(items: list[dict], unit: str, stacked: bool) -> dict:
    """Parts of a whole. items: {name, value, text, tip, filter} (one bar each), or with
    stacked=True, {name, parts: [{name, value}]} (one stacked bar per item)."""
    if not stacked:
        data = [point(it["name"], it["value"], tip=it.get("tip"), text=it.get("text"), filter=it.get("filter"),
                      color=ACCENT) for it in items]
        shown = len(items) <= 20
        return option("bar", [{"name": "value", "data": data}], labels=shown, label_colors=shown, value_axis="x",
                      unit=unit_suffix(unit), plotOptions=_horizontal(len(items), dataLabels={"position": "top"}),
                      dataLabels={"enabled": shown, **OUTSIDE_LABELS})
    parts: list[str] = []
    for it in items:
        for p in it["parts"]:
            if p["name"] not in parts:
                parts.append(p["name"])
    series = [{"name": part, "data": [point(it["name"], next((p["value"] for p in it["parts"]
                                                               if p["name"] == part), None)) for it in items]}
              for part in parts]
    return option("bar", series, tips=False, value_axis="x", unit=unit_suffix(unit),
                  colors=[PALETTE[i % len(PALETTE)] for i in range(len(parts))],
                  legend={"show": True, "position": "top"}, chart={"stacked": True},
                  plotOptions=_horizontal(len(items)), stroke={"width": 1, "colors": ["#ffffff"]})
