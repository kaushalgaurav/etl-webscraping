"""The ETL capability: read tools, proposals, approvals (Plan 2, Task 9)."""
import pandas as pd
import pytest
from sqlalchemy import inspect, text

from app.models import AgentAction, Dataset, Workflow, WorkflowRun
from app.modules.agent import actions
from app.modules.agent.capabilities.etl import CAPABILITY, sample, tools
from app.modules.agent.capability import ToolError
from app.modules.agent.scope import AgentScope
from app.modules.workflows import runner, snapshots
from app.modules.workflows.snapshots import MetricRow

CENSUS_URL = "https://censusindia.gov.in/nada/index.php/api/"
HMIS_URL = "https://hmis.mohfw.gov.in/"


def scope(survey_id, partner=3):
    return AgentScope(partner_id=partner, user_id="u1", survey_id=survey_id)


def make_workflow(db, survey_id, partner=3, with_csv=False):
    sources = [{"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": "once",
                "request": {"survey_id": survey_id, "type": "api", "url": CENSUS_URL}},
               {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
                "request": {"survey_id": survey_id, "type": "api", "url": HMIS_URL}}]
    if with_csv:
        sources.append({"kind": "fetch", "key": "csv", "label": "CSV", "refresh": "every_run",
                        "request": {"survey_id": survey_id, "type": "csv",
                                    "url": "https://data.example.org/x.csv"}})
    wf = Workflow(type="etl_refresh", partner_id=partner, survey_id=survey_id,
                  name=f"Survey {survey_id}", config={"survey_id": survey_id, "sources": sources},
                  schedule={"kind": "daily", "time": "02:00", "weekday": None},
                  source_state={"census": {"last_status": "fetched",
                                           "last_fetched_at": "2026-11-01T02:00:00+00:00"}})
    db.add(wf); db.commit()
    return wf


def tool(name):
    return next(t for t in CAPABILITY.tools if t.name == name)


@pytest.fixture
def fake_sample(monkeypatch):
    seen = []

    def fake(db, survey_id, source):
        seen.append(source)
        return {"rows": 3, "columns": ["district", "value"],
                "preview": [{"district": "Patna", "value": 1}], "warnings": []}

    monkeypatch.setattr(sample, "sample_fetch", fake)
    return seen


def test_capability_needs_a_survey():
    assert CAPABILITY.available(scope(1)) is True
    assert CAPABILITY.available(AgentScope(partner_id=3, user_id="u", survey_id=None)) is False


def test_get_refresh_setup_without_workflow_suggests_setup(db):
    with pytest.raises(ToolError, match="propose_setup_refresh"):
        tool("get_refresh_setup").handler(db, scope(1901), {})


def test_get_refresh_setup(db):
    make_workflow(db, 1902)
    setup = tool("get_refresh_setup").handler(db, scope(1902), {})
    assert [s["key"] for s in setup["sources"]] == ["census", "hmis"]
    assert setup["sources"][0]["last_status"] == "fetched"
    assert setup["schedule"]["kind"] == "daily" and setup["last_run"] is None


def test_other_partner_sees_no_workflow(db):
    make_workflow(db, 1903, partner=3)
    with pytest.raises(ToolError):
        tool("get_refresh_setup").handler(db, scope(1903, partner=4), {})


def test_query_history_scoped_to_survey(db):
    mine, other = make_workflow(db, 1904), make_workflow(db, 1905)
    for wf, value in ((mine, 1.0), (other, 2.0)):
        run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual",
                          status="succeeded")
        db.add(run); db.commit()
        snapshots.write_snapshots(db, run, [MetricRow("KPI-01", "Total Population", "india",
                                                      None, "India", "all", 0, value,
                                                      "persons", "dashboard")])
    rows = tool("query_history").handler(db, scope(1904), {"metric_key": "KPI-01",
                                                          "group_level": "india"})["rows"]
    assert [r["value"] for r in rows] == [1.0]
    runs = tool("list_runs").handler(db, scope(1904), {})["runs"]
    assert len(runs) == 1
    latest = tool("get_run").handler(db, scope(1904), {"run_id": "latest"})
    assert latest["status"] == "succeeded"
    other_run = db.query(WorkflowRun).filter_by(workflow_id=other.id).one()
    with pytest.raises(ToolError):
        tool("get_run").handler(db, scope(1904), {"run_id": other_run.id})


