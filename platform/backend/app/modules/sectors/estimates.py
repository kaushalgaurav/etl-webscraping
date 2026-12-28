"""Estimates: a contest per figure across its places, from several start years (spec §5.6).

Three methods guess the years after each start year from the years up to it:
- line:    the trend of every known year, recent years counting more, carried on from the last known
           value: the same % change each year (the same amount when any value is ≤ 0);
- fading:  the same trend, slowing down a little more each year;
- chronos: chronos-3-mini's median, through the ETL's forecast runner and worker (its own
           environment; the app process never imports torch).
The winner has the lowest median miss over all the figure's scored points, recent years counting
more (ties within 0.5 points go to the simpler method), and then estimates the next years from all known years. Ranges are
estimate ± the 80th percentile of the winner's misses at that step, never narrowing with a later
step. Unusual years are never learned from or scored. A total made of parts (a "sum" arrow) is
the sum of its parts' estimates, its range the sum of their lows and highs. The method is chosen per
figure, not per place, so a place whose estimate leaves its own recent path is marked less certain.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from app.core.config import settings
from app.modules.forecast import runner
from app.modules.web_warehouse.years import is_part_year, year_kind

METHODS = ("line", "fading", "chronos")   # simplest first
MIN_YEARS = 7            # a figure needs one place with this many known years
MIN_FIT = 5              # known years up to a start year
DECAY = 0.7              # each year counts 30% less than the year after it (trends and the contest)
FADE = 0.8               # a fading trend keeps 80% of its pace each year
RECENT = 5               # known years that make a place's own recent path
OFF_PATH = 0.15          # outside that path by more than 15% of the latest value: less certain
MAX_STEPS = 5
MAX_STARTS = 5
MAX_STARTS_LARGE = 3     # sectors with more than LARGE series
LARGE = 20_000
MIN_POINTS = 10          # scored points per step
MAX_AGE = 3              # latest data at most this many years before the current year
QUANTILE = 0.8
TIE = 0.005              # 0.5 points of a relative miss

@dataclass
class Result:
    rows: pd.DataFrame
    figures: dict[str, dict]
    points: pd.DataFrame
    notes: list[str] = field(default_factory=list)
    partial: bool = False


@dataclass
class _Series:
    key: str
    kind: str
    years: np.ndarray                   # every year from first to last
    places: list[str]
    known: np.ndarray                   # places × years, NaN where unknown or unusual
    latest: int


def _current(kind: str, today: date) -> int:
    return today.year if kind == "calendar" else (today.year if today.month >= 4 else today.year - 1)


def label(year: int, kind: str) -> str:
    return str(year) if kind == "calendar" else f"{year}-{year + 1}"


def _series(key: str, fig: dict, values: pd.DataFrame) -> _Series | None:
    """`values`: this figure's rows only."""
    v = values[values["period"].notna() & values["start_year"].notna()]
    if v.empty:
        return None
    v = v[~v["period"].map(is_part_year).astype(bool)]
    kind = fig.get("period_kind")
    v = v[v["period"].map(year_kind) == kind]
    if v.empty:
        return None
    unusual = v["unusual"] if "unusual" in v else pd.Series(False, index=v.index)
    learn = v[~unusual.astype(bool)]
    years = np.arange(int(v["start_year"].min()), int(v["start_year"].max()) + 1)
    grid = learn.pivot_table(index="place", columns="start_year", values="value", aggfunc="first")
    grid = grid.reindex(columns=years)
    return _Series(key, kind, years, list(grid.index), grid.to_numpy(dtype=float), int(v["start_year"].max()))


def _slope(t: np.ndarray, y: np.ndarray, decay: float) -> tuple[float, bool]:
    """The yearly change of a straight line through every point, each year counting `decay` times
    the year after it; on the log scale (a % change) when every value is above 0."""
    log = bool(np.all(y > 0))
    v = np.log(y) if log else y
    w = decay ** (t[-1] - t).astype(float)
    dt = t - (w * t).sum() / w.sum()
    return float((w * dt * (v - (w * v).sum() / w.sum())).sum() / (w * dt * dt).sum()), log


def _onward(last: float, moved: np.ndarray, log: bool) -> np.ndarray:
    return last * np.exp(moved) if log else last + moved


