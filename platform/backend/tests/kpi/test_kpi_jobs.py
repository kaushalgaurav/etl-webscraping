"""Auto-generate and Ask with a prompt: gpt-oss through app/llm, run as background jobs."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply, LlmUnavailable
from app.main import app
from tests.kpi.test_added_dashboard import HOME, TOTAL, survey  # noqa: F401  (fixture)

client = TestClient(app)


def _wait(job_id: str) -> dict:
    for _ in range(150):
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.1)
    raise AssertionError(job)


def _spec(name, num, den, **extra):
    # gpt-oss may leave out empty fields; they default to null / [].
    return {"rank": 1, "name": name, "definition": "d", "formula": "f", "numerator": num,
            "denominator": den, "scale": 100, "unit": "%", "aggregation": "ratio_of_sums",
            "visualisation": "kpi_card", "filter_behaviour": "filter_responsive", **extra}


def test_generate_is_a_job_on_gpt_oss(survey):  # noqa: F811
    fake = FakeLlm([LlmReply(content=json.dumps({
        "dataset_understanding": "Deliveries by district.",
        "kpis": [_spec("Home share", HOME, TOTAL, required_columns=[HOME, TOTAL]),
                 _spec("Made up", "web_no_such_column", TOTAL)]}))])
    llm_client.set_client(fake)
    resp = client.post("/kpi/generate", json={"survey_id": survey, "max_kpis": 5})
    assert resp.status_code == 202 and resp.json()["status"] == "queued"
    job = _wait(resp.json()["job_id"])
    assert job["status"] == "succeeded", job
    result = job["result"]
    assert [k["name"] for k in result["kpis"]] == ["Home share"]
    assert result["kpis"][0]["value"] == pytest.approx(10.0)
    assert [k["name"] for k in result["rejected"]] == ["Made up"]
    assert result["unavailable"] == [] and result["request"]["max_kpis"] == 5
    assert "Return about 5 KPIs" in fake.calls[0][1]["content"]


def test_prompt_is_a_job_on_gpt_oss(survey):  # noqa: F811
    llm_client.set_client(FakeLlm([LlmReply(content=json.dumps({
        "narrative": "Patna leads.",
        "kpis": [{"name": "Top home deliveries", "description": "d",
                  "computation": {"type": "top_n", "column": HOME, "n": 2}}]}))]))
    resp = client.post("/kpi", json={"survey_id": survey, "prompt": "Which districts have most home deliveries?"})
    assert resp.status_code == 202
    job = _wait(resp.json()["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["narrative"] == "Patna leads." and job["result"]["kpis"][0]["name"] == "Top home deliveries"


def test_model_unavailable_fails_the_job(survey):  # noqa: F811
    llm_client.set_client(FakeLlm([LlmUnavailable("no key")]))
    job = _wait(client.post("/kpi/generate", json={"survey_id": survey}).json()["job_id"])
    assert job["status"] == "failed" and "assistant is unavailable" in job["error"]


def test_unmerged_survey_is_404_not_a_job():
    assert client.post("/kpi/generate", json={"survey_id": 987654}).status_code == 404
    assert client.post("/kpi", json={"survey_id": 987654, "prompt": "x"}).status_code == 404
