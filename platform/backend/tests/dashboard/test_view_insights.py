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


FOUR = ("2016-2017", "2017-2018", "2018-2019", "2019-2020")   # inst grows 5 pts a year in the frame


def test_projection_for_latest_period(db, ctx):
    ctx["ctx"] = h.context(h.merged_frame(years=FOUR))
    ins = service.view(db, 1, Filters(state="Kerala"), list(service.SECTIONS) + ["insights"])["insights"]
    p = next(p for p in ins["projections"] if p["figure"] == "KPI-10")
    assert p["projected"][0]["label"] == "2020-2021" and "At the current pace" in p["sentence"]


def test_no_projection_for_an_older_period(db, ctx):
    ctx["ctx"] = h.context(h.merged_frame(years=FOUR))
    ins = service.view(db, 1, Filters(state="Kerala", period="2018-2019|MonthUpToMarch"),
                       list(service.SECTIONS) + ["insights"])["insights"]
    assert ins["projections"] == []
    assert "Projections are shown for the latest full period only." in ins["notes"]


def test_unknown_section_still_refused(db, ctx):
    with pytest.raises(FilterError):
        service.view(db, 1, Filters(), ["nope"])
