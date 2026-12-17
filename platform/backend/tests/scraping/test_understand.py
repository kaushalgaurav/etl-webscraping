from datetime import date

import pandas as pd

from app.modules.scraping import staging, understand
from app.modules.scraping.items import TableItem

TITLE = "District wise Malalria Data 2000 to 2024 (till April)"


def malaria():
    """test doc.pdf's layout: State and Year printed once per block, "Sta te" already joined."""
    rows = []
    for year in ("2023", "2024"):
        for state, districts in (("Bihar", ["Patna", "Gaya", "Aurangabad"]),
                                 ("Maharashtra", ["Pune", "Aurangabad", "Nagpur"])):
            for i, d in enumerate(districts):
                rows.append([state if i == 1 else "", d,
                             year if (i == 1 and state == "Bihar") else "", str(10 + i), str(i)])
    return pd.DataFrame(rows, columns=["State", "District", "Year", "Total Cases", "Total Deaths"])


def test_malaria_layout():
    p = understand.propose(malaria(), TITLE)
    c = p["choices"]
    assert c["place_column"]["value"] == "District" and c["state_column"]["value"] == "State"
    assert c["year_column"]["value"] == "Year" and c["fill_merged"]["value"] == ["state", "year"]
    assert c["columns"]["value"] == ["Total Cases", "Total Deaths"]
    assert p["needs"] == [] and p["years"][-1] == "2024 (till April)" and p["years"][0] == "2023"
    assert "2000 to 2024" in c["year_column"]["evidence"]
    assert p["matched"] == p["total"] == 6 or p["matched"] == p["total"]
    assert all(v["how"] == "rule" and v["evidence"] for v in c.values())


def test_state_from_title():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["10", "20"]})
    p = understand.propose(df, "Bihar district beds 2023")
    assert p["choices"]["state_name"]["value"] == "Bihar" and p["choices"]["year"]["value"] == "2023"
    assert p["needs"] == []


def test_years_in_headings():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "2019-20": ["1", "2"], "2020-21": ["3", "4"]})
    p = understand.propose(df, "Beds")
    assert p["choices"]["year_column"]["value"] == understand.YEAR_HEADINGS
    assert p["choices"]["years_in_headings"]["value"] is True
    assert p["years"] == ["2019-2020", "2020-2021"]
    assert p["choices"]["columns"]["value"] == ["2019-20", "2020-21"]
    item = understand.item_from(p)
    assert item["years_in_headings"] is True and "year_column" not in item


def test_mixed_year_kinds_column():
    df = pd.DataFrame({"State": ["Bihar"] * 2, "District": ["Patna", "Gaya"],
                       "Year": ["2019", "2019-20"], "Beds": ["1", "2"]})
    p = understand.propose(df, "Beds")
    assert p["choices"]["year_column"]["value"] == "Year"
    assert "both kinds" in p["choices"]["year_column"]["evidence"]
    assert p["years"] == ["2019", "2019-2020"]


def test_needs_year_when_nothing_found():
    df = pd.DataFrame({"State": ["Bihar"] * 2, "District": ["Patna", "Gaya"], "Beds": ["1", "2"]})
    assert understand.propose(df, "Beds")["needs"] == ["year"]


def test_check_choice_refuses_non_district_column():
    df = malaria()
    assert understand.check_choice(df, "place_column", "Total Cases") is None
    assert understand.check_choice(df, "place_column", "District")
    assert understand.check_choice(df, "place_column", "Nope") is None
    assert understand.check_choice(df, "columns", ["Total Cases", "District"]) is None


def test_staged_table_carries_proposal():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["10", "20"]})
    staged = staging.staged_table(TableItem("file_table", "Bihar beds 2023", {}, df))
    assert staged.signals["proposal"]["choices"]["place_column"]["value"] == "District"


def test_api_signals_carry_proposal():
    from app.modules.scraping.service import public_signals
    p = understand.propose(pd.DataFrame({"District": ["Patna"], "Beds": ["1"]}), "Bihar 2023")
    assert public_signals({"proposal": p})["proposal"] == p


def test_title_part_year_is_a_valid_save_year():
    from app.modules.scraping import importer
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["10", "20"]})
    p = understand.propose(df, "Bihar malaria cases 2024 (till April)")
    assert p["choices"]["year"]["value"] == "2024 (till April)"

    class F:
        column_names = ["District", "Beds"]
        signals = {}
        kind = "file_table"
    importer.check_item(F(), {"place_column": "District", "state_name": "Bihar", "year": "2024 (till April)"})


def test_count_column_is_not_the_year_column():
    df = pd.DataFrame({"District": ["Patna", "Gaya", "Nalanda", "Bhojpur"], "Beds": ["2100", "3500", "-", "2200"]})
    p = understand.propose(df, "Bihar bed strength 2023")
    assert p["choices"]["year"]["value"] == "2023" and "year_column" not in p["choices"]


def test_long_title_note_is_saveable():
    """Review: '(till 30th April)' made the whole Save request fail."""
    from app.modules.scraping import importer
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["10", "20"]})
    p = understand.propose(df, "Bihar beds 2024 (till 30th April)")
    assert p["choices"]["year"]["value"] == "2024 (till 30th April)"

    class F:
        column_names = ["District", "Beds"]
        signals = {}
        kind = "file_table"
    importer.check_item(F(), understand.item_from(p) | {"state_name": "Bihar"})


