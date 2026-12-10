"""A source card "% A Vs B" sent as its two counts (A and the base B) becomes a real % figure
(2026-12-09, survey 5487: "% Verified Healthcare Professionals Vs Council Data" held only the
council count, 170,902 for Kerala, and was answered as Kerala's rate)."""
import pandas as pd
import pytest

from app.modules.agent.capabilities.etl import query_tools
from app.modules.agent.query import checks
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from app.modules.dashboard_report import frame as fr
from tests.agent.query.helpers import context

SCOPE = AgentScope(partner_id=3, user_id="u", survey_id=9501)
TITLE = "% Verified Healthcare Professionals Vs Council Data (2021)"
GROUPS = {"web_hpr_verified": (TITLE, "Verified Healthcare Professionals"),
          "web_hpr_total": (TITLE, "HPR Total — % Verified Healthcare Professionals Vs Council Data (2021)")}
LABELS = {"web_hpr_verified": "Verified Healthcare Professionals",
          "web_hpr_total": "HPR Total — % Verified Healthcare Professionals Vs Council Data"}


def _states():
    rows = [("Bihar", 10, 69968.0, 118663.0), ("Kerala", 32, 49394.0, 170902.0), ("Manipur", 14, 5298.0, 0.0)]
    df = pd.DataFrame([{"state_id": i, "state_name": s, "year": "2026-2027", "web_hpr_verified": a,
                        "web_hpr_total": b, "survey_id": 9501} for s, i, a, b in rows])
    df[fr.STATE] = df["state_name"]
    return df


def _view(groups=GROUPS):
    return build_view(context(state_df=_states(), labels=LABELS), web_groups=groups)


def _share(view):
    return next(f for f in view.figures if f.label == TITLE)


def test_the_card_becomes_a_real_percentage_for_each_state():
    view = _view()
    share = _share(view)
    assert share.kind == "rate" and share.unit == "%" and share.table == "state_figures"
    sf = view.tables["state_figures"]
    values = sf[sf["figure"] == share.name].set_index("state")["value"]
    assert values["Kerala"] == pytest.approx(49394 / 170902 * 100)
    assert "Manipur" not in values.index           # no base: no %, never 0% or infinite


def test_india_is_total_over_total_and_states_without_a_base_are_named():
    share = _share(_view())
    india = (69968 + 49394) / (118663 + 170902) * 100
    assert f"{india:.1f}%" in share.definition and "2 states" in share.definition
    assert "Manipur" in share.caution and "0%" in share.caution


def test_the_base_is_named_as_the_base_not_a_percentage():
    view = _view()
    base = next(f for f in view.figures if f.column == "web_hpr_total")
    assert "base" in base.label.lower() and "Council Data" in base.label
    assert "percentage, but its values are counts" not in (base.caution or "")


def test_the_share_can_be_ranked_and_read():
    view = _view()
    share = _share(view)
    sql = f"SELECT state, value FROM state_figures WHERE figure = '{share.name}' ORDER BY value DESC"
    checks.check(view, sql)


def test_nothing_is_paired_without_a_vs_title():
    groups = {c: ("Health workforce", f) for c, (_, f) in GROUPS.items()}
    assert not any(f.label == TITLE for f in _view(groups).figures)
    assert not any(f.label == TITLE for f in _view(None).figures)


def test_states_without_a_base_come_with_their_count():
    assert "Manipur (5,298 Verified Healthcare Professionals)" in _share(_view()).caution


def test_states_without_a_base_come_with_india_for_comparison():
    india = (69968 + 49394) / (118663 + 170902) * 100
    assert f"India: {india:.1f}%" in _share(_view()).caution
