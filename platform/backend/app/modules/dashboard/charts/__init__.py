"""Chart builders: ApexCharts options, and the Leaflet payload for maps (map.py).

Each ApexCharts builder returns a plain JSON-able dict the portal's one generic box
draws with `new ApexCharts(el, option)`. Rules every builder keeps:
- No aggregation: values arrive computed and formatted (texts and tooltips too).
- No functions (ApexCharts formats through functions, which JSON can't carry).
  Instead every data point carries what the box's generic helpers show:
  `tip` (tooltip text), `text` (data-label text), `label_color` (label colour on
  a filled cell) and `filter` (merged into the filters on click). The `nimbli`
  block says which helpers to switch on and how to label the value axis.
- `nimbli.axes` = {axis: unit suffix}: the box formats those axes' numbers
  (Indian grouping + suffix); category axes are left alone.
- Text and axis colours are never set (the portal's theme owns them); mark
  colours (fills, good/bad, highlight) are set here and must not be changed.
"""
from __future__ import annotations

APEXCHARTS_VERSION = "3.54.1"


def point(x, y, *, tip: str | None = None, text: str | None = None, filter: dict | None = None,
          color: str | None = None, label_color: str | None = None, **extra) -> dict:
    """One data point: {x, y} plus the fields the generic box reads."""
    out = {"x": x, "y": y}
    if color:
        out["fillColor"] = color
    if tip:
        out["tip"] = tip
    if text is not None:
        out["text"] = text
    if label_color:
        out["label_color"] = label_color
    if filter:
        out["filter"] = filter
    out.update(extra)
    return out


def option(kind: str, series: list[dict], *, tips: bool = True, labels: bool = False,
           label_colors: bool = False, value_axis: str | None = None, unit: str = "",
           axes: dict[str, str] | None = None, **extra) -> dict:
    """An ApexCharts option with the common settings. `value_axis` ("x" | "y") is the
    axis whose numbers the box formats (Indian grouping + `unit`); `axes` = several
    ({"x": "%", "y": ""}). Category axes are never listed."""
    axes = dict(axes) if axes is not None else ({value_axis: unit} if value_axis else {})
    out = {
        "chart": {"type": kind, "toolbar": {"show": False}, "zoom": {"enabled": False},
                  "animations": {"enabled": False}},
        "series": series,
        "dataLabels": {"enabled": labels},
        "legend": {"show": False},
        "tooltip": {"enabled": True, "shared": False, "intersect": True},
        "states": {"active": {"filter": {"type": "none"}}},
        "nimbli": {"tips": tips, "labels": labels, "label_colors": label_colors,
                   "axes": axes},
    }
    for key, value in extra.items():
        if key == "chart":
            out["chart"].update(value)
        else:
            out[key] = value
    return out


def unit_suffix(unit: str) -> str:
    return "%" if unit == "%" else ""


def bar_height(n: int) -> str:
    return "62%" if n > 3 else "40%"