def _trends(y: np.ndarray, t: np.ndarray, upto: int, targets: np.ndarray) -> dict[str, np.ndarray]:
    """{"line", "fading"} for the target years, both starting from the last known value."""
    ok = ~np.isnan(y) & (t <= upto)
    ty, yy = t[ok], y[ok]
    if len(yy) < 2:
        return {m: np.full(len(targets), np.nan) for m in ("line", "fading")}
    slope, log = _slope(ty, yy, DECAY)
    ahead = (targets - ty[-1]).astype(float)
    faded = FADE * (1 - FADE ** ahead) / (1 - FADE)          # FADE + FADE² + … , one term a year
    return {"line": _onward(yy[-1], slope * ahead, log), "fading": _onward(yy[-1], slope * faded, log)}


# --- chronos through the forecast worker -------------------------------------------------------

def _chronos_possible() -> bool:
    """chronos runs through the ETL's forecast runner (its worker, its environment, its settings)."""
    try:
        runner.check_available()
        return True
    except runner.ForecastUnavailable:
        return False


def _chronos_input(series: list[_Series], starts: dict[str, list[int]], horizon: dict[str, int],
                   finals: dict[str, dict[str, tuple[int, int]]]) -> pd.DataFrame:
    rows = []
    for s in series:
        for i, place in enumerate(s.places):
            y = s.known[i]
            for c, start in enumerate(starts.get(s.key, []), start=1):
                ok = ~np.isnan(y) & (s.years <= start)
                if ok.sum() >= MIN_FIT:
                    item = f"{s.key}|{place}|{start}|c"
                    rows += [(item, c, "year", f"{t}-01-01", float(v), horizon[s.key])
                             for t, v in zip(s.years[ok], y[ok])]
            if place in finals.get(s.key, {}):
                start, steps = finals[s.key][place]
                ok = ~np.isnan(y)
                rows += [(f"{s.key}|{place}|{start}|f", 0, "year", f"{t}-01-01", float(v), steps)
                         for t, v in zip(s.years[ok], y[ok])]
    return pd.DataFrame(rows, columns=["item_id", "chunk", "freq", "timestamp", "target", "horizon"])


# --- the contest ---------------------------------------------------------------------------------

def _contest_points(s: _Series, starts: list[int], horizon: int, chronos: dict | None) -> pd.DataFrame:
    rows = []
    t = s.years
    for i, place in enumerate(s.places):
        y = s.known[i]
        for start in starts:
            if (~np.isnan(y) & (t <= start)).sum() < MIN_FIT:
                continue
            targets = np.arange(start + 1, start + horizon + 1)
            trends = _trends(y, t, start, targets)
            for step, year in enumerate(targets, start=1):
                j = np.searchsorted(t, year)
                if j >= len(t) or t[j] != year or np.isnan(y[j]):
                    continue
                ch = chronos.get((s.key, place, int(start), step)) if chronos is not None else None
                rows.append((s.key, place, int(start), step, int(year), float(y[j]),
                             float(trends["line"][step - 1]), float(trends["fading"][step - 1]),
                             np.nan if ch is None else ch))
    return pd.DataFrame(rows, columns=["figure_key", "place", "start", "step", "year", "actual",
                                       "line", "fading", "chronos"])


def _misses(points: pd.DataFrame, method: str, absolute: bool) -> pd.Series:
    diff = (points[method] - points["actual"]).abs()
    return diff if absolute else diff / points["actual"].abs()


def _typical(misses: pd.Series, years: pd.Series) -> float:
    """The median miss, each year counting DECAY times the year after it: how a figure moves now
    says more about its next years than how it moved long ago."""
    order = np.argsort(misses.to_numpy(), kind="stable")
    weight = np.cumsum((DECAY ** (years.max() - years).astype(float)).to_numpy()[order])
    return float(misses.to_numpy()[order][np.searchsorted(weight, weight[-1] / 2)])


def _judge(points: pd.DataFrame, horizon: int, absolute: bool, chronos_ok: bool) -> dict | None:
    """Winner, typical misses and per-step range half-widths, or None with too few points."""
    per_step = points.groupby("step").size()
    if any(per_step.get(k, 0) < MIN_POINTS for k in range(1, horizon + 1)):
        return None
    methods = [m for m in METHODS if m != "chronos" or (chronos_ok and points["chronos"].notna().all())]
    typical = {m: _typical(_misses(points, m, absolute), points["year"]) for m in methods}
    scale = float(points["actual"].abs().median()) if absolute else 1.0
    best = min(typical.values())
    winner = next(m for m in methods if typical[m] <= best + TIE * scale)
    q, prev = [], 0.0
    for k in range(1, horizon + 1):
        at = points[points["step"] == k]
        prev = max(prev, float(np.quantile(_misses(at, winner, absolute), QUANTILE)))
        q.append(prev)
    return {"winner": winner, "misses": {m: typical.get(m) for m in METHODS}, "points": int(len(points)),
            "q": q, "miss_kind": "absolute" if absolute else "relative"}


