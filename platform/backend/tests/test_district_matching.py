"""District matching against the master list (found in the 2026-11-25 end-to-end test:
24 of Census 2011's 640 districts were lost or mis-matched in the merge)."""
import pytest

from app.constants import district_crosswalk as cw


def uid(state, district):
    return (cw.lookup_district(state, district) or {}).get("unique_id")


def test_city_and_rural_district_are_not_merged():
    assert uid("Karnataka", "Bangalore") == 2918
    assert uid("Karnataka", "Bangalore Rural") == 2929
    assert uid("Karnataka", "Bangalore (Rural)") == 2929


@pytest.mark.parametrize("district,expected", [
    ("Hyderabad", 365), ("Adilabad", 361), ("Rangareddy", None), ("Warangal", None)])
def test_census_2011_andhra_pradesh_finds_todays_telangana_districts(district, expected):
    got = uid("Andhra Pradesh", district)
    assert got is not None
    if expected:
        assert got == expected
    assert cw.lookup_district("Andhra Pradesh", district)["state"] == "Telangana"


@pytest.mark.parametrize("state,district,expected", [
    ("Gujarat", "Ahmadabad", 247),
    ("Madhya Pradesh", "Khargone (West Nimar)", 2323),
    ("Madhya Pradesh", "Khandwa (East Nimar)", 2349),
    ("Andhra Pradesh", "Y.S.R.", 2810),
])
def test_spelling_variants(state, district, expected):
    assert uid(state, district) == expected


def test_unknown_district_still_unmatched():
    assert uid("Bihar", "Atlantis") is None
    assert uid("Andhra Pradesh", "Atlantis") is None


@pytest.mark.parametrize("state,district", [
    ("West Bengal", "Purba Barddhaman"),
    ("Assam", "South Salmara Mancachar"), ("Jammu & Kashmir", "Jammu & Kashmir")])
def test_newer_districts_and_state_rows_stay_unmatched(state, district):
    assert uid(state, district) is None


def test_meghalaya_post_2011_districts():
    assert uid("Meghalaya", "East Jaintia Hills") == 1711
    assert uid("Meghalaya", "North Garo Hills") == 178
    assert uid("Meghalaya", "WEST JAINTIA HILLS") == 177  # renamed Jaintia Hills


def test_bengaluru_spellings():
    assert uid("Karnataka", "Bengaluru Urban") == 2918
    assert uid("Karnataka", "Bengaluru Rural") == 2929
