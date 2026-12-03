"""Indicator, overall and focus insights from fixed rules."""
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


def _cands_scope(db, flt: Filters):
    st = service._State(db, 1, flt)
    ctx, scope = st.ctx, st.scope
    cand_figs = service._candidate_figures(st.figures, st.meanings, st.cards + [st.indicator], flt.theme)
    sv = scope_values(ctx, scope.period, scope.state, service._with_bases(ctx, cand_figs, st.meanings),
                      service._level(scope))
    trends = service._sparks_and_trends(ctx, scope, cand_figs, sv)
    cands = service._candidates(st, cand_figs, sv, trends)
    return st, cands, scope, trends


def _blocks(db, flt: Filters):
    st, cands, scope, trends = _cands_scope(db, flt)
    prev = fr.previous_slice(st.ctx.slices, scope.period)
    prev_label = prev.label if prev else None
    latest = bool(st.ctx.slices) and scope.period.key == rules.distinct_slices(st.ctx, st.ctx.slices[-1])[-1].key
    return [b for c in cands
            if (b := insights.indicator_block(c, scope, trends.get(c.fid, []),
                                              latest=latest, previous_label=prev_label)) is not None]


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
