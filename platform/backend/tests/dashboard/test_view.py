"""The whole dashboard for one set of filters (service.view), on hand-made frames."""
import json

import pytest

from app.llm import client as llm
from app.modules.dashboard import service
from app.modules.dashboard.scope import Filters
from app.modules.dashboard_report.summary import scope_values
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


def test_view_shape_and_json_safe(db, ctx):
    out = service.view(db, 1, Filters())
    json.dumps(out, allow_nan=False)
    assert set(out) >= {"survey_id", "filters", "scope", "period", "previous_period", "findings",
                        "cards", "sections", "ahead", "notes", "meta"}
    assert out["scope"]["type"] == "india" and out["filters"]["indicator"] == "KPI-10"
    assert set(out["sections"]) == {"act", "explore", "ahead"}
    assert out["sections"]["explore"][-1]["type"] == "table"
    for p in out["sections"]["explore"]:
        body = {"apexcharts": "option", "leaflet": "map", "table": "rows"}[p["renderer"]]
        assert body in p
        if body == "option":
            assert p["option"]["chart"]["height"] == p["height"]
    assert len(out["findings"]) <= 5
    for f in out["findings"]:
        assert f["panel"]["section"] == "finding"
    assert out["meta"]["charts"] == {"apexcharts": "3.54.1", "leaflet": "1.9.4"} and out["meta"]["prepared"] is False


def test_flagged_card_value_unchanged_but_flagged(db, ctx):
    out = service.view(db, 1, Filters(state="Bihar"), ["cards"])
    card = next(c for c in out["cards"] if c["id"] == "KPI-10")
    c = ctx["ctx"]
    period = next(s for s in c.slices if s.key == out["filters"]["period"])
    sv = scope_values(c, period, "Bihar", [c.by_id["KPI-10"]])
    assert card["value"] == sv.overall["KPI-10"]
    assert any(f["type"] == "over_100" for f in card["flags"])


def test_state_filter_switches_map_to_districts(db, ctx):
    out = service.view(db, 1, Filters(state="Bihar", indicator="pct_anc4_hmis"), ["explore"])
    maps = [p for p in out["sections"]["explore"] if p["type"] == "map"]
    assert maps and maps[0]["maps"] == ["in-10-districts"]
    assert out["meta"]["maps"] == ["in-10-districts"]


def test_state_only_survey_works(db, ctx):
    ctx["ctx"] = h.state_only_context()
    out = service.view(db, 1, Filters())
    json.dumps(out, allow_nan=False)
    assert out["filters"]["indicator"] == "web_pmjay_pct_verified"
    assert {p["type"] for p in out["sections"]["explore"]} >= {"ranking", "table"}


def test_no_model_call_during_view(db, ctx):
    llm.set_client(llm.FakeLlm([AssertionError("a model was called")]))
    try:
        out = service.view(db, 1, Filters())
        assert out["cards"]
    finally:
        llm.set_client(None)


def test_same_input_same_output(db, ctx):
    assert _strip(service.view(db, 1, Filters())) == _strip(service.view(db, 1, Filters()))


def test_meta_maps_lists_needed_maps(db, ctx):
    out = service.view(db, 1, Filters(indicator="pct_anc4_hmis"))
    needed = sorted({m for sec in out["sections"].values() for p in sec for m in p["maps"]})
    assert out["meta"]["maps"] == needed == ["in-states"]


def test_unknown_indicator_and_section_raise(db, ctx):
    from app.modules.dashboard.scope import FilterError
    with pytest.raises(FilterError):
        service.view(db, 1, Filters(indicator="nope"))
    with pytest.raises(FilterError):
        service.view(db, 1, Filters(), ["pies"])