def _clamp(fig: dict, values: np.ndarray, nonneg: bool) -> np.ndarray:
    unit = fig.get("unit")
    if unit == "fraction":
        return np.clip(values, 0, 1)
    if unit == "percent":
        return np.clip(values, 0, 100)
    if nonneg or unit in ("count", "money"):
        return np.clip(values, 0, None)
    return values


def run(figures: dict[str, dict], values: pd.DataFrame, totals: dict[str, list[str]],
        today: date | None = None, timeout: float | None = None) -> Result:
    today = today or date.today()
    timeout = settings.forecast_timeout_seconds if timeout is None else timeout
    actual = values if "kind" not in values else values[values["kind"] == "actual"]
    info: dict[str, dict] = {}
    series: dict[str, _Series] = {}
    horizon: dict[str, int] = {}
    starts: dict[str, list[int]] = {}
    notes: list[str] = []
    n_series = int(actual[["figure_key", "place"]].drop_duplicates().shape[0])
    # Each figure's rows, found once (a scan per figure made 2,000-figure sectors take minutes).
    by_fig = {k: g for k, g in actual.groupby("figure_key", sort=False)}
    empty = actual.iloc[0:0]
    max_starts = MAX_STARTS_LARGE if n_series > LARGE else MAX_STARTS

    for key, fig in figures.items():
        if fig.get("snapshot") or fig.get("period_kind") not in ("calendar", "financial"):
            info[key] = {"reason": "no years to estimate from"}
            continue
        s = _series(key, fig, by_fig.get(key, empty))
        if s is None:
            info[key] = {"reason": "no years to estimate from"}
            continue
        current = _current(s.kind, today)
        counts = (~np.isnan(s.known)).sum(axis=1)
        if s.latest < current - MAX_AGE:
            info[key] = {"reason": f"latest data is for {label(s.latest, s.kind)}, too old to estimate from"}
            continue
        if counts.max(initial=0) < MIN_YEARS:
            info[key] = {"reason": "too few years"}
            continue
        h = min(MAX_STEPS, current + 2 - s.latest)
        if h < 1:
            info[key] = {"reason": "the data already reaches past the years to estimate"}
            continue
        series[key], horizon[key] = s, h
        firsts = s.latest - h
        starts[key] = [st for st in range(firsts, firsts - max_starts, -1)
                       if ((~np.isnan(s.known)) & (s.years <= st)).sum(axis=1).max(initial=0) >= MIN_FIT]

    # Where each place's estimates start and how many steps it gets (steps ≤ known years − 5).
    finals: dict[str, dict[str, tuple[int, int]]] = {}
    for key, s in series.items():
        finals[key] = {}
        for i, place in enumerate(s.places):
            ok = ~np.isnan(s.known[i])
            if not ok.any():
                continue
            last_year = int(s.years[ok][-1])
            steps = min(horizon[key], int(ok.sum()) - MIN_FIT) + (s.latest - last_year)
            if last_year >= s.latest - 2 and steps > s.latest - last_year:
                finals[key][place] = (last_year, steps)

    chronos: dict | None = None
    chronos_ok, partial = False, False
    frame = _chronos_input(list(series.values()), starts, horizon, finals) if _chronos_possible() else \
        pd.DataFrame()
    if not _chronos_possible():
        notes.append("chronos-3-mini was not available (the forecast environment is not set up), so the contest "
                     "was between the other two methods")
    if len(frame):
        try:
            out, stopped = runner.predict(frame, timeout)
            chronos = {}
            for item, step, mid in zip(out["item_id"], out["step"], out["mid"]):
                fkey, place, start, tag = str(item).rsplit("|", 3)
                chronos[(fkey, place, int(start), int(step)) if tag == "c" else (fkey, place, "final", int(step))] = float(mid)
            expected = frame["item_id"].nunique()
            chronos_ok = not stopped and out["item_id"].nunique() >= expected
            if not chronos_ok:
                partial = True
                notes.append("chronos-3-mini didn't finish within its time budget, so the contest was between "
                             "the other two methods")
        except (runner.ForecastUnavailable, runner.ForecastFailed) as exc:
            notes.append(f"chronos-3-mini was not available ({exc}), so the contest was between the other two methods")

    all_points = []
    judged: dict[str, dict] = {}
    for key, s in series.items():
        pts = _contest_points(s, starts[key], horizon[key], chronos if chronos_ok else None)
        absolute = bool((by_fig[key]["value"] <= 0).any())
        j = _judge(pts, horizon[key], absolute, chronos_ok) if len(pts) else None
        all_points.append(pts.assign(group=key))
        if j is not None:
            judged[key] = dict(j, pooled=False)

    # Figures with too few points: pool with the same value column of the same table.
    points = pd.concat(all_points, ignore_index=True) if all_points else pd.DataFrame()
    groups: dict[tuple, list[str]] = {}
    for key in series:
        f = figures[key]
        groups.setdefault((f.get("table"), f.get("column")), []).append(key)
    for members in groups.values():
        lacking = [k for k in members if k not in judged]
        if not lacking:
            continue
        h = min(horizon[k] for k in members)
        pool = points[points["figure_key"].isin(members) & (points["step"] <= h)]
        absolute = bool((actual.loc[actual["figure_key"].isin(members), "value"] <= 0).any())
        j = _judge(pool, h, absolute, chronos_ok) if len(pool) and len(members) > 1 else None
        for k in lacking:
            if j is None:
                info[k] = {"reason": "too little history to test the estimates"}
                continue
            judged[k] = dict(j, pooled=True)
            horizon[k] = h
            points.loc[points["figure_key"] == k, "group"] = "pool:" + "|".join(sorted(members))

    rows = []
    for key, j in judged.items():
        s, fig = series[key], figures[key]
        nonneg = bool((by_fig[key]["value"] >= 0).all())
        for i, place in enumerate(s.places):
            if place not in finals[key]:
                continue
            start, steps = finals[key][place]
            years = np.arange(start + 1, start + steps + 1)
            keep = years > s.latest
            if j["winner"] in ("line", "fading"):
                est = _trends(s.known[i], s.years, start, years)[j["winner"]]
            else:
                est = np.array([chronos.get((key, place, "final", k), np.nan) for k in range(1, steps + 1)])
            est, years = est[keep], years[keep]
            q = np.array([j["q"][min(k, len(j["q"])) - 1] for k in range(1, len(years) + 1)])
            if j["miss_kind"] == "relative":
                low, high = est * (1 - q), est * (1 + q)
            else:
                low, high = est - q, est + q
            est, low, high = (_clamp(fig, a, nonneg) for a in (est, low, high))
            for y, e, lo, hi in zip(years, est, low, high):
                if np.isfinite(e):
                    rows.append((key, place, label(int(y), s.kind), int(y), float(e), float(min(lo, e)),
                                 float(max(hi, e)), j["winner"]))
        info[key] = dict(j, reason=None, method=j["winner"], steps=horizon[key],
                         years=[label(int(y), s.kind) for y in range(s.latest + 1, s.latest + horizon[key] + 1)])
    est_rows = pd.DataFrame(rows, columns=["figure_key", "place", "period", "start_year", "value", "low", "high",
                                           "method"])
    latest = {k: s.latest for k, s in series.items()}
    for k in totals:                     # a total too short to estimate still has a latest year
        if k not in latest:
            yrs = actual.loc[actual["figure_key"] == k, "start_year"].dropna()
            if len(yrs):
                latest[k] = int(yrs.max())
    est_rows = _totals(est_rows, totals, info, latest, figures, actual)
    for key, places in _off_path(est_rows, series).items():
        info[key]["less_certain"] = places
    if len(points):
        points = _with_winner_misses(points, judged)
    return Result(rows=est_rows, figures=info, points=points, notes=notes, partial=partial)


