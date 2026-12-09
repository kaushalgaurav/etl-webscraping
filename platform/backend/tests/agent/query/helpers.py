"""A small survey for the query view tests: 3 Bihar districts, Census + HMIS + Website +
a live feed's state figure.

Each district has HMIS rows for 2019-2020 (Apr–Jun and the full year, with the report's
own previous-year columns) and a Website row for 2026-2027; Census repeats on every row,
as in dashboard_master. Patna's institutional delivery % is 112 (a flagged value).
"""
import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context

DISTRICTS = [  # id, name, population, aged 0-6, literate, inst del, home del, ayushman cards
    (1028, "Patna", 5800, 800, 3500, 900, 100, 400),
    (1034, "Gaya", 4400, 900, 2100, 300, 200, 250),
    (1027, "Nalanda", 2900, 500, 1600, 250, 50, 150),
]
FULL, Q1 = "MonthUpToMarch", "MonthUpToJune"


def _census(pop, young, literate):
    return {"state_name_census": "Bihar", "total_population_both_sexes_census": pop,
            "persons_aged_0_to_6_census": young, "literate_population_both_sexes_census": literate}


def merged(extra_rows: list[dict] | None = None, inst_pct_patna: float = 112.0) -> pd.DataFrame:
    rows = []
    for uid, name, pop, young, lit, inst, home, cards in DISTRICTS:
        base = {"unique_id": uid, "district_name_census": name, **_census(pop, young, lit),
                "survey_id": 9501, "_dataset_id": "d"}
        for period, share in ((Q1, 0.25), (FULL, 1.0)):
            i, h = inst * share, home * share
            pct = inst_pct_patna if name == "Patna" else round(100 * i / (i + h), 2)
            rows.append({**base, "year": "2019-2020", "report_year_hmis": "2019-2020",
                         "period_hmis": period, "district_name_hmis": name, "state_name_hmis": "Bihar",
                         "inst_del_hmis": i, "home_del_hmis": h, "total_del_hmis": i + h,
                         "pct_inst_del_hmis": pct,
                         "pct_home_del_hmis": round(100 * h / (i + h), 2),
                         "inst_del_prev_hmis": i * 0.9, "home_del_prev_hmis": h * 1.1,
                         "total_del_prev_hmis": i * 0.9 + h * 1.1})
        rows.append({**base, "year": "2026-2027", "web_state_name": "Bihar", "web_district_name": name,
                     "web_cards_ayushman_cards": cards})
    rows += extra_rows or []
    return pd.DataFrame(rows)


def state_rows() -> pd.DataFrame:
    df = pd.DataFrame([{"state_id": 10, "state_name": "Bihar", "year": "2026-2027",
                        "web_abha_abha_created": 12345.0, "survey_id": 9501}])
    df[fr.STATE] = "Bihar"
    return df


def context(df: pd.DataFrame | None = None, state_df: pd.DataFrame | None = None,
            district_level: bool = True, labels: dict | None = None) -> Context:
    prepared = fr.prepare(df if df is not None else merged()) if district_level else None
    state_df = state_rows() if state_df is None else state_df
    labels = {"web_cards_ayushman_cards": "Ayushman Cards", "web_abha_abha_created": "ABHA Created",
              **(labels or {})}
    return Context(survey_id=9501, df=prepared, state_df=state_df,
                   figures=figs.catalog(prepared, state_df, labels), slices=[])
