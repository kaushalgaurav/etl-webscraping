"""Unusual years (spec §5.5): a year in which most series dip (or jump) together and come back.

Rule, per kind of year (calendar or financial) over every yearly series (figure × place):
1. fit a robust straight line (Theil–Sen; log scale for positive series) through the series'
   other years within 4 years of it (at least 4 of them);
2. the year is unusual when, in ≥ 60% of the series that have it, it sits ≥ 1.5 typical
   deviations off that line in the same direction, and the dip has the shape of one: it falls
   off the pace of the years before it and the first normal year after it climbs back (each by
   ≥ 1.5 × the series' own year-to-year wobble) and is near the line again. A run of unusual
   years (2020–2021) counts as one dip, judged at its deepest year;
3. mark the worst such year, refit without it, repeat; at most 3 years.
Files that share no figure are judged apart: a second file without the COVID dip must not hide it in
the first, nor lend it to figures that never had it. Files that hold the same figures (one per state
or per year) are judged together.
The first and last data years are never judged (a dip needs years on both sides). Unusual years
are kept on the dashboard (shaded) and left out of estimates and pattern fitting.

Tuned on the sample (spec §5.5 lets the builder tune; its acceptance check decides): the spec's
starting rule (all years, 3 deviations, back within 1.5) marked neither 2020 nor 2021, since a
line through all 13 other years bends around these series' slow curve and their own wobble is
3–6% a year. With this rule 2021 holds in 87% of series, then 2020 in 65%; no other year passes
34%. A lasting step down is not a dip (the year after it moves at the usual pace), and neither
are the years before a step.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
import pandas as pd

from app.modules.web_warehouse.years import is_part_year, year_kind

SHARE = 0.6
OFF = 1.5
WINDOW = 4
MAX_YEARS = 3
MIN_FIT = 4


@dataclass
class Found:
    years: list[str] = field(default_factory=list)          # periods as written, oldest first
    directions: dict[str, str] = field(default_factory=dict)  # period -> dip | jump
    shares: dict[str, float] = field(default_factory=dict)
    note: str | None = None
    groups: list["Found"] = field(default_factory=list)       # one per set of files judged together
    sources: frozenset = frozenset()                          # a group's files

    def of(self, source) -> "Found":
        return next((g for g in self.groups if source in g.sources), self)


def _yearly(values: pd.DataFrame) -> pd.DataFrame:
    v = values[values["period"].notna() & values["start_year"].notna()]
    if v.empty:
        return v.assign(kind=None)
    v = v[~v["period"].map(is_part_year).astype(bool)]
    return v.assign(kind=v["period"].map(year_kind))


def _fit_deviations(x: np.ndarray, t: np.ndarray, exclude: list[int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(residuals of every year, typical deviation per series, points used per series)."""
    xf = x.copy()
    xf[:, exclude] = np.nan
    pairs = list(combinations(range(len(t)), 2))
    a = np.array([p[0] for p in pairs])
    b = np.array([p[1] for p in pairs])
    with np.errstate(invalid="ignore", divide="ignore"), _quiet():
        slope = np.nanmedian((xf[:, b] - xf[:, a]) / (t[b] - t[a]), axis=1)
        intercept = np.nanmedian(xf - slope[:, None] * t[None, :], axis=1)
        resid = x - (intercept[:, None] + slope[:, None] * t[None, :])
        rf = np.where(np.isnan(xf), np.nan, resid)
        centre = np.nanmedian(rf, axis=1)
        sigma = 1.4826 * np.nanmedian(np.abs(rf - centre[:, None]), axis=1)
    scale = np.nanmedian(np.abs(xf), axis=1)
    sigma = np.maximum(np.nan_to_num(sigma, nan=np.inf), 1e-9 + 1e-6 * np.nan_to_num(scale))
    return resid, sigma, np.sum(~np.isnan(xf), axis=1)


