from app.modules.forecast import estimate
from app.modules.forecast.estimate import Estimate
from app.modules.forecast.series import Refusal, Series


def _series(unit="", figure="f", place="india"):
    return Series(figure_id=figure, place_key=place, freq="year",
                  labels=["2015-2016", "2016-2017", "2017-2018", "2018-2019", "2019-2020"],
                  values=[1.0, 2.0, 3.0, 4.0, 5.0], unit=unit, targets=["2020-2021", "2021-2022"],
                  known=0.0, horizon=2, quarter_steps=[1, 1])


def test_clamp_keeps_order():
    s = _series(unit="%")
    [e1, e2] = estimate.finish(s, [(97, 99, 104), (101, 103, 108)])
    assert (e1.low, e1.value, e1.high) == (97, 99, 100)
    assert (e2.low, e2.value, e2.high) == (100, 100, 100)
    c = estimate.finish(_series(unit=""), [(-5, -1, 4), (1, 2, 3)])[0]
    assert c.low == 0 and c.value == 0 and c.high == 4


def test_low_above_median_is_pulled_down():
    e = estimate.finish(_series(), [(120, 100, 130), (1, 2, 3)])[0]
    assert e.low <= e.value <= e.high and e.low == 100


def test_irregular_when_range_wider_than_value():
    [e, _] = estimate.finish(_series(), [(100, 400, 900), (0, 1, 2)])
    assert e.status == "irregular"
    [ok, _] = estimate.finish(_series(), [(300, 400, 600), (0, 1, 2)])
    assert ok.status == "ok" and ok.step == 1 and ok.target == "2020-2021"


def test_sentence_states_the_next_value_even_when_close_to_now():
    text, nums = estimate.sentence("Infant deaths", "", "down", [("2019-2020", 2524.0)],
                                   Estimate("2020-2021", 1, 2450.0, 2100.0, 2800.0, "ok"))
    assert text == ("Estimate for 2020-2021: about 2,450 (likely 2,100–2,800, about 8 in 10), "
                    "down from 2,524 in 2019-2020. That would be an improvement.")
    assert "same" not in text and {n["of"] for n in nums} == {"projection", "low", "high", "last"}


def test_sentence_unchanged_only_when_exactly_equal():
    text, _ = estimate.sentence("X", "", "neutral", [("2019-2020", 2450.0)],
                                Estimate("2020-2021", 1, 2450.0, 2100.0, 2800.0, "ok"))
    assert text == ("Estimate for 2020-2021: about 2,450 (likely 2,100–2,800, about 8 in 10), "
                    "unchanged from 2,450 in 2019-2020.")


def test_sentence_direction_words():
    text, nums = estimate.sentence("Infant deaths", "", "down", [("2019-2020", 2524.0)],
                                   Estimate("2020-2021", 1, 2000.0, 1900.0, 2100.0, "ok"))
    assert text.endswith("down from 2,524 in 2019-2020. That would be an improvement.")
    assert "last" in {n["of"] for n in nums}


def test_sentence_step_back_and_neutral():
    est = Estimate("2020-2021", 1, 3000.0, 2900.0, 3100.0, "ok")
    up_bad = estimate.sentence("X", "", "down", [("2019-2020", 2524.0)], est)[0]
    assert up_bad.endswith("up from 2,524 in 2019-2020. That would be a step back.")
    neutral = estimate.sentence("X", "", "neutral", [("2019-2020", 2524.0)], est)[0]
    assert neutral.endswith("up from 2,524 in 2019-2020.")


def test_sentence_irregular_has_no_estimate_numbers():
    text, nums = estimate.sentence("X", "", "up", [("2018", 740.0), ("2019", 2524.0)],
                                   Estimate("2020", 1, 900.0, 0.0, 2500.0, "irregular"))
    assert text == "Too irregular to estimate: values have moved between 740 and 2,524."
    assert {n["of"] for n in nums} == {"min", "max"}


def test_rows_for_estimates_and_refusal():
    s = _series()
    ests = estimate.finish(s, [(1, 2, 3), (1, 2, 3)])
    rows = estimate.rows(s, ests, "hmis:x")
    assert [r["step"] for r in rows] == [1, 2] and rows[0]["figure_key"] == "hmis:x"
    assert rows[0]["history"][0] == ["2015-2016", 1.0] and rows[0]["status"] == "ok"
    refusal = Refusal("f", "india", "year", [("2015-2016", 1.0)], "too_few")
    [r] = estimate.rows(refusal, None, "hmis:x")
    assert r["status"] == "refused" and r["reason"] == "too_few" and r["value"] is None


def test_notes_are_word_for_word():
    assert estimate.FOOTNOTE == ("Estimates from past values by a forecasting model (Chronos). "
                                 "Not a certainty: real values depend on what changes.")
    assert estimate.OLDER_YEAR_NOTE == "Estimates are shown for the latest year only."


def test_sentence_direction_follows_the_printed_numbers():
    """Review: 'about 87.4%, up from 87.4%. That would be an improvement.'"""
    text, _ = estimate.sentence("ANC", "%", "up", [("2018-2019", 81.2), ("2019-2020", 87.41)],
                                Estimate("2020-2021", 1, 87.44, 85.0, 89.0, "ok"))
    assert "unchanged from 87.4%" in text and "improvement" not in text and "step back" not in text
    text, _ = estimate.sentence("X", "", "up", [("2019-2020", 1232000.0)],
                                Estimate("2020-2021", 1, 1232000.4, 1100000.0, 1350000.0, "ok"))
    assert "unchanged from" in text and "improvement" not in text   # both print as the same rounded count
