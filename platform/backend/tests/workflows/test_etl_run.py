"""A whole ETL refresh run, end to end, with the outside world faked (Task 13).

Fetching, layer rebuilds, the merge and reading dashboard_master are faked;
the real steps, runner, snapshots, checks, report and notification run.
"""
from pathlib import Path

import pandas as pd
import pytest

from app.models import MetricSnapshot, Notification, Workflow, WorkflowRun, WorkflowStep
from app.modules.census_warehouse import service as census_service
from app.modules.hmis_warehouse import service as hmis_service
from app.modules.merging import run as merge_run, survey
from app.modules.merging.run import MergeRequestError
from app.modules.web_warehouse import service as web_service
from app.modules.workflows import runner
from app.modules.workflows.etl import fetch, steps
from app.modules.workflows.etl.fetch import SourceOutcome

POP = "total_population_both_sexes_census"


def merged_frame():
    rows = []
    for year, period in (("2024-2025", "UpToSeptember"), ("2024-2025", "UpToDecember")):
        for uid, name, pop in ((101, "Patna", 5_000_000), (102, "Gaya", 4_000_000)):
            rows.append({"unique_id": uid, "district_name_census": name,
                         "state_name_census": "Bihar", POP: pop,
                         "report_year_hmis": year, "period_hmis": period})
    return pd.DataFrame(rows)


@pytest.fixture
def fake_services(monkeypatch):
    calls = {"fetch": [], "clean": [], "merge": [], "outcomes": {}, "has_rows": True,
             "merge_error": None}

    def fake_fetch(db, survey_id, source, progress):
        calls["fetch"].append(source.key)
        status = calls["outcomes"].get(source.key, "fetched")
        connector = {"census": "census", "hmis": "hmis"}.get(source.key)
        return SourceOutcome(key=source.key, status=status, connector=connector,
                             rows=100 if status == "fetched" else 0,
                             error="site down" if status == "failed" else None)

    def builder(name):
        def build(db, operations=None, survey_id=None, **kw):
            calls["clean"].append(name)
            return {}
        return build

    def fake_merge(db, request, progress=None):
        calls["merge"].append(request)
        if calls["merge_error"]:
            raise MergeRequestError(calls["merge_error"])
        return type("D", (), {"id": "merged1"})(), {}

    monkeypatch.setattr(fetch, "fetch_source", fake_fetch)
    for name, module in (("census", census_service), ("hmis", hmis_service), ("web", web_service)):
        monkeypatch.setattr(module, "build_clean", builder(f"{name}.clean"))
        monkeypatch.setattr(module, "build_master", builder(f"{name}.master"))
    monkeypatch.setattr(web_service, "list_tables", lambda db, sid: [])
    monkeypatch.setattr(merge_run, "run_merge", fake_merge)
    monkeypatch.setattr(survey, "load_dashboard", lambda db, sid=None: merged_frame())
    monkeypatch.setattr(steps, "dashboard_has_rows", lambda db, sid: calls["has_rows"])
    return calls


def _workflow(db, survey_id, census="once", hmis="recent_years", source_state=None):
    config = {"survey_id": survey_id, "sources": [
        {"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": census,
         "request": {"survey_id": survey_id, "type": "api",
                     "url": "https://censusindia.gov.in/nada/index.php/api/"}},
        {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": hmis,
         "request": {"survey_id": survey_id, "type": "api", "url": "https://hmis.mohfw.gov.in/"}}]}
    wf = Workflow(type="etl_refresh", partner_id=7, survey_id=survey_id, name=f"Survey {survey_id}",
                  config=config, schedule={"kind": "manual"}, source_state=source_state or {})
    db.add(wf); db.commit()
    return wf


def _run(db, wf):
    run = runner.start_run(db, wf.id, "manual", submit=False)
    runner.execute_run(run.id)
    db.expire_all()
    run = db.get(WorkflowRun, run.id)
    step_rows = (db.query(WorkflowStep).filter_by(run_id=run.id)
                 .order_by(WorkflowStep.position).all())
    return run, {s.name: s for s in step_rows}


def _notes(db, run):
    return [n for n in db.query(Notification).all() if (n.link or {}).get("run_id") == run.id]


def test_full_run_success(db, fake_services):
    wf = _workflow(db, 1401)
    run, by = _run(db, wf)
    assert run.status == "succeeded", {k: (s.status, s.error) for k, s in by.items()}
    assert list(by) == ["fetch_sources", "rebuild_layers", "merge", "compute_metrics", "check",
                        "report", "notify"]
    assert db.query(MetricSnapshot).filter_by(run_id=run.id).count() > 0
    assert run.report_path and Path(run.report_path).read_bytes().startswith(b"%PDF")
    assert run.summary["first_run"] is True
    notes = _notes(db, run)
    assert [n.kind for n in notes] == ["refresh_succeeded"] and notes[0].partner_id == 7
    assert sorted(fake_services["clean"]) == ["census.clean", "census.master", "hmis.clean",
                                              "hmis.master"]
    db.refresh(wf)
    assert wf.source_state["census"]["last_status"] == "fetched"
    assert wf.source_state["census"]["last_fetched_at"]


