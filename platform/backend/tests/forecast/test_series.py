import pandas as pd
import pytest

from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import scope_values
from app.modules.forecast import breaks, series as series_mod
from tests.dashboard import helpers as h

SIX = ("2014-2015", "2015-2016", "2016-2017", "2017-2018", "2018-2019", "2019-2020")
FOUR = SIX[2:]
JUNE, SEP, DEC, MAR = "MonthUpToJune", "MonthUpToSeptember", "MonthUpToDecember", "MonthUpToMarch"
ALL4 = (JUNE, SEP, DEC, MAR)


def _fig(ctx, fid):
    return next(f for f in ctx.figures if f.id == fid)


def _count_figure(ctx):
    return _fig(ctx, "deliveries_hmis")


def _by_key(series):
    return {(s.figure_id, s.place_key): s for s in series}


def test_series_values_equal_scope_values():
    ctx = h.context(h.merged_frame(years=SIX))
    fig = _count_figure(ctx)
    series, _ = series_mod.build(ctx, [fig])
    s = next(x for x in series if x.place_key == "s:Bihar" and x.freq == "year")
    last = [sl for sl in ctx.slices if sl.year == SIX[-1] and sl.period == fr.FULL_YEAR][0]
    assert s.values[-1] == scope_values(ctx, last, None, [fig]).places[fig.id]["Bihar"]
    india = next(x for x in series if x.place_key == "india")
    assert india.values[-1] == scope_values(ctx, last, None, [fig]).overall[fig.id]
    d = next(x for x in series if x.place_key == "d:Bihar|Patna")
    sv = scope_values(ctx, last, None, [fig], level="district")
    assert d.values[-1] == sv.places[fig.id]["Patna, Bihar"]


def test_state_only_survey_has_no_district_series():
    ctx = h.state_only_context()
    series, refusals = series_mod.build(ctx, ctx.figures)
    assert not [x for x in series + refusals if x.place_key.startswith("d:")]


def test_four_years_refused_too_few():
    ctx = h.context(h.merged_frame(years=FOUR))
    series, refusals = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    assert not series
    assert refusals and {r.reason for r in refusals} == {"too_few"}


def test_flagged_point_dropped():
    df = h.merged_frame(years=SIX)
    # Every district's first-year % is 140: the India value is over 100 too, 5 points left.
    df.loc[(df["year"] == SIX[0]) & (df["period_hmis"] == fr.FULL_YEAR), "pct_anc4_hmis"] = 140.0
    ctx = h.context(df)
    series, _ = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    india = next(x for x in series if x.place_key == "india")
    assert len(india.values) == 5 and india.labels[0] == SIX[1]


def test_break_cuts_history():
    df = h.merged_frame(years=SIX)
    df.loc[df["year"].isin(SIX[3:]), "deliveries_hmis"] *= 10      # recording changes in 2017-2018
    ctx = h.context(df)
    series, refusals = series_mod.build(ctx, [_count_figure(ctx)])
    assert not series
    assert {r.reason for r in refusals} == {"break"}
    assert all(r.history for r in refusals)


def test_break_cut_leaves_enough_points():
    df = h.merged_frame(years=SIX + ("2020-2021",))
    df.loc[df["year"].isin(SIX[1:]) | (df["year"] == "2020-2021"), "deliveries_hmis"] *= 10
    ctx = h.context(df)
    series, refusals = series_mod.build(ctx, [_count_figure(ctx)])
    s = next(x for x in series if x.place_key == "india")
    assert s.labels[0] == SIX[1] and len(s.labels) == 6


def _quarterly_ctx(scales_by_year, years):
    return h.context(h.merged_frame(years=years, periods=scales_by_year))


def test_quarterly_differencing():
    # cumulative 10, 25, 45, 60 -> quarters 10, 15, 20, 15 (scaled to the frame's own counts)
    years = SIX
    cum = {JUNE: 10, SEP: 25, DEC: 45, MAR: 60}
    ctx = _quarterly_ctx({y: dict(cum) for y in years}, years)
    fig = _count_figure(ctx)
    series, _ = series_mod.build(ctx, [fig])
    s = next(x for x in series if x.place_key == "india" and x.freq == "quarter")
    assert s.labels[:4] == [f"{years[0]} Q1", f"{years[0]} Q2", f"{years[0]} Q3", f"{years[0]} Q4"]
    q = [v / s.values[0] for v in s.values[:4]]
    assert [round(x, 6) for x in q] == [1.0, 1.5, 2.0, 1.5]
    assert s.horizon == 8 and s.quarter_steps == [4, 4] and s.known == 0.0
    assert s.targets == series_mod.next_years(years[-1], 2)


