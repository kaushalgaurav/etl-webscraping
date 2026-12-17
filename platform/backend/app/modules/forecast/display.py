"""One place's stored estimates, shaped for the Dashboard view and the PDF report.

Never runs the model and never fails the caller: a missing table gives status `none`.
Every sentence is `estimate.sentence` (fixed templates); nothing here writes text.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.modules.dashboard import config, context
from app.modules.dashboard.charts import line
from app.modules.dashboard.scope import Scope
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import Context
from app.modules.forecast import estimate, job, runner, store
from app.modules.forecast.estimate import Estimate
from app.modules.forecast.series import place_key

MAX_PANELS = 6
PANEL_HEIGHT = 280


@dataclass
class FigureEstimate:
    figure_id: str
    label: str
    unit: str
    status: str                                   # ok | irregular
    history: list[tuple[str, float]]
    estimates: list[Estimate]
    sentence: str
    numbers: list[dict] = field(default_factory=list)


def latest_merge(db: Session, survey_id: int) -> str | None:
    return context.latest_merge(db, survey_id)


def scope_place(scope: Scope) -> str:
    return place_key(scope.state, scope.district) if scope.state else "india"


def _older(ctx: Context, scope: Scope) -> bool:
    main = [s.year for s in ctx.slices if s.main and s.year]
    if not main or not scope.period.year:
        return False
    return fr._year_start(scope.period.year) != max(fr._year_start(y) for y in main)


def _yearly_history(history: list, freq: str) -> list[tuple[str, float]]:
    """Years to compare an estimate with. Quarters are added up, whole years only."""
    if freq != "quarter":
        return [(str(label), float(v)) for label, v in history]
    parts: dict[str, list[float]] = {}
    for label, v in history:
        parts.setdefault(str(label).rsplit(" Q", 1)[0], []).append(float(v))
    return [(y, sum(vs)) for y, vs in parts.items() if len(vs) == 4]


def for_scope(db: Session, ctx: Context, survey_id: int, scope: Scope, figures: list[Figure],
              meanings: dict) -> tuple[str, dict[str, FigureEstimate]]:
    """-> (status, {figure id: FigureEstimate}); status ready | updating | older_period | none."""
    if not runner.enabled():
        return "none", {}              # estimates turned off: nothing is coming
    try:
        run = store.current(db, survey_id)
        newest = latest_merge(db, survey_id)
        if run is None or run.merged_dataset_id != newest:
            # "being updated" only while a run is queued or going; otherwise (never run, ended
            # without estimates, cut off by a restart) no estimate is on its way
            return ("updating" if job.pending(db, survey_id) else "none"), {}
        if _older(ctx, scope):
            return "older_period", {}
        rows = store.rows_for_place(db, run.id, scope_place(scope))
        to_id = config.key_maps(db, survey_id, ctx.figures)[1]
    except SQLAlchemyError:
        db.rollback()
        return "none", {}
    shown = {f.id: f for f in figures}
    by_figure: dict[str, list] = {}
    for r in rows:
        fid = to_id.get(r.figure_key)
        if fid in shown and r.status != "refused":
            by_figure.setdefault(fid, []).append(r)
    if not by_figure and any(r.status == "refused" and r.reason == "outdated" for r in rows):
        return "outdated", {}
    found: dict[str, FigureEstimate] = {}
    for fid, rs in by_figure.items():
        rs.sort(key=lambda r: r.step or 0)
        history = _yearly_history(rs[0].history, rs[0].freq)
        if not history:
            continue
        ests = [Estimate(r.target, r.step, r.value, r.low, r.high, r.status) for r in rs]
        if ests[0].status == "irregular" and len({v for _, v in history}) == 1:
            continue   # the same value every year (often 0): no panel, nothing to say
        m = meanings[fid]
        text, numbers = estimate.sentence(m.label, shown[fid].unit, m.direction, history, ests[0])
        found[fid] = FigureEstimate(fid, m.label, shown[fid].unit, ests[0].status, history, ests, text, numbers)
    return ("ready" if found else "none"), found


def outdated_note(db: Session, survey_id: int, scope: Scope) -> str | None:
    """Why there is no estimate when the data stops long before today, in plain words."""
    try:
        run = store.current(db, survey_id)
        rows = store.rows_for_place(db, run.id, scope_place(scope)) if run else []
    except SQLAlchemyError:
        db.rollback()
        return None
    labels = [str(r.history[-1][0]).split(" ")[0] for r in rows if r.reason == "outdated" and r.history]
    if not labels:
        return None
    latest = max(labels, key=lambda y: (fr._year_start(y), y))
    return f"No estimates: the latest data is for {latest}, too far back to estimate the coming years."


def order(found: dict[str, FigureEstimate], indicator: str, cards: list[str]) -> list[str]:
    """Selected indicator, then the cards' figures, then the longest histories; at most six."""
    first = [f for f in dict.fromkeys([indicator] + list(cards)) if f in found]
    rest = sorted((f for f in found if f not in first), key=lambda f: -len(found[f].history))
    return (first + rest)[:MAX_PANELS]


def panel(fe: FigureEstimate) -> dict:
    labels, values = [l for l, _ in fe.history], [v for _, v in fe.history]
    if fe.status == "ok":
        opt = line.projection(labels, values, [e.target for e in fe.estimates],
                              [e.value for e in fe.estimates], [e.low for e in fe.estimates],
                              [e.high for e in fe.estimates], fe.unit)
    else:
        opt = line.trend(labels, [{"name": "Actual", "values": values}], fe.unit, None)
    opt = {**opt, "chart": {**opt.get("chart", {}), "height": PANEL_HEIGHT}}
    return {"key": f"ahead.{fe.figure_id}", "type": "estimate", "renderer": "apexcharts",
            "title": fe.label, "sentence": fe.sentence, "numbers": fe.numbers, "status": fe.status,
            "figure": fe.figure_id, "option": opt}