def test_propose_add_source_runs_sample_and_creates_action(db, fake_sample):
    wf = make_workflow(db, 1906)
    out = tool("propose_add_source").handler(db, scope(1906), {
        "request": {"type": "csv", "url": "https://data.example.org/new.csv", "survey_id": 99}})
    action = db.get(AgentAction, out["pending_action"]["id"])
    assert action.status == "pending" and action.action_type == "add_source"
    assert action.based_on == {"workflow_id": wf.id, "version": 1}
    assert action.payload["source"]["request"]["survey_id"] == 1906  # scope wins
    assert action.preview["rows"] == 3 and fake_sample[0].refresh == "once"


def test_failed_sample_creates_no_action(db, monkeypatch):
    make_workflow(db, 1907)

    def broken(db_, survey_id, source):
        raise RuntimeError("404 Not Found")

    monkeypatch.setattr(sample, "sample_fetch", broken)
    before = db.query(AgentAction).count()
    with pytest.raises(ToolError, match="404 Not Found"):
        tool("propose_add_source").handler(db, scope(1907), {
            "request": {"type": "csv", "url": "https://data.example.org/gone.csv"}})
    assert db.query(AgentAction).count() == before


def test_approve_add_source_bumps_version(db, fake_sample):
    wf = make_workflow(db, 1908)
    out = tool("propose_add_source").handler(db, scope(1908), {
        "request": {"type": "csv", "url": "https://data.example.org/new.csv"}})
    done = actions.approve(db, out["pending_action"]["id"], scope(1908))
    assert done.status == "approved", done.error
    db.refresh(wf)
    assert wf.version == 2 and len(wf.config["sources"]) == 3
    again = tool("propose_add_source").handler(db, scope(1908), {
        "request": {"type": "csv", "url": "https://data.example.org/third.csv"}})
    wf.version = 3; db.commit()  # someone changed the setup meanwhile
    with pytest.raises(actions.StaleAction, match="changed since this was proposed"):
        actions.approve(db, again["pending_action"]["id"], scope(1908))


def test_approve_remove_source_refused_when_unmergeable(db):
    wf = make_workflow(db, 1909)
    out = tool("propose_remove_source").handler(db, scope(1909), {"key": "hmis"})
    done = actions.approve(db, out["pending_action"]["id"], scope(1909))
    assert done.status == "failed" and "at least two sources" in done.error
    db.refresh(wf)
    assert wf.version == 1 and len(wf.config["sources"]) == 2
    wf2 = make_workflow(db, 1910, with_csv=True)
    ok = tool("propose_remove_source").handler(db, scope(1910), {"key": "csv"})
    assert actions.approve(db, ok["pending_action"]["id"], scope(1910)).status == "approved"
    db.refresh(wf2)
    assert [s["key"] for s in wf2.config["sources"]] == ["census", "hmis"]
    with pytest.raises(ToolError, match="No source"):
        tool("propose_remove_source").handler(db, scope(1910), {"key": "nope"})


def test_approve_schedule(db):
    wf = make_workflow(db, 1911)
    out = tool("propose_schedule").handler(db, scope(1911), {"kind": "weekly", "time": "03:30",
                                                             "weekday": 0})
    assert actions.approve(db, out["pending_action"]["id"], scope(1911)).status == "approved"
    db.refresh(wf)
    assert wf.schedule == {"kind": "weekly", "time": "03:30", "weekday": 0}
    with pytest.raises(ToolError):
        tool("propose_schedule").handler(db, scope(1911), {"kind": "hourly"})


