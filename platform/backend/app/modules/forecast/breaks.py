"""Years where a figure's recording changed (spec §5.3), judged on the same rule Nima uses.

A change is a break when the India-wide value moves several-fold (or 25 points for a %)
*and* most districts that report both years moved the same way. With too few districts
reporting both years, the India series alone is judged, on the national thresholds.
"""
from __future__ import annotations

from app.modules.agent.query.breaks import (BROAD, COUNT_RATIO, DISTRICT_POINTS, DISTRICT_RATIO,
                                            MIN_DISTRICTS, PCT_POINTS)
from app.modules.dashboard_report import frame as fr


def _moved(old: float, new: float, unit: str, count_ratio: float, points: float) -> int:
    """+1 / -1 when `new` moved up / down by the threshold, else 0."""
    if (unit or "").strip() == "%":
        diff = new - old
        return 1 if diff >= points else -1 if diff <= -points else 0
    if old <= 0 and new <= 0:
        return 0
    if old <= 0:
        return 1
    if new <= 0:
        return -1
    ratio = new / old
    return 1 if ratio >= count_ratio else -1 if ratio <= 1 / count_ratio else 0


def break_years(by_place: dict[str, dict[str, float]], unit: str) -> set[str]:
    """`by_place`: place key -> {year label: value}. Returns the later year of each break."""
    india = by_place.get("india", {})
    labels = sorted({y for vals in by_place.values() for y in vals}, key=lambda y: (fr._year_start(y), y))
    districts = {k: v for k, v in by_place.items() if k.startswith("d:")}
    found: set[str] = set()
    for prev, year in zip(labels, labels[1:]):
        if prev not in india or year not in india:
            continue
        national = _moved(india[prev], india[year], unit, COUNT_RATIO, PCT_POINTS)
        if not national:
            continue
        both = [v for v in districts.values() if prev in v and year in v]
        if len(both) < MIN_DISTRICTS:
            found.add(year)
            continue
        same = sum(1 for v in both
                   if _moved(v[prev], v[year], unit, DISTRICT_RATIO, DISTRICT_POINTS) == national)
        if same / len(both) >= BROAD:
            found.add(year)
    return found
