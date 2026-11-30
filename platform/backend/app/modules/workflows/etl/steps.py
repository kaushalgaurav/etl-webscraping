"""The steps of an ETL refresh run, in order.

fetch_sources → rebuild_layers → merge → compute_metrics → check → report → notify

Safety rules (spec §6): a source that failed this run is not rebuilt, so its
last good master layer stays; the merge runs only when every rebuild
succeeded, and `run_merge` commits the survey's delete only together with the
new rows, so a failed merge leaves dashboard_master as it was; report
and notify run even after a failure, so a broken night is never silent.
"""
from dataclasses import asdict

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import utcnow
from app.modules.census_warehouse import service as census_service
from app.modules.hmis_warehouse import service as hmis_service
from app.modules.merging import run as merge_run, survey
from app.modules.web_warehouse import service as web_service
from app.modules.workflows import notifications, snapshots
from app.modules.workflows.checks import compare_runs, count_drops
from app.modules.workflows.context import RunContext, StepResult
from app.modules.workflows.etl import fetch, sources as etl_sources
from app.modules.workflows.etl.config import EtlConfig
from app.modules.workflows.etl.diff import build_diff
from app.modules.workflows.etl.metrics import compute_metric_rows
from app.modules.workflows.etl.narrative import model_summary
from app.modules.workflows.etl.report import build_sections, headline_facts, summary_text
from app.modules.workflows.registry import Step
from app.modules.workflows.report_pdf import build_pdf

WAREHOUSE_SERVICES = {"census": census_service, "hmis": hmis_service, "web": web_service}
REBUILD_ORDER = ("census", "hmis", "web")


def dashboard_has_rows(db: Session, survey_id: int) -> bool:
    conn = db.connection()
    if not inspect(conn).has_table(survey.DASHBOARD_TABLE):
        return False
    quote = conn.dialect.identifier_preparer.quote
    return conn.execute(text(
        f"SELECT 1 FROM {quote(survey.DASHBOARD_TABLE)} WHERE {quote(survey.SURVEY_COL)} = :s "
        "LIMIT 1"), {"s": survey_id}).first() is not None


def _add_new_sources(ctx: RunContext) -> list[str]:
    """Sources the survey fetched or saved since the refresh was set up join it
    first, so they are refreshed from this run on. A setup the addition would
    break is left as it was, with a warning."""
    try:
        added = etl_sources.sync(ctx.db, ctx.workflow)
    except Exception as exc:  # noqa: BLE001 — never stops the run
        ctx.db.rollback()
        ctx.state["add_sources_error"] = str(getattr(exc, "detail", exc))
        return []
    if added:
        ctx.config = EtlConfig.model_validate(ctx.workflow.config)
        ctx.run.workflow_version = ctx.workflow.version
        ctx.db.commit()
    ctx.state["added_sources"] = added
    return added


def fetch_sources(ctx: RunContext) -> StepResult:
    added = _add_new_sources(ctx)
    cfg, wf = ctx.config, ctx.workflow
    state = {k: dict(v) for k, v in (wf.source_state or {}).items()}
    outcomes = []
    for source in cfg.sources:
        if not fetch.is_due(source, state):
            connector = "web" if source.kind == "web" else fetch.connector_for(source.request)
            outcomes.append(fetch.SourceOutcome(key=source.key, status="skipped",
                                                connector=connector))
            continue
        ctx.progress(f"Fetching {source.label}")
        outcome = fetch.fetch_source(ctx.db, cfg.survey_id, source, ctx.progress)
        outcomes.append(outcome)
        entry = state.setdefault(source.key, {})
        entry["last_status"] = outcome.status
        if outcome.status in ("fetched", "needs_review"):
            entry["last_fetched_at"] = utcnow().isoformat()
    # A fresh dict, so the JSON column is seen as changed.
    wf.source_state = state
    ctx.state["sources"] = [asdict(o) for o in outcomes]
    ctx.db.commit()

    due = [o for o in outcomes if o.status != "skipped"]
    problems = [o for o in due if o.status in ("failed", "needs_review")]
    warnings = [f"{o.key}: {o.error or 'needs review'}" for o in problems]
    warnings += [f"{o.key}: {w}" for o in due for w in o.warnings]
    counts = {o.status: sum(1 for x in outcomes if x.status == o.status) for o in outcomes}
    if added:
        counts["added_to_refresh"] = added
    if ctx.state.get("add_sources_error"):
        warnings.insert(0, "New sources in this survey could not be added to the refresh: "
                        + ctx.state["add_sources_error"])
    if due and all(o.status == "failed" for o in due):
        return StepResult("failed", result=counts, warnings=warnings,
                          error="Every source due this run failed to fetch.")
    return StepResult("partial" if problems else "succeeded", result=counts, warnings=warnings)


