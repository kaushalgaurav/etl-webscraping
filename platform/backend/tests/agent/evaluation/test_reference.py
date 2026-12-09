"""The test set's reference answers: plain pandas, the dashboard's rules, no query view."""
import pytest

from app.modules.agent.evaluation.reference import Reference
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from tests.agent.query.helpers import merged, state_rows

FULL = "MonthUpToMarch"


def _reference(df=None, sdf=None):
    prepared = fr.prepare(merged() if df is None else df)
    sdf = state_rows() if sdf is None else sdf
    return Reference(prepared, sdf, figs.catalog(prepared, sdf, {"web_abha_abha_created": "ABHA Created"}))


def test_reference_does_not_use_the_query_view():
    import app.modules.agent.evaluation.reference as module
    assert "agent.query" not in open(module.__file__, encoding="utf-8").read()


def test_census_counted_once():
    ref = _reference()  # each district has 2 HMIS rows and a Website row
    assert ref.total("total_population_both_sexes_census") == 5800 + 4400 + 2900
    assert ref.total("total_population_both_sexes_census", state="Bihar") == 13100


def test_true_share_not_average():
    from tests.test_hmis_pct_formulas import _frame
    ref = _reference(_frame())
    share = ref.total("pct_home_del_hmis", state="Bihar", year="2019-2020", period=FULL)
    assert share == pytest.approx(100 * 1100 / 12000)  # 9.17, not the 6.67 average


def test_literacy_rate_over_people_aged_7_and_above():
    ref = _reference()
    assert ref.total("KPI-03") == pytest.approx(100 * (3500 + 2100 + 1600) / (5000 + 3500 + 2400))


def test_hmis_one_period():
    ref = _reference()
    assert ref.total("inst_del_hmis", year="2019-2020", period=FULL) == 1450
    assert ref.total("inst_del_hmis", year="2019-2020", period="MonthUpToJune") == pytest.approx(362.5)


def test_ranking_leaves_flags_out():
    ranked = _reference().by_place("pct_inst_del_hmis", "district", year="2019-2020", period=FULL)
    assert "Patna" not in ranked and set(ranked) == {"Gaya", "Nalanda"}


def test_live_state_value_from_state_df():
    assert _reference().total("web_abha_abha_created", state="Bihar") == 12345


def test_change_uses_the_reports_previous_year_columns():
    a, b = _reference().change("inst_del_hmis", "Bihar", "2018-2019", "2019-2020", FULL)
    assert (a, b) == (pytest.approx(1450 * 0.9), 1450)


def test_share_count_and_filtered_values():
    ref = _reference()
    assert ref.share("total_population_both_sexes_census", "Bihar") == pytest.approx(100.0)
    assert ref.count_where("inst_del_hmis", ">", 260, "district", year="2019-2020", period=FULL) == 2
    # Districts with more than 260 institutional deliveries: Patna (900) and Gaya (300).
    assert ref.filtered_value("total_population_both_sexes_census", "inst_del_hmis", ">", 260,
                              year="2019-2020", period=FULL) == pytest.approx((5800 + 4400) / 2)


def test_rate_per_population_from_two_sources():
    ref = _reference()
    assert ref.per_population("web_cards_ayushman_cards", "Bihar", year="2026-2027", per=1000) == \
        pytest.approx(800 * 1000 / 13100)


def test_a_rate_pairs_its_parts_like_the_dashboard():
    """A district that leaves home deliveries blank is left out of both parts, as the
    dashboard does (pair_on="uid"): survey 101 shows 5.41%, not 5.37%."""
    import pandas as pd
    from tests.test_hmis_pct_formulas import _frame
    df = _frame()
    extra = df[df["district_name_hmis"] == "Small"].assign(unique_id=1029, district_name_hmis="Extra",
                                                           home_del_hmis=None)
    df = pd.concat([df, extra], ignore_index=True)  # reports 1,000 deliveries, home left blank
    share = _reference(df).total("pct_home_del_hmis", year="2019-2020", period=FULL)
    assert share == pytest.approx(100 * 1100 / 12000)


def test_unknown_figure_is_no_value():
    assert _reference().total("not_a_figure") is None


def test_districts_are_counted_by_id_not_by_name():
    """Two Aurangabads (Bihar, Maharashtra) are two districts (2026-12-08: 299 vs 304)."""
    import pandas as pd
    df = merged()
    gaya = df[df["unique_id"] == 1034]
    bihar = gaya.assign(unique_id=1033, district_name_census="Aurangabad", district_name_hmis="Aurangabad")
    maha = gaya.assign(unique_id=2719, district_name_census="Aurangabad", district_name_hmis="Aurangabad",
                       state_name_census="Maharashtra", state_name_hmis="Maharashtra")
    ref = _reference(pd.concat([df[df["unique_id"] != 1034], bihar, maha], ignore_index=True))
    assert ref.count_where("inst_del_hmis", ">", 0, "district", year="2019-2020", period=FULL) == 4
    ranked = ref.by_place("inst_del_hmis", "district", year="2019-2020", period=FULL)
    assert len(ranked) == 4 and "Aurangabad (Bihar)" in ranked and "Aurangabad (Maharashtra)" in ranked


def test_a_live_figure_per_population_uses_the_states_own_value():
    sdf = state_rows()
    sdf["web_cards_ayushman_cards"] = 999.0
    ref = _reference(sdf=sdf)
    assert ref.per_population("web_cards_ayushman_cards", "Bihar", year="2026-2027", per=1000) == \
        pytest.approx(999 * 1000 / 13100)   # the source's own state value, not the districts' 800