class _quiet:
    def __enter__(self):
        import warnings

        self._w = warnings.catch_warnings()
        self._w.__enter__()
        warnings.simplefilter("ignore", RuntimeWarning)

    def __exit__(self, *exc):
        return self._w.__exit__(*exc)


def _run(j: int, marked: list[int]) -> list[int]:
    """Year j with the marked years next to it: one dip (2020–2021)."""
    run = {j}
    while min(run) - 1 in marked:
        run.add(min(run) - 1)
    while max(run) + 1 in marked:
        run.add(max(run) + 1)
    return sorted(run)


def _wobble(x: np.ndarray, cols: list[int]) -> np.ndarray:
    """Each series' own year-to-year noise: robust spread of its second differences ÷ √6. A single
    step changes only two of them, so it barely moves this (unlike the line's misses)."""
    with _quiet():
        d2 = np.diff(x[:, cols], 2, axis=1)
        centre = np.nanmedian(d2, axis=1)
        spread = 1.4826 * np.nanmedian(np.abs(d2 - centre[:, None]), axis=1) / np.sqrt(6)
    return np.maximum(np.nan_to_num(spread, nan=np.inf), 1e-6)


def _dip_shape(x: np.ndarray, t: np.ndarray, resid: np.ndarray, sigma: np.ndarray, j: int,
               marked: list[int]) -> tuple[np.ndarray, np.ndarray] | None:
    """(down, up): per series, whether the run holding year j has the shape of a dip (down) or a
    jump (up) that comes back:
    - the run's deepest year is off the pace of the years before it (≥ 1.5 × the series' wobble);
    - the first normal year after the run moves back against it, by as much, at that pace;
    - and that next year is near the local line again (within 1.5 typical deviations or half
      the run's deepest miss).
    A lasting step fails the second test: the year after it moves at the usual pace."""
    n = x.shape[1]
    run = _run(j, marked)
    before = [k for k in range(max(0, run[0] - WINDOW), run[0]) if k not in marked]
    after = [k for k in range(run[-1] + 1, n) if k not in marked]
    if len(before) < 2 or not after:
        return None
    nxt, prev = after[0], before[-1]
    xb, tb = x[:, before], t[before]
    window = [k for k in range(max(0, j - WINDOW), min(n, j + WINDOW + 1)) if k not in marked and k != j]
    noise = OFF * _wobble(x, window)
    with _quiet():
        pace = np.nanmedian(np.stack([(xb[:, b] - xb[:, a]) / (tb[b] - tb[a])
                                      for a, b in combinations(range(len(before)), 2)], axis=1), axis=1)
        gaps = x[:, run] - (x[:, [prev]] + pace[:, None] * (t[run][None, :] - t[prev]))
        deepest = np.nanargmax(np.abs(np.nan_to_num(gaps)), axis=1)
        leave = gaps[np.arange(len(gaps)), deepest]
        bounce = x[:, nxt] - x[:, run[-1]] - pace * (t[nxt] - t[run[-1]])
        miss = np.nanmax(np.abs(resid[:, run]), axis=1)
    near = np.abs(resid[:, nxt]) <= np.maximum(OFF * sigma, 0.5 * miss)
    down = near & (leave <= -noise) & (bounce >= noise)
    up = near & (leave >= noise) & (bounce <= -noise)
    return np.nan_to_num(down, nan=False).astype(bool), np.nan_to_num(up, nan=False).astype(bool)


