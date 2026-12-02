"""ECharts option builders. Each returns a plain JSON-able dict that the portal's
one generic box draws with `chart.setOption(option)`.

Rules every builder keeps (spec §13.6):
- No aggregation: values arrive computed and formatted (texts and tooltips too).
- No functions anywhere; tooltips use `{@tip}`, a ready-made text dimension.
- Clickable items carry `filter` ({"state": ...}); the box merges it and asks again.
- Text and axis colours are never set (the portal's theme owns them); only labels
  drawn inside filled cells get a colour, per item, from `palette.label_on`.
"""
from __future__ import annotations

TIP = "{@tip}"


def tip_tooltip(trigger: str = "item") -> dict:
    return {"trigger": trigger, "formatter": TIP}


def category_axis(names: list[str], **extra) -> dict:
    return {"type": "category", "data": list(names), "axisTick": {"show": False}, **extra}


def value_axis(unit: str = "", **extra) -> dict:
    axis = {"type": "value", **extra}
    if unit == "%":
        axis["axisLabel"] = {"formatter": "{value}%"}
    return axis