def test_partial_year_targets_current(monkeypatch):
    from datetime import date
    monkeypatch.setattr(series_mod, "today", lambda: date(2019, 12, 1))   # inside the part-way year
    years = SIX
    periods = {y: ALL4 for y in years[:-1]}
    periods[years[-1]] = (JUNE, SEP)
    ctx = _quarterly_ctx(periods, years)
    series, _ = series_mod.build(ctx, [_count_figure(ctx)])
    s = next(x for x in series if x.place_key == "india" and x.freq == "quarter")
    assert s.targets[0] == years[-1] and s.targets[1] == series_mod.next_years(years[-1], 1)[0]
    assert s.labels[-1] == f"{years[-1]} Q2"
    assert s.known == pytest.approx(s.values[-1] + s.values[-2])
    assert s.quarter_steps == [2, 4] and s.horizon == 6


def test_partial_year_yearly_is_not_a_point(monkeypatch):
    from datetime import date
    monkeypatch.setattr(series_mod, "today", lambda: date(2019, 12, 1))   # inside the part-way year
    years = SIX
    df = h.merged_frame(years=years, periods={years[-1]: (JUNE, SEP)})
    ctx = h.context(df)
    series, _ = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    s = next(x for x in series if x.place_key == "india")
    assert s.freq == "year" and s.labels[-1] == years[-2]
    assert s.targets == [years[-1], series_mod.next_years(years[-1], 1)[0]]


def test_census_and_running_total_not_eligible():
    ctx = h.context(h.merged_frame(years=SIX))
    ids = {f.id for f in series_mod.eligible(ctx.figures)}
    assert "KPI-01" not in ids and "deliveries_hmis" in ids
    import dataclasses
    running = dataclasses.replace(_count_figure(ctx), period_type="running_total")
    assert series_mod.eligible([running]) == []


def test_next_years_formats():
    assert series_mod.next_years("2019-2020", 2) == ["2020-2021", "2021-2022"]
    assert series_mod.next_years("2019-20", 1) == ["2020-21"]
    assert series_mod.next_years("2020", 1) == ["2021"]


def test_place_key():
    assert series_mod.place_key() == "india"
    assert series_mod.place_key("Bihar") == "s:Bihar"
    assert series_mod.place_key("Bihar", "Patna") == "d:Bihar|Patna"


def test_break_years_judged_on_districts():
    by_place = {"india": {"2016": 100.0, "2017": 1000.0}}
    for i in range(12):
        by_place[f"d:S|D{i}"] = {"2016": 10.0, "2017": 100.0}
    assert breaks.break_years(by_place, "") == {"2017"}
    by_place = {"india": {"2016": 100.0, "2017": 1000.0}}
    for i in range(12):   # national jump but districts did not move: not a break
        by_place[f"d:S|D{i}"] = {"2016": 10.0, "2017": 10.5}
    assert breaks.break_years(by_place, "") == set()


def test_break_years_uses_india_when_few_districts():
    assert breaks.break_years({"india": {"2016": 10.0, "2017": 40.0}}, "") == {"2017"}
    assert breaks.break_years({"india": {"2016": 10.0, "2017": 30.0}}, "%") == set()
    assert breaks.break_years({"india": {"2016": 10.0, "2017": 40.0}}, "%") == {"2017"}


def test_gap_in_years_cuts_history():
    """Survey 5 on the real data had 2018-19, 2019-20 and then 2026-27: never forecast across a gap."""
    years = ("2012-2013", "2013-2014", "2014-2015", "2016-2017", "2017-2018", "2018-2019", "2019-2020", "2020-2021")
    ctx = h.context(h.merged_frame(years=years))
    series, _ = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    india = next(x for x in series if x.place_key == "india")
    assert india.labels == list(years[3:]) and india.targets == ["2021-2022", "2022-2023"]


def test_a_lone_year_after_a_long_gap_is_too_few():
    years = ("2018-2019", "2019-2020", "2026-2027")
    ctx = h.context(h.merged_frame(years=years))
    series, refusals = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    assert not series and {r.reason for r in refusals} <= {"too_few"}


def test_quarterly_place_that_stopped_reporting_is_not_forecast():
    years = SIX
    df = h.merged_frame(years=years, periods={y: ALL4 for y in years})
    # Patna reports nothing in the latest year: its quarters end a year early.
    df = df[~((df["unique_id"] == 1028) & (df["year"] == years[-1]))]
    ctx = h.context(df)
    series, refusals = series_mod.build(ctx, [_count_figure(ctx)])
    assert not [s for s in series if s.place_key == "d:Bihar|Patna"]
    assert [s for s in series if s.place_key == "d:Bihar|Gaya"]


