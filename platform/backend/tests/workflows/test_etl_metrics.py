"""ETL KPIs per period and level (Task 10, ETL part).

Column names are the real ones after a merge: census columns end `_census`,
HMIS ones `_hmis` (`report_year_hmis`, `period_hmis`), Website ones start
`web_` beside the shared `year` column.
"""
import pandas as pd

from app.modules.workflows.etl.config import KpiSettings
from app.modules.workflows.etl.metrics import compute_metric_rows, period_slices

POP = "total_population_both_sexes_census"
SLICES = [("2023-2024", "UpToMarch"), ("2024-2025", "MonthUpToJune"), ("2024-2025", "UpToMarch")]
DISTRICTS = [(101, "Patna", "Bihar", 5_000_000), (102, "Gaya", "Bihar", 4_000_000)]


def frame(slices=SLICES):
    rows = []
    for year, period in slices:
        for uid, district, state, pop in DISTRICTS:
            rows.append({"unique_id": uid, "district_name_census": district,
                         "state_name_census": state, POP: pop,
                         "report_year_hmis": year, "period_hmis": period})
    return pd.DataFrame(rows)


def rows_for(rows, key, level):
    return [r for r in rows if r.metric_key == key and r.group_level == level]


def test_period_slices_ordered_and_never_combined():
    shuffled = frame(list(reversed(SLICES)))
    slices = period_slices(shuffled)
    assert [s[0] for s in slices] == ["2023-2024 UpToMarch", "2024-2025 MonthUpToJune",
                                      "2024-2025 UpToMarch"]
    assert all(len(s[2]) == 2 for s in slices)
    assert [s[1] for s in slices] == sorted(s[1] for s in slices)


def test_month_prefixed_period_names_sort_by_month():
    df = frame([("2008-2009", "MonthUpToDecember"), ("2008-2009", "UpToSeptember")])
    assert [s[0] for s in period_slices(df)] == ["2008-2009 UpToSeptember",
                                                "2008-2009 MonthUpToDecember"]


def test_no_period_columns_is_one_slice():
    df = frame().drop(columns=["report_year_hmis", "period_hmis"])
    assert [(s[0], s[1]) for s in period_slices(df)] == [("all", 0)]


def test_census_population_not_multiplied_by_periods():
    rows = compute_metric_rows(frame(), KpiSettings(district_periods=0))
    india = rows_for(rows, "KPI-01", "india")
    assert len(india) == 3
    assert all(r.value == 9_000_000 for r in india)
    state = rows_for(rows, "KPI-01", "state")
    assert all(r.value == 9_000_000 and r.group_key == "Bihar" for r in state)


def test_district_rows_only_for_latest_periods():
    rows = compute_metric_rows(frame(), KpiSettings(district_periods=1))
    district = rows_for(rows, "KPI-01", "district")
    assert {r.period for r in district} == {"2024-2025 UpToMarch"}
    assert {r.group_key: r.value for r in district} == {"101": 5_000_000, "102": 4_000_000}
    assert {r.group_label for r in district} == {"Patna", "Gaya"}


def test_unavailable_kpi_is_none_not_zero():
    rows = compute_metric_rows(frame(), KpiSettings(district_periods=0))
    female = rows_for(rows, "KPI-02", "india")[0]
    assert female.value is None and female.flags["available"] is False
    assert "total_population_females_census" in female.flags["reason"]


def test_web_indicator_per_year():
    df = pd.DataFrame([
        {"unique_id": 101, "district_name_census": "Patna", "state_name_census": "Bihar",
         "year": "2019-2020", "web_nfhs5_stunting": 31.5},
        {"unique_id": 102, "district_name_census": "Gaya", "state_name_census": "Bihar",
         "year": "2019-2020", "web_nfhs5_stunting": 40.0},
        {"unique_id": 101, "district_name_census": "Patna", "state_name_census": "Bihar",
         "year": "2015-2016", "web_nfhs5_stunting": 35.0},
    ])
    rows = [r for r in compute_metric_rows(df, KpiSettings(dashboard_cards=False))
            if r.source == "web"]
    by = {(r.period, r.group_key): r.value for r in rows}
    assert by == {("2019-2020", "101"): 31.5, ("2019-2020", "102"): 40.0,
                  ("2015-2016", "101"): 35.0}
    assert all(r.group_level == "district" for r in rows)
    order = {r.period: r.period_order for r in rows}
    assert order["2015-2016"] < order["2019-2020"]
