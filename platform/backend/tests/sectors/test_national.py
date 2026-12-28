"""India worked out from the states where the files have no India (spec §5.17)."""
import pandas as pd
import pytest

from tests.sectors import made_up_factors as made, oracle
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant


@pytest.fixture
def view(client, sector_id, assistant):
    assistant(FakeAssistant(directions={"nurses": "higher"}))

    def go(d, name="d.csv", **choice):
        status = upload(client, sector_id, [(name, d if isinstance(d, bytes) else d.to_csv(index=False).encode())])
        figs = {i["name"]: i["key"] for g in client.get(f"{at(sector_id)}/filters").json()["figures"] for i in g["items"]}
        return status, lambda figure, place="India": client.post(
            f"{at(sector_id)}/view", json={"figure": figs[figure], "place": place}), figs
    return go


def test_a_rate_is_averaged_and_says_so(view, client, sector_id):
    d = made.table()
    status, look, figs = view(d)
    assert status["summary"]["places"]["count"] == 29                     # India isn't in the file
    v = look(made.NURSES).json()
    last = d[d["Year"] == 2023][made.NURSES]
    assert v["cards"][0]["value"] == pytest.approx(last.mean())
    assert "India (average of 29 states)" in v["cards"][0]["label"] and "not the country's official figure" in v["place"]["note"]
    assert v["notes"][0] == v["place"]["note"] and any(c["key"] == "estimate" for c in v["cards"])
    assert next(p for p in v["panels"] if p["type"] == "trend")
    goals = client.post(f"{at(sector_id)}/levers", json={"figure": figs[made.NURSES], "place": "Bihar"}).json()["goals"]
    assert not any(g["label"] == "India's value" for g in goals)
    csv = client.get(f"{at(sector_id)}/export.csv").content.decode("utf-8-sig")
    assert "average of states" in csv


def test_a_count_is_added_up(view):
    d = made.table()[["State", "Year"]].assign(**{"Number of beds": range(1, 29 * 14 + 1)})
    _s, look, _f = view(d)
    v = look("Number of beds").json()
    assert v["cards"][0]["value"] == d[d["Year"] == 2023]["Number of beds"].sum()
    assert "total of 29 states" in v["cards"][0]["label"]


@pytest.mark.parametrize("name,how", [("Cost of a visit (Rs)", "average"), ("Health budget (Rs crore)", "total"),
                                      ("Average number of students", "average")])
def test_prices_and_averages_are_never_added_up(view, name, how):
    d = made.table()[["State", "Year"]].assign(**{name: [50 + (7 * i) % 41 for i in range(29 * 14)]})
    _s, look, _f = view(d)
    assert f"India ({how} of 29 states)" in look(name).json()["cards"][0]["label"]


def test_the_files_own_india_is_never_replaced(view):
    d = made.table()[["State", "Year", made.NURSES]]
    own = pd.DataFrame({"State": "India", "Year": range(2010, 2024), made.NURSES: 7.0})
    _s, look, _f = view(pd.concat([d, own]))
    v = look(made.NURSES).json()
    assert v["cards"][0]["value"] == 7.0 and v["place"]["note"] is None and v["place"]["label"] == "India"


def test_a_few_states_are_not_india(view):
    d = made.table()
    _s, look, _f = view(d[d["State"].isin(sorted(d["State"].unique())[:20])])
    assert look(made.NURSES).status_code == 422


def test_the_official_sample_stays_as_it_is(view):
    status, look, figs = view(oracle.SAMPLE.read_bytes(), "ihme_data.xlsx")
    for name in figs:
        assert look(name).json()["place"]["note"] is None