def test_years_that_have_already_passed_are_refused_as_outdated(monkeypatch):
    from datetime import date
    ctx = h.context(h.merged_frame(years=SIX))                  # data ends 2019-2020
    monkeypatch.setattr(series_mod, "today", lambda: date(2026, 12, 15))
    series, refusals = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    assert not series and {r.reason for r in refusals} == {"outdated"}
    assert refusals[0].history[-1][0] == "2019-2020"


def test_the_upcoming_year_is_estimated(monkeypatch):
    from datetime import date
    ctx = h.context(h.merged_frame(years=SIX))
    for today in (date(2020, 4, 1), date(2021, 3, 31)):         # all of financial year 2020-21
        monkeypatch.setattr(series_mod, "today", lambda t=today: t)
        series, _ = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
        assert series and series[0].targets[0] == "2020-2021"
    monkeypatch.setattr(series_mod, "today", lambda: date(2021, 4, 1))   # 2020-21 is over
    series, refusals = series_mod.build(ctx, [_fig(ctx, "pct_anc4_hmis")])
    assert not series and {r.reason for r in refusals} == {"outdated"}


def test_each_year_kind_keeps_its_own_figures():
    """Review: one Website table with a calendar year newer than HMIS's April–March years made
    every HMIS series disappear, without a refusal."""
    df = h.merged_frame(years=SIX)
    ctx0 = h.context(df)
    base, _ = series_mod.build(ctx0, ctx0.figures)
    extra = df[(df["year"] == SIX[-1]) & (df["period_hmis"] == fr.FULL_YEAR)].copy()
    extra["year"] = "2020"
    for c in ["report_year_hmis", "period_hmis", "pct_inst_del_hmis", "pct_inst_del_prev_hmis",
              "pct_anc4_hmis", "deliveries_hmis"]:
        extra[c] = None
    extra["web_tbl_score"] = 5.0
    ctx = h.context(pd.concat([df, extra], ignore_index=True))
    built, _ = series_mod.build(ctx, ctx.figures)
    hmis = lambda ss: sorted((s.figure_id, s.place_key) for s in ss if s.figure_id.endswith("_hmis"))  # noqa: E731
    assert hmis(built) == hmis(base) and hmis(built)


def test_latest_year_with_only_its_full_year_is_estimated_yearly():
    """Review: earlier years with all four quarters and the newest with only its full year read as
    'too old to estimate'."""
    periods = {y: ALL4 for y in SIX[:-1]}
    periods[SIX[-1]] = (MAR,)
    ctx = _quarterly_ctx(periods, SIX)
    series, refusals = series_mod.build(ctx, [_count_figure(ctx)])
    india = next(s for s in series if s.place_key == "india")
    assert india.freq == "year" and india.labels[-1] == SIX[-1]
    assert india.targets == series_mod.next_years(SIX[-1], 2)
    assert not [r for r in refusals if r.reason == "outdated"]


def test_a_lower_cumulative_total_does_not_inflate_the_next_quarter():
    """Review: a revised-down Apr–Sep total made Apr–Dec minus it too big."""
    cum = {JUNE: 10, SEP: 8, DEC: 30, MAR: 40}
    ctx = _quarterly_ctx({y: dict(cum) for y in SIX}, SIX)
    series, _ = series_mod.build(ctx, [_count_figure(ctx)])
    s = next(x for x in series if x.place_key == "india" and x.freq == "quarter")
    first_year = dict(zip(s.labels, s.values))
    q1 = first_year[f"{SIX[0]} Q1"]
    assert f"{SIX[0]} Q2" not in first_year
    assert round(first_year[f"{SIX[0]} Q3"] / q1, 6) == 2.0 and round(first_year[f"{SIX[0]} Q4"] / q1, 6) == 1.0


def test_backtest_can_build_series_from_old_data(monkeypatch):
    from datetime import date
    monkeypatch.setattr(series_mod, "today", lambda: date(2026, 12, 15))
    ctx = h.context(h.merged_frame(years=SIX))
    assert series_mod.build(ctx, ctx.figures)[0] == []
    assert series_mod.build(ctx, ctx.figures, refuse_outdated=False)[0]


def test_backtest_aims_at_the_hidden_year_then_the_one_after():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("bt", Path(__file__).resolve().parents[2] / "scripts" / "forecast_backtest.py")
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    ctx = h.context(h.merged_frame(years=SIX))
    s = next(x for x in series_mod.build(ctx, ctx.figures)[0] if x.freq == "year")
    hidden = bt.hide_last_year(s)
    assert hidden.targets == [SIX[-1], series_mod.next_years(SIX[-1], 1)[0]] and hidden.labels[-1] == SIX[-2]