def rebuild_layers(ctx: RunContext) -> StepResult:
    outcomes = ctx.state.get("sources", [])
    fetched = {o["connector"] for o in outcomes
               if o["status"] in ("fetched", "needs_review") and o["connector"]}
    failed = {o["connector"] for o in outcomes if o["status"] == "failed" and o["connector"]}
    # Website sources are rebuilt table by table, so one failing link keeps its own
    # last good rows while a healthy link's new snapshot is still rebuilt.
    if "web" in fetched:
        failed.discard("web")
    todo = [c for c in REBUILD_ORDER if c in fetched - failed]
    rebuilt, errors = [], []
    for connector in todo:
        service = WAREHOUSE_SERVICES[connector]
        ctx.progress(f"Rebuilding {connector} clean and master layers")
        try:
            service.build_clean(ctx.db, survey_id=ctx.config.survey_id)
            service.build_master(ctx.db, survey_id=ctx.config.survey_id)
            rebuilt.append(connector)
        except Exception as exc:  # noqa: BLE001
            ctx.db.rollback()
            errors.append(f"{connector}: {exc}")
    ctx.state["rebuilt"] = rebuilt
    ctx.state["rebuild_failed"] = [e.split(":", 1)[0] for e in errors]
    kept = sorted(failed & set(REBUILD_ORDER))
    result = {"rebuilt": rebuilt, "kept_last_good": kept}
    if errors and not rebuilt:
        return StepResult("failed", result=result, warnings=errors, error="; ".join(errors))
    return StepResult("partial" if errors else "succeeded", result=result, warnings=errors)


def merge(ctx: RunContext) -> StepResult:
    survey_id = ctx.config.survey_id
    broken = ctx.state.get("rebuild_failed") or []
    if broken:
        return StepResult("failed", error=(
            f"Not merged: rebuilding {', '.join(broken)} failed, so the dashboard keeps its "
            "last good data."))
    if not ctx.state.get("rebuilt") and dashboard_has_rows(ctx.db, survey_id):
        return StepResult("skipped", result={"reason": "no new data"})
    web_tables = [t["web_table_id"] for t in web_service.list_tables(ctx.db, survey_id)
                  if t.get("mergeable")]
    request = {"survey_id": survey_id, "connectors": ctx.config.merge.connectors,
               "web_tables": web_tables, "name": ctx.config.merge.name}
    try:
        dataset, summary = merge_run.run_merge(ctx.db, request, ctx.progress)
    except merge_run.MergeRequestError as exc:
        ctx.db.rollback()
        return StepResult("failed", error=str(exc))
    if dataset is None:  # state-level sources only: dashboard_state was written
        return StepResult("succeeded", result={"dataset_id": None, "rows": 0,
                                               "state_rows": summary.get("state_rows", 0)},
                          warnings=[s for s in summary.get("steps", []) if "skipped" in s])
    ctx.state["merge_dataset_id"] = dataset.id
    return StepResult("succeeded", result={"dataset_id": dataset.id,
                                           "rows": (summary or {}).get("rows"),
                                           "state_rows": (summary or {}).get("state_rows", 0)})


