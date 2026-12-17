"""KPI endpoints.

Two kinds, deliberately separate:

* The template's own 227 Key Performance Indicators — `GET /kpi/catalog` and
  `POST /kpi/compute`. Fixed definitions, deterministic formulas, no model.
* Ad-hoc exploration — `POST /kpi`, where the assistant (gpt-oss) proposes which computations
  to run over a survey and the backend executes them.

Plus suggested KPIs an admin can add (`/kpi/suggestions`, `/kpi/added`): each becomes a
Dashboard figure. The model calls run as background jobs (202 + GET /jobs/{id}).
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.constants.kpi_catalog import load_catalog
from app.db.session import get_db
from app.modules.kpi import dynamic, explorer, indicators
from app.core import access
from app.core.api_docs import errors
from app.models import Dataset, Job, KpiRequest
from app.modules.agent import limits
from app.modules.jobs import service as jobs
from app.modules.dashboard_report.summary import SummaryError
from app.modules.kpi import (suggestions, survey_figures, template_corrections, template_store,
                             template_view)
from app.modules.kpi.service import (WEB_SOURCE, AggregateDimension, AggregateKpi,  # noqa: F401
                                      AggregateSource, KpiAggregateRequest,
                                      aggregate_for_survey, execute_proposal,
                                      with_web_dimensions, with_web_source,
                                      with_web_time_slices, with_web_year)
from app.modules.merging import survey, web_join

router = APIRouter(prefix="/kpi", tags=["kpi"])


class KpiPromptRequest(BaseModel):
    survey_id: int = Field(
        description="Which survey to compute KPIs for. The merged dashboard_master "
                    "rows for this survey are what the assistant is shown and what the "
                    "computations run against.",
        examples=[1],
    )
    prompt: str = Field(
        description="What you want to know, in plain language.",
        examples=["Which districts have the lowest institutional delivery rate per capita?"],
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"survey_id": 1, "prompt": "Top 5 districts by ANC registrations per capita."},
                {"survey_id": 1, "prompt": "Is population correlated with institutional deliveries?"},
            ]
        }
    }


class KpiComputeRequest(BaseModel):
    """Compute the template's indicators for one survey."""

    survey_id: int = Field(
        description="Which survey's merged dashboard_master rows to compute over.",
        examples=[1],
    )
    themes: list[str] | None = Field(
        default=None,
        description="Limit to these template themes, e.g. ['Demographic','RMNCH']; themes this "
                    "survey's data doesn't support are skipped and named in `notes`. Omit for "
                    "every supported theme.",
        examples=[["Demographic", "RMNCH"]],
    )
    shape: Literal["long", "wide"] = Field(
        default="long",
        description="long = one record per (district, indicator). "
                    "wide = one row per district, one column per indicator — "
                    "the layout the template's sheets use.",
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"survey_id": 1},
                {"survey_id": 1, "shape": "wide"},
                {"survey_id": 1, "themes": ["Demographic"], "shape": "wide"},
            ]
        }
    }


def _merge_dataset(db: Session, survey_id: int) -> Dataset:
    """The most recent run that wrote this survey's dashboard_master rows.

    Recorded as the KPI's lineage, so a result can always be traced back to the
    merge it was computed from.
    """
    dataset = (
        db.query(Dataset)
        .filter(Dataset.table_name == survey.DASHBOARD_TABLE,
                Dataset.survey_id == survey_id)
        .order_by(Dataset.created_at.desc())
        .first()
    )
    if dataset is None:
        raise HTTPException(
            status_code=404,
            detail=f"No merged data for survey {survey_id}. "
                   "Run POST /datasets/merge for it first.",
        )
    return dataset


def _queue(db: Session, job_type: str, payload: dict) -> dict:
    """The model calls run as background jobs: 202 with the job id; poll GET /jobs/{id}."""
    try:
        limits.check_tokens(db)
    except limits.LimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    job = jobs.enqueue(db, job_type, payload=payload)
    return {"job_id": job.id, "status": job.status}


