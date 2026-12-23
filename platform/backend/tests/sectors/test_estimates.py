"""Estimates: the contest per figure across places from several start years (spec §5.6)."""
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.modules.forecast import runner
from app.modules.sectors import arrows, estimates, figures, reading, unusual

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
TODAY = date(2026, 12, 22)


@pytest.fixture(scope="module")
def sample():
    tables = reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes())
    out = figures.assemble([figures.SourceFile("ihme_data.xlsx", 0, tables)])
    found = unusual.find(out.values)
    values = out.values.assign(unusual=unusual.flags(out.values, found))
    sums = arrows.find_sums(out.figures, out.values)
    result = estimates.run(out.figures, values, sums.totals, today=TODAY)
    return out, sums, result


def _key(out, name):
    return next(k for k, f in out.figures.items() if f["name"].startswith(name + " ·"))


def test_every_figure_records_its_winner_and_typical_miss(sample):
    out, _sums, result = sample
    assert set(result.figures) == set(out.figures)
    for info in result.figures.values():
        assert info["winner"] in estimates.METHODS
        assert info["misses"]["line"] is not None and info["misses"]["fading"] is not None
        assert info["points"] >= 10
    assert any("chronos" in n for n in result.notes)       # no forecast environment in tests


def test_bihar_gets_2024_to_2028_inside_their_ranges(sample):
    out, _sums, result = sample
    hem = _key(out, "Maternal hemorrhage")
    rows = result.rows[(result.rows["figure_key"] == hem) & (result.rows["place"] == "Bihar")]
    assert list(rows["period"]) == ["2024", "2025", "2026", "2027", "2028"]
    assert (rows["low"] <= rows["value"]).all() and (rows["value"] <= rows["high"]).all()
    assert (rows["low"] >= 0).all() and (rows["high"] <= 1).all()
    widths = (rows["high"] - rows["low"]) / rows["value"]
    assert (np.diff(widths.to_numpy()) >= -1e-9).all()


def test_a_total_is_the_sum_of_its_parts_estimates(sample):
    out, sums, result = sample
    total = _key(out, "Maternal disorders")
    r = result.rows.set_index(["figure_key", "place", "period"])
    parts = sum(r.loc[(p, "Bihar", "2028"), "value"] for p in sums.totals[total])
    assert r.loc[(total, "Bihar", "2028"), "value"] == pytest.approx(parts)
    assert r.loc[(total, "Bihar", "2028"), "method"] == "sum of parts"
    low = sum(r.loc[(p, "Bihar", "2028"), "low"] for p in sums.totals[total])
    assert r.loc[(total, "Bihar", "2028"), "low"] == pytest.approx(low)


def test_ranges_hold_a_left_out_start_year_about_eight_in_ten(sample):
    _out, _sums, result = sample
    held = estimates.leave_one_start_year_out(result)
    assert 0.70 <= held <= 0.95


def test_unusual_years_are_never_learned_from(sample):
    _out, _sums, result = sample
    assert not result.points["year"].isin([2020, 2021]).any()


# --- small made-up sectors ------------------------------------------------------------------

def _sector(series: dict[str, dict[int, float]], unit="count"):
    rows = [{"figure_key": "f", "place": p, "period": str(y), "start_year": y, "value": v, "unusual": False}
            for p, ys in series.items() for y, v in ys.items()]
    figs = {"f": {"key": "f", "name": "F", "measure": "F", "column": "F", "table": "t", "unit": unit,
                  "categories": {}, "period_kind": "calendar", "snapshot": False}}
    return figs, pd.DataFrame(rows)


def _places(n, years, fn):
    return {f"P{i}": {y: fn(i, y) for y in years} for i in range(n)}


def test_too_few_years_and_too_old_data_say_why():
    figs, vals = _sector(_places(12, range(2018, 2024), lambda i, y: 10.0 + i))
    assert estimates.run(figs, vals, {}, today=TODAY).figures["f"]["reason"] == "too few years"
    figs, vals = _sector(_places(12, range(2008, 2020), lambda i, y: 10.0 + i))
    assert estimates.run(figs, vals, {}, today=TODAY).figures["f"]["reason"] == \
        "latest data is for 2019, too old to estimate from"


