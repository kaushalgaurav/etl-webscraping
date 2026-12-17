"""Hand-made frames for the dynamic dashboard tests.

Six states, 2-3 districts each, except Bihar with six (state-level district maps
need five or more areas). Ids and names are real, from district_crosswalk.tsv;
every id is unique (check_unique_ids enforces it since 2026-12-08).
"""
import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context

FY, Q1 = "MonthUpToMarch", "MonthUpToJune"
YEARS = ("2018-2019", "2019-2020")
OVER_100 = 112.0  # Patna's institutional deliveries in 2019-2020, full year

# (state, ((unique_id, district, population, literate, aged 0-6), ...))
PLACES = (
    ("Bihar", ((1028, "Patna", 100.0, 60.0, 10.0), (1034, "Gaya", 50.0, 20.0, 10.0),
               (1027, "Nalanda", 80.0, 40.0, 12.0), (1014, "Muzaffarpur", 90.0, 45.0, 14.0),
               (1022, "Bhagalpur", 70.0, 35.0, 9.0), (1013, "Darbhanga", 60.0, 27.0, 11.0))),
    ("Kerala", ((327, "Thrissur", 40.0, 36.0, 4.0), (323, "Wayanad", 20.0, 17.0, 2.0),
                (324, "Kozhikode", 45.0, 40.0, 4.0))),
    ("Punjab", ((37, "Ludhiana", 55.0, 44.0, 6.0), (315, "Amritsar", 48.0, 35.0, 6.0),
                (314, "Patiala", 42.0, 33.0, 5.0))),
    ("Meghalaya", ((171, "West Garo Hills", 30.0, 18.0, 6.0), (175, "Ribhoi", 25.0, 17.0, 5.0),
                   (176, "East Khasi Hills", 35.0, 26.0, 6.0))),
    ("Goa", ((301, "North Goa", 22.0, 20.0, 2.0), (302, "South Goa", 18.0, 16.0, 2.0))),
    ("Uttarakhand", ((55, "Dehradun", 52.0, 41.0, 6.0), (52, "Chamoli", 21.0, 15.0, 3.0))),
)
STATES = [state for state, _ in PLACES]
N_DISTRICTS = sum(len(d) for _, d in PLACES)


SCALES = {"MonthUpToJune": 0.25, "MonthUpToSeptember": 0.5, "MonthUpToDecember": 0.75, "MonthUpToMarch": 1.0}


def merged_frame(years: tuple[str, ...] = YEARS, periods: dict | None = None) -> pd.DataFrame:
    """Census once per district (repeated on each HMIS row), HMIS for N years x 2 periods.

    `periods` ({year: (period, ...) or {period: scale}}) replaces the two default periods for those years;
    a period's count is its cumulative share (June .25 ... March 1) of the year's."""
    rows = []
    for s, (state, districts) in enumerate(PLACES):
        for d, (uid, name, pop, lit, young) in enumerate(districts):
            for y, year in enumerate(years):
                per = (periods or {}).get(year)
                for period, scale in ((list(per.items()) if isinstance(per, dict) else [(p, SCALES[p]) for p in per]) if per else ((FY, 1.0), (Q1, 0.25))):
                    inst = 60.0 + 3 * s + 4 * d + 5 * y
                    if uid == 1028 and year == years[-1] and period == FY:
                        inst = OVER_100
                    rows.append({
                        "unique_id": uid, "state_name_hmis": state, "district_name_hmis": name,
                        "report_year_hmis": year, "period_hmis": period, "year": year,
                        "total_population_both_sexes_census": pop,
                        "literate_population_both_sexes_census": lit,
                        "persons_aged_0_to_6_census": young,
                        "pct_inst_del_hmis": inst * (1 if period == FY else 0.9),
                        "pct_inst_del_prev_hmis": inst - 4.0,
                        "pct_anc4_hmis": 50.0 + 2 * s + 3 * d + 4 * y,
                        "deliveries_hmis": (100.0 + 10 * s + 5 * d + 20 * y) * scale,
                    })
    return pd.DataFrame(rows)


def state_frame() -> pd.DataFrame:
    """A dashboard_state-shaped frame: one Website rate per state, for 2019-2020."""
    frame = pd.DataFrame([{"state_name": state, "year": "2019-2020",
                           "web_pmjay_pct_verified": 60.0 + 5 * i} for i, state in enumerate(STATES)])
    frame[fr.STATE] = frame["state_name"].map(fr.canonical_state)
    return frame


def context(df: pd.DataFrame | None = None, state_df: pd.DataFrame | None = None) -> Context:
    df = fr.prepare(df if df is not None else merged_frame())
    state_df = state_df if state_df is not None else pd.DataFrame()
    return Context(survey_id=1, df=df, state_df=state_df, figures=figs.catalog(df, state_df),
                   slices=fr.slices(df), sources=fr.sources(df), dims=fr.dimensions(df),
                   filled=set(df.columns[df.notna().any()]))


def state_only_context(state_df: pd.DataFrame | None = None) -> Context:
    """A survey with only state-level sources: no district frame."""
    state_df = state_df if state_df is not None else state_frame()
    years = sorted(set(state_df["year"].dropna()))
    return Context(survey_id=1, df=None, state_df=state_df, figures=figs.catalog(None, state_df),
                   slices=[fr.Slice(y, y, y, None, {"year": y}) for y in years],
                   sources=[], dims={}, filled=set())
