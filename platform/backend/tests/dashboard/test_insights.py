"""Indicator, overall and focus insights from fixed rules."""
import re

import pytest

from app.llm.guard import unsupported_numbers
from app.modules.dashboard import insights, rules, service
from app.modules.dashboard.scope import Filters
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import scope_values
from tests.dashboard import helpers as h


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


def _state_cands(db, flt: Filters):
    st = service._State(db, 1, flt)
    ctx, scope = st.ctx, st.scope
    cand_figs = service._candidate_figures(st.figures, st.meanings, st.cards + [st.indicator], flt.theme)
    sv = scope_values(ctx, scope.period, scope.state, service._with_bases(ctx, cand_figs, st.meanings),
                      service._level(scope))
    trends = service._sparks_and_trends(ctx, scope, cand_figs, sv)
    cands = service._candidates(st, cand_figs, sv, trends)
    return st, cands, scope, trends


def _cands_scope(db, flt: Filters):
    _, cands, scope, _ = _state_cands(db, flt)
    return cands, scope


def _blocks(db, flt: Filters, estimates=None):
    st, cands, scope, trends = _state_cands(db, flt)
    prev = fr.previous_slice(st.ctx.slices, scope.period)
    prev_label = prev.label if prev else None
    return [b for c in cands
            if (b := insights.indicator_block(c, scope, trends.get(c.fid, []),
                                              estimates=estimates or {}, previous_label=prev_label)) is not None]


def test_level_first_and_at_most_three(db, ctx):
    blocks = _blocks(db, Filters(state="Bihar"))
    kpi10 = next(b for b in blocks if b["figure"] == "KPI-10")
    assert kpi10["insights"][0]["type"] == "level" and len(kpi10["insights"]) <= 3
    assert "Bihar" in kpi10["insights"][0]["sentence"] and "India" in kpi10["insights"][0]["sentence"]


def test_every_number_in_a_sentence_is_listed(db, ctx):
    for b in _blocks(db, Filters(state="Bihar")):
        for i in b["insights"]:
            for n in i["numbers"]:
                assert n["text"] in i["sentence"]
            assert unsupported_numbers(i["sentence"], [n["value"] for n in i["numbers"]]) == [], i["sentence"]


def test_flagged_place_never_named(db, ctx):     # Patna's 112% on KPI-10 / pct_inst_del_hmis
    for b in _blocks(db, Filters(state="Bihar")):
        if b["figure"] in ("KPI-10", "pct_inst_del_hmis"):
            assert all("Patna" not in i["sentence"] for i in b["insights"] if i["type"] != "data_warning")


def test_neutral_indicator_has_no_good_bad_words(db, ctx):
    b = next(b for b in _blocks(db, Filters(state="Bihar")) if b["figure"] == "deliveries_hmis")
    text = " ".join(i["sentence"] for i in b["insights"]).lower()
    assert not any(w in text for w in ("improved", "worse", "behind", "ahead", "above", "below"))


def test_change_mentions_previous_period(db, ctx):
    b = next(b for b in _blocks(db, Filters(state="Bihar")) if b["figure"] == "pct_anc4_hmis")
    assert any(i["type"] == "change" and "2018-2019" in i["sentence"] for i in b["insights"])


def test_unreadable_labels():
    assert not insights.readable("6abcd621571f4e0b9a") and not insights.readable("field_12")
    assert insights.readable("Maternal deaths per 1,000 deliveries")


def test_momentum_counts(db, ctx):
    o = insights.overall(*_cands_scope(db, Filters(state="Bihar")), "2018-2019", set())
    m = next(i for i in o if i["type"] == "momentum")
    assert "since 2018-2019" in m["sentence"] and re.search(r"Of \d+ indicators", m["sentence"])


def test_against_parent_only_below_india(db, ctx):
    assert not [i for i in insights.overall(*_cands_scope(db, Filters()), "2018-2019", set())
                if i["type"] == "against_parent"]
    o = insights.overall(*_cands_scope(db, Filters(state="Bihar")), "2018-2019", set())
    assert any(i["type"] == "against_parent" and "India" in i["sentence"] for i in o)


