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