def test_a_short_series_gets_fewer_steps():
    series = _places(12, range(2010, 2024), lambda i, y: 100 * 0.97 ** (y - 2010) + i)
    series["Short"] = {y: 50.0 * 0.97 ** (y - 2016) for y in range(2016, 2024)}    # 8 known years
    figs, vals = _sector(series)
    rows = estimates.run(figs, vals, {}, today=TODAY).rows
    assert len(rows[rows["place"] == "Short"]) == 3 and len(rows[rows["place"] == "P0"]) == 5


def test_a_tie_goes_to_the_simpler_method():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: 10.0 + i))
    assert estimates.run(figs, vals, {}, today=TODAY).figures["f"]["winner"] == "line"


def test_a_level_figure_stays_level():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: 10.0 + i))
    rows = estimates.run(figs, vals, {}, today=TODAY).rows
    assert np.allclose(rows["value"], 10.0 + rows["place"].str[1:].astype(int))


def test_repeating_the_latest_value_is_not_a_method(sample):
    _out, _sums, result = sample
    assert "last" not in estimates.METHODS and "last" not in result.points
    assert "last" not in set(result.rows["method"])


def test_the_trend_reads_every_known_year():
    years = np.arange(2010, 2024)
    y = 100 * 0.95 ** (years - 2010.0)
    base = estimates._trends(y, years, 2023, np.array([2024]))["line"][0]
    for k in range(len(years)):
        changed = y.copy()
        changed[k] *= 1.2
        assert estimates._trends(changed, years, 2023, np.array([2024]))["line"][0] != pytest.approx(base, rel=1e-6), years[k]


def test_a_steady_trend_is_won_by_the_straight_line():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: (20 + i) * 0.93 ** (y - 2010)))
    info = estimates.run(figs, vals, {}, today=TODAY).figures["f"]
    assert info["winner"] == "line" and info["misses"]["line"] < 0.01


def test_a_trend_starts_from_the_latest_value_and_counts_recent_years_more():
    years = np.arange(2010, 2024)
    y = np.where(years <= 2018, 100 * 0.9 ** (years - 2010.0), 100 * 0.9 ** 8 * 0.98 ** (years - 2018.0))
    out = estimates._trends(y, years, 2023, np.arange(2024, 2029))
    pace = out["line"][0] / y[-1] - 1
    whole = np.exp(np.polyfit(years, np.log(y), 1)[0]) - 1          # every year counted the same
    assert whole < pace < -0.02                                      # nearer the recent 2% than the whole history is
    assert np.allclose(out["line"][1:] / out["line"][:-1] - 1, pace)
    slowing = np.abs(np.diff(np.log(np.r_[y[-1], out["fading"]])))
    assert (np.diff(slowing) < 0).all() and out["fading"][-1] > out["line"][-1]


def test_older_years_still_shape_the_trend():
    years = np.arange(2010, 2024)
    y = 100 * 0.95 ** (years - 2010.0)
    other = y.copy()
    other[:5] *= 1.5
    at = np.arange(2024, 2025)
    assert estimates._trends(other, years, 2023, at)["line"][0] < estimates._trends(y, years, 2023, at)["line"][0]


def test_a_slowing_trend_is_won_by_the_fading_one():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: (20 + i) * np.exp(-0.9 * (1 - 0.8 ** (y - 2010)))))
    assert estimates.run(figs, vals, {}, today=TODAY).figures["f"]["winner"] == "fading"


def test_recent_years_count_more_in_a_typical_miss():
    years = pd.Series([2015] * 6 + [2023] * 4)
    misses = pd.Series([0.01] * 6 + [0.30] * 4)
    assert float(misses.median()) == 0.01 and estimates._typical(misses, years) == 0.30


