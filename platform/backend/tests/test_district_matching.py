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


# ---- every district has its own id (2026-12-08: the merge joined 11 pairs of districts) ----

def test_every_district_id_is_unique():
    cw.check_unique_ids()  # raises when two districts share an id
    ids = [entry["unique_id"] for _, entry in cw._all_entries()]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("first,second", [
    (("Jammu & Kashmir", "Ganderbal"), ("Sikkim", "North District")),
    (("Jammu & Kashmir", "Jammu"), ("Arunachal Pradesh", "Tawang")),
    (("Himachal Pradesh", "Shimla"), ("Odisha", "Bargarh")),
    (("Punjab", "Faridkot"), ("Lakshadweep", "Lakshadweep")),
    (("Punjab", "Pathankot"), ("Kerala", "Kasaragod"))])
def test_districts_that_used_to_share_an_id_no_longer_do(first, second):
    assert uid(*first) is not None and uid(*second) is not None
    assert uid(*first) != uid(*second)


def test_the_one_digit_state_kept_its_id_and_the_other_got_state_times_1000():
    assert uid("Jammu & Kashmir", "Ganderbal") == 111
    assert uid("Sikkim", "North District") == 11001
    assert uid("Kerala", "Kannur") == 32002


def test_a_shared_id_stops_the_check(monkeypatch):
    clash = [("sikkim", {"district": "North District", "state": "Sikkim", "unique_id": 111}),
             ("jammu and kashmir", {"district": "Ganderbal", "state": "Jammu & Kashmir", "unique_id": 111})]
    monkeypatch.setattr(cw, "_all_entries", lambda: clash)
    with pytest.raises(cw.DuplicateDistrictId, match="111: North District .Sikkim. and Ganderbal"):
        cw.check_unique_ids()
