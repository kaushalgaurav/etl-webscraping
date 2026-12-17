"""Per-figure, per-place series from the dashboard Context (spec §5.1–5.3).

Values are the dashboard's own (`scope_values`), so an estimate's last actual is the
number on the card. Yearly series for everything; quarterly for HMIS counts, whose
periods are cumulative (Apr–Jun, Apr–Sep, Apr–Dec, Apr–Mar). Series too short after
dropping flagged values and cutting at the latest break are refused, not forecast.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date

from app.modules.dashboard.insights import readable
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, scope_values
from app.modules.forecast import breaks
from app.modules.web_warehouse import years as years_mod

MIN_YEARS = 5
MIN_QUARTERS = 8
QUARTERS = ("MonthUpToJune", "MonthUpToSeptember", "MonthUpToDecember", "MonthUpToMarch")

_SPAN = re.compile(r"^(\d{4})-(\d{2,4})$")
_ONE = re.compile(r"^(\d{4})$")


@dataclass(frozen=True)
class Series:
    figure_id: str
    place_key: str
    freq: str                 # year | quarter
    labels: list[str]
    values: list[float]
    unit: str
    targets: list[str]        # two year labels
    known: float              # quarterly: sum of the first target year's known quarters
    horizon: int
    quarter_steps: list[int]


@dataclass(frozen=True)
class Refusal:
    figure_id: str
    place_key: str
    freq: str
    history: list[tuple[str, float]]
    reason: str               # too_few | break | outdated


def today() -> date:
    return date.today()


def _upcoming(first_target: str) -> bool:
    """True when the year to estimate has not ended yet: this year, or later (a financial year
    runs April–March, so before April the current one began last calendar year)."""
    now = today()
    current = now.year if re.fullmatch(r"\d{4}", first_target) else (now.year if now.month >= 4 else now.year - 1)
    return fr._year_start(first_target) >= current


def place_key(state: str | None = None, district: str | None = None) -> str:
    if state and district:
        return f"d:{state}|{district}"
    return f"s:{state}" if state else "india"


def next_years(last: str, steps: int) -> list[str] | None:
    """The next `steps` year labels after `last` ('2019-2020' -> ['2020-2021', ...]), else None."""
    if steps <= 0:
        return []
    s = str(last or "").strip()
    m = _SPAN.match(s)
    if m:
        a, b, width = int(m.group(1)), int(m.group(2)), len(m.group(2))
        return [f"{a + k}-{(b + k) % 10 ** width:0{width}d}" for k in range(1, steps + 1)]
    if _ONE.match(s):
        return [str(int(s) + k) for k in range(1, steps + 1)]
    return None


def eligible(figures: list[figs.Figure]) -> list[figs.Figure]:
    return [f for f in figures
            if not f.census_only and not f.undated and f.period_type != "running_total"
            and readable(f.label)]


# --- helpers --------------------------------------------------------------------

def _ok(value, unit: str) -> bool:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return False
    if (unit or "").strip() == "%":
        return 0 <= value <= 100
    return value >= 0


def _district_key(name: str, states: dict[str, str]) -> str | None:
    state = states.get(name)
    if not state or not name.endswith(f", {state}"):
        return None
    return place_key(state, name[: -(len(state) + 2)])


def _quarter_index(label: str) -> int:
    """Quarters counted from year 0: orders "2019-2020 Q3" against any other quarter label."""
    return _year_of(label) * 4 + int(label.rsplit("Q", 1)[1])


def _year_of(label: str) -> int:
    return fr._year_start(label.split(" ")[0])


def _year_runs(ctx: Context) -> list[list[str]]:
    """Whole years the survey has slices for, one run per kind of year (calendar 2019, April–March
    2019-2020), each the consecutive years up to that kind's latest, oldest first. Runs come newest
    first. Each kind has its own run, so a Website table's calendar 2026 never hides HMIS's
    2019-2020 … 2025-2026 (a figure's values sit in the slices of its own kind)."""
    seen = {s.year for s in ctx.slices if s.year and not years_mod.is_part_year(s.year)
            and next_years(s.year, 1) is not None}
    ordered = sorted(seen, key=lambda y: (fr._year_start(y), y))
    if not ordered:
        return []
    kinds = {years_mod.year_kind(y) for y in ordered} - {None} or {None}
    runs = []
    for kind in kinds:
        same = [y for y in ordered if years_mod.year_kind(y) in (kind, None)]
        run = [same[-1]]       # only the run of consecutive years that ends at the latest one:
        for year in reversed(same[:-1]):   # never forecast across a gap in the years
            if next_years(year, 1) != [run[0]]:
                break
            run.insert(0, year)
        runs.append(run)
    return sorted(runs, key=lambda r: (fr._year_start(r[-1]), r[-1]), reverse=True)


def _slice(ctx: Context, year: str, periods: tuple) -> fr.Slice | None:
    return next((s for s in ctx.slices if s.year == year and s.period in periods), None)


def _collect(ctx: Context, sl: fr.Slice, figures: list[figs.Figure]) -> dict[tuple[str, str], float]:
    """(figure id, place key) -> the dashboard's value, India, states and (with a frame) districts."""
    out: dict[tuple[str, str], float] = {}
    sv = scope_values(ctx, sl, None, figures)
    for f in figures:
        if f.id in sv.overall and _ok(sv.overall[f.id], f.unit):
            out[(f.id, "india")] = float(sv.overall[f.id])
        for state, v in sv.places.get(f.id, {}).items():
            if _ok(v, f.unit):
                out[(f.id, place_key(state))] = float(v)
    if ctx.df is not None:
        sd = scope_values(ctx, sl, None, figures, level="district")
        for f in figures:
            for name, v in sd.places.get(f.id, {}).items():
                key = _district_key(name, sd.place_states)
                if key and _ok(v, f.unit):
                    out[(f.id, key)] = float(v)
    return out


# --- build ----------------------------------------------------------------------

def build(ctx: Context, figures: list[figs.Figure],
          refuse_outdated: bool = True) -> tuple[list[Series], list[Refusal]]:
    """Every eligible figure's series per place. `refuse_outdated=False` (the backtest only) keeps
    series whose next year has already passed."""
    figures = eligible(figures)
    if not figures:
        return [], []
    series: list[Series] = []
    refusals: list[Refusal] = []
    done: set[tuple[str, str]] = set()
    for years in _year_runs(ctx):      # newest first: a figure in two kinds keeps the newer one
        built, refused = _build_run(ctx, figures, years, refuse_outdated)
        series += [x for x in built if (x.figure_id, x.place_key) not in done]
        refusals += [x for x in refused if (x.figure_id, x.place_key) not in done]
        done |= {(x.figure_id, x.place_key) for x in built + refused}
    return series, refusals


def _build_run(ctx: Context, figures: list[figs.Figure], years: list[str],
               refuse_outdated: bool) -> tuple[list[Series], list[Refusal]]:
    latest = years[-1]
    full = {y: _slice(ctx, y, (fr.FULL_YEAR, None)) for y in years}
    latest_complete = full[latest] is not None

    yearly: dict[tuple[str, str], dict[str, float]] = {}
    for y in years:
        if full[y] is None:
            continue
        for (fid, place), v in _collect(ctx, full[y], figures).items():
            yearly.setdefault((fid, place), {})[y] = v

    quarterly_ids = _quarterly_figures(ctx, figures, years, latest, latest_complete)
    cum: dict[tuple[str, str], dict[tuple[str, int], float]] = {}
    if quarterly_ids:
        qfigs = [f for f in figures if f.id in quarterly_ids]
        for y in years:
            for i, p in enumerate(QUARTERS):
                sl = _slice(ctx, y, (p,))
                if sl is None:
                    continue
                for (fid, place), v in _collect(ctx, sl, qfigs).items():
                    cum.setdefault((fid, place), {})[(y, i)] = v

    series: list[Series] = []
    refusals: list[Refusal] = []
    for f in figures:
        places = sorted({p for (fid, p) in yearly if fid == f.id} |
                        {p for (fid, p) in cum if fid == f.id})
        by_place = {p: yearly[(f.id, p)] for p in places if (f.id, p) in yearly}
        cut = max((fr._year_start(y) for y in breaks.break_years(by_place, f.unit)), default=None)
        quarterly = f.id in quarterly_ids
        qpoints = ({p: _quarter_points(cum.get((f.id, p), {}), years, latest, latest_complete) for p in places}
                   if quarterly else {})
        newest = max((_quarter_index(v[0][-1][0]) for v in qpoints.values() if v[0]), default=None)
        for p in places:
            if quarterly:
                points, targets, known, steps = qpoints[p]
                if not points or _quarter_index(points[-1][0]) != newest:
                    continue   # a place whose quarters stop early is not forecast
            else:
                points = [(y, v) for y, v in sorted(yearly.get((f.id, p), {}).items(),
                                                    key=lambda kv: fr._year_start(kv[0]))]
                last_full = latest if latest_complete else years[-2] if len(years) > 1 else None
                if not points or points[-1][0] != last_full:
                    continue   # a place that stopped reporting is not forecast
                targets = next_years(latest, 2) if latest_complete else [latest, next_years(latest, 1)[0]]
                known, steps = 0.0, [1, 1]
            if not points or targets is None:
                continue
            used = [(l, v) for l, v in points if cut is None or _year_of(l) >= cut]
            need = MIN_QUARTERS if quarterly else MIN_YEARS
            freq = "quarter" if quarterly else "year"
            if len(used) < need:
                reason = "break" if len(used) < len(points) else "too_few"
                refusals.append(Refusal(f.id, p, freq, points, reason))
                continue
            if refuse_outdated and not _upcoming(targets[0]):
                # The data stops long before today: say so, never "estimate" a year that has passed.
                refusals.append(Refusal(f.id, p, freq, points, "outdated"))
                continue
            series.append(Series(f.id, p, freq, [l for l, _ in used], [v for _, v in used], f.unit,
                                 targets, known, sum(steps) if quarterly else 2, steps))
    return series, refusals


def _quarterly_figures(ctx: Context, figures, years: list[str], latest: str, latest_complete: bool) -> set[str]:
    """HMIS counts (not %), when every earlier year has all four quarterly slices and the latest
    year has them too, or is still part-way. A latest year that came as its full year only is
    estimated yearly: its quarters can't be told apart."""
    if ctx.df is None:
        return set()
    for y in years[:-1]:
        if any(_slice(ctx, y, (p,)) is None for p in QUARTERS):
            return set()
    latest_quarters = [_slice(ctx, latest, (p,)) is not None for p in QUARTERS]
    if latest_complete and not all(latest_quarters):
        return set()
    if not latest_quarters[0] and len(years) < 2:
        return set()
    return {f.id for f in figures if f.group == "HMIS" and f.kind == "count"
            and (f.unit or "").strip() != "%"}


def _quarter_points(cum: dict[tuple[str, int], float], years: list[str], latest: str,
                    latest_complete: bool):
    """Quarter values from cumulative ones. Returns (points, targets, known, quarter_steps)."""
    points: list[tuple[str, float]] = []
    k_latest = 0
    for y in years:
        highest = 0.0     # the highest year-to-date total so far: a total revised down is skipped,
        for i in range(4):          # and the next quarter is counted from the higher one
            now = cum.get((y, i))
            if now is None:
                continue
            if i > 0 and cum.get((y, i - 1)) is None:
                highest = max(highest, now)   # the quarter before is missing: this one can't be told
                continue
            if now >= highest:
                points.append((f"{y} Q{i + 1}", now - highest))
                highest = now
    # How many of the latest year's quarters are in, counted from Q1 without a gap.
    while k_latest < 4 and (latest, k_latest) in cum:
        k_latest += 1
    if latest_complete and k_latest == 4:
        return points, next_years(latest, 2), 0.0, [4, 4]
    in_latest = [v for l, v in points if l.startswith(f"{latest} Q") and int(l[-1]) <= k_latest]
    known = float(sum(in_latest))
    nxt = next_years(latest, 1)
    return points, ([latest, nxt[0]] if nxt else None), known, [4 - k_latest, 4]