def _find_kind(v: pd.DataFrame) -> list[tuple[int, str, float]]:
    """[(start year, dip|jump, share)] for one kind of year."""
    m = v.pivot_table(index=["figure_key", "place"], columns="start_year", values="value", aggfunc="mean")
    years = [int(c) for c in m.columns]
    if len(years) < MIN_FIT + 2:
        return []
    raw = m.to_numpy(dtype=float)
    positive = np.nanmin(raw, axis=1) > 0
    x = np.where(positive[:, None], np.log(np.where(raw > 0, raw, np.nan)), raw)
    t = np.array(years, dtype=float)
    marked: list[int] = []
    out = []
    for _round in range(MAX_YEARS):
        best = None
        for j in range(1, len(years) - 1):         # never the first or last data year
            if j in marked:
                continue
            far = [k for k in range(len(years)) if abs(k - j) > WINDOW]
            resid, sigma, used = _fit_deviations(x, t, marked + [j] + far)
            dev = resid[:, j] / sigma
            shape = _dip_shape(x, t, resid, sigma, j, marked)
            if shape is None:
                continue
            dips, jumps = shape
            eligible = ~np.isnan(x[:, j]) & (used >= MIN_FIT)
            n = int(eligible.sum())
            if n == 0:
                continue
            down = int(np.sum(eligible & (dev <= -OFF) & dips))
            up = int(np.sum(eligible & (dev >= OFF) & jumps))
            share = max(down, up) / n
            size = float(np.nanmedian(np.abs(dev[eligible])))
            if share >= SHARE and (best is None or (share, size) > (best[1], best[2])):
                best = (j, share, size, "dip" if down >= up else "jump")
        if best is None:
            break
        marked.append(best[0])
        out.append((years[best[0]], best[3], best[1]))
    return out


def _span(periods: list[str]) -> str:
    return periods[0] if len(periods) == 1 else (
        f"{periods[0]}–{periods[-1]}" if len(periods) == 2 else ", ".join(periods[:-1]) + f" and {periods[-1]}")


def _together(v: pd.DataFrame) -> list[frozenset]:
    """The files, in sets that share figures (directly or through another file)."""
    sets: list[set] = []
    for _key, sources in v.groupby("figure_key", sort=False)["source"].unique().items():
        mine = set(sources)
        for s in [s for s in sets if s & mine]:
            mine |= s
            sets.remove(s)
        sets.append(mine)
    return [frozenset(s) for s in sets]


def find(values: pd.DataFrame) -> Found:
    v = _yearly(values)
    if v.empty:
        return Found()
    if "source" not in v:
        return _find(v)
    groups = []
    for sources in _together(v):
        one = _find(v[v["source"].isin(sources)])
        one.sources = sources
        groups.append(one)
    if len(groups) == 1:
        return Found(groups[0].years, groups[0].directions, groups[0].shares, groups[0].note, groups)
    out = Found(groups=groups)
    for g in groups:
        out.directions.update(g.directions)
        for period, share in g.shares.items():
            out.shares[period] = max(share, out.shares.get(period, 0))
    out.years = sorted(out.directions)
    notes = {g.note for g in groups}
    out.note = notes.pop() if len(notes) == 1 else "; ".join(
        f"in {', '.join(sorted(map(str, g.sources)))}, {g.note}" for g in groups if g.note) or None
    return out


def _find(v: pd.DataFrame) -> Found:
    found = Found()
    for kind, group in v.groupby("kind"):
        label = group.drop_duplicates("start_year").set_index("start_year")["period"]
        for year, direction, share in _find_kind(group):
            period = label[year]
            found.years.append(period)
            found.directions[period] = direction
            found.shares[period] = round(share, 3)
    found.years.sort()
    if found.years:
        kinds = set(found.directions.values())
        what = "a dip and a bounce back" if kinds == {"dip"} else (
            "a jump and a fall back" if kinds == {"jump"} else "a sudden move and a return")
        found.note = (f"{_span(found.years)} looked unusual in most figures ({what}) and "
                      f"{'are' if len(found.years) > 1 else 'is'} not used for estimates")
    return found


def flags(values: pd.DataFrame, found: Found) -> pd.Series:
    """True on every row of a year that is unusual in the row's own files."""
    if not found.groups:
        return values["period"].isin(found.years)
    odd = {(s, y) for g in found.groups for s in g.sources for y in g.years}
    return pd.Series([k in odd for k in zip(values["source"], values["period"])], index=values.index, dtype=bool)