def _totals(rows: pd.DataFrame, totals: dict[str, list[str]], info: dict[str, dict], latest: dict[str, int],
            figures: dict[str, dict], actual: pd.DataFrame) -> pd.DataFrame:
    """A total's estimate is the sum of its parts' (parts first, so nested totals work), when the
    parts' data reach as far as the total's. A total with newer actuals than its parts keeps its own
    estimates (from its own contest)."""
    done: set[str] = set()

    def build(total: str, seen: tuple = ()) -> None:
        nonlocal rows
        if total in done or total in seen:
            return
        for p in totals[total]:
            if p in totals:
                build(p, seen + (total,))
        own = latest.get(total)
        if own is None or any(latest.get(p) != own for p in totals[total]):
            done.add(total)
            return                               # its own estimates stand
        parts = rows[rows["figure_key"].isin(totals[total]) & (rows["start_year"] > own)]
        need = len(totals[total])
        summed = parts.groupby(["place", "period", "start_year"]).agg(
            value=("value", "sum"), low=("low", "sum"), high=("high", "sum"), n=("value", "size")).reset_index()
        summed = summed[summed["n"] == need].drop(columns="n")
        nonneg = bool((actual.loc[actual["figure_key"] == total, "value"] >= 0).all())
        for col in ("value", "low", "high"):
            summed[col] = _clamp(figures.get(total, {}), summed[col].to_numpy(dtype=float), nonneg)
        rows = rows[rows["figure_key"] != total]
        if len(summed):
            rows = pd.concat([rows, summed.assign(figure_key=total, method="sum of parts")[rows.columns]],
                             ignore_index=True)
            entry = info.setdefault(total, {})
            entry.update(method="sum of parts", reason=None, parts=list(totals[total]))
        else:
            info[total] = dict(info.get(total, {}), method=None,
                               reason="its parts have no estimates")
        done.add(total)

    for total in totals:
        build(total)
    return rows.sort_values(["figure_key", "place", "start_year"], kind="stable").reset_index(drop=True)