_JOB_NOTE = """
**Runs in the background** (the model can take a minute): answers **202**
`{"job_id", "status": "queued"}`; poll `GET /jobs/{job_id}` until `status` is
`succeeded` (the answer is in `result`) or `failed` (`error` says why, e.g. the
assistant is unavailable). **429** when today's shared AI usage limit is reached.
"""


@router.post("", status_code=202)
def request_kpi(body: KpiPromptRequest, db: Session = Depends(get_db)) -> dict:
    """Ask the assistant (gpt-oss) for KPIs over a survey's merged data, then compute them.

    The model never touches the data: it is shown the column profile and a sample
    of rows and returns which computations to run, which this backend executes
    deterministically. That keeps results reproducible and auditable.

    Job `kpi_prompt`; `result` = `{id, survey_id, dataset_id, prompt, narrative,
    kpis, column_labels}`.
    """ + _JOB_NOTE
    _merge_dataset(db, body.survey_id)   # 404 now rather than a failed job
    return _queue(db, "kpi_prompt", {"survey_id": body.survey_id, "prompt": body.prompt})


class KpiGenerateRequest(BaseModel):
    """Generate dashboard KPIs dynamically from whatever the merged data holds."""

    survey_id: int = Field(
        description="Which survey's merged dashboard_master rows to analyse.",
        examples=[1],
    )
    max_kpis: int = Field(
        default=10, ge=3, le=20,
        description="Roughly how many KPIs to return, ranked most useful first.",
    )
    focus: str | None = Field(
        default=None,
        description="Optional steer, e.g. 'maternal health' or 'geographic disparities'. "
                    "Omit to let the selection follow the data.",
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"survey_id": 1},
                {"survey_id": 1, "max_kpis": 8, "focus": "geographic disparities"},
            ]
        }
    }


@router.post("/generate", status_code=202)
def generate_kpis(body: KpiGenerateRequest, db: Session = Depends(get_db)) -> dict:
    """Analyse a survey's merged data and propose ranked dashboard KPIs.

    Assumes nothing about the domain or the columns: the assistant (gpt-oss) is
    shown the real structure of `dashboard_master` — every column's type, null
    share, range and sample values — and returns about ten dashboard-ready KPIs,
    each with an exact formula, numerator, denominator, unit, aggregation,
    recommended visualisation and filter behaviour.

    Two things are enforced here rather than merely asked of the model. Every
    column a KPI names is checked against the real frame, so a KPI referencing
    a column that does not exist is **rejected** with the reason instead of
    being computed on a guess. And the arithmetic is done by pandas from the
    declared formula, so the model never produces a number and every value can
    be recomputed from its spec.

    KPIs that would be valuable but lack a valid denominator come back under
    `unavailable` with the specific reason — never with an invented base.

    Job `kpi_generate`; `result` = `{id, survey_id, rows_analysed,
    columns_analysed, dataset_understanding, kpis, rejected, unavailable,
    summary, column_labels}`.

    For the report template's own fixed 227 indicators, use
    `GET /kpi/catalog` and `POST /kpi/compute` instead.
    """ + _JOB_NOTE
    _merge_dataset(db, body.survey_id)
    return _queue(db, "kpi_generate", {"survey_id": body.survey_id, "max_kpis": body.max_kpis,
                                       "focus": body.focus})


# --- Suggested KPIs an admin can add (spec 2026-12-09-kpi-suggestions-design.md) ----

class SuggestRequest(BaseModel):
    survey_id: int = Field(description="Which survey to suggest KPIs for.", examples=[101])


class AddRequest(BaseModel):
    survey_id: int = Field(examples=[101])
    suggestion_id: str = Field(description="A suggestion's `id` from the last run.")
    user_id: str | None = Field(default=None, max_length=64,
                                description="The portal's user id, recorded as who added it.")


_SUGGESTION_FIELDS = """
A suggestion: `{id, status, name, definition, why, formula (in words), unit,
direction (up = higher is better / down / neutral), theme, value, value_text,
scope_text ("All India · 2019-2020 · Full year (Apr–Mar)": the view the value is
for), figure_id (once added)}`. Every value is worked out by the Dashboard's own
code; the assistant only picks the two figures and writes the words.
"""


