"""Auto refresh carries uploaded tables: merged every run, counted as a source, listed in the
report, never fetched (spec §10)."""
import pandas as pd
import pytest

from app.models import Workflow, WorkflowRun
from app.modules.merging import survey
from app.modules.workflows import snapshots
from app.modules.workflows.etl import report, steps
from app.modules.workflows.etl.config import EtlConfig
from app.modules.workflows.etl.validate import validate_against_db
from app.modules.workflows.runner import RunContext
from tests.merging.test_merge_uploads import save_upload
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import PATNA, hmis

def hmis_config(survey_id: int) -> EtlConfig:
    """A refresh whose only fetched source is HMIS."""
    source = {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
              "request": {"survey_id": survey_id, "type": "api", "url": "https://hmis.mohfw.gov.in/"}}
    return EtlConfig(survey_id=survey_id, sources=[source])


def _ctx(db, survey_id: int, config: EtlConfig) -> RunContext:
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=survey_id, name="Uploads survey",
                  config=config.model_dump(), schedule={"kind": "manual"}, source_state={})
    db.add(wf)
    db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running")
    db.add(run)
    db.commit()
    return RunContext(db=db, workflow=wf, run=run, config=config, state={"sources": []},
                      previous_run=None, steps_so_far=[], progress=lambda _m: None)


def test_refresh_merge_keeps_uploaded_figures(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    cfg = hmis_config(s)
    ctx = _ctx(db, s, cfg)
    ctx.state["rebuilt"] = ["hmis"]

    res = steps.merge(ctx)
    assert res.status == "succeeded", res.error
    df = survey.load_dashboard(db, s)
    assert "upload_beds_beds" in df.columns
    patna = df[(df.unique_id == PATNA) & (df.year == "2019-2020")]
    assert patna["upload_beds_beds"].item() == 5


def test_hmis_plus_upload_is_enough(db):
    s = new_survey()
    save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                name="beds.csv", year="2019-2020", table_name="Beds")
    cfg = hmis_config(s)
    validate_against_db(db, cfg)


def test_one_source_still_refused(db):
    s = new_survey()
    cfg = hmis_config(s)
    with pytest.raises(ValueError, match="at least two sources"):
        validate_against_db(db, cfg)


def test_report_lists_uploaded_files(db):
    s = new_survey()
    hmis(s)
    save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                name="district_beds.csv", year="2019-2020", table_name="Beds")
    cfg = hmis_config(s)
    ctx = _ctx(db, s, cfg)
    diff = {"first_run": True, "new_periods": [], "latest_period": "all",
            "sources": {"fetched": ["hmis"], "skipped": [], "failed": [], "needs_review": []},
            "kpi_changes": [], "findings": []}
    sections = report.build_sections(ctx, diff, pd.DataFrame(columns=snapshots.FIELDS))
    titles = [sec.title for sec in sections]
    assert "Uploaded files (not refreshed)" in titles
    sec = next(sec for sec in sections if sec.title == "Uploaded files (not refreshed)")
    rows = sec.tables[0].rows
    assert ["Beds", "district_beds.csv"] in rows


def test_uploads_never_fetched(db, monkeypatch):
    from app.modules.workflows.etl import fetch
    s = new_survey()
    hmis(s)
    save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                name="beds.csv", year="2019-2020", table_name="Beds")
    cfg = hmis_config(s)
    ctx = _ctx(db, s, cfg)
    fetched = []

    def fake_fetch(_db, _survey_id, source, _progress):
        fetched.append(source.key)
        return fetch.SourceOutcome(key=source.key, status="fetched", connector="hmis")

    monkeypatch.setattr(fetch, "fetch_source", fake_fetch)
    steps.fetch_sources(ctx)
    assert fetched == ["hmis"]  # never the uploaded table


def test_one_table_saved_for_two_years_counts_as_one_source(db):
    # review 2026-12-16: the merge joins one table name into one source; counting each saved year
    # passed this check, then every nightly merge failed with "needs at least two sources"
    s = new_survey()
    for year in ("2019-2020", "2020-2021"):
        save_upload(db, s, ["District", "Beds"], [["Patna", "5"]], name="beds.csv", year=year,
                    table_name="Beds")
    cfg = hmis_config(s).model_copy(update={"sources": []})
    with pytest.raises(ValueError, match="at least two sources"):
        validate_against_db(db, cfg)
