"""scope_values(): per-place values for any scope and level."""
import pytest

from app.modules.dashboard_report.summary import ScopeValues, scope_values
from tests.dashboard import helpers as h
from tests.dashboard.helpers import FY, context, state_frame, state_only_context

SLICE = f"2019-2020|{FY}"
HEADLINE = "pct_inst_del_hmis"


def _fig(ctx, fid):
    return ctx.by_id[fid]


def _current(ctx):
    from app.modules.dashboard_report import frame as fr
    return fr.find_slice(ctx.slices, SLICE)


def test_india_scope_state_places():
    ctx = context()
    sv = scope_values(ctx, _current(ctx), None, [_fig(ctx, HEADLINE)])
    assert isinstance(sv, ScopeValues)
    assert sv.level == "state"
    assert set(sv.places[HEADLINE]) == set(h.STATES)
    assert sv.parent == {}
    assert sv.place_states == {}


def test_state_scope_district_places_and_parent():
    ctx = context()
    current = _current(ctx)
    india = scope_values(ctx, current, None, [_fig(ctx, HEADLINE)])
    sv = scope_values(ctx, current, "Bihar", [_fig(ctx, HEADLINE)])
    assert sv.level == "district"
    assert set(sv.places[HEADLINE]) == {"Patna", "Gaya", "Nalanda", "Muzaffarpur", "Bhagalpur", "Darbhanga"}
    assert sv.parent[HEADLINE] == pytest.approx(india.overall[HEADLINE])


def test_district_level_at_india():
    ctx = context()
    sv = scope_values(ctx, _current(ctx), None, [_fig(ctx, HEADLINE)], level="district")
    places = sv.places[HEADLINE]
    assert sv.level == "district"
    assert len(places) == h.N_DISTRICTS
    assert places["Patna, Bihar"] == pytest.approx(h.OVER_100)
    assert sv.place_states["Patna, Bihar"] == "Bihar"
    assert sv.place_states["Thrissur, Kerala"] == "Kerala"


def test_previous_from_prev_columns():
    ctx = context()
    sv = scope_values(ctx, _current(ctx), "Bihar", [_fig(ctx, HEADLINE)])
    assert sv.prev_mode[HEADLINE] == "columns"
    assert sv.previous_places[HEADLINE]["Patna"] == pytest.approx(h.OVER_100 - 4.0)
    assert sv.previous[HEADLINE] is not None
    assert sv.reporting[HEADLINE] == 6


def test_state_only_figure_from_dashboard_state():
    ctx = state_only_context(state_frame())
    current = ctx.slices[0]
    fig = _fig(ctx, "web_pmjay_pct_verified")
    sv = scope_values(ctx, current, None, [fig])
    assert fig.state_only
    assert len(sv.places["web_pmjay_pct_verified"]) == 6
    assert set(sv.places["web_pmjay_pct_verified"]) == set(h.STATES)
    # a state's own value; a rate has no India value
    assert sv.overall["web_pmjay_pct_verified"] is None
