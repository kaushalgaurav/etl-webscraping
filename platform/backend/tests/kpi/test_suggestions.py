"""Suggested KPIs: which figures may be divided, the checks, storage, add / remove.

The model is a FakeLlm; the survey is the dashboard tests' hand-made frame (Bihar and
five other states; Census once per district, HMIS deliveries per period).
"""
import json

import pytest

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.models import DashKpi
from app.modules.dashboard import context as dashboard_context
from app.modules.kpi import suggestions
from tests.dashboard import helpers as h

POP = "total_population_both_sexes_census"
LIT = "literate_population_both_sexes_census"
YOUNG = "persons_aged_0_to_6_census"
DEL = "deliveries_hmis"


def _p(num, den, scale=1000, name="Deliveries per 1,000 people", unit="per 1,000 people", **extra):
    return {"name": name, "definition": "How many deliveries per 1,000 people.", "numerator": num,
            "denominator": den, "scale": scale, "unit": unit, "direction": "up", "theme": "Maternal Health",
            "why": "Shows reach.", **extra}


def _reply(*proposals) -> LlmReply:
    return LlmReply(content=json.dumps({"suggestions": list(proposals)}))


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: box["ctx"])
    yield box
    llm_client.set_client(None)


@pytest.fixture
def survey(db):
    from tests.web_warehouse.helpers import new_survey
    s = new_survey()
    yield s
    db.query(DashKpi).filter(DashKpi.survey_id == s).delete()
    db.commit()


def test_candidates_are_single_counts(ctx):
    ids = {f.id for f in suggestions.candidates(ctx["ctx"])}
    assert {POP, LIT, YOUNG, DEL} <= ids
    assert not any(i.startswith("KPI-") for i in ids)          # named figures are not parts
    assert "pct_inst_del_hmis" not in ids                      # a rate is never a part


def test_which_pairs_may_be_divided(ctx):
    by_id = {f.id: f for f in suggestions.candidates(ctx["ctx"])}
    assert suggestions.allowed(by_id[DEL], by_id[POP])         # anything ÷ Census
    assert suggestions.allowed(by_id[LIT], by_id[POP])
    assert not suggestions.allowed(by_id[POP], by_id[DEL])     # Census ÷ HMIS
    assert not suggestions.allowed(by_id[DEL], by_id[DEL])


def test_run_keeps_checked_suggestions_and_says_why_others_went(db, ctx, survey):
    llm_client.set_client(FakeLlm([_reply(
        _p(DEL, POP),                                               # kept
        _p("no_such_figure", POP),                                  # unknown figure
        _p(POP, DEL, name="People per delivery"),                   # can't be divided
        _p(POP, DEL[::-1]),                                         # unknown figure
        _p(DEL, POP, name="Again"),                                 # same pair as the first
        _p(LIT, POP, scale=7, name="Odd scale"),                    # unusual scale
        _p(POP, YOUNG, scale=100, name="Too big a share", unit="%"),  # a share over 100%
        _p(LIT, POP, scale=100, name="Crude literacy", unit="%"),   # kept
    )]))
    out = suggestions.run(db, survey)
    assert [s["name"] for s in out["suggestions"]] == ["Deliveries per 1,000 people", "Crude literacy"]
    assert out["proposed"] == 8 and out["dropped"] == 6
    assert out["dropped_because"] == {"unknown figure": 2, "figures that can't be divided": 1,
                                      "already on the dashboard": 1, "unusual scale": 1,
                                      "a share over 100%": 1}
    first = out["suggestions"][0]
    assert first["formula"] == "Deliveries ÷ Total population both sexes × 1,000"
    assert first["scope_text"] == "All India · 2019-2020 · Full year (Apr–Mar)"
    assert first["value"] > 0 and first["value_text"] and first["status"] == "suggested"
    assert "no_such_figure" not in json.dumps(out)
    stored = db.query(DashKpi).filter(DashKpi.survey_id == survey).all()
    assert len(stored) == 2 and {r.numerator_key for r in stored} == {DEL, LIT}


