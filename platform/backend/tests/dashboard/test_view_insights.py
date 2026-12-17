"""The opt-in `insights` section of dashboard.service.view()."""
import json

import pytest

from app.modules.dashboard import service
from app.modules.dashboard.scope import FilterError, Filters
from tests.dashboard import helpers as h


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


def _strip(out):
    out = json.loads(json.dumps(out))
    out["meta"].pop("generated_at")
    return out


def test_insights_opt_in_and_other_sections_identical(db, ctx):
    plain = _strip(service.view(db, 1, Filters(state="Bihar")))
    both = _strip(service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"]))
    assert "insights" not in plain
    assert {k: v for k, v in both.items() if k != "insights"} == plain
    assert set(both["insights"]) == {"overall", "focus", "indicators", "projections", "notes"}


def test_single_period_survey_has_no_time_sentences(db, ctx):
    ctx["ctx"] = h.state_only_context()
    ins = service.view(db, 1, Filters(), list(service.SECTIONS) + ["insights"])["insights"]
    types = {i["type"] for b in ins["indicators"] for i in b["insights"]} | {i["type"] for i in ins["overall"]}
    assert not types & {"change", "momentum", "projection", "turning_point"} and ins["projections"] == []


def _fake_estimates(monkeypatch, status="ready", with_estimate=True):
    from tests.dashboard.test_insights import _estimate
    found = {"KPI-10": _estimate()} if with_estimate else {}
    monkeypatch.setattr(service, "_estimates", lambda st, figures: (status, found))
    return found


def test_projection_comes_from_the_stored_estimate(db, ctx, monkeypatch):
    found = _fake_estimates(monkeypatch)
    ins = service.view(db, 1, Filters(state="Kerala"), list(service.SECTIONS) + ["insights"])["insights"]
    p = next(p for p in ins["projections"] if p["figure"] == "KPI-10")
    assert p["projected"][0]["label"] == "2020-2021" and p["sentence"] == found["KPI-10"].sentence
    assert ins["notes"] == []


def test_older_period_note_replaces_projections(db, ctx, monkeypatch):
    from app.modules.forecast import estimate
    _fake_estimates(monkeypatch, status="older_period", with_estimate=False)
    ins = service.view(db, 1, Filters(state="Kerala", period="2018-2019|MonthUpToMarch"),
                       list(service.SECTIONS) + ["insights"])["insights"]
    assert ins["projections"] == [] and estimate.OLDER_YEAR_NOTE in ins["notes"]


def test_outdated_data_note_is_also_in_the_insights(db, ctx, monkeypatch):
    from app.modules.forecast import display
    _fake_estimates(monkeypatch, status="outdated", with_estimate=False)
    monkeypatch.setattr(display, "outdated_note", lambda db, sid, scope: "No estimates: the latest data is for 2019-2020.")
    ins = service.view(db, 1, Filters(state="Kerala"), list(service.SECTIONS) + ["insights"])["insights"]
    assert ins["projections"] == [] and "No estimates: the latest data is for 2019-2020." in ins["notes"]


def test_unknown_section_still_refused(db, ctx):
    with pytest.raises(FilterError):
        service.view(db, 1, Filters(), ["nope"])