def _suggestion_errors(exc: Exception) -> HTTPException:
    if isinstance(exc, suggestions.TableMissing):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, suggestions.NotFound):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


@router.post("/suggestions", status_code=202,
             responses=errors(e404="The survey has nothing merged.",
                              e409="A suggestion run for this survey is already going (`job_id` in the detail).",
                              e503="The dash_kpis migration isn't applied."))
def suggest_kpis(body: SuggestRequest, db: Session = Depends(get_db)) -> dict:
    """Suggest up to 10 KPIs from the survey's own data (KPIs page → Suggest indicators).

    Each divides one figure the survey merged by another (a share, a rate per 1,000…).
    The assistant picks the pairs; the backend checks each one (the two figures may be
    divided, it isn't already on the dashboard, a share is at most 100%, at least 3
    districts have a value) and drops the rest, so fewer than 10 can come back.
    A new run replaces the survey's earlier suggestions (never its added KPIs).

    Job `kpi_suggest`; `result` = `{survey_id, suggestions: [...], proposed, dropped,
    dropped_because: {reason: count}}`.
    """ + _JOB_NOTE + _SUGGESTION_FIELDS
    _merge_dataset(db, body.survey_id)
    try:
        suggestions.ensure_table(db)
    except suggestions.TableMissing as exc:
        raise _suggestion_errors(exc) from exc
    running = (db.query(Job).filter(Job.job_type == "kpi_suggest", Job.status.in_(("queued", "running")))
               .order_by(Job.created_at.desc()).all())
    for job in running:
        if int(((job.result or {}).get("request") or {}).get("survey_id") or -1) == body.survey_id:
            raise HTTPException(status_code=409, detail={"message": "Suggestions are already being made "
                                                         "for this survey.", "job_id": job.id})
    return _queue(db, "kpi_suggest", {"survey_id": body.survey_id})


@router.get("/suggestions", responses=errors(e503="The dash_kpis migration isn't applied."))
def list_suggestions(survey_id: int = Query(examples=[101]), db: Session = Depends(get_db)) -> list[dict]:
    """The survey's current suggestions (from the last run), so reopening the panel needs no
    new run. `[]` when none.""" + _SUGGESTION_FIELDS
    try:
        return suggestions.current(db, survey_id)
    except suggestions.TableMissing as exc:
        raise _suggestion_errors(exc) from exc


@router.post("/added", status_code=201,
             responses=errors(e404="No such suggestion (a new run replaced it).",
                              e409="Already added, the same two figures already added, or 30 added.",
                              e503="The dash_kpis migration isn't applied."))
def add_kpi(body: AddRequest, db: Session = Depends(get_db)) -> dict:
    """Add one suggestion to the survey. Only a stored suggestion's `id` is accepted:
    no formula can be sent. From then on it is a Dashboard figure (`figure_id`): in the
    Indicator list, available as a card in Configure, with map, ranking and PDF pages.
    It never becomes a default card or headline by itself.""" + _SUGGESTION_FIELDS
    try:
        return suggestions.add(db, body.survey_id, body.suggestion_id, body.user_id)
    except (suggestions.TableMissing, suggestions.NotFound, suggestions.Conflict) as exc:
        raise _suggestion_errors(exc) from exc


@router.delete("/added/{kpi_id}", status_code=204,
               responses=errors(e404="No such added KPI for this survey.",
                                e503="The dash_kpis migration isn't applied."))
def remove_kpi(kpi_id: str, survey_id: int = Query(examples=[101]), db: Session = Depends(get_db)) -> Response:
    """Remove an added KPI: it leaves the Dashboard, reports and Nima at the next request.
    Configure settings that named it are kept but skipped."""
    try:
        suggestions.remove(db, survey_id, kpi_id)
    except (suggestions.TableMissing, suggestions.NotFound) as exc:
        raise _suggestion_errors(exc) from exc
    return Response(status_code=204)