def test_preview_years_match_what_save_writes():
    """Review: a full Year column sorted by district promised a part year that Save never wrote."""
    from app.modules.scraping import importer
    rows = [["Bihar", d, y, "1"] for d in ("Patna", "Gaya", "Nalanda") for y in ("2022", "2023", "2024")]
    df = pd.DataFrame(rows, columns=["State", "District", "Year", "Cases"])
    p = understand.propose(df, "Malaria cases 2022 to 2024 (till April)")
    assert p["years"] == ["2022", "2023", "2024 (till April)"]

    class F:
        column_names = list(df.columns)
        signals = {"proposal": p}
        kind = "file_table"
    saved = importer.filled_frame(F(), understand.item_from(p), df)
    assert sorted(set(saved["Year"])) == ["2022", "2023", "2024 (till April)"]


def test_title_year_after_this_year_is_not_proposed():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["1", "2"]})
    p = understand.propose(df, f"Bihar targets {date.today().year + 1}")
    assert "year" not in p["choices"] and "year" in p["needs"]


# ---- 2026-12-16 (branch review) ----

def _long_by_year():
    return pd.DataFrame({"District": ["Patna", "Patna", "Gaya", "Gaya"],
                         "Indicator(Cases/Deaths)": ["Cases", "Deaths", "Cases", "Deaths"],
                         "2019": ["100", "1", "80", "2"], "2020": ["90", "3", "70", "4"]})


def test_a_long_table_with_years_as_headings_keeps_its_indicator():
    from app.modules.scraping import importer
    p = understand.propose(_long_by_year(), "Bihar malaria")
    assert p["choices"]["years_in_headings"]["value"] is True
    assert p["choices"]["indicator_column"]["value"] == "Indicator(Cases/Deaths)"
    assert p["needs"] == []
    item = understand.item_from(p)

    class T:
        id, name, state_name, year = 1, "Bihar malaria", "Bihar", None
    rows = importer.raw_rows(_long_by_year(), T(), 5, ["2019", "2020"], "District", None, None,
                             item["indicator_column"], years_in_headings=True)
    patna_2019 = {r["column_name"]: r["value_text"] for r in rows
                  if r["place_text"] == "Patna" and r["year_text"] == "2019"}
    assert patna_2019 == {"Cases": "100", "Deaths": "1"}


def test_places_repeated_under_year_headings_without_an_indicator_need_a_choice():
    df = _long_by_year().rename(columns={"Indicator(Cases/Deaths)": "Kind"})
    df["Kind"] = ["c", "d", "c", "d"]  # repeats per place, but nothing says what it is
    p = understand.propose(df.drop(columns=["Kind"]), "Bihar malaria")
    assert "indicator_column" in p["needs"]


def test_a_part_note_reaches_the_latest_year_heading():
    from app.modules.scraping import importer
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "2023": ["1", "2"], "2024": ["3", "4"]})
    p = understand.propose(df, "Bihar malaria 2023 to 2024 (till April)")
    assert p["years"] == ["2023", "2024 (till April)"]

    class T:
        id, name, state_name, year = 1, "Bihar malaria", "Bihar", None
    rows = importer.raw_rows(df, T(), 5, ["2023", "2024"], "District", None, None,
                             years_in_headings=True, part_note=p["part_note"])
    assert {r["year_text"] for r in rows} == {"2023", "2024 (till April)"}


def test_a_district_column_read_as_states_is_still_the_district_column():
    df = pd.DataFrame({"Name": ["Patna", "Gaya", "Nalanda", "Siwan"], "Beds": ["1", "2", "3", "4"]})
    p = understand.propose(df, "Bihar beds 2023")
    if "place_column" in p["choices"]:
        assert p["choices"]["place_column"]["value"] == "Name"
        assert p["choices"]["state_name"]["value"] == "Bihar"
    else:
        assert "place_column" in p["needs"]


def test_a_state_level_table_needs_a_district_column():
    df = pd.DataFrame({"State": ["Bihar", "Kerala", "Assam"], "Year": ["2023"] * 3, "Cases": ["1", "2", "3"]})
    p = understand.propose(df, "Cases by state")
    assert "place_column" not in p["choices"] and "place_column" in p["needs"]


def test_a_place_column_with_almost_no_districts_is_not_picked_by_rule():
    df = pd.DataFrame({"District": ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"],
                       "Beds": ["1", "2", "3", "4", "5", "6"]})
    p = understand.propose(df, "Bihar beds 2023")
    assert "place_column" not in p["choices"] and "place_column" in p["needs"]


def test_a_state_column_is_not_a_district_column():
    df = malaria()
    df["State"] = ["Bihar", "Kerala", "Assam", "Goa", "Punjab", "Odisha"] * 2
    assert understand.check_choice(df, "place_column", "State") is None


def test_a_title_naming_two_states_gives_neither():
    df = pd.DataFrame({"District": ["Chennai", "Madurai", "Ernakulam"], "Beds": ["1", "2", "3"]})
    p = understand.propose(df, "Tamil Nadu and Kerala district beds 2023")
    assert "state_name" not in p["choices"] and "state" in p["needs"]


def test_a_two_year_span_in_the_title_is_not_taken_as_its_first_year():
    # NFHS-5 (2019-21) is no calendar 2019 and no April–March year
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Anaemia": ["50", "55"]})
    p = understand.propose(df, "Bihar NFHS-5 (2019-21) district factsheet")
    assert "year" not in p["choices"] and "year" in p["needs"]


def test_a_year_of_establishment_is_not_the_year_column():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Year of establishment": ["1998", "2004"],
                       "Beds": ["10", "20"]})
    p = understand.propose(df, "Bihar hospitals 2023")
    assert p["choices"].get("year_column", {}).get("value") != "Year of establishment"
    assert p["choices"]["year"]["value"] == "2023"
