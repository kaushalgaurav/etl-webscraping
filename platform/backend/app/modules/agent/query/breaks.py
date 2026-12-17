"""Year-to-year jumps too large and too broad to be a real change.

When a figure's India-wide value moves several-fold between two years *and* most districts
moved the same way, the way it is recorded almost always changed (2019-20: HMIS's
"Infants given Measles" fell from 9.2 million to 0.9 million because Measles was replaced
by the MR vaccine, so "% Drop Out between BCG & Measles" jumped to ~100% everywhere).
Such a figure gets a `caution` in Nima's catalogue and in every query result that reads it,
so the answer says the years aren't comparable instead of ranking the jump.

Only districts that report the figure in both years are compared, so a change in how many
districts report doesn't look like a jump. A survey with one year has no jumps.
"""
from __future__ import annotations

import pandas as pd

from app.modules.web_warehouse import years

from app.modules.dashboard_report import frame as fr

MIN_DISTRICTS = 10       # fewer districts reporting both years: not judged
COUNT_RATIO = 3.0        # India total ×3 or ÷3 ...
DISTRICT_RATIO = 2.0     # ... and a district counts as moving the same way at ×2 / ÷2
PCT_POINTS = 25.0        # a % moving 25 points nationally ...
DISTRICT_POINTS = 15.0   # ... and a district counts at 15 points the same way
RATE_SHARE = 0.5         # other rates: half their value nationally and per district
BROAD = 0.6              # share of districts that must have moved the same way
FULL = "Full year (Apr–Mar)"
_ORDER = {fr.PERIOD_LABELS.get(p, p): i for i, p in enumerate(fr.PERIOD_ORDER)}


def _period(frame: pd.DataFrame, y0: str, y1: str) -> str | None:
    """One period both years have: the full year, else the latest common one."""
    common = set(frame.loc[frame["year"] == y0, "period"].dropna()) & \
        set(frame.loc[frame["year"] == y1, "period"].dropna())
    if not common:
        return None
    return FULL if FULL in common else max(common, key=lambda p: (_ORDER.get(p, -1), p))


def _rows(frame: pd.DataFrame, year: str, period: str | None, columns: list[str]) -> pd.DataFrame:
    rows = frame[frame["year"] == year]
    if period is not None:
        rows = rows[rows["period"] == period]
    rows = rows.drop_duplicates("district_id").set_index("district_id")[columns]
    return rows.apply(pd.to_numeric, errors="coerce")


def _value(v: float, unit: str) -> str:
    if unit == "%":
        return f"{v:.1f}%"
    return f"{v:,.1f} {unit}".strip()


def _pair(frame: pd.DataFrame, name: str, kind: str, unit: str, average_only: bool,
          y0: str, y1: str) -> str | None:
    period = _period(frame, y0, y1) if "period" in frame.columns else None
    if "period" in frame.columns and period is None:
        return None
    parts = [f"{name}_num", f"{name}_den"]
    with_parts = kind == "rate" and not average_only and all(p in frame.columns for p in parts)
    columns = [name] + (parts if with_parts else [])
    a, b = _rows(frame, y0, period, columns), _rows(frame, y1, period, columns)
    both = a.join(b, lsuffix="_0", rsuffix="_1", how="inner").dropna()
    n = len(both)
    if n < MIN_DISTRICTS:
        return None
    x0, x1 = both[f"{name}_0"], both[f"{name}_1"]

    if kind == "count":
        t0, t1 = float(x0.sum()), float(x1.sum())
        if t0 <= 0 or not (t1 >= t0 * COUNT_RATIO or t1 <= t0 / COUNT_RATIO):
            return None
        up = t1 > t0
        moved = int(((x1 >= x0 * DISTRICT_RATIO) & ((x0 > 0) | (x1 > 0))).sum()) if up \
            else int(((x0 > 0) & (x1 <= x0 / DISTRICT_RATIO)).sum())
        what = f"Its total over the {n} districts reporting both years goes from {t0:,.0f} in {y0} to {t1:,.0f} in {y1}"
        how = "at least doubled" if up else "at least halved"
    else:
        if with_parts:
            den0, den1 = both[f"{name}_den_0"].sum(), both[f"{name}_den_1"].sum()
            if not den0 or not den1:
                return None
            scale = 100.0 if unit == "%" else 1.0
            ratio0, ratio1 = (both[f"{name}_num_0"].sum() / den0), (both[f"{name}_num_1"].sum() / den1)
            v0, v1 = float(ratio0 * scale), float(ratio1 * scale)
            if unit != "%":  # the scale is in the figure's own values: take it from the medians
                v0, v1 = float(x0.median()), float(x1.median())
            what_how = f"Its value for all {n} districts reporting both years together goes"
        else:
            v0, v1 = float(x0.median()), float(x1.median())
            what_how = f"Its median district (of the {n} reporting both years) goes"
        up = v1 > v0
        sign = 1 if up else -1
        if unit == "%":
            if abs(v1 - v0) < PCT_POINTS:
                return None
            # a district already within 15 points of 100 (or 0) can't move 15 points that way
            room = (x0 <= 100 - DISTRICT_POINTS) if up else (x0 >= DISTRICT_POINTS)
            moved = int(((((x1 - x0) * sign) >= DISTRICT_POINTS) & room).sum())
            n = int(room.sum())
            how = f"by {DISTRICT_POINTS:.0f} points or more, of those that had room to"
        else:
            if v0 == 0 or abs(v1 - v0) < RATE_SHARE * abs(v0):
                return None
            moved = int((((x1 - x0) * sign) >= RATE_SHARE * x0.abs()).sum())
            how = "by half or more"
        what = f"{what_how} from {_value(v0, unit)} in {y0} to {_value(v1, unit)} in {y1}"
    if n < MIN_DISTRICTS or moved < BROAD * n:
        return None
    return (f"{what}, and {moved} of {n} districts moved the same way ({how}). A jump this large "
            "and this broad usually means what is recorded changed (a new form, vaccine, programme or "
            f"definition), so {y0} and {y1} are not like for like: say so when comparing them, and "
            "don't rank places on that change.")


def year_jump(frame: pd.DataFrame, name: str, *, kind: str, unit: str, average_only: bool) -> str | None:
    """A caution for `name` in `frame` (district rows with `year`, maybe `period`), or None."""
    if frame is None or name not in frame.columns or "year" not in frame.columns \
            or "district_id" not in frame.columns:
        return None
    found = set(frame.loc[frame[name].notna(), "year"].dropna().astype(str))
    # Neighbours within one kind of year only (2019 with 2020, 2019-2020 with 2020-2021), never a
    # part year ("2024 (till April)" is never compared) (review 2026-12-16).
    notes = []
    for kind_of_year in ("calendar", "financial"):
        same = sorted(y for y in found if years.year_kind(y) == kind_of_year and not years.is_part_year(y))
        notes += [note for y0, y1 in zip(same, same[1:])
                  if (note := _pair(frame, name, kind, unit, average_only, y0, y1))]
    return " ".join(notes) or None
