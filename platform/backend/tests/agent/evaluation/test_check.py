"""Scoring one answer against a generated case: numbers in any wording, places, refusals."""
import pytest

from app.modules.agent.evaluation.check import score


def case(**kw):
    base = {"type": "single_value", "expect_values": [], "expect_places": None, "ordered": False,
            "tolerance": 0.005, "tolerance_kind": "relative", "expect_unanswerable": False, "keywords": []}
    return {**base, **kw}


COUNT = case(expect_values=[18016890.0])
RATE = case(expect_values=[5.37], tolerance=0.05, tolerance_kind="absolute")


@pytest.mark.parametrize("text", ["There were 1,80,16,890 institutional deliveries.",
                                  "India recorded 18,016,890 deliveries.", "About 1.80 crore deliveries.",
                                  "Roughly 180.17 lakh."])
def test_number_in_any_wording(text):
    assert score(COUNT, text)[0]


def test_wrong_number_fails():
    ok, problems = score(COUNT, "About 1.9 crore deliveries.")
    assert not ok and "18,016,890" in problems[0]


@pytest.mark.parametrize("text,passes", [("5.37% of deliveries", True), ("5.37 % of deliveries", True),
                                         ("about 5.4%", True), ("6.14% of deliveries", False),
                                         ("**5.37\u202f%** of deliveries", True)])  # the model's own spacing
def test_rate_tolerance(text, passes):
    assert score(RATE, text)[0] is passes


def test_every_expected_value_must_appear():
    change = case(type="change", expect_values=[1305.0, 1450.0])
    assert score(change, "It rose from 1,305 in 2018-19 to 1,450 in 2019-20.")[0]
    assert not score(change, "It is 1,450 now.")[0]


def test_ordered_places():
    ranking = case(type="ranking", expect_places=["Pune", "Murshidabad", "Thane"], ordered=True)
    assert score(ranking, "1. Pune\n2. Murshidabad\n3. Thane")[0]
    ok, problems = score(ranking, "1. Thane\n2. Pune\n3. Murshidabad")
    assert not ok and "order" in problems[0]
    assert not score(ranking, "1. Pune\n2. Murshidabad\n3. Nashik")[0]


def test_unanswerable():
    refusal = case(type="not_answerable", expect_unanswerable=True)
    assert score(refusal, "This survey doesn't have data for 2009-2010; it covers 2019-2020.")[0]
    assert not score(refusal, "It was 12,34,567 in 2009-10.")[0]


def test_definition_keywords():
    definition = case(type="definition", keywords=["home", "deliveries"])
    assert score(definition, "Home deliveries counts births at home, from HMIS.")[0]
    assert not score(definition, "It measures something.")[0]


def test_places_match_whatever_spaces_the_model_writes():
    """gpt-oss writes "Daman & Diu" (narrow no-break space); that is still Daman & Diu."""
    ranking = case(type="ranking", expect_places=["Daman & Diu", "Papum Pare"], ordered=True)
    assert score(ranking, "1. Daman & Diu\n2. Papum Pare")[0]