def _key_figures(db: Session, survey_id: int) -> list[dict]:
    try:
        return survey_figures.key_figures(db, survey_id)
    except SummaryError:          # merged rows the Dashboard can't read yet: the 28 still answer
        return []


@router.get("/dashboard")
def dashboard_kpis(
    survey_id: int = Query(description="Which survey's merged rows to compute over."),
    by_place: bool = Query(
        default=False,
        description="Also return each KPI per district — the dashboard's map and data table.",
    ),
    db: Session = Depends(get_db),
) -> dict:
    """The 28 dashboard KPIs with their latest snapshot values.

    The fixed card set behind the Public Sector Dashboard: KPI-01..KPI-28, each
    with its domain, aggregation, source formula, business meaning and snapshot
    — the same columns as the specification sheet, so the two read across.

    Nothing here is generated, so a card shows the same number on every run.
    A KPI whose column is absent from this survey's merged rows comes back
    `available: false` with the reason, rather than a zero that looks like data.
    Percentages above 100 carry a quality flag: HMIS counts services against an
    estimated denominator, so those are reporting intensity, not coverage.

    `added`: the KPIs an admin added from suggestions, same fields plus `id` (to
    remove it), `figure_id` (its Dashboard figure), `added: true`, `value_text` and
    `scope_text`. Their `latest_snapshot` is the Dashboard's own value for the view in
    `scope_text` (All India, or the survey's only state; the default period, else the
    latest one with a value), so it matches the Dashboard. One whose figures a later
    merge no longer has is `available: false` with the `reason`.

    `key_figures`: this survey's own key figures, from any source (the Dashboard KPIs tab's
    new list; `kpis` stays the fixed 28 until the portal switches). In order: the
    Dashboard's cards (Configure's, else its default six), the other named figures, derived
    rates, added KPIs; hidden figures left out. Same row fields as `GET /kpi/indicators`,
    with the Dashboard's own numbers.
    """
    try:
        df = survey.load_dashboard(db, survey_id)
    except survey.SurveyMergeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    result = indicators.dashboard_snapshot(df)
    payload = {"survey_id": survey_id, "places": int(df.shape[0]), **result,
               "added": suggestions.dashboard_rows(db, survey_id),
               "key_figures": _key_figures(db, survey_id)}
    if by_place:
        payload["by_place"] = indicators.dashboard_by_place(df)
    return payload


@router.post("/aggregate")
def aggregate_kpis(body: KpiAggregateRequest, db: Session = Depends(get_db)) -> dict:
    """Compute declarative KPIs for a filtered selection, overall and per group.

    Built for configurable dashboards: KPI cards (no grouping), maps and
    rankings (group by a geography dimension), trends (one call per time
    slice). Only column names and a fixed aggregation list are accepted — no
    formulas are evaluated. Each column is aggregated over its own source,
    one row per that source's place and, for a time-varying source, within the
    requested slice, so repeated census values and cumulative HMIS periods are
    never double-counted.
    """
    try:
        return aggregate_for_survey(db, body)
    except survey.SurveyMergeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except explorer.ExplorerError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class KpiDimensionsRequest(BaseModel):
    survey_id: int
    dimensions: dict[str, AggregateDimension] = Field(default_factory=dict)
    labels: dict[str, list[str]] = Field(default_factory=dict)
    time_columns: list[str] = Field(default_factory=list, max_length=4)


@router.post("/dimensions")
def kpi_dimensions(body: KpiDimensionsRequest, db: Session = Depends(get_db)) -> dict:
    """What a dashboard can filter and measure for a survey.

    Every column with whether it is numeric; the distinct combinations of the
    requested (coalesced) dimensions and labels, so filters can cascade (the
    districts of a state are the combos carrying it); and the distinct time
    slices.
    """
    try:
        df = survey.load_dashboard(db, body.survey_id)
    except survey.SurveyMergeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        result = explorer.dimensions(
            df, with_web_dimensions(df, {n: d.model_dump() for n, d in body.dimensions.items()}),
            body.labels, body.time_columns,
        )
        result["time_slices"] = with_web_time_slices(df, result["time_slices"], body.time_columns)
        return {"survey_id": body.survey_id, **result,
                "column_labels": web_join.column_labels(db, body.survey_id, df.columns)}
    except explorer.ExplorerError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/catalog", responses=errors(e404="The survey has nothing merged."))
