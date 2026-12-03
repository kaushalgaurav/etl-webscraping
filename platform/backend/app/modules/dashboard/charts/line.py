"""Lines over periods: a figure's trend, and ranks over time (bump chart)."""
from __future__ import annotations

from app.modules.dashboard.charts import option, point, unit_suffix
from app.modules.dashboard.charts.palette import ACCENT, NEUTRAL, PALETTE


def trend(categories: list[str], series: list[dict], unit: str, note: str | None) -> dict:
    """series: {name, values, tips?, filter_by_index?: [filter per point]}."""
    out = []
    for s in series:
        filters, tips = s.get("filter_by_index") or [], s.get("tips") or []
        data = [point(cat, v, tip=tips[j] if j < len(tips) else None,
                      filter=filters[j] if j < len(filters) else None)
                for j, (cat, v) in enumerate(zip(categories, s["values"]))]
        out.append({"name": s["name"], "data": data})
    colours = [PALETTE[i % len(PALETTE)] for i in range(len(series))] if len(series) > 1 else [ACCENT]
    extra = {"subtitle": {"text": note, "align": "right"}} if note else {}
    return option("line", out, tips=any(s.get("tips") for s in series), value_axis="y", unit=unit_suffix(unit),
                  colors=colours, stroke={"width": 2, "curve": "straight"}, markers={"size": 5},
                  legend={"show": len(series) > 1, "position": "top"},
                  tooltip={"enabled": True, "shared": True, "intersect": False}, **extra)


def bump(periods: list[str], series: list[dict]) -> dict:
    """Ranks over periods (1 = best at the top). series: {name, ranks, filter?}."""
    out = []
    for s in series:
        data = [point(p, r, tip=f"{s['name']}: rank {r} in {p}" if r is not None else None, filter=s.get("filter"))
                for p, r in zip(periods, s["ranks"])]
        out.append({"name": s["name"], "data": data})
    top = max((r for s in series for r in s["ranks"] if r is not None), default=1)
    colours = [PALETTE[i] if i < len(PALETTE) else NEUTRAL for i in range(len(series))]
    return option("line", out, colors=colours, stroke={"width": 2}, markers={"size": 6},
                  legend={"show": True, "position": "right"},
                  yaxis={"reversed": True, "min": 1, "max": top, "tickAmount": max(1, min(top - 1, 10)),
                         "decimalsInFloat": 0})
