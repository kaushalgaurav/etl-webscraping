"""PDF builder and the ETL refresh report (Task 12)."""
import pandas as pd

from app.models import Workflow, WorkflowRun
from app.modules.workflows import snapshots
from app.modules.workflows.context import RunContext, StepResult
from app.modules.workflows.etl.config import EtlConfig
from app.modules.workflows.etl.report import build_sections, fmt, summary_text
from app.modules.workflows.registry import Step
from app.modules.workflows.report_pdf import ReportSection, ReportTable, build_pdf
from app.modules.workflows.snapshots import MetricRow


def test_build_pdf_returns_pdf_bytes():
    pdf = build_pdf("Refresh <report> & more", "Survey 7", [
        ReportSection("What's new", ["New data: 2025 & <b>"],
                      [ReportTable(["KPI", "Value"], [["A & B", "—"]])])])
    assert pdf.startswith(b"%PDF") and len(pdf) > 500


def test_fmt_indian_grouping_and_missing():
    assert fmt(1234567, "persons") == "12,34,567"
    assert fmt(123, "persons") == "123"
    assert fmt(-1234567.4, None) == "-12,34,567"
    assert fmt(None, "%") == "—"
    assert fmt(float("nan"), "%") == "—"
    assert fmt(94.04, "%") == "94.0%"
    assert fmt(1.26, "pp") == "1.3 pp"
    assert fmt(0.4567, "ratio") == "0.46"


def test_summary_text_first_run():
    assert summary_text({"first_run": True}).startswith("First refresh for this survey.")
    assert summary_text({}) .startswith("First refresh for this survey.")


def test_summary_text_mentions_failed_source_and_stale_date():
    diff = {"first_run": False, "new_periods": ["2025-2026 UpToSeptember"],
            "kpi_changes": [
                {"metric_name": "Institutional Deliveries", "previous": 100.0, "current": 106.2,
                 "change_pct": 6.2},
                {"metric_name": "B", "previous": 10.0, "current": 9.0, "change_pct": -10.0 / 1}],
            "sources": {"failed": [{"key": "hmis", "label": "HMIS", "error": "down",
                                    "stale_since": "2026-11-16T02:00:00+00:00"}]}}
    diff["kpi_changes"].sort(key=lambda c: abs(c["change_pct"]), reverse=True)
    text = summary_text(diff)
    assert "New data: 2025-2026 UpToSeptember." in text
    assert "1 KPI rose and 1 fell" in text
    assert "largest change was B (-10.0%)" in text
    assert "HMIS (since 16 Nov 2026)" in text


def test_summary_text_no_change():
    text = summary_text({"first_run": False, "new_periods": [], "kpi_changes": [],
                         "sources": {"failed": []}})
    assert "No KPI changed" in text


def _ctx(db, survey_id, status="succeeded"):
    cfg = EtlConfig(survey_id=survey_id, sources=[
        {"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": "once",
         "request": {"survey_id": survey_id, "type": "api",
                     "url": "https://censusindia.gov.in/nada/index.php/api/"}},
        {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
         "request": {"survey_id": survey_id, "type": "api", "url": "https://hmis.mohfw.gov.in/"}}])
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=survey_id, name="Bihar survey",
                  config=cfg.model_dump(), schedule={"kind": "manual"})
    db.add(wf); db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running")
    db.add(run); db.commit()
    steps = [(Step("merge", lambda c: None), StepResult(status, error="merge refused")
              if status == "failed" else StepResult("succeeded"))]
    return RunContext(db=db, workflow=wf, run=run, config=cfg, state={"sources": []},
                      previous_run=None, steps_so_far=steps, progress=lambda m: None)


def _texts(sections):
    out = []
    for s in sections:
        out += [s.title] + s.paragraphs
        for t in s.tables:
            out += t.headers + [cell for row in t.rows for cell in row]
    return " ".join(out)


def test_report_first_run_and_missing_values(db):
    ctx = _ctx(db, 1301)
    rows = [MetricRow("KPI-01", "Total Population", "india", None, "India", "all", 0,
                      9_000_000.0, "persons", "dashboard", {"available": True}),
            MetricRow("KPI-02", "Female Population Share", "india", None, "India", "all", 0,
                      None, "%", "dashboard", {"available": False})]
    snapshots.write_snapshots(db, ctx.run, rows)
    frame = snapshots.load_run_frame(db, ctx.run.id)
    diff = {"first_run": True, "new_periods": [], "latest_period": "all",
            "sources": {"fetched": ["census", "hmis"], "skipped": [], "failed": [],
                        "needs_review": []}, "kpi_changes": [], "findings": []}
    sections = build_sections(ctx, diff, frame)
    titles = [s.title for s in sections]
    assert titles == ["Survey", "What's new", "Summary", "Headline KPIs", "Biggest movers",
                      "Data issues", "Sources and timestamps"]
    text = _texts(sections)
    assert "first refresh" in text.lower()
    assert "90,00,000" in text
    assert "—" in text
    assert build_pdf("Dashboard refresh", "Bihar survey", sections).startswith(b"%PDF")


def test_failed_run_gets_short_report(db):
    ctx = _ctx(db, 1302, status="failed")
    diff = {"first_run": True, "new_periods": [], "latest_period": None,
            "sources": {"fetched": [], "skipped": [], "failed": [], "needs_review": []},
            "kpi_changes": [], "findings": []}
    sections = build_sections(ctx, diff, pd.DataFrame(columns=snapshots.FIELDS))
    assert [s.title for s in sections] == ["Survey", "What's new", "Data issues"]
    assert "merge refused" in _texts(sections)


def test_summary_text_failed_source_not_on_dashboard():
    diff = {"first_run": False, "new_periods": [], "kpi_changes": [],
            "sources": {"failed": [{"key": "csv", "label": "Rainfall CSV", "error": "429",
                                    "stale_since": None, "feeds_dashboard": False}]}}
    text = summary_text(diff)
    assert "Rainfall CSV" in text and "last good data" not in text
    assert "not part of the dashboard" in text
