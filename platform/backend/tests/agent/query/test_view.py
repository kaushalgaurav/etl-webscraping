"""Nima's view of a survey: four trap-free tables and a figure catalogue."""
import pandas as pd

from app.modules.agent.query import naming
from app.modules.agent.query.view import build_view
from tests.agent.query.helpers import context, merged


def _figure(view, column):
    return next(f for f in view.figures if f.column == column)


def test_census_once_per_district():
    view = build_view(context())
    places = view.tables["places"]
    assert len(places) == 3
    pop = _figure(view, "total_population_both_sexes_census").name
    assert places[pop].sum() == 5800 + 4400 + 2900
    assert set(places.columns) >= {"state", "district", "district_id"}


def test_hmis_keeps_periods_apart_with_labels():
    hmis = build_view(context()).tables["hmis"]
    fetched = hmis[~hmis["from_previous_columns"]]
    assert set(fetched["period"]) == {"Apr–Jun", "Full year (Apr–Mar)"}
    assert set(fetched["year"]) == {"2019-2020"}


def test_previous_year_rows_from_the_reports_own_columns():
    view = build_view(context())
    hmis = view.tables["hmis"]
    inst = _figure(view, "inst_del_hmis").name
    prev = hmis[hmis["from_previous_columns"] & (hmis["year"] == "2018-2019")
                & (hmis["period"] == "Full year (Apr–Mar)")]
    assert len(prev) == 3
    assert prev.set_index("district").loc["Patna", inst] == 900 * 0.9


def test_fetched_year_wins_over_previous_columns():
    real = [{"unique_id": 1028, "district_name_census": "Patna", "year": "2018-2019",
             "report_year_hmis": "2018-2019", "period_hmis": "MonthUpToMarch",
             "district_name_hmis": "Patna", "state_name_hmis": "Bihar", "inst_del_hmis": 777.0,
             "home_del_hmis": 1.0, "total_del_hmis": 778.0}]
    view = build_view(context(merged(real)))
    hmis = view.tables["hmis"]
    inst = _figure(view, "inst_del_hmis").name
    patna = hmis[(hmis["district"] == "Patna") & (hmis["year"] == "2018-2019")
                 & (hmis["period"] == "Full year (Apr–Mar)")]
    assert patna[inst].tolist() == [777.0] and not patna["from_previous_columns"].any()


def test_flags():
    view = build_view(context())
    figure = _figure(view, "pct_inst_del_hmis")
    assert figure.flag_column == f"{figure.name}_flag"
    hmis = view.tables["hmis"]
    flags = hmis[~hmis["from_previous_columns"]].set_index(["district", "period"])[figure.flag_column]
    assert flags.loc[("Patna", "Full year (Apr–Mar)")] == "over_100"
    assert pd.isna(flags.loc[("Gaya", "Full year (Apr–Mar)")])
    assert _figure(view, "inst_del_hmis").flag_column is None  # nothing flagged: no column


def test_combine_rules():
    view = build_view(context())
    name = {f.column: f.name for f in view.figures}
    home = _figure(view, "pct_home_del_hmis")
    assert home.combine == f"SUM({home.name}_num) / SUM({home.name}_den) * 100"  # paired parts
    literacy = next(f for f in view.figures if f.label == "Literacy Rate")
    assert literacy.table == "places" and literacy.combine == \
        f"SUM({literacy.name}_num) / SUM({literacy.name}_den) * 100"
    places = view.tables["places"].set_index("district")
    assert places.loc["Patna", f"{literacy.name}_den"] == 5000  # people aged 7 and above
    assert _figure(view, "inst_del_hmis").combine == "sum"
    assert _figure(view, "total_population_both_sexes_census").combine == \
        "sum over places (Census, once per district)"


def test_a_rate_without_a_formula_says_average_only():
    df = merged()
    df["pct_hiv_pos_hmis"] = 0.5
    view = build_view(context(df))
    assert _figure(view, "pct_hiv_pos_hmis").combine == "average of districts only (no true total)"


def test_census_rate_has_a_value_per_district():
    view = build_view(context())
    literacy = next(f for f in view.figures if f.label == "Literacy Rate")
    places = view.tables["places"].set_index("district")
    assert round(places.loc["Patna", literacy.name], 2) == round(100 * 3500 / 5000, 2)


def test_web_one_row_per_district_per_year():
    view = build_view(context())
    web = view.tables["web"]
    cards = _figure(view, "web_cards_ayushman_cards").name
    assert len(web) == 3 and set(web["year"]) == {"2026-2027"} and web[cards].sum() == 800


def test_state_figures_long_and_marked_live():
    view = build_view(context())
    sf = view.tables["state_figures"]
    abha = _figure(view, "web_abha_abha_created")
    assert sf.to_dict("records") == [{"state": "Bihar", "year": "2026-2027", "figure": abha.name,
                                      "kind": "count", "unit": "", "value": 12345.0}]
    assert abha.name in view.live_state_figures and abha.table == "state_figures"
    assert abha.combine == "source's own state values: state_figures"


def test_figures_table_lists_the_catalogue():
    view = build_view(context())
    table = view.tables["figures"]
    assert set(table.columns) == {"name", "table", "label", "unit", "kind", "combine", "source",
                                  "years", "definition", "caution"}
    assert len(table) == len(view.figures)


def test_hmis_periods_per_year():
    assert build_view(context()).hmis_periods["2019-2020"] == ["Apr–Jun", "Full year (Apr–Mar)"]


def test_names_are_readable_unique_and_stable():
    one, two = build_view(context()), build_view(context())
    assert [f.name for f in one.figures] == [f.name for f in two.figures]
    for table in ("places", "hmis", "web"):
        columns = list(one.tables[table].columns)
        assert len(columns) == len(set(columns))
    assert all(naming.is_safe(f.name) for f in one.figures)


def test_naming_rules():
    names = naming.column_names({"a": "% Home deliveries to Total Reported Deliveries",
                                 "b": "Number of Home deliveries", "c": "Number of home deliveries",
                                 "d": "Select", "e": "2nd dose given"})
    assert names["a"] == "pct_home_deliveries_to_total_reported_deliveries"
    assert names["b"] == "home_deliveries" and names["c"] == "home_deliveries_2"
    assert names["d"] == "select_value" and names["e"] == "n_2nd_dose_given"
    assert all(len(n) <= 60 for n in names.values())


def test_state_only_survey_view():
    view = build_view(context(district_level=False))
    assert set(view.tables) == {"state_figures", "figures"}


def test_place_codes_are_not_figures():
    df = merged()
    df["state_census"], df["district_census"] = 10, 28
    view = build_view(context(df))
    assert not [f for f in view.figures if f.column in ("state_census", "district_census")]
    assert "district_2" not in view.tables["places"].columns


def test_district_ids_stored_as_text():
    """Production's dashboard_master holds unique_id as text ("101.0"): int("101.0") crashed
    every chat in query mode (2026-12-09). "1028" and "1028.0" are one district."""
    df = merged()
    df["unique_id"] = [f"{int(u)}.0" if i % 2 else str(int(u)) for i, u in enumerate(df["unique_id"])]
    expected = build_view(context())
    view = build_view(context(df))
    places = view.tables["places"]
    assert len(places) == 3
    assert places["district_id"].dtype == "int64"
    assert sorted(places["district_id"]) == sorted(expected.tables["places"]["district_id"])
    pop = _figure(view, "total_population_both_sexes_census").name
    assert places[pop].sum() == 5800 + 4400 + 2900
    assert len(view.tables["hmis"]) == len(expected.tables["hmis"])
