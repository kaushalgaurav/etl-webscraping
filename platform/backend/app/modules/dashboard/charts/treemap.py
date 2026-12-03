"""Treemap of a count, one level: clicking a state filters to it (its districts then)."""
from __future__ import annotations

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import SEQUENTIAL


def treemap(nodes: list[dict]) -> dict:
    """nodes: {name, value, tip?, filter, children?}; children are not drawn (drill = click)."""
    data = [point(n["name"], n["value"], tip=n.get("tip"), filter=n.get("filter")) for n in nodes]
    return option("treemap", [{"data": data}], colors=[SEQUENTIAL[4]], legend={"show": False},
                  dataLabels={"enabled": True},
                  plotOptions={"treemap": {"enableShades": True, "shadeIntensity": 0.4,
                                           "distributed": False}})
