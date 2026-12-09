"""The place check: a number beside a place must be that place's number (llm/places.py)."""
import json

from app.llm.places import misplaced_numbers

STATES = {"summary": "mean of rate by state, 2024-2025", "place": None, "period": "2024-2025",
          "overall": {"rate": {"value": 42.0}},
          "groups": [{"name": "Bihar", "value": 45.2}, {"name": "Uttar Pradesh", "value": 38.7},
                     {"name": "Jharkhand", "value": 51.0}]}
BIHAR = {"summary": "mean of rate by district in Bihar, 2024-2025", "place": "Bihar",
         "period": "2024-2025", "overall": {"rate": {"value": 45.2}},
         "groups": [{"name": "Patna", "value": 60.1, "difference_from_state": 14.9},
                    {"name": "Gaya", "value": 20.4, "difference_from_state": -24.8}]}


def test_right_numbers_beside_the_right_places_pass():
    text = ("Jharkhand is highest at 51%, Bihar has 45.2% and Uttar Pradesh 38.7%. "
            "The national average is 42%.")
    assert misplaced_numbers(text, [STATES]) == []


def test_swapped_numbers_are_caught():
    bad = misplaced_numbers("Bihar has 38.7% and Uttar Pradesh 45.2%.", [STATES])
    assert bad == ["38.7% (the figure for Uttar Pradesh, not Bihar)",
                   "45.2% (the figure for Bihar, not Uttar Pradesh)"]


def test_place_written_after_the_number():
    facts = [BIHAR]
    assert misplaced_numbers("Patna has 60.1%, while the average is 45.2% in Bihar.", facts) == []
    assert misplaced_numbers("Gaya stands at 45.2% in Patna.", facts) != []


def test_a_number_between_place_and_number_breaks_the_pairing():
    # "the state is at 45.2" follows Gaya's own number: not read as Gaya's.
    text = "In Bihar, Patna is highest at 60.1% and Gaya lowest at 20.4%; the state is at 45.2%."
    assert misplaced_numbers(text, [BIHAR]) == []


def test_numbers_inside_a_place_row_belong_to_it():
    assert misplaced_numbers("Patna is 14.9 points above the state.", [BIHAR]) == []
    assert misplaced_numbers("Gaya is 14.9 points above the state.", [BIHAR]) == [
        "14.9 (the figure for Patna, not Gaya)"]


def test_a_named_place_covers_its_overall_value():
    assert misplaced_numbers("Bihar's average is 45.2%.", [BIHAR]) == []


def test_number_tied_to_no_place_may_go_anywhere():
    facts = [{"summary": "x", "overall": {"rate": {"value": 77.7}}},
             {"groups": [{"name": "Bihar", "value": 1.5}]}]
    assert misplaced_numbers("Bihar is at 77.7%.", facts) == []


def test_small_counts_and_unknown_numbers_are_left_to_the_number_guard():
    assert misplaced_numbers("Bihar has 3 districts above 99.9%.", [STATES]) == []


def test_tool_results_stored_as_text_are_read():
    assert misplaced_numbers("Uttar Pradesh: 45.2%.", [[json.dumps(STATES)]]) == [
        "45.2% (the figure for Bihar, not Uttar Pradesh)"]


def test_markdown_table_rows():
    table = "| State | Rate |\n|---|---|\n| Bihar | 45.2 |\n| Uttar Pradesh | 45.2 |"
    assert misplaced_numbers(table, [STATES]) == ["45.2 (the figure for Bihar, not Uttar Pradesh)"]


def test_no_places_in_the_facts_means_nothing_to_check():
    assert misplaced_numbers("Bihar has 45.2%.", [{"overall": {"x": {"value": 45.2}}}]) == []
