"""`PATCH /kpi/template/matches`: a person marks a match wrong (figure_id null), picks another
figure, or hands the indicator back to the automatic matching ("auto"). Corrections survive
re-runs, re-merges and table renames."""
import pytest
from fastapi.testclient import TestClient

from app.core import access
from app.core.config import settings
from app.llm import client as llm_client
from app.main import app
from app.modules.dashboard import context as dashboard_context
from app.modules.kpi import template_job
from tests.auth import notes
from tests.kpi.test_template_job import INST5, TB, _table
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import merged

client = TestClient(app)


@pytest.fixture
def survey(db):
    llm_client.set_client(None)
    s = new_survey()
    tables = [_table(db, s, "NFHS-5 factsheet", "Institutional births %", [80, 70, 75, 60]),
              _table(db, s, "TB report", "TB deaths", [12, 8, 5, 4], year="2023-2024")]
    merged(db, s, [], tables)
    template_job.run(db, s)
    return s, tables


def _row(s, indicator):
    out = client.get("/kpi/template", params={"survey_id": s}).json()
    return next(r for r in out["indicators"] if r["id"] == indicator)


def _patch(s, indicator, figure_id, **kw):
    return client.patch("/kpi/template/matches",
                        json={"survey_id": s, "indicator_id": indicator, "figure_id": figure_id}, **kw)


def test_wrong_match_survives_a_rerun(db, survey):
    s, _ = survey
    assert _row(s, INST5)["coverage"] == "matched"
    resp = _patch(s, INST5, None)
    assert resp.status_code == 200, resp.text
    assert resp.json()["coverage"] != "matched"
    template_job.run(db, s)
    assert _row(s, INST5)["coverage"] != "matched"


def test_pick_another_survives_rename_and_remerge(db, survey):
    s, tables = survey
    other = _row(s, TB)["match"]["figure_id"]
    resp = _patch(s, INST5, other)
    assert resp.status_code == 200, resp.text
    assert resp.json()["match"]["how"] == "person" and resp.json()["match"]["figure_id"] == other

    renamed = client.patch(f"/warehouse/web/tables/{tables[1].key}", json={"name": "Tuberculosis"})
    assert renamed.status_code == 200, renamed.text
    db.expire_all()
    merged(db, s, [], tables)
    dashboard_context.invalidate(s)
    template_job.run(db, s)
    row = _row(s, INST5)
    assert row["match"]["how"] == "person"
    assert row["match"]["figure_id"] == _row(s, TB)["match"]["figure_id"]


def test_auto_hands_back_to_the_rules(db, survey):
    s, _ = survey
    other = _row(s, TB)["match"]["figure_id"]
    _patch(s, INST5, other)
    resp = _patch(s, INST5, "auto")
    assert resp.status_code == 200, resp.text
    template_job.run(db, s)
    assert _row(s, INST5)["match"]["how"] == "rule"


def test_unknown_indicator_or_figure_is_404(survey):
    s, _ = survey
    assert _patch(s, "no_such_indicator", "auto").status_code == 404
    assert _patch(s, INST5, "no_such_figure").status_code == 404


def test_nothing_to_mark_wrong_is_409(survey):
    s, _ = survey
    resp = _patch(s, "ncds__potential_change_in_life_expectancy_due_to_air_pollution_indian_standard", None)
    assert resp.status_code == 409, resp.text


def test_view_only_note_cannot_correct(monkeypatch, survey):
    s, _ = survey
    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", notes.KEYS_SETTING)
    access.reset_counters()
    resp = _patch(s, INST5, None, headers=notes.bearer(survey=s, access="view"))
    assert resp.status_code == 403 and resp.json()["code"] == "edit_required"
