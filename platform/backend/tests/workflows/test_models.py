"""Workflow engine tables (Task 1).

The test database is shared by every test in the session, so each test uses
its own survey ids.
"""
import pytest
from sqlalchemy.exc import IntegrityError

from app.models import MetricSnapshot, Workflow, WorkflowRun, WorkflowStep

MANUAL = {"kind": "manual", "time": None, "weekday": None}


def test_workflow_rows_round_trip(db):
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=7, name="S7",
                  config={}, schedule=MANUAL)
    db.add(wf); db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="queued")
    db.add(run); db.commit()
    db.add(WorkflowStep(run_id=run.id, position=0, name="fetch_sources", status="succeeded"))
    db.add(MetricSnapshot(run_id=run.id, workflow_id=wf.id, metric_key="KPI-01",
                          metric_name="Total Population", group_level="india",
                          period="all", period_order=0, value=None, source="dashboard"))
    db.commit()
    fresh = db.get(Workflow, wf.id)
    assert fresh.source_state == {}
    assert fresh.enabled is True and fresh.version == 1
    assert db.query(MetricSnapshot).filter_by(run_id=run.id).one().value is None
    assert db.query(WorkflowStep).filter_by(run_id=run.id).one().warnings == []


@pytest.mark.parametrize("partner_id, survey_id", [(None, 8), (3, 9)])
def test_one_workflow_per_type_per_survey(db, partner_id, survey_id):
    # Postgres and SQLite treat NULLs as distinct in a plain unique
    # constraint, so the no-partner case is the one that matters.
    for _ in range(2):
        db.add(Workflow(type="etl_refresh", partner_id=partner_id, survey_id=survey_id,
                        name="dup", config={}, schedule=MANUAL))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_other_partner_may_have_same_survey_workflow(db):
    for partner in (11, 12):
        db.add(Workflow(type="etl_refresh", partner_id=partner, survey_id=10,
                        name="p", config={}, schedule=MANUAL))
    db.commit()


def test_a_snapshot_period_holds_the_longest_website_year():
    # Website years are kept as written (up to 40 characters, part years); the KPI step stores
    # them as the period, which was VARCHAR(32) and failed on Postgres (branch review 2026-12-16)
    from app.models.workflow import MetricSnapshot
    from app.models.web_warehouse import WebMaster
    assert MetricSnapshot.__table__.c.period.type.length >= WebMaster.__table__.c.year.type.length
