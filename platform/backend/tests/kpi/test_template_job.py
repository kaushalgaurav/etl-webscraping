"""Job `kpi_template_match`: rules, then the assistant for what's left (names only, every
answer checked), stored in dash_template_matches; queued after each merge."""
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.main import app
from app.models import Job
from app.modules.dashboard import prepare
from app.modules.kpi import template_job, template_store
from app.modules.web_warehouse import service as web_service
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import merged

client = TestClient(app)
INST5 = "rmnch__percentage_of_institutional_births_nfhs_5_overall_state_and_district_lev"
TB = "communicable_diseases__tb_deaths_hmis_2019_20"
ABHA = "infrastructire__no_of_abha_ids_abdm_dashboard_reference_period_april_aug_2023"
ABHA_PCT = "infrastructire__percentage_of_population_having_abha_id_abdm_dashboard_reference_period_"
DISTRICTS = ["Patna", "Gaya", "Nalanda", "Muzaffarpur"]


def _table(db, s, name, header, values, year="2019-2020"):
    t = saved_table(db, s, ["District", header], [[d, str(v)] for d, v in zip(DISTRICTS, values)],
                    name=name, year=year)
    web_service.build_clean(db, survey_id=s, table=t.key)
    web_service.build_master(db, survey_id=s, table=t.key)
    return t


@pytest.fixture
def survey(db):
    s = new_survey()
    tables = [_table(db, s, "NFHS-5 factsheet", "Institutional births %", [80, 70, 75, 60]),
              _table(db, s, "TB report", "TB deaths", [12, 8, 5, 4], year="2023-2024"),
              _table(db, s, "ABDM", "ABHA cards created", [500, 300, 200, 100])]
    merged(db, s, [], tables)
    yield s
    llm_client.set_client(None)


def _pick(indicator_name: str, figure_label: str, reason="same thing"):
    """A FakeLlm reply that pairs the listed indicator and figure whose names contain these."""
    def reply(messages):
        text = "\n".join(m["content"] for m in messages)
        ind = re.search(rf"^I(\d+) \| [^\n]*{re.escape(indicator_name)}", text, re.M | re.I)
        fig = re.search(rf"^F(\d+) \| [^\n]*{re.escape(figure_label)}", text, re.M | re.I)
        matches = [{"indicator": int(ind.group(1)), "figure": int(fig.group(1)), "reason": reason}] if ind and fig else []
        matches.append({"indicator": 9999, "figure": 0, "reason": "out of range"})
        return LlmReply(content=json.dumps({"matches": matches}))
    return reply


def _active(db, s):
    return {r.indicator_id: r for r in template_store.load(db, s) if r.status == "active"}


def test_rules_then_assistant(db, survey):
    fake = FakeLlm([_pick("No of ABHA IDs", "ABHA cards created")] * 10)
    llm_client.set_client(fake)
    summary = template_job.run(db, survey)
    rows = _active(db, survey)
    assert rows[INST5].how == "rule"
    assert rows[TB].how == "rule"
    assert rows[TB].year_note == "Template asks for 2019-20; this value is for 2023-2024"
    assert rows[ABHA].how == "assistant" and rows[ABHA].evidence == "same thing"
    assert summary["rule"] >= 2 and summary["assistant"] == 1 and fake.calls


def test_assistant_answer_with_a_clashing_kind_is_dropped(db, survey):
    llm_client.set_client(FakeLlm([_pick("Percentage of Population having ABHA", "ABHA cards created")] * 10))
    template_job.run(db, survey)
    assert ABHA_PCT not in _active(db, survey)


def test_no_assistant_still_succeeds(db, survey):
    llm_client.set_client(None)
    summary = template_job.run(db, survey)
    assert summary["assistant"] == 0 and summary["rule"] >= 2


def test_person_rows_untouched(db, survey):
    template_store.choose(db, survey, INST5, "web:somewhere:else", "admin-1")
    llm_client.set_client(None)
    template_job.run(db, survey)
    assert _active(db, survey)[INST5].how == "person"


def test_unchanged_survey_asks_the_assistant_once(db, survey):
    fake = FakeLlm([_pick("No of ABHA IDs", "ABHA cards created")] * 10)
    llm_client.set_client(fake)
    template_job.run(db, survey)
    first = len(fake.calls)
    summary = template_job.run(db, survey, last_fingerprint=template_job.fingerprint_of(db, survey))
    assert len(fake.calls) == first and summary["ai_calls"] == 0
    assert _active(db, survey)[ABHA].how == "assistant"


def test_merge_queues_the_job_once(db, monkeypatch, survey):
    queued = []
    monkeypatch.setattr(template_job.jobs, "enqueue", lambda db, t, payload=None, **k: queued.append((t, payload)))
    template_job.enqueue(db, survey)
    assert queued == [("kpi_template_match", {"survey_id": survey})]
    db.add(Job(job_type="kpi_template_match", status="queued", survey_id=survey,
               result={"request": {"survey_id": survey}}))
    db.commit()
    template_job.enqueue(db, survey)
    assert len(queued) == 1


def test_enqueue_after_merge_calls_template_job(db, monkeypatch):
    called = []
    monkeypatch.setattr(template_job, "enqueue", lambda db, s: called.append(s))
    prepare.enqueue_after_merge(db, 424242)
    assert called == [424242]


def test_rerun_endpoint_is_202(db, survey):
    llm_client.set_client(None)
    resp = client.post("/kpi/template/match", json={"survey_id": survey})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    for _ in range(150):
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    assert job["status"] == "succeeded", job
    assert job["result"]["rule"] >= 2


def test_failed_assistant_call_is_asked_again_next_run(db, survey):
    llm_client.set_client(FakeLlm([RuntimeError("Bedrock key expired")]))
    first = template_job.run(db, survey)
    assert first["assistant"] == 0 and first["fingerprint"] is None
    fake = FakeLlm([_pick("No of ABHA IDs", "ABHA cards created")] * 10)
    llm_client.set_client(fake)
    template_job.run(db, survey)
    assert fake.calls and _active(db, survey)[ABHA].how == "assistant"
