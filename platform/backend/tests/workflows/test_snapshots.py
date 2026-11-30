"""Metric snapshots: write, load, query (Task 10, engine part)."""
import math

from app.models import Workflow, WorkflowRun
from app.modules.workflows import snapshots
from app.modules.workflows.snapshots import MetricRow


def _run(db, survey_id):
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=survey_id, name="s", config={},
                  schedule={"kind": "manual"})
    db.add(wf); db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running")
    db.add(run); db.commit()
    return wf, run


def _row(key, value, level="india", group=None, period="2024-2025 UpToMarch"):
    return MetricRow(metric_key=key, metric_name=key, group_level=level, group_key=group,
                     group_label=group, period=period, period_order=20243, value=value,
                     unit="persons", source="dashboard")


def test_write_and_query_snapshots(db):
    wf, run = _run(db, 1101)
    n = snapshots.write_snapshots(db, run, [_row("KPI-01", 10.0), _row("KPI-02", math.nan),
                                            _row("KPI-01", 4.0, "state", "Bihar")])
    assert n == 3
    got = snapshots.query(db, wf.id, metric_key="KPI-01")
    assert sorted(r["value"] for r in got) == [4.0, 10.0]
    nan_row = snapshots.query(db, wf.id, metric_key="KPI-02")[0]
    assert nan_row["value"] is None
    assert snapshots.query(db, wf.id, metric_key="KPI-01", group_level="state")[0]["group_key"] == "Bihar"
    frame = snapshots.load_run_frame(db, run.id)
    assert len(frame) == 3 and "period_order" in frame.columns


def test_query_defaults_to_latest_snapshotted_run(db):
    wf, first = _run(db, 1102)
    snapshots.write_snapshots(db, first, [_row("KPI-01", 1.0)])
    first.status = "succeeded"; db.commit()  # one active run per workflow at a time
    second = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running")
    db.add(second); db.commit()
    snapshots.write_snapshots(db, second, [_row("KPI-01", 2.0)])
    second.status = "succeeded"; db.commit()
    third = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="failed")
    db.add(third); db.commit()  # no snapshots
    assert [r["value"] for r in snapshots.query(db, wf.id)] == [2.0]
    assert [r["value"] for r in snapshots.query(db, wf.id, run_id=first.id)] == [1.0]


def test_query_unknown_workflow_is_empty(db):
    assert snapshots.query(db, "nope") == []
