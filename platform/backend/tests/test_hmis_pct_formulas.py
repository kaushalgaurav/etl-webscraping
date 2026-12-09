"""HMIS percentages for India and states are total ÷ total, not an average of district
percentages (2026-12-08: home deliveries 6.14% averaged vs 5.37% true share)."""
import pandas as pd
import pytest

from app.constants import hmis_pct_formulas as pf
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr

# A big district and two small ones: the average of their percentages (6.67%) is far
# from the true share of home deliveries (1,100 of 12,000 = 9.17%).
DISTRICTS = [  # unique_id, district, state, home, inst, home by SBA
    (1001, "Big", "Bihar", 1000, 9000, 400),
    (1002, "Small", "Bihar", 50, 950, 20),
    (1003, "Tiny", "Bihar", 50, 950, 10),
]


def _frame(published_home=None):
    rows = []
    for (uid, name, state, home, inst, sba), pub in zip(DISTRICTS, published_home or [None] * len(DISTRICTS)):
        total = home + inst
        rows.append({"unique_id": uid, "district_name_hmis": name, "state_name_hmis": state,
                     "report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch",
                     "home_del_hmis": home, "inst_del_hmis": inst, "home_del_sba_hmis": sba,
                     "total_del_hmis": total,
                     "pct_home_del_hmis": round(100 * home / total, 2) if pub is None else pub,
                     "pct_inst_del_hmis": round(100 * inst / total, 2),
                     "pct_safe_del_hmis": round(100 * (inst + sba) / total, 2)})
    return pd.DataFrame(rows)


def test_every_formula_names_hmis_variables_once():
    assert len(pf.FORMULAS) == 40
    for variable, (parts, base) in pf.FORMULAS.items():
        assert variable.startswith("pct_") and parts and base not in parts


def test_verified_only_when_the_counts_give_hmis_own_percentage():
    assert pf.verified(_frame(), "pct_home_del_hmis")
    assert not pf.verified(_frame(published_home=[50.0, 50.0, 50.0]), "pct_home_del_hmis")
    assert not pf.verified(_frame().drop(columns=["total_del_hmis"]), "pct_home_del_hmis")
    assert not pf.verified(_frame(), "pct_hiv_pos_hmis")  # no formula: stays an average


def test_two_count_numerators_are_added_with_blanks_as_zero():
    df = pd.DataFrame({"inst_del_hmis": [10.0, None, None], "home_del_sba_hmis": [2.0, 3.0, None]})
    pf.add_numerators(df)
    assert df["__rpt_pct_safe_del_num_hmis"].tolist()[:2] == [12.0, 3.0]
    assert pd.isna(df["__rpt_pct_safe_del_num_hmis"].iloc[2])
    assert pf.formula("pct_safe_del_hmis") == ("__rpt_pct_safe_del_num_hmis", "total_del_hmis",
                                               ("inst_del_hmis", "home_del_sba_hmis"))


def _figures(df):
    return {f.id: f for f in figs.catalog(fr.prepare(df))}


def test_dashboard_figures_use_total_over_total_when_verified():
    found = _figures(_frame())
    for fid, numerator in (("pct_home_del_hmis", "home_del_hmis"), ("KPI-10", "inst_del_hmis"),
                           ("pct_safe_del_hmis", "__rpt_pct_safe_del_num_hmis")):
        spec = found[fid].spec
        assert (spec["aggregation"], spec["numerator"], spec["denominator"]) == \
            ("ratio_of_sums", numerator, "total_del_hmis"), fid


def test_a_percentage_the_counts_dont_reproduce_stays_an_average():
    found = _figures(_frame(published_home=[50.0, 50.0, 50.0]))
    assert found["pct_home_del_hmis"].spec["aggregation"] == "mean"


def test_fixed_cards_give_the_true_share_for_a_group_of_districts():
    from app.modules.kpi import indicators
    cards = {k["id"]: k for k in indicators.dashboard_snapshot(_frame())["kpis"]}
    assert cards["KPI-10"]["latest_snapshot"] == pytest.approx(100 * 10900 / 12000, abs=1e-3)  # 90.83, not 93.33


def test_nima_reads_the_true_share_and_a_single_district_keeps_hmis_figure(db, monkeypatch):
    from app.helpers import turn_cache
    from app.modules.agent.capabilities.etl import tools
    from app.modules.agent.scope import AgentScope
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _frame())
    scope = AgentScope(partner_id=3, user_id="u", survey_id=9401)
    with turn_cache.active():
        india = tools.aggregate(db, scope, {"column": "pct_home_del_hmis", "agg": "mean"})
        by_district = tools.aggregate(db, scope, {"column": "pct_home_del_hmis",
                                                  "group_by": "district"})
    assert india["overall"]["pct_home_del_hmis"]["value"] == pytest.approx(100 * 1100 / 12000, abs=1e-3)
    assert "home deliveries ÷ total reported deliveries" in india["based_on"]
    assert {g["name"]: round(g["value"], 2) for g in by_district["groups"]} == {"Big": 10.0, "Small": 5.0, "Tiny": 5.0}


def test_a_count_shared_by_several_rates_is_not_refused(db, monkeypatch):
    """Institutional deliveries is the numerator of two rates (÷ total deliveries, ÷ ANC
    registrations), so the model's own base for it can't be second-guessed."""
    from app.modules.agent.capabilities.etl import tools
    figures = {"a": figs.Figure(id="a", label="A", group="HMIS", unit="%", kind="rate",
                                direction="up", spec={"aggregation": "ratio_of_sums",
                                                      "numerator": "inst_del_hmis",
                                                      "denominator": "total_del_hmis"}),
               "b": figs.Figure(id="b", label="B", group="HMIS", unit="%", kind="rate",
                                direction="up", spec={"aggregation": "ratio_of_sums",
                                                      "numerator": "inst_del_hmis",
                                                      "denominator": "anc_reg_hmis"})}
    tools._refuse_if_ready_made("inst_del_hmis", "total_population_both_sexes_census", figures)
    with pytest.raises(tools.ToolError, match="ready-made"):
        tools._refuse_if_ready_made("inst_del_hmis", "x", {"a": figures["a"]})