def test_approve_run_now_while_running(db, monkeypatch):
    monkeypatch.setattr(runner._executor, "submit", lambda *a, **k: None)
    wf = make_workflow(db, 1912)
    out = tool("propose_run_now").handler(db, scope(1912), {})
    first = actions.approve(db, out["pending_action"]["id"], scope(1912))
    assert first.status == "approved" and first.result["run_id"]
    second = tool("propose_run_now").handler(db, scope(1912), {})
    refused = actions.approve(db, second["pending_action"]["id"], scope(1912))
    assert refused.status == "failed" and refused.error == "A refresh is already running."


def test_propose_setup_refresh_and_approve(db):
    from app.models import Job
    for job_type, request in (("fetch", {"survey_id": 1913, "type": "api", "url": CENSUS_URL}),
                              ("hmis_crawl", {"survey_id": 1913, "type": "api", "url": HMIS_URL})):
        db.add(Job(job_type=job_type, status="succeeded", result={"request": request}))
    db.commit()
    out = tool("propose_setup_refresh").handler(db, scope(1913), {})
    assert {s["key"] for s in out["pending_action"]["preview"]["sources"]} == {"census", "hmis"}
    done = actions.approve(db, out["pending_action"]["id"], scope(1913))
    assert done.status == "approved", done.error
    wf = db.query(Workflow).filter_by(survey_id=1913, partner_id=3).one()
    assert wf.source_state["census"]["last_status"] == "fetched"
    with pytest.raises(ToolError, match="already"):
        tool("propose_setup_refresh").handler(db, scope(1913), {})


def _history_with_websites(db, survey_id):
    from app.models import Job, WebTable
    for job_type, request in (("fetch", {"survey_id": survey_id, "type": "api", "url": CENSUS_URL}),
                              ("hmis_crawl", {"survey_id": survey_id, "type": "api", "url": HMIS_URL})):
        db.add(Job(job_type=job_type, status="succeeded", result={"request": request}))
    for page in ("https://raw.githubusercontent.com/x/NFHS-5.csv",
                 "https://esankhyiki.mospi.gov.in/macroindicators?product=nfhs"):
        db.add(WebTable(survey_id=survey_id, page_url=page, name=f"t{len(page)}",
                        source_locator={"kind": "table", "index": 0}))
    db.commit()


def test_propose_setup_refresh_leaves_out_named_sources(db):
    _history_with_websites(db, 1931)
    out = tool("propose_setup_refresh").handler(
        db, scope(1931), {"exclude": ["raw.githubusercontent.com", "esankhyiki.mospi.gov.in"]})
    pending = out["pending_action"]
    assert {s["key"] for s in pending["preview"]["sources"]} == {"census", "hmis"}
    assert "githubusercontent" not in pending["summary"] and "esankhyiki" not in pending["summary"]
    # A website table saved after the proposal must not sneak in on approval.
    from app.models import WebTable
    db.add(WebTable(survey_id=1931, page_url="https://state.bihar.gov.in/t.pdf", name="late",
                    source_locator={"kind": "table", "index": 0}))
    db.commit()
    done = actions.approve(db, pending["id"], scope(1931))
    assert done.status == "approved", done.error
    wf = db.query(Workflow).filter_by(survey_id=1931, partner_id=3).one()
    assert [s["key"] for s in wf.config["sources"]] == ["census", "hmis"]
    assert set(wf.source_state) == {"census", "hmis"}


def test_propose_setup_refresh_include_only(db):
    _history_with_websites(db, 1932)
    out = tool("propose_setup_refresh").handler(db, scope(1932), {"include": ["HMIS", "census"]})
    assert {s["key"] for s in out["pending_action"]["preview"]["sources"]} == {"census", "hmis"}


def test_propose_setup_refresh_unknown_name_lists_the_sources(db):
    _history_with_websites(db, 1933)
    with pytest.raises(ToolError, match="nfhs.gov.in.*census"):
        tool("propose_setup_refresh").handler(db, scope(1933), {"exclude": ["nfhs.gov.in"]})