def test_focus_places_ordered_with_reasons(db, ctx):
    f = insights.focus(*_cands_scope(db, Filters()), "2018-2019")
    scores = [p["score"] for p in f["places"]]
    assert scores == sorted(scores, reverse=True) and len(scores) <= 5
    for p in f["places"]:
        assert p["place"] in p["sentence"] and (p["behind"] >= 2 or p["worse"] >= 2)


def test_district_scope_focus_is_about_the_district(db, ctx):
    f = insights.focus(*_cands_scope(db, Filters(state="Bihar", district="Gaya")), "2018-2019")
    assert f["places"] == [] and "Gaya" in f["district"]["sentence"]


def test_overall_at_most_six_and_numbers_listed(db, ctx):
    o = insights.overall(*_cands_scope(db, Filters()), "2018-2019", set())
    assert len(o) <= 6
    for i in o:
        for n in i["numbers"]:
            assert n["text"] in i["sentence"]
        assert unsupported_numbers(i["sentence"], [n["value"] for n in i["numbers"]]) == [], i["sentence"]



def test_flagged_own_value_is_a_warning_not_a_fact(db, ctx):   # Patna's 112% on KPI-10 / pct_inst_del_hmis
    blocks = _blocks(db, Filters(state="Bihar", district="Patna"))
    b = next(b for b in blocks if b["figure"] == "KPI-10")
    first = b["insights"][0]
    assert first["type"] == "data_warning"
    assert "above 100%" in first["sentence"] and "not compared or ranked" in first["sentence"]
    assert all(i["type"] not in ("level", "projection") for i in b["insights"])


def test_same_column_twice_gives_one_indicator(db, ctx):        # KPI-10 is built on pct_inst_del_hmis
    ins = service.view(db, 1, Filters(state="Bihar"), ["insights"])["insights"]
    figs = [b["figure"] for b in ins["indicators"]]
    assert "KPI-10" in figs and "pct_inst_del_hmis" not in figs
    together = [o["sentence"] for o in ins["overall"] if o["type"] == "moves_together"]
    assert len(together) == len(set(together))


def test_focus_worse_is_none_without_an_earlier_period(db, ctx):
    import dataclasses
    cands, scope = _cands_scope(db, Filters())
    sv = dataclasses.replace(cands[0].values, prev_mode={})
    cands = [dataclasses.replace(c, values=sv) for c in cands]
    places = insights.focus(cands, scope, None)["places"]
    assert places and all(p["worse"] is None for p in places)


def _estimate(fid="KPI-10", status="ok"):
    from app.modules.forecast.display import FigureEstimate
    from app.modules.forecast.estimate import Estimate, sentence
    hist = [("2018-2019", 60.0), ("2019-2020", 62.0)]
    ests = [Estimate("2020-2021", 1, 70.0, 66.0, 74.0, status), Estimate("2021-2022", 2, 72.0, 65.0, 79.0, status)]
    text, nums = sentence("Institutional delivery rate", "%", "up", hist, ests[0])
    return FigureEstimate(fid, "Institutional delivery rate", "%", status, hist, ests, text, nums)


def test_block_projection_uses_the_stored_sentence(db, ctx):
    fe = _estimate()
    b = next(b for b in _blocks(db, Filters(state="Bihar"), {"KPI-10": fe}) if b["figure"] == "KPI-10")
    assert b["projection"]["sentence"] == fe.sentence and b["projection"]["n"] == 2
    assert b["projection"]["projected"][0] == {"label": "2020-2021", "value": 70.0, "low": 66.0, "high": 74.0}
    assert "slope" not in b["projection"] and "r2" not in b["projection"]


def test_irregular_estimate_gives_no_projection(db, ctx):
    b = next(b for b in _blocks(db, Filters(state="Bihar"), {"KPI-10": _estimate(status="irregular")})
             if b["figure"] == "KPI-10")
    assert b["projection"] is None and all(i["type"] != "projection" for i in b["insights"])
