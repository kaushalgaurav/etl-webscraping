"""What changed in a refresh run (Task 11, ETL part)."""
from app.models import Workflow, WorkflowRun
from app.modules.workflows import snapshots
from app.modules.workflows.context import RunContext
from app.modules.workflows.etl.config import EtlConfig
from app.modules.workflows.etl.diff import build_diff
from app.modules.workflows.snapshots import MetricRow

CONFIG = {"survey_id": 1201, "sources": [
    {"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": "once",
     "request": {"survey_id": 1201, "type": "api",
                 "url": "https://censusindia.gov.in/nada/index.php/api/"}},
    {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
     "request": {"survey_id": 1201, "type": "api", "url": "https://hmis.mohfw.gov.in/"}}]}
P1, P2 = "2024-2025 UpToSeptember", "2024-2025 UpToDecember"


def _row(key, value, period, order):
    return MetricRow(metric_key=key, metric_name=f"name {key}", group_level="india",
                     group_key=None, group_label="India", period=period, period_order=order,
                     value=value, unit="%", source="dashboard")


def _ctx(db, survey_id, previous=None, state=None, source_state=None):
    cfg = {**CONFIG, "survey_id": survey_id,
           "sources": [{**s, "request": {**s["request"], "survey_id": survey_id}}
                       for s in CONFIG["sources"]]}
    wf = db.query(Workflow).filter_by(survey_id=survey_id).first()
    if wf is None:
        wf = Workflow(type="etl_refresh", partner_id=None, survey_id=survey_id, name="d",
                      config=cfg, schedule={"kind": "manual"}, source_state=source_state or {})
        db.add(wf); db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running")
    db.add(run); db.commit()
    return RunContext(db=db, workflow=wf, run=run, config=EtlConfig(**cfg), state=state or {},
                      previous_run=previous, steps_so_far=[], progress=lambda m: None)


def test_diff_first_run_flag_and_failed_source_stale_since(db):
    state = {"sources": [
        {"key": "census", "status": "skipped", "connector": "census", "rows": 0,
         "dataset_ids": [], "warnings": [], "error": None},
        {"key": "hmis", "status": "failed", "connector": "hmis", "rows": 0,
         "dataset_ids": [], "warnings": [], "error": "site down"}]}
    ctx = _ctx(db, 1201, state=state,
               source_state={"hmis": {"last_fetched_at": "2026-10-01T02:00:00+00:00",
                                      "last_status": "failed"}})
    snapshots.write_snapshots(db, ctx.run, [_row("KPI-10", 50.0, P1, 20241)])
    diff = build_diff(ctx, findings=[])
    assert diff["first_run"] is True
    assert diff["latest_period"] == P1
    assert diff["sources"]["skipped"] == ["census"]
    assert diff["sources"]["failed"] == [{"key": "hmis", "label": "HMIS", "error": "site down",
                                          "stale_since": "2026-10-01T02:00:00+00:00",
                                          "feeds_dashboard": True}]
    assert diff["kpi_changes"] == [] and diff["new_periods"] == []


def test_diff_kpi_changes_same_period_and_new_periods(db):
    first = _ctx(db, 1202)
    snapshots.write_snapshots(db, first.run, [_row("KPI-10", 50.0, P1, 20241),
                                              _row("KPI-11", 80.0, P1, 20241)])
    first.run.status = "succeeded"; db.commit()
    ctx = _ctx(db, 1202, previous=first.run, state={"sources": []})
    snapshots.write_snapshots(db, ctx.run, [_row("KPI-10", 60.0, P1, 20241),
                                            _row("KPI-11", 80.0, P1, 20241),
                                            _row("KPI-10", 70.0, P2, 20242)])
    findings = [{"kind": "new_period", "period": P2}]
    diff = build_diff(ctx, findings)
    assert diff["first_run"] is False
    assert diff["new_periods"] == [P2] and diff["latest_period"] == P2
    assert [(c["metric_key"], c["period"], c["previous"], c["current"]) for c in diff["kpi_changes"]] \
        == [("KPI-10", P1, 50.0, 60.0)]
    assert round(diff["kpi_changes"][0]["change_pct"], 1) == 20.0
    assert diff["findings"] == findings


def test_failed_source_says_whether_it_feeds_the_dashboard(db):
    state = {"sources": [
        {"key": "hmis", "status": "failed", "connector": "hmis", "rows": 0, "dataset_ids": [],
         "warnings": [], "error": "down"}]}
    ctx = _ctx(db, 1203, state=state)
    assert build_diff(ctx, [])["sources"]["failed"][0]["feeds_dashboard"] is True