def test_propose_setup_refresh_must_still_merge(db):
    _history_with_websites(db, 1934)
    with pytest.raises(ToolError, match="two sources"):
        tool("propose_setup_refresh").handler(db, scope(1934), {"include": ["hmis"]})
    assert db.query(AgentAction).filter_by(survey_id=1934).count() == 0


def test_context_block(db):
    make_workflow(db, 1914)
    block = CAPABILITY.context(db, scope(1914))
    assert "Survey 1914" in block and "Census 2011" in block and "cumulative" in block
    assert len(block.splitlines()) <= 15
    assert "no automatic refresh" in CAPABILITY.context(db, scope(1915))


def _counts(db):
    conn = db.connection()
    names = inspect(conn).get_table_names()
    return {t: conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
            for t in ("census_raw", "hmis_raw", "datasets", "web_raw") if t in names}


def test_sample_fetch_writes_nothing(db, monkeypatch):
    from app.modules.ingestion import service as ingestion_service
    from app.modules.ingestion.connectors.base import IngestResult
    from app.modules.ingestion.connectors import hmis_reports
    from app.modules.workflows.etl.config import FetchSource
    frame = pd.DataFrame({"district": ["Patna", "Gaya"], "value": [1, 2]})
    seen = {}

    def params(connector, config):
        seen["census"] = (connector, config)
        return IngestResult(dataframe=frame, connector=connector, source_ref="x")

    monkeypatch.setattr(ingestion_service, "ingest_with_params", params)
    monkeypatch.setattr(ingestion_service, "ingest_from_url",
                        lambda url, connector_override=None: IngestResult(frame, "csv_excel", url))
    monkeypatch.setattr(sample, "_first_hmis_folder", lambda path, report_type: [("a", "p1")])
    monkeypatch.setattr(sample, "check_public_url", lambda url: None)  # no DNS in tests
    chunk = hmis_reports.Chunk(label="a", path="p1", dataframe=frame, files=1)
    monkeypatch.setattr(hmis_reports, "iter_chunks",
                        lambda path, **kw: (seen.setdefault("hmis", kw), iter([chunk]))[1])
    before = _counts(db)
    census = sample.sample_fetch(db, 2001, FetchSource(
        key="c", label="c", refresh="once",
        request={"survey_id": 2001, "type": "api", "url": CENSUS_URL}))
    csv = sample.sample_fetch(db, 2001, FetchSource(
        key="x", label="x", refresh="every_run",
        request={"survey_id": 2001, "type": "csv", "url": "https://data.example.org/x.csv"}))
    hmis = sample.sample_fetch(db, 2001, FetchSource(
        key="h", label="h", refresh="recent_years",
        request={"survey_id": 2001, "type": "api", "url": HMIS_URL}))
    assert census["rows"] == csv["rows"] == hmis["rows"] == 2
    assert census["preview"][0] == {"district": "Patna", "value": 1}
    assert seen["census"][0] == "census_india" and seen["census"][1]["state"] == 10
    assert seen["hmis"]["max_files_per_chunk"] == 1 and seen["hmis"]["plan"] == [("a", "p1")]
    assert _counts(db) == before
    assert db.query(Dataset).filter_by(survey_id=2001).count() == 0


def _merged():
    rows = []
    for year, period in (("2024-2025", "UpToSeptember"), ("2024-2025", "UpToDecember")):
        for uid, name, state, pop, deliveries in ((101, "Patna", "Bihar", 500, 10),
                                                  (102, "Gaya", "Bihar", 400, 20),
                                                  (201, "Ranchi", "Jharkhand", 300, 5)):
            rows.append({"unique_id": uid, "district_name_census": name,
                         "state_name_census": state, "total_population_both_sexes_census": pop,
                         "report_year_hmis": year, "period_hmis": period,
                         "inst_del_hmis": deliveries * (2 if "Dec" in period else 1),
                         "_dataset_id": "d1", "survey_id": 2101})
    return pd.DataFrame(rows)