def kpi_catalog(
    theme: str | None = Query(default=None, description="Filter to one theme."),
    status: str | None = Query(
        default=None,
        description="computed | proxy | unavailable — filter by whether we can "
                    "answer the indicator (with `survey_id`: from this survey's data).",
    ),
    survey_id: int | None = Query(
        default=None,
        description="Count for this survey: only the themes its data supports, by its coverage.",
    ),
    db: Session = Depends(get_db),
) -> dict:
    """The 227 Key Performance Indicators of the report template.

    The definitive list, straight from `General_Population_Template.xlsx`, each
    with its theme, the template's own definition, and whether this platform
    can compute it today:

    * `computed` — produced from the source the template names.
    * `proxy` — the template names a survey we have not ingested (usually
      NFHS-5) but HMIS reports a service-based equivalent; the value is real
      and labelled so a facility-reported rate is never mistaken for a
      household-survey one.
    * `unavailable` — nothing ingested answers it; `reason` says what is missing.

    **With `survey_id`** (the theme table of one survey): `by_theme` holds only the themes this
    survey's data can fill at least one indicator of, each `{computed: recipe + matched, proxy,
    unavailable: not_in_survey + unavailable, detail: {recipe, matched, proxy, not_in_survey,
    unavailable}}`; `indicators` only those themes' indicators, each with `coverage` and `reason`
    (as `GET /kpi/template`); `status` filters on the same three labels; `note` when no theme is
    supported. Place-name rows (State, District) are not counted.
    """
    if survey_id is not None:
        return _survey_catalog(db, survey_id, theme, status)
    entries = load_catalog()
    if theme:
        entries = [e for e in entries if e["theme"].lower() == theme.lower()]
    if status:
        entries = [e for e in entries if e["status"] == status.lower()]

    by_theme: dict[str, dict] = {}
    for e in load_catalog():
        bucket = by_theme.setdefault(e["theme"], {"computed": 0, "proxy": 0, "unavailable": 0})
        bucket[e["status"]] += 1

    return {
        "total": len(load_catalog()),
        "returned": len(entries),
        "by_theme": by_theme,
        "indicators": [
            {
                "id": e["id"], "theme": e["theme"], "name": e["name"],
                "definition": e["definition"], "unit": e["unit"],
                "status": e["status"], "basis": e["basis"],
                "template_source": e["template_source"],
                "reason": e.get("reason"),
            }
            for e in entries
        ],
    }


def _survey_catalog(db: Session, survey_id: int, theme: str | None, status: str | None) -> dict:
    try:
        cv = template_view.covers(db, survey_id)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    by_theme = template_view.theme_counts(cv.items)
    entries = {e["id"]: e for e in load_catalog()}
    rows = [c.row for c in cv.items if not c.identity and c.row["theme"] in by_theme]
    total = len(rows)
    if theme:
        rows = [r for r in rows if r["theme"].lower() == theme.lower()]
    if status:
        rows = [r for r in rows if template_view.survey_status(r["coverage"]) == status.lower()]
    out = {
        "survey_id": survey_id, "total": total, "returned": len(rows), "by_theme": by_theme,
        "indicators": [
            {"id": r["id"], "theme": r["theme"], "name": r["name"], "definition": r["definition"],
             "unit": entries[r["id"]]["unit"], "status": r["status"], "basis": entries[r["id"]]["basis"],
             "template_source": r["template_source"], "coverage": r["coverage"],
             "reason": r["reason"] or entries[r["id"]].get("reason")}
            for r in rows
        ],
    }
    if not by_theme:
        out["note"] = template_view.NO_THEMES
    return out


