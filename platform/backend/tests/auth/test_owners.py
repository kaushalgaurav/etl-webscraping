"""Which survey (and person) owns an object (spec §7.4), looked up the way each router looks it up."""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.core.owners import KINDS, MISSING, Owner, lookup
from app.db.session import engine
from app.models import Job
from app.models.agent import AgentAction, AgentConversation
from app.models.dashboard import DashKpi
from app.models.dataset import Dataset
from app.models.kpi import KpiRequest
from app.models.scrape import ScrapeScan
from app.models.upload import UploadTable
from app.models.web_warehouse import WebTable
from app.models.workflow import Workflow, WorkflowRun
from app.modules.ai_data import store as ai_store
from app.modules.uploads import service as uploads

S = 636


@pytest.fixture
def objects(db) -> dict[str, str]:
    """One object of every kind, all in survey 636; returns kind → the key its router uses."""
    dataset = Dataset(name="d", stage="raw", connector="census", survey_id=S)
    job = Job(job_type="fetch", status="queued", survey_id=S)
    scan = ScrapeScan(url="https://example.org", status="done", options={}, blocked=[], survey_id=S)
    batch, files = uploads.create_batch(db, [{"name": "a.csv", "size": 10}], survey_id=S)
    web = WebTable(survey_id=S, name="t", page_url="https://example.org")
    workflow = Workflow(type="etl_refresh", name="w", survey_id=S)
    convo = AgentConversation(user_id="113", survey_id=S)
    action = AgentAction(user_id="113", survey_id=S, capability="etl", action_type="x", summary="s")
    kpi_added = DashKpi(survey_id=S, status="added", name="k", definition="d", numerator="n",
                        denominator="d", numerator_key="a", denominator_key="b",
                        numerator_label="A", denominator_label="B", scale=100, unit="%",
                        direction="up")
    db.add_all([dataset, job, scan, web, workflow, convo, action, kpi_added])
    db.flush()
    upload_table = UploadTable(survey_id=S, file_id=files[0].id, name="u", file_name="a.csv")
    run = WorkflowRun(workflow_id=workflow.id, workflow_version=1, trigger="manual")
    kpi = KpiRequest(dataset_id=dataset.id, prompt="p", survey_id=S)
    db.add_all([upload_table, run, kpi])
    db.commit()
    fetch_id = uuid.uuid4().hex
    with engine.begin() as conn:
        # ai_store.ensure_tables is Postgres SQL; the columns lookup reads are enough here.
        conn.execute(text(f"CREATE TABLE IF NOT EXISTS {ai_store.FETCHES} (id TEXT PRIMARY KEY, "
                          "survey_id BIGINT NOT NULL, prompt TEXT NOT NULL, created_at TIMESTAMP)"))
        conn.execute(text(f"INSERT INTO {ai_store.FETCHES} (id, survey_id, prompt, created_at) "
                          "VALUES (:i, :s, 'p', :t)"),
                     {"i": fetch_id, "s": S, "t": datetime.now(timezone.utc)})
    return {"job": job.id, "dataset": dataset.id, "scan": scan.key, "upload": batch.key,
            "web_table": web.key, "upload_table": upload_table.key, "workflow": workflow.id,
            "run": run.id, "ai_fetch": fetch_id, "kpi_request": kpi.id,
            "kpi_added": kpi_added.key, "conversation": convo.id, "action": action.id}


def test_lookup_each_kind(db, objects):
    assert set(objects) == set(KINDS)
    for kind, key in objects.items():
        owner = lookup(db, kind, key)
        assert owner.found and owner.survey == S, kind
    assert lookup(db, "conversation", objects["conversation"]).user == "113"
    assert lookup(db, "action", objects["action"]).user == "113"


def test_lookup_missing(db):
    for kind in KINDS:
        assert lookup(db, kind, "no-such-thing") == MISSING, kind
        assert lookup(db, kind, str(uuid.uuid4())) == MISSING, kind


def test_unknown_kind_raises(db):
    with pytest.raises(ValueError):
        lookup(db, "planet", "x")


def test_owner_without_survey(db):
    dataset = Dataset(name="old", stage="raw", connector="census")
    db.add(dataset)
    db.commit()
    assert lookup(db, "dataset", dataset.id) == Owner(found=True, survey=None)
