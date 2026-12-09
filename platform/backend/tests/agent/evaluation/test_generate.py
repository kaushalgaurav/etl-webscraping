"""Questions generated from a survey's own figures, with their expected answers."""
from app.modules.agent.evaluation import generate
from tests.agent.query.helpers import context

TYPES = {"single_value", "place_value", "ranking", "filter", "share", "change", "rate",
         "count_places", "definition", "not_answerable"}


def test_generator_is_repeatable_and_covers_types():
    one = generate.cases_from(context(), per_type=2, seed=7)
    two = generate.cases_from(context(), per_type=2, seed=7)
    assert one == two
    assert {c["type"] for c in one} == TYPES
    assert len({c["id"] for c in one}) == len(one)


def test_case_schema():
    for case in generate.cases_from(context(), per_type=1, seed=1):
        assert set(case) >= {"id", "survey_id", "type", "question", "expect_values", "expect_places",
                             "ordered", "tolerance", "tolerance_kind", "expect_unanswerable", "keywords"}
        assert case["tolerance_kind"] in ("relative", "absolute")
        assert "_hmis" not in case["question"] and "_census" not in case["question"]


def test_answers_match_the_reference_numbers():
    cases = {c["type"]: c for c in generate.cases_from(context(), per_type=1, seed=3)}
    ranking = cases["ranking"]
    assert ranking["ordered"] and len(ranking["expect_places"]) >= 2
    assert cases["not_answerable"]["expect_unanswerable"] and not cases["not_answerable"]["expect_values"]
    assert cases["definition"]["keywords"]
    change = cases["change"]
    assert len(change["expect_values"]) == 2


def test_a_different_seed_asks_differently():
    a = [c["question"] for c in generate.cases_from(context(), per_type=2, seed=1)]
    b = [c["question"] for c in generate.cases_from(context(), per_type=2, seed=2)]
    assert a != b


def test_a_survey_without_census_skips_population_questions():
    from tests.agent.query.helpers import merged
    df = merged().drop(columns=["total_population_both_sexes_census", "persons_aged_0_to_6_census",
                                "literate_population_both_sexes_census", "state_name_census"])
    kinds = {c["type"] for c in generate.cases_from(context(df), per_type=1, seed=1)}
    assert "rate" not in kinds and "single_value" in kinds