def test_existing_ratios_are_not_suggested_again(db, ctx, survey):
    named = next(f for f in ctx["ctx"].figures if f.spec and f.spec.get("denominator"))
    num, den = named.spec["numerator"], named.spec["denominator"]
    taken = suggestions.existing_pairs(ctx["ctx"])
    assert frozenset((num, den)) in taken


def test_too_few_places_dropped(db, ctx, survey):
    df = h.merged_frame()
    df.loc[df["state_name_hmis"] != "Goa", DEL] = None                # Goa's two districts only
    ctx["ctx"] = h.context(df)
    llm_client.set_client(FakeLlm([_reply(_p(DEL, POP))]))
    out = suggestions.run(db, survey)
    assert out["suggestions"] == [] and out["dropped_because"] == {"too few places": 1}


def test_keeps_at_most_ten_never_pads(db, ctx, survey):
    parts = [f.id for f in suggestions.candidates(ctx["ctx"])]
    pairs = [(a, b) for a in parts for b in parts if a != b][:14]
    llm_client.set_client(FakeLlm([_reply(*[_p(a, b, scale=1, name=f"R{i}") for i, (a, b) in enumerate(pairs)])]))
    out = suggestions.run(db, survey)
    assert len(out["suggestions"]) <= suggestions.MAX_KEEP
    assert [s["name"] for s in out["suggestions"]] == sorted((s["name"] for s in out["suggestions"]),
                                                             key=lambda n: int(n[1:]))  # model's order


def test_bad_json_twice_fails_cleanly(db, ctx, survey):
    llm_client.set_client(FakeLlm([LlmReply(content="not json"), LlmReply(content="{}")]))
    with pytest.raises(ValueError):
        suggestions.run(db, survey)


def test_new_run_replaces_suggestions_keeps_added(db, ctx, survey):
    llm_client.set_client(FakeLlm([_reply(_p(DEL, POP), _p(LIT, POP, scale=100, name="Crude literacy", unit="%"))]))
    first = suggestions.run(db, survey)["suggestions"]
    suggestions.add(db, survey, first[0]["id"], "admin-1")
    llm_client.set_client(FakeLlm([_reply(_p(YOUNG, POP, scale=100, name="Young share", unit="%"))]))
    second = suggestions.run(db, survey)["suggestions"]
    assert [s["name"] for s in second] == ["Young share"]
    assert [s["name"] for s in suggestions.current(db, survey)] == ["Young share"]
    added = db.query(DashKpi).filter(DashKpi.survey_id == survey, DashKpi.status == "added").all()
    assert [r.name for r in added] == ["Deliveries per 1,000 people"] and added[0].added_by == "admin-1"


def test_add_only_a_stored_suggestion_once(db, ctx, survey, monkeypatch):
    llm_client.set_client(FakeLlm([_reply(_p(DEL, POP), _p(LIT, POP, scale=100, name="Crude literacy", unit="%"))]))
    rows = suggestions.run(db, survey)["suggestions"]
    with pytest.raises(suggestions.NotFound):
        suggestions.add(db, survey, "not-an-id")
    with pytest.raises(suggestions.NotFound):
        suggestions.add(db, survey + 1, rows[0]["id"])            # another survey's
    added = suggestions.add(db, survey, rows[0]["id"])
    assert added["status"] == "added" and added["figure_id"].startswith("kpi_")
    with pytest.raises(suggestions.Conflict, match="already added"):
        suggestions.add(db, survey, rows[0]["id"])
    monkeypatch.setattr(suggestions, "MAX_ADDED", 1)
    with pytest.raises(suggestions.Conflict, match="at most 1"):
        suggestions.add(db, survey, rows[1]["id"])
    suggestions.remove(db, survey, rows[0]["id"])
    with pytest.raises(suggestions.NotFound):
        suggestions.remove(db, survey, rows[0]["id"])