def compute_metrics(ctx: RunContext) -> StepResult:
    if not dashboard_has_rows(ctx.db, ctx.config.survey_id):
        return StepResult("skipped", result={
            "reason": "no district dashboard rows (state-level sources only; their values "
                      "are in dashboard_state)"})
    df = survey.load_dashboard(ctx.db, ctx.config.survey_id)
    rows = compute_metric_rows(df, ctx.config.kpis)
    written = snapshots.write_snapshots(ctx.db, ctx.run, rows)
    return StepResult("succeeded", result={"snapshots": written, "dashboard_rows": len(df)})


def _source_rows(state: dict | None) -> dict[str, int]:
    return {o["key"]: o["rows"] for o in (state or {}).get("sources", [])
            if o["status"] == "fetched" and o.get("rows")}


def check(ctx: RunContext) -> StepResult:
    current = snapshots.load_run_frame(ctx.db, ctx.run.id)
    previous = (snapshots.load_run_frame(ctx.db, ctx.previous_run.id)
                if ctx.previous_run is not None else None)
    findings = compare_runs(current, previous, jump_pct=ctx.config.checks.kpi_jump_pct)
    if ctx.previous_run is not None:
        findings += count_drops(_source_rows(ctx.previous_run.state), _source_rows(ctx.state),
                                drop_pct=ctx.config.checks.row_drop_pct)
    diff = build_diff(ctx, findings)
    ctx.state["diff"] = diff
    ctx.run.summary = diff
    ctx.db.commit()
    return StepResult("succeeded", result={"findings": len(findings)})


def _diff(ctx: RunContext) -> dict:
    if "diff" not in ctx.state:
        ctx.state["diff"] = build_diff(ctx, [])
        ctx.run.summary = ctx.state["diff"]
        ctx.db.commit()
    return ctx.state["diff"]


def report(ctx: RunContext) -> StepResult:
    if not ctx.config.report.enabled:
        return StepResult("skipped", result={"reason": "report turned off"})
    diff = _diff(ctx)
    frame = snapshots.load_run_frame(ctx.db, ctx.run.id)
    model_text = None
    if ctx.status_so_far() != "failed":
        model_text = model_summary({"diff": diff, "headlines": headline_facts(ctx, diff, frame)})
    sections = build_sections(ctx, diff, frame, model_text=model_text)
    pdf = build_pdf(f"Dashboard refresh: {ctx.workflow.name}",
                    f"Survey {ctx.config.survey_id} · run {ctx.run.id}", sections)
    folder = settings.reports_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"workflow_{ctx.workflow.id}_run_{ctx.run.id}.pdf"
    path.write_bytes(pdf)
    ctx.run.report_path = str(path)
    ctx.db.commit()
    return StepResult("succeeded", result={"path": str(path), "bytes": len(pdf),
                                           "model_summary": model_text is not None})


def notify(ctx: RunContext) -> StepResult:
    status = ctx.status_so_far()
    diff = ctx.state.get("diff") or {}
    body = summary_text(diff)
    failures = [f"{s.name}: {r.error}" for s, r in ctx.steps_so_far if r.status == "failed"]
    if status == "failed" and failures:
        body = f"The refresh failed — {'; '.join(failures)}. " + body
    note = notifications.notify(
        ctx.db, ctx.workflow.partner_id, kind=f"refresh_{status}",
        title=f"Dashboard refresh {status}: {ctx.workflow.name}", body=body,
        link={"workflow_id": ctx.workflow.id, "run_id": ctx.run.id})
    return StepResult("succeeded", result={"notification_id": note.id})


STEPS = (
    Step("fetch_sources", fetch_sources, on_failure="continue"),
    Step("rebuild_layers", rebuild_layers, on_failure="continue"),
    Step("merge", merge, on_failure="stop"),
    Step("compute_metrics", compute_metrics, on_failure="stop"),
    Step("check", check, on_failure="continue"),
    Step("report", report, on_failure="continue", always=True),
    Step("notify", notify, on_failure="continue", always=True),
)
