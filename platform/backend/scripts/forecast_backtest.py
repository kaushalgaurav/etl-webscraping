"""Backtest of the predictive estimates on one survey's real data. Costs nothing but CPU.

    venv/bin/python scripts/forecast_backtest.py --survey 7 [--max-series 2000]

Hides each yearly series' last year, estimates it with the same code path as the job
(series.build -> runner.run -> estimate.finish), and prints three numbers:
  - the typical miss (median % off the real value),
  - the same for "same as last year" (the bar the model has to beat),
  - the share of real values that fall inside the shown range (about 8 in 10 expected).
Needs PLATFORM_FORECAST_PYTHON (the forecast environment) like the job does.
"""
import argparse
import dataclasses
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.modules.dashboard import context  # noqa: E402
from app.modules.forecast import estimate, job, runner, series as series_mod  # noqa: E402


def hide_last_year(s: series_mod.Series) -> series_mod.Series | None:
    """The series without its last point, aimed at that point's year; None when too short."""
    if s.freq != "year" or len(s.values) - 1 < series_mod.MIN_YEARS:
        return None
    return dataclasses.replace(s, labels=s.labels[:-1], values=s.values[:-1],
                               targets=[s.labels[-1], s.targets[0]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--survey", type=int, required=True)
    ap.add_argument("--max-series", type=int, default=2000)
    args = ap.parse_args()
    if not settings.forecast_python:
        print("Set PLATFORM_FORECAST_PYTHON to the forecast environment's Python first.")
        return 1
    db = SessionLocal()
    try:
        ctx = context.get_context(db, args.survey)
    finally:
        db.close()
    built, _ = series_mod.build(ctx, ctx.figures, refuse_outdated=False)   # old data is fine to test on
    truth = {(s.figure_id, s.place_key): s.values[-1] for s in built}
    hidden = [h for s in built if (h := hide_last_year(s)) is not None][: args.max_series]
    if not hidden:
        print("No yearly series with at least 6 points in this survey: nothing to test.")
        return 0
    print(f"Testing {len(hidden)} series (of {len(built)} built)...")
    results, stopped = runner.run(job._chunks(ctx.figures, hidden), settings.forecast_timeout_seconds)
    miss, naive, inside = [], [], []
    for s in hidden:
        quantiles = results.get((s.figure_id, s.place_key))
        actual = truth[(s.figure_id, s.place_key)]
        if quantiles is None or not actual:
            continue
        first = estimate.finish(s, quantiles)[0]
        miss.append(abs(first.value - actual) / abs(actual) * 100)
        naive.append(abs(s.values[-1] - actual) / abs(actual) * 100)
        inside.append(first.low <= actual <= first.high)
    if not miss:
        print("The model returned nothing.")
        return 1
    print(f"Scored {len(miss)} series{f' (stopped early: {stopped.why})' if stopped else ''}.")
    print(f"Typical miss (median):            {statistics.median(miss):6.1f}%")
    print(f"'Same as last year' typical miss: {statistics.median(naive):6.1f}%")
    print(f"Real value inside the range:      {sum(inside) / len(inside) * 100:6.1f}%  (about 80% expected)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