@router.get("/indicators", responses=errors(e404="The survey has nothing merged."))
def survey_indicators(
    survey_id: int = Query(description="Which survey's merged data to list.", examples=[101]),
    theme: str | None = Query(default=None, description="Only this theme."),
    source: str | None = Query(default=None, description="Only figures whose `source` starts with "
                               "this, e.g. `Website`, `Uploaded file`, `HMIS`, `Census`."),
    db: Session = Depends(get_db),
) -> dict:
    """Every figure this survey has, from any source (Census, HMIS, Website tables, uploaded
    files, live feeds, added KPIs), grouped by theme: the Template Indicators tab's
    "This survey's indicators" view. Figures hidden in the Dashboard's Configure are left out.

    The names, themes and numbers are the Dashboard's own: `value` is for `scope_text`
    (All India, or the survey's only state; the Dashboard's default period, else the latest
    period with a value). Nothing here is "unavailable": a figure with no value in any period
    has `value: null` and a `reason`.

    `{survey_id, themes: {theme: count}, indicators: [{figure_id, key, name, theme, unit, kind,
    direction, source, formula, meaning, value, value_text, scope_text, available, reason?,
    data_quality_flag?}]}`.
    """
    try:
        return survey_figures.indicators(db, survey_id, theme=theme, source=source)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/template", responses=errors(e404="The survey has nothing merged."))
def survey_template(
    survey_id: int = Query(description="Which survey's coverage to show.", examples=[101]),
    theme: str | None = Query(default=None, description="Only this template theme."),
    coverage: Literal["recipe", "proxy", "matched", "not_in_survey", "unavailable"] | None = Query(
        default=None, description="Only indicators covered this way."),
    db: Session = Depends(get_db),
) -> dict:
    """Sambodhi's 227 template indicators, each saying how *this survey* covers it: the
    Template Indicators tab's "Sambodhi template" view.

    `coverage`: `recipe` (the fixed Census/HMIS recipe, and this survey has its columns),
    `proxy` (the recipe's HMIS stand-in for a survey we don't hold), `matched` (a figure of
    this survey from any source, found by the rules, the assistant or a person: `match` says
    which and how), `not_in_survey` (a recipe or match exists but this survey lacks the data:
    `reason`), `unavailable` (nothing answers it: `reason`). A person's match beats the recipe;
    a match from the survey round the indicator names (an NFHS-5 file for an NFHS-5 indicator)
    beats the HMIS proxy. `value` is the Dashboard's own (All India or the survey's only state;
    a matched figure at the indicator's own year when it has it), for `scope_text`;
    `year_note` says when the value is for another year than the indicator names.

    `{survey_id, summary: {theme: {coverage: n}}, indicators: [{id, theme, name, definition,
    template_source, status, coverage, unit, value, value_text, scope_text, match: {figure_id,
    figure_label, source, how, evidence} | null, year_note, reason}], warning?}`. `warning`
    when the matches table is missing (migration not applied): recipes only.
    """
    try:
        return template_view.template(db, survey_id, theme=theme, coverage=coverage)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class TemplateCorrection(BaseModel):
    survey_id: int = Field(examples=[101])
    indicator_id: str = Field(description="A template indicator's `id` (from `GET /kpi/template`).")
    figure_id: str | None = Field(
        description="A figure of this survey (`figure_id` from `GET /kpi/indicators`) = use this one; "
                    "`null` = the current match is wrong (no run gives that figure back); "
                    '`"auto"` = forget the corrections, the next run decides.')


@router.patch("/template/matches",
              responses=errors(e404="No such indicator, or the figure isn't in this survey; or nothing merged.",
                               e409="`null` sent but the indicator has no match to mark wrong.",
                               e503="The dash_template_matches migration isn't applied."))
def correct_template_match(body: TemplateCorrection, request: Request,
                           db: Session = Depends(get_db)) -> dict:
    """Correct how a template indicator is covered in this survey (Wrong match / Pick another
    column / back to automatic). A person's choice beats the fixed recipe and is never
    overwritten by a run; it survives re-merges and table renames. Answers the indicator's
    row as `GET /kpi/template` gives it."""
    caller = access.caller_of(request)
    try:
        return template_corrections.correct(db, body.survey_id, body.indicator_id, body.figure_id,
                                            user=caller.sub if caller else None)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except template_corrections.NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except template_corrections.NothingToReject as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except template_store.TableMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class TemplateMatchRequest(BaseModel):
    survey_id: int = Field(description="Which survey to match template indicators for.", examples=[101])