def test_an_estimate_that_leaves_the_places_own_path_is_less_certain():
    figs, vals = _sector({"Up": {y: 10.0 for y in range(2015, 2024)}, "Down": {y: 10.0 for y in range(2015, 2024)},
                          "Fine": {y: 10 * 0.9 ** (y - 2015) for y in range(2015, 2024)}})
    s = estimates._series("f", figs["f"], vals)
    last = 10 * 0.9 ** 8
    rows = pd.DataFrame([("f", p, y, v) for p, v in (("Up", 15.0), ("Down", 6.0), ("Fine", last * 0.8))
                         for y in (2024, 2025)], columns=["figure_key", "place", "start_year", "value"])
    assert estimates._off_path(rows, {"f": s}) == {"f": {"Up": "higher", "Down": "lower"}}


def test_no_sample_place_jumps_away_from_its_latest_value(sample):
    out, _sums, result = sample
    first = result.rows[(result.rows["period"] == "2024")].set_index(["figure_key", "place"])["value"]
    latest = out.values[out.values["period"] == "2023"].set_index(["figure_key", "place"])["value"]
    assert (first / latest.reindex(first.index) - 1).abs().max() < 0.2      # Bihar's maternal and neonatal was -19%


def test_values_at_or_below_zero_use_absolute_misses():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: (y - 2016) * 0.5 + i - 3), unit="number")
    result = estimates.run(figs, vals, {}, today=TODAY)
    assert result.figures["f"]["miss_kind"] == "absolute"
    rows = result.rows
    assert np.allclose(rows["high"] - rows["value"], rows["value"] - rows["low"])


def test_too_few_places_are_pooled_with_their_table_column_or_get_no_estimates():
    series = _places(1, range(2010, 2024), lambda i, y: (20 + i) * 0.95 ** (y - 2010))   # 5 points a step
    figs, vals = _sector(series)
    assert estimates.run(figs, vals, {}, today=TODAY).figures["f"]["reason"] == "too little history to test the estimates"
    figs["g"] = dict(figs["f"], key="g", name="G")
    more = vals.assign(figure_key="g", place=vals["place"] + "x")
    more2 = vals.assign(figure_key="g", place=vals["place"] + "y")
    both = pd.concat([vals, more, more2], ignore_index=True)
    result = estimates.run(figs, both, {}, today=TODAY)
    assert result.figures["f"]["pooled"] is True and result.figures["f"]["winner"] == result.figures["g"]["winner"]


def test_chronos_takes_part_through_its_backend_with_unusual_years_as_gaps():
    series = _places(12, range(2010, 2024), lambda i, y: 50 + 10 * np.sin(y + i))
    figs, vals = _sector(series)
    vals.loc[vals["start_year"] == 2020, "unusual"] = True
    truth = vals.set_index(["place", "start_year"])["value"]
    seen = []

    def oracle(frame, timeout):
        seen.append(frame)
        out = []
        for item, g in frame.groupby("item_id"):
            place, start = item.split("|")[1], int(item.split("|")[2])
            for step in range(1, int(g["horizon"].iloc[0]) + 1):
                out.append({"item_id": item, "step": step, "mid": truth.get((place, start + step), 50.0)})
        return pd.DataFrame(out), False

    runner.set_backend(oracle)
    try:
        result = estimates.run(figs, vals, {}, today=TODAY)
    finally:
        runner.set_backend(None)
    assert result.figures["f"]["winner"] == "chronos"
    frame = pd.concat(seen)
    assert not frame["timestamp"].astype(str).str.startswith("2020").any()


def test_a_slow_chronos_leaves_the_contest_to_the_others_and_marks_partial():
    figs, vals = _sector(_places(12, range(2010, 2024), lambda i, y: (20 + i) * 0.93 ** (y - 2010)))
    runner.set_backend(lambda frame, timeout: (pd.DataFrame(columns=["item_id", "step", "mid"]), True))
    try:
        result = estimates.run(figs, vals, {}, today=TODAY)
    finally:
        runner.set_backend(None)
    assert result.partial is True and result.figures["f"]["winner"] == "line"
