import pandas as pd

from app.constants import district_crosswalk
from app.modules.scraping import fill

BIHAR = ["Patna", "Gaya", "Nalanda", "Bhojpur", "Aurangabad"]


def frame(rows, cols=("State", "District", "Year", "Cases")):
    return pd.DataFrame(rows, columns=list(cols))


def test_state_label_in_the_middle():
    rows = [["", d, "", 1] for d in BIHAR]
    rows[2][0] = "Bihar"
    out, rep = fill.fill_states(frame(rows), "District", "State")
    assert out["State"].tolist() == ["Bihar"] * 5 and rep == {"filled": 4, "left_empty": 0}


def test_state_split_over_two_rows():
    rows = [["Andaman And Nicobar", "Nicobars", "", 1], ["", "South Andaman", "", 2],
            ["Islands", "North And Middle Andaman", "", 3]]
    out, _ = fill.fill_states(frame(rows), "District", "State")
    want = district_crosswalk.lookup_state("Andaman And Nicobar Islands")["state"]
    assert out["State"].tolist() == [want] * 3


def test_shared_district_name_takes_its_run():
    rows = [["Bihar", "Patna", "", 1], ["", "Aurangabad", "", 1], ["", "Gaya", "", 1],
            ["Maharashtra", "Pune", "", 1], ["", "Aurangabad", "", 1], ["", "Nagpur", "", 1]]
    out, _ = fill.fill_states(frame(rows), "District", "State")
    assert out["State"].tolist() == ["Bihar"] * 3 + ["Maharashtra"] * 3


def test_unknown_district_takes_the_run_and_unclaimed_stay_empty():
    rows = [["", "Pune", "", 1], ["Bihar", "Patna", "", 1], ["", "Vadodara MC#", "", 1]]
    out, rep = fill.fill_states(frame(rows), "District", "State")
    assert out["State"].tolist() == ["", "Bihar", "Bihar"] and rep["left_empty"] == 1


def test_fill_does_not_change_the_input():
    df = frame([["Bihar", "Patna", "", 1], ["", "Gaya", "", 1]])
    fill.fill_states(df, "District", "State")
    assert df["State"].tolist() == ["Bihar", ""]


def test_year_label_mid_block():
    names = ["A", "B", "C", "D"]
    rows = [["Bihar", n, "", 1] for n in names * 2]
    rows[1][2], rows[6][2] = "2000", "2001"
    out, rep = fill.fill_years(frame(rows), "District", "State", "Year")
    assert out["Year"].tolist() == ["2000"] * 4 + ["2001"] * 4 and rep["left_empty"] == 0


def test_duplicate_district_does_not_borrow_a_year():
    rows = [["Bihar", n, "", 1] for n in "ABCBD"]
    rows[0][2] = "2000"
    out, rep = fill.fill_years(frame(rows), "District", "State", "Year")
    assert out["Year"].tolist() == ["2000"] * 3 + ["", ""] and rep == {"filled": 2, "left_empty": 2}


def test_block_with_two_labels_left_empty():
    rows = [["Bihar", n, "", 1] for n in "ABCD"]
    rows[0][2], rows[3][2] = "2000", "2001"
    out, rep = fill.fill_years(frame(rows), "District", "State", "Year")
    assert out["Year"].tolist() == ["2000", "", "", "2001"] and rep["filled"] == 0
    assert rep["left_empty"] == 2


def test_part_note_on_last_year():
    rows = [["Bihar", n, "", 1] for n in "ABAB"]
    rows[0][2], rows[2][2] = "2023", "2024"
    out, _ = fill.fill_years(frame(rows), "District", "State", "Year", part_note="till April")
    assert out["Year"].tolist() == ["2023", "2023", "2024 (till April)", "2024 (till April)"]


def test_fill_merged_runs_states_then_years():
    rows = [["Bihar", "Patna", "2000", 1], ["", "Gaya", "", 1], ["", "Patna", "2001", 1],
            ["", "Gaya", "", 1]]
    out, rep = fill.fill_merged(frame(rows), "District", "State", "Year", ["state", "year"])
    assert out["State"].tolist() == ["Bihar"] * 4 and out["Year"].tolist() == ["2000"] * 2 + ["2001"] * 2
    assert set(rep) == {"state", "year"}


def test_second_year_block_never_gets_the_first_years_label():
    """Review: a repeated district inside one year must not push the next year's label back."""
    rows = [["Bihar", n, "", 1] for n in "ABCBD" + "ABCD"]
    rows[0][2], rows[5][2] = "2000", "2001"
    out, rep = fill.fill_years(frame(rows), "District", "State", "Year")
    assert out["Year"].tolist()[:5] != ["2000", "2000", "2000", "2001", "2001"]
    assert "2001" not in out["Year"].tolist()[3:5]
    assert rep["filled"] == 0 and rep["left_empty"] == 7   # ambiguous: nothing is invented


def test_part_note_goes_to_the_latest_year_not_the_last_block():
    rows = [["Bihar", n, "", 1] for n in "ABABAB"]
    rows[0][2], rows[2][2], rows[4][2] = "2024", "2023", "2022"
    out, _ = fill.fill_years(frame(rows), "District", "State", "Year", part_note="till April")
    assert out["Year"].tolist() == ["2024 (till April)"] * 2 + ["2023"] * 2 + ["2022"] * 2