def _off_path(rows: pd.DataFrame, series: dict[str, _Series]) -> dict[str, dict[str, str]]:
    """{figure: {place: "higher" | "lower"}}: estimates that leave the place's own recent path, which
    runs from "stays at the latest value" to "its last known years' trend goes on"."""
    out: dict[str, dict[str, str]] = {}
    for (key, place), g in rows.groupby(["figure_key", "place"], sort=False):
        s = series.get(key)
        if s is None or place not in s.places:
            continue
        y = s.known[s.places.index(place)]
        ok = ~np.isnan(y)
        t, v = s.years[ok][-RECENT:], y[ok][-RECENT:]
        if len(v) < 2:
            continue
        slope, log = _slope(t, v, 1.0)
        ahead = g["start_year"].to_numpy(dtype=float) - t[-1]
        goes_on = _onward(v[-1], slope * ahead, log)
        room = OFF_PATH * abs(v[-1])
        est = g["value"].to_numpy(dtype=float)
        if (est > np.maximum(goes_on, v[-1]) + room).any():
            out.setdefault(key, {})[place] = "higher"
        elif (est < np.minimum(goes_on, v[-1]) - room).any():
            out.setdefault(key, {})[place] = "lower"
    return out


def _with_winner_misses(points: pd.DataFrame, judged: dict[str, dict]) -> pd.DataFrame:
    points = points[points["figure_key"].isin(judged)].copy()
    winner = points["figure_key"].map(lambda k: judged[k]["winner"])
    absolute = points["figure_key"].map(lambda k: judged[k]["miss_kind"] == "absolute")
    pred = np.select([winner == m for m in METHODS], [points[m] for m in METHODS])
    diff = np.abs(pred - points["actual"])
    points["pred"] = pred
    points["miss"] = np.where(absolute, diff, diff / points["actual"].abs())
    points["absolute"] = absolute
    return points


def leave_one_start_year_out(result: Result) -> float:
    """Share of each start year's real values inside ranges built from the other start years only
    (spec §5.6 acceptance: about 8 in 10)."""
    held, total = 0, 0
    p = result.points.dropna(subset=["miss"])
    for _group, g in p.groupby("group"):
        for start in g["start"].unique():
            train, test = g[g["start"] != start], g[g["start"] == start]
            prev, q = 0.0, {}
            for step in sorted(g["step"].unique()):
                at = train[train["step"] == step]["miss"]
                if len(at):
                    prev = max(prev, float(np.quantile(at, QUANTILE)))
                q[step] = prev
            width = test["step"].map(q) * np.where(test["absolute"], 1.0, test["pred"].abs())
            held += int((np.abs(test["actual"] - test["pred"]) <= width).sum())
            total += len(test)
    return held / total if total else 0.0