def test_aggregate_tool_latest_period_census_counted_once(db, monkeypatch):
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _merged())
    s = scope(2101)
    total = tool("aggregate").handler(db, s, {"column": "inst_del_hmis"})
    assert total["period"] == "2024-2025 UpToDecember"
    assert total["overall"]["inst_del_hmis"]["value"] == 70
    pop = tool("aggregate").handler(db, s, {"column": "total_population_both_sexes_census"})
    assert pop["overall"]["total_population_both_sexes_census"]["value"] == 1200
    by_state = tool("aggregate").handler(db, s, {"column": "inst_del_hmis",
                                                 "group_by": "state",
                                                 "period": "2024-2025 UpToSeptember"})
    assert by_state["groups_total"] == 2
    with pytest.raises(ToolError, match="find_indicator"):
        tool("aggregate").handler(db, s, {"column": "nope"})
    with pytest.raises(ToolError, match="Unknown period"):
        tool("aggregate").handler(db, s, {"column": "inst_del_hmis", "period": "1999 X"})


def test_index_run_writes_run_and_column_docs(db, monkeypatch):
    from app.modules.agent.capabilities.etl.indexing import index_run
    from app.modules.agent.rag.store import KeywordStore
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _merged())
    wf = make_workflow(db, 2102)
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="succeeded",
                      summary={"first_run": True})
    db.add(run); db.commit()
    index_run(db, run)
    index_run(db, run)  # columns are replaced, not stacked
    store = KeywordStore()
    runs = store.search(db, "runs", "refresh", partner_id=3, survey_id=2102)
    assert [h.doc.doc_key for h in runs] == [run.id] and "First refresh" in runs[0].doc.text
    cols = store.search(db, "columns", "institutional deliveries", partner_id=3, survey_id=2102,
                        k=50)
    keys = [h.doc.doc_key for h in cols]
    assert sorted(keys) == ["inst_del_hmis", "total_population_both_sexes_census"]
    assert keys[0] == "inst_del_hmis"
    assert store.search(db, "columns", "x", partner_id=4, survey_id=2102) == []
    found = tool("find_indicator").handler(db, scope(2102), {"text": "institutional deliveries"})
    assert found["matches"][0]["in_this_survey"] is True


def test_find_indicator_maps_catalogue_hit_to_survey_column(db, monkeypatch):
    """With the shared catalogue indexed, the HMIS indicator itself is the top
    hit, and it counts as present when the survey has its `<variable>_hmis` column."""
    from app.modules.agent.capabilities.etl.indexing import index_run
    from app.modules.agent.rag.indexer import index_catalogue
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _merged())
    index_catalogue(db)
    wf = make_workflow(db, 2103)
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="succeeded")
    db.add(run); db.commit()
    index_run(db, run)
    found = tool("find_indicator").handler(db, scope(2103), {"text": "institutional deliveries"})
    top = found["matches"][0]
    assert top["column"] == "inst_del_hmis" and top["in_this_survey"] is True


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/iam/",
                                 "http://127.0.0.1:8000/workflows", "http://10.0.0.5/x.csv",
                                 "file:///etc/passwd"])
def test_sample_refuses_private_and_non_http_addresses(db, monkeypatch, url):
    from app.modules.ingestion import service as ingestion_service
    from app.modules.workflows.etl.config import FetchSource
    monkeypatch.setattr(ingestion_service, "ingest_from_url",
                        lambda *a, **k: pytest.fail("fetched a private address"))
    source = FetchSource(key="x", label="x", refresh="once",
                         request={"survey_id": 2401, "type": "api", "url": url})
    with pytest.raises(ValueError, match="(?i)address|http"):
        sample.sample_fetch(db, 2401, source)