@router.post("/template/match", status_code=202,
             responses=errors(e404="The survey has nothing merged."))
def rerun_template_match(body: TemplateMatchRequest, db: Session = Depends(get_db)) -> dict:
    """Match Sambodhi's template indicators to this survey's figures again (it also runs by
    itself after every merge). Rules first (same name and kind of number), then the assistant
    for what's left: it sees names only, never values, and every answer is checked (no clash
    of kind or survey round). A person's choices are kept.

    Job `kpi_template_match`; `result` = `{request, rule, assistant, stored, kept_person,
    unmatched, ai_calls, fingerprint}`.
    """ + _JOB_NOTE
    _merge_dataset(db, body.survey_id)
    from app.modules.kpi import template_job
    try:
        limits.check_tokens(db)
    except limits.LimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    template_job.enqueue(db, body.survey_id)
    job = (db.query(Job).filter(Job.job_type == template_job.JOB_TYPE, Job.survey_id == body.survey_id)
           .order_by(Job.created_at.desc()).first())
    return {"job_id": job.id, "status": job.status}


@router.post("/compute", responses=errors(e404="The survey has nothing merged."))
def compute_kpis(body: KpiComputeRequest, db: Session = Depends(get_db)) -> dict:
    """Sambodhi's template indicators for this survey, place by place.

    The columns are the indicators this survey covers (a fixed Census/HMIS method, an HMIS
    stand-in, or a matched figure from any source: see `GET /kpi/template`), only in the themes
    its data supports. Each value is the Dashboard's number for that district (or state, when the
    survey has only state rows: `level`), at the period `columns[].scope_text` names; a matched
    figure from another year than the template asks for carries `year_note`. No model is
    involved. `shape=wide` returns one row per place with an indicator per column, the layout
    the template's sheets use. Themes this survey's data doesn't support are skipped and named in
    `notes`; `summary` counts like `GET /kpi/catalog?survey_id=` (computed = recipe + matched,
    unavailable = not_in_survey + unavailable, `detail` by coverage).
    """
    from app.modules.kpi import compute_view
    try:
        return compute_view.compute(db, body.survey_id, body.themes, body.shape)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("")
def list_kpis(
    survey_id: int | None = Query(default=None, description="Only this survey's KPI requests."),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """Every KPI request, newest first — the listing for a survey's generated KPIs.

    Rows carry a `kpi_count` rather than the full results; fetch one with
    `GET /kpi/{kpi_id}` to see the computations and their values. A row with
    `error` set is a request that failed before any KPI was computed.
    """
    query = db.query(KpiRequest)
    if survey_id is not None:
        query = query.filter(KpiRequest.survey_id == survey_id)
    total = query.count()
    records = (
        query.order_by(KpiRequest.created_at.desc()).limit(limit).offset(offset).all()
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "returned": len(records),
        "kpis": [
            {
                "id": r.id,
                "survey_id": r.survey_id,
                "dataset_id": r.dataset_id,
                "prompt": r.prompt,
                "narrative": r.narrative,
                "kpi_count": len(r.kpi_json or []),
                "error": r.error,
                "created_at": r.created_at,
            }
            for r in records
        ],
    }


@router.get("/{kpi_id}")
def get_kpi(kpi_id: str, db: Session = Depends(get_db)):
    """One KPI request with its full computed results."""
    record = db.get(KpiRequest, kpi_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"KPI request '{kpi_id}' not found.")
    return {
        "id": record.id,
        "survey_id": record.survey_id,
        "dataset_id": record.dataset_id,
        "prompt": record.prompt,
        "narrative": record.narrative,
        "kpis": record.kpi_json or [],
        "error": record.error,
        "created_at": record.created_at,
    }