def test_failed_source_gives_partial_and_skips_its_rebuild(db, fake_services):
    wf = _workflow(db, 1402, source_state={
        "hmis": {"last_fetched_at": "2026-11-16T02:00:00+00:00", "last_status": "fetched"}})
    fake_services["outcomes"]["hmis"] = "failed"
    run, by = _run(db, wf)
    assert run.status == "partial"
    assert by["fetch_sources"].status == "partial"
    assert sorted(fake_services["clean"]) == ["census.clean", "census.master"]
    assert len(fake_services["merge"]) == 1
    failed = run.summary["sources"]["failed"]
    assert failed[0]["key"] == "hmis" and failed[0]["stale_since"].startswith("2026-11-16")
    db.refresh(wf)
    assert wf.source_state["hmis"] == {"last_fetched_at": "2026-11-16T02:00:00+00:00",
                                       "last_status": "failed"}
    assert [n.kind for n in _notes(db, run)] == ["refresh_partial"]


def test_merge_failure_fails_run_but_reports_and_notifies(db, fake_services):
    wf = _workflow(db, 1403)
    fake_services["merge_error"] = "This merge would give dashboard_master 1,500 columns"
    run, by = _run(db, wf)
    assert run.status == "failed"
    assert by["merge"].status == "failed" and "1,500 columns" in by["merge"].error
    assert by["compute_metrics"].status == "skipped" and by["check"].status == "skipped"
    assert by["report"].status == "succeeded" and by["notify"].status == "succeeded"
    assert Path(run.report_path).exists()
    notes = _notes(db, run)
    assert [n.kind for n in notes] == ["refresh_failed"] and "1,500 columns" in notes[0].body


def test_rebuild_failure_blocks_merge(db, fake_services, monkeypatch):
    def broken(db_, operations=None, survey_id=None, **kw):
        raise RuntimeError("clean blew up")

    monkeypatch.setattr(hmis_service, "build_clean", broken)
    wf = _workflow(db, 1404)
    run, by = _run(db, wf)
    assert by["rebuild_layers"].status == "partial"
    assert by["merge"].status == "failed" and "hmis" in by["merge"].error
    assert fake_services["merge"] == [] and run.status == "failed"


def test_nothing_new_skips_merge(db, fake_services):
    done = {"last_fetched_at": "2026-11-01T02:00:00+00:00", "last_status": "fetched"}
    wf = _workflow(db, 1405, census="once", hmis="once",
                   source_state={"census": dict(done), "hmis": dict(done)})
    run, by = _run(db, wf)
    assert fake_services["fetch"] == []
    assert by["merge"].status == "skipped" and fake_services["merge"] == []
    assert by["compute_metrics"].status == "succeeded"
    assert run.status == "succeeded"


def test_first_merge_runs_even_without_new_data(db, fake_services):
    done = {"last_fetched_at": "2026-11-01T02:00:00+00:00", "last_status": "fetched"}
    fake_services["has_rows"] = False
    wf = _workflow(db, 1406, census="once", hmis="once",
                   source_state={"census": dict(done), "hmis": dict(done)})
    run, by = _run(db, wf)
    assert by["merge"].status == "succeeded" and len(fake_services["merge"]) == 1


def test_once_source_skipped_on_second_run(db, fake_services):
    wf = _workflow(db, 1407)
    first, _ = _run(db, wf)
    assert fake_services["fetch"] == ["census", "hmis"]
    second, by = _run(db, wf)
    assert fake_services["fetch"] == ["census", "hmis", "hmis"]
    assert second.summary["first_run"] is False
    assert "census" in second.summary["sources"]["skipped"]


def test_report_step_asks_model_with_diff_and_headlines(db, fake_services, monkeypatch):
    seen = []

    def fake_summary(facts):
        seen.append(facts)
        return "The refresh added data."

    monkeypatch.setattr(steps, "model_summary", fake_summary)
    run, by = _run(db, _workflow(db, 1408))
    assert by["report"].status == "succeeded" and len(seen) == 1
    assert seen[0]["diff"]["first_run"] is True
    assert {h["metric_key"] for h in seen[0]["headlines"]} >= {"KPI-01"}
    assert by["report"].result["model_summary"] is True


def test_failed_run_report_does_not_ask_model(db, fake_services, monkeypatch):
    monkeypatch.setattr(steps, "model_summary", lambda facts: pytest.fail("model asked"))
    fake_services["merge_error"] = "refused"
    run, by = _run(db, _workflow(db, 1409))
    assert run.status == "failed" and by["report"].status == "succeeded"
