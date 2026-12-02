"""Treemap of a count: states, each zooming into its districts."""
from __future__ import annotations

from app.modules.dashboard.charts.palette import SEQUENTIAL


def _node(n: dict) -> dict:
    out = {"name": n["name"], "value": n["value"]}
    if n.get("tip"):
        out["tip"] = n["tip"]
    if n.get("filter"):
        out["filter"] = n["filter"]
    if n.get("children"):
        out["children"] = [_node(c) for c in n["children"]]
    return out


def treemap(nodes: list[dict]) -> dict:
    """nodes: {name, value, tip?, filter, children: [...]}; one level shown at a time."""
    return {
        "tooltip": {"formatter": "{b}: {c}"},
        "series": [{"type": "treemap", "data": [_node(n) for n in nodes], "leafDepth": 1,
                    "nodeClick": "zoomToNode", "roam": False, "top": 30, "bottom": 10,
                    "left": 0, "right": 0, "breadcrumb": {"show": True, "top": 0},
                    "label": {"show": True, "formatter": "{b}"},
                    "upperLabel": {"show": True, "height": 22},
                    "levels": [{"color": SEQUENTIAL[2:], "colorMappingBy": "value",
                                "itemStyle": {"borderColor": "#ffffff", "borderWidth": 2, "gapWidth": 2}},
                               {"colorSaturation": [0.35, 0.6],
                                "itemStyle": {"borderColorSaturation": 0.7, "gapWidth": 1, "borderWidth": 1}}]}],
    }
