"""Descriptive statistics over per-place values. Pure Python.

Every function ignores None/NaN and returns None (or {}) when the answer is
undefined: too few places, or no spread. Nothing returned is ever NaN.
"""
from __future__ import annotations

import math
import statistics

MIN_N = 5          # fewest shared places for a correlation
EQUAL_BINS = 8


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def clean(values: dict[str, float | None]) -> dict[str, float]:
    return {k: float(v) for k, v in values.items() if is_number(v)}


def quantiles(xs: list[float]) -> tuple[float, float, float] | None:
    xs = [float(x) for x in xs if is_number(x)]
    if len(xs) < 2:
        return None
    q1, q2, q3 = statistics.quantiles(xs, n=4, method="inclusive")
    return q1, q2, q3


def five_number(xs: list[float]) -> list[float] | None:
    xs = [float(x) for x in xs if is_number(x)]
    q = quantiles(xs)
    if q is None:
        return None
    return [min(xs), q[0], q[1], q[2], max(xs)]


def mad_z(xs: dict[str, float]) -> dict[str, float]:
    """Robust z per place: 0.6745 * (x - median) / MAD."""
    xs = clean(xs)
    if len(xs) < 3:
        return {}
    med = statistics.median(xs.values())
    mad = statistics.median(abs(v - med) for v in xs.values())
    if mad == 0:
        return {}
    return {k: 0.6745 * (v - med) / mad for k, v in xs.items()}


def _ranks(values: list[float]) -> list[float]:
    """Average ranks (ties share the mean of their positions)."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: dict[str, float], b: dict[str, float]) -> tuple[float | None, int]:
    """(rho, number of places both have). None below MIN_N places or with no spread."""
    a, b = clean(a), clean(b)
    shared = sorted(set(a) & set(b))
    n = len(shared)
    if n < MIN_N:
        return None, n
    ra, rb = _ranks([a[k] for k in shared]), _ranks([b[k] for k in shared])
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    if va == 0 or vb == 0:
        return None, n
    return round(cov / math.sqrt(va * vb), 6), n


def _percent_edges(xs: list[float]) -> list[float]:
    low = max(0.0, min(70.0, math.floor(min(xs) / 10) * 10))
    edges = [float(e) for e in range(int(low), 70, 10)] + [float(e) for e in range(70, 101, 5)]
    if max(xs) > 100:
        edges.append(math.ceil(max(xs)))
    return edges


def bins(xs: list[float], percent: bool = False) -> list[tuple[float, float, int]]:
    """Histogram bins as (low, high, count). Percentages: 10-point bins below 70,
    5-point bins up to 100, one bin above 100. Otherwise 8 equal bins."""
    xs = [float(x) for x in xs if is_number(x)]
    if not xs:
        return []
    if percent:
        edges = _percent_edges(xs)
    else:
        lo, hi = min(xs), max(xs)
        if lo == hi:
            return [(lo, hi, len(xs))]
        step = (hi - lo) / EQUAL_BINS
        edges = [lo + i * step for i in range(EQUAL_BINS)] + [hi]
    out = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        last = i == len(edges) - 2
        n = sum(1 for x in xs if (lo <= x < hi) or (last and x == hi) or (i == 0 and x < lo))
        out.append((round(lo, 6), round(hi, 6), n))
    return out