def test_propose_add_source_private_url_creates_no_action(db, monkeypatch):
    from app.modules.ingestion import service as ingestion_service
    monkeypatch.setattr(ingestion_service, "ingest_from_url",
                        lambda *a, **k: pytest.fail("fetched a private address"))
    make_workflow(db, 2402)
    before = db.query(AgentAction).count()
    with pytest.raises(ToolError):
        tool("propose_add_source").handler(db, scope(2402), {
            "request": {"type": "api", "url": "http://169.254.169.254/latest/meta-data/"}})
    assert db.query(AgentAction).count() == before


def test_web_source_sample_does_not_scan_inside_the_request(db, monkeypatch):
    from app.modules.scraping import scan as scan_module, service as scraping_service
    from app.modules.workflows.etl.config import WebSource
    monkeypatch.setattr(scraping_service, "create_scan",
                        lambda *a, **k: pytest.fail("scanned inside the chat request"))
    monkeypatch.setattr(scan_module, "run_scan", lambda *a, **k: pytest.fail("scanned"))
    source = WebSource(key="w", label="NFHS", page_url="https://example.org/nfhs",
                       tables=[{"locator": {"kind": "table", "index": 0}, "name": "nfhs5"}])
    monkeypatch.setattr(sample, "check_public_url", lambda url: None)  # no DNS in tests
    out = sample.sample_fetch(db, 2403, source)
    assert out["rows"] == 0 and out["preview"] == []
    assert "first refresh" in out["warnings"][0]


def test_remove_source_proposal_says_stored_data_is_kept(db):
    make_workflow(db, 2191, with_csv=True)
    out = tool("propose_remove_source").handler(db, scope(2191), {"key": "csv"})
    assert "kept" in out["note"] and "Nothing changes until the user approves" in out["note"]


def test_hmis_sample_reads_one_file_of_the_latest_year_without_walking_the_site(db, monkeypatch):
    """A whole-site walk before taking one file hung the chat (2026-11-27)."""
    from app.modules.ingestion.connectors import hmis_reports
    from app.modules.ingestion.connectors.hmis_reports import Entry
    from app.modules.workflows.etl.config import FetchSource
    report = "9~F.1. Performance of Key HMIS Indicators(upto District Level)"
    tree = {"Standard Reports": [f"Standard Reports/{report}", "Standard Reports/9~RCH"],
            f"Standard Reports/{report}": [f"Standard Reports/{report}/{y}"
                                           for y in ("2018-2019", "2019-2020", "2020-2021")],
            f"Standard Reports/{report}/2020-2021": [f"Standard Reports/{report}/2020-2021/{s}"
                                                     for s in ("A&N", "Bihar", "Goa")]}
    leaf = f"Standard Reports/{report}/2020-2021/A&N"
    listed = []

    def listing(path):
        listed.append(path)
        if path == leaf:
            return [Entry(name="ALL.xls", path=f"BASEDIR/{leaf}/ALL.xls", is_directory=False)]
        return [Entry(name=p.rsplit("/", 1)[-1], path=f"BASEDIR/{p}", is_directory=True)
                for p in tree.get(path, [])]

    seen = {}
    frame = pd.DataFrame({"district": ["Port Blair"], "value": [1]})
    monkeypatch.setattr(hmis_reports, "list_directory", listing)
    monkeypatch.setattr(hmis_reports, "iter_chunks", lambda path, **kw: (
        seen.update(kw), iter([hmis_reports.Chunk(label="a", path=leaf, dataframe=frame, files=1)]))[1])
    out = sample.sample_fetch(db, 2001, FetchSource(
        key="h", label="h", refresh="recent_years",
        request={"survey_id": 2001, "type": "api", "url": HMIS_URL, "report_type": report}))
    assert out["rows"] == 1
    assert seen["plan"] == [(" / ".join(leaf.split("/")[1:]), leaf)] and seen["max_files_per_chunk"] == 1
    # Root, the report type, the latest year, its first state: nothing else.
    assert listed == ["Standard Reports", f"Standard Reports/{report}",
                      f"Standard Reports/{report}/2020-2021", leaf]
