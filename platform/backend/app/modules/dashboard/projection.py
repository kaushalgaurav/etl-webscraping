"""Straight-line trend projections with a 90% prediction interval. Pure maths."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.modules.web_warehouse import years

MIN_POINTS = 3
MAX_POINTS = 6
MIN_R2 = 0.5
Z_90 = 1.645

_YEAR_SPAN = re.compile(r"^(\d{4})-(\d{2,4})$")
_YEAR_ONE = re.compile(r"^(\d{4})$")


@dataclass(frozen=True)
class Projection:
    slope: float  # per year
    r2: float
    n: int
    labels: list[str]
    values: list[float]
    low: list[float]
    high: list[float]


def year_start(text: str) -> int | None:
    """Starting year of a period label ('2019-2020' -> 2019, '2026' -> 2026), else None."""
    s = str(text or "").strip()
    m = _YEAR_SPAN.match(s) or _YEAR_ONE.match(s)
    return int(m.group(1)) if m else None


def next_labels(last: str, steps: int) -> list[str] | None:
    """Next `steps` period labels after `last` ('2019-2020' -> ['2020-2021', ...]), else None."""
    if steps <= 0:
        return []
    s = str(last or "").strip()
    m = _YEAR_SPAN.match(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        width = len(m.group(2))
        mod = 10 ** width
        return [f"{a + k}-{(b + k) % mod:0{width}d}" for k in range(1, steps + 1)]
    m = _YEAR_ONE.match(s)
    if m:
        a = int(m.group(1))
        return [str(a + k) for k in range(1, steps + 1)]
    return None


def _clamp(value: float, unit: str) -> float:
    if (unit or "").strip() == "%":
        return min(100.0, max(0.0, value))
    return max(0.0, value)


def project(points: list[tuple[str, float]], unit: str, steps: int = 2) -> Projection | None:
    """Ordinary least squares over the last 3-6 usable points (oldest first).
    Returns None for <3 usable points, unparseable years, R² < 0.5, or zero variance in years."""
    usable: list[tuple[int, float, str]] = []
    # A part year is never a point, and the line stays in one kind of year (the latest's).
    whole = [(label, v) for label, v in points if not years.is_part_year(label)]
    kind = next((years.year_kind(label) for label, _ in reversed(whole)
                 if years.year_kind(label)), None)
    for label, v in whole:
        if kind and years.year_kind(label) not in (kind, None):
            continue
        yr = year_start(label)
        if yr is not None and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            usable.append((yr, float(v), str(label).strip()))
    usable = usable[-MAX_POINTS:]
    n = len(usable)
    if n < MIN_POINTS:
        return None
    future = next_labels(usable[-1][2], steps)
    if future is None:
        return None

    xs = [x for x, _, _ in usable]
    ys = [y for _, y, _ in usable]
    x_mean = sum(xs) / n
    y_mean = sum(ys) / n
    sxx = sum((x - x_mean) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = y_mean - slope * x_mean
    ssr = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    sst = sum((y - y_mean) ** 2 for y in ys)
    r2 = 1.0 if sst == 0 else max(0.0, 1.0 - ssr / sst)
    if r2 < MIN_R2:
        return None

    se = math.sqrt(max(0.0, ssr) / (n - 2))
    values, lows, highs = [], [], []
    last_x = xs[-1]
    for k in range(1, steps + 1):
        x0 = last_x + k
        y0 = intercept + slope * x0
        half = Z_90 * se * math.sqrt(1.0 + 1.0 / n + ((x0 - x_mean) ** 2) / sxx)
        values.append(_clamp(y0, unit))
        lows.append(_clamp(y0 - half, unit))
        highs.append(_clamp(y0 + half, unit))

    return Projection(slope=slope, r2=r2, n=n, labels=future, values=values, low=lows, high=highs)
