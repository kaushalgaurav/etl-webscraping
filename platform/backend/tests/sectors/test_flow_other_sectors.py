"""The same flow on made-up sectors whose right answers are known, because the files were made from
them: steady growth, a rate worked out from two files, a planted pattern, a shock year, bad files."""
import io
import re

import numpy as np
import pandas as pd
import pytest

from tests.sectors import oracle
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant

STATES = ["Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Rajasthan", "Haryana", "Tamil Nadu",
          "Karnataka", "Telangana"]


def read(client, sector, call, status=200, **body):
    r = client.get(f"{at(sector)}/{call}") if call in ("filters", "web") else \
        client.post(f"{at(sector)}/{call}", json=body)
    assert r.status_code == status, r.text
    return r.json()


def keys(client, sector):
    return {f["name"]: f["key"] for g in read(client, sector, "filters")["figures"] for f in g["items"]}


def cards(view):
    return {c["key"]: c for c in view["cards"]}


def series(view, name):
    trend = next(p for p in view["panels"] if p["type"] == "trend")
    return {p["x"]: p["y"] for p in next(s for s in trend["option"]["series"] if s["name"] == name)["data"]}


# --- agriculture: districts, crop years, two files --------------------------------------------------------

DISTRICTS = ["Patna", "Gaya", "Nalanda", "Vaishali", "Saran", "Siwan", "Bhojpur", "Buxar"]
CROP_YEARS = [f"{y}-{str(y + 1)[2:]}" for y in range(2012, 2025)]


def production(i, k):
    return 200_000 * (1 + i) * 1.04 ** k           # tonnes: exactly 4% more every year


def area(i, k):
    return 90_000 * (1 + i) * 1.01 ** k            # hectares: exactly 1% more every year


@pytest.fixture
def farms(client, sector_id, assistant):
    """Production in a titled Excel sheet with a column per year; area and yield in a CSV, a row per year."""
    grid = [["Rice production by district", *[None] * len(CROP_YEARS)], [None] * (len(CROP_YEARS) + 1),
            ["District", *CROP_YEARS]]
    grid += [[d, *[production(i, k) for k in range(len(CROP_YEARS))]] for i, d in enumerate(DISTRICTS)]
    book = io.BytesIO()
    pd.DataFrame(grid).to_excel(book, sheet_name="Rice production (tonnes)", index=False, header=False)
    rows = [("Bihar", d, y, area(i, k), production(i, k) / area(i, k))
            for i, d in enumerate(DISTRICTS) for k, y in enumerate(CROP_YEARS)]
    plain = pd.DataFrame(rows, columns=["State", "District", "Year", "Rice area (hectares)", "Rice yield (tonnes per hectare)"])
    assistant(FakeAssistant(directions={"yield": "higher", "production": "higher", "area": "higher"},
                            steps={"area": "resources", "production": "services", "yield": "outcomes"}))
    status = upload(client, sector_id, [("rice.xlsx", book.getvalue()), ("rice_area.csv", plain.to_csv(index=False).encode())])
    assert status["status"] == "ready" and status["current_build"]["status"] == "succeeded", status
    return status


def farm_keys(client, sector):
    k = keys(client, sector)
    return tuple(next(v for n, v in k.items() if w in n.lower()) for w in ("production", "area", "yield"))


def test_steady_growth_is_carried_on_exactly(client, sector_id, farms):
    made, land, rate = farm_keys(client, sector_id)
    assert farms["summary"]["places"]["count"] == 8 and farms["summary"]["unusual"]["years"] == []
    for key, truth in ((made, production), (land, area), (rate, lambda i, k: production(i, k) / area(i, k))):
        for i, d in enumerate(DISTRICTS):
            v = read(client, sector_id, "view", figure=key, place=d)
            actual, est = series(v, "Actual"), series(v, "Estimate")
            years = [y for y, x in actual.items() if x is not None]
            assert len(years) == 13 and years[-1].startswith("2024")
            assert [actual[y] for y in years] == pytest.approx([truth(i, k) for k in range(13)], rel=1e-6)
            ahead = [y for y, x in est.items() if x is not None and y not in years]
            assert len(ahead) == 4                                       # 2025-26 … 2028-29
            assert [est[y] for y in ahead] == pytest.approx([truth(i, 13 + k) for k in range(4)], rel=1e-6)
            e = cards(v)["estimate"]
            assert e["range"]["low"] == pytest.approx(e["value"], rel=1e-6)   # never missed: no doubt to show


def test_the_district_map_and_ranking(client, sector_id, farms):
    made, _land, _rate = farm_keys(client, sector_id)
    v = read(client, sector_id, "view", figure=made, place="Patna")
    m = next(p for p in v["panels"] if p["type"] == "map")["map"]
    assert m["name"] == "in-10-districts" and len(m["areas"]) == 8
    names = {f["properties"]["name"] for f in client.get(f"/dashboards/maps/{m['name']}.geojson").json()["features"]}
    assert {a["name"] for a in m["areas"]} <= names
    bars = next(p for p in v["panels"] if p["type"] == "ranking")["option"]["series"][0]["data"]
    assert [b["x"] for b in bars] == DISTRICTS[::-1]                        # more is better: biggest first
    assert cards(v)["value"]["text"] == "3,20,206"                          # 200000 × 1.04¹², Indian commas


def test_a_yield_is_linked_to_production_and_area(client, sector_id, farms):
    made, land, rate = farm_keys(client, sector_id)
    kinds = {(a["from"], a["to"], a["kind"]) for a in farms["summary"]["arrows"]}
    names = {k: n for n, k in keys(client, sector_id).items()}
    assert kinds == {(names[made], names[rate], "ratio"), (names[land], names[rate], "ratio")}
    before = production(0, 12) / area(0, 12)
    for key, percent, factor in ((made, 10, 1.1), (land, 10, 1 / 1.1), (made, -50, 0.5)):
        out = read(client, sector_id, "what-if", place="Patna", changes=[{"figure": key, "percent": percent}])
        got = next(f for f in out["figures"] if f["key"] == rate)["years"]
        assert got[0]["after"]["value"] == pytest.approx(before * factor, rel=1e-6)
        assert got[-1]["after"]["value"] == pytest.approx(before * (1.04 / 1.01) ** 4 * factor, rel=1e-6)


# --- education: a level figure, a slowing one, a shock year, a planted pattern ------------------------------

def table(name, fn, years=range(2011, 2025)):
    rows = [(s, y, fn(i, y - years[0])) for i, s in enumerate(STATES) for y in years]
    return pd.DataFrame(rows, columns=["State", "Year", name])


def csv_of(*tables):
    out = tables[0]
    for t in tables[1:]:
        out = out.merge(t, on=["State", "Year"])
    return out.to_csv(index=False).encode()


def test_level_slowing_and_steady_figures_get_the_right_method(client, sector_id):
    slowing = lambda i, k: 1000 * (i + 2) * np.exp(-0.25 * sum(0.8 ** j for j in range(1, k + 1)))  # noqa: E731
    status = upload(client, sector_id, [("s.csv", csv_of(
        table("Number of schools", lambda i, k: 500 * (i + 1)),
        table("Number of children out of school", slowing),
        table("Number of teachers", lambda i, k: 2000 * (i + 1) * 1.03 ** k)))])
    k = keys(client, sector_id)
    ways = {e["figure"]: e["method"] for e in status["summary"]["estimates"]}
    assert ways["Number of children out of school"] == "fading" and ways["Number of teachers"] == "line"
    for i, s in enumerate(STATES):
        flat = cards(read(client, sector_id, "view", figure=k["Number of schools"], place=s))["estimate"]
        assert flat["value"] == pytest.approx(500 * (i + 1)) and "unchanged" in flat["text"]
        slow = series(read(client, sector_id, "view", figure=k["Number of children out of school"], place=s), "Estimate")
        truth = slowing(i, 17)                                                  # 4 years on
        steady = oracle.trend({2011 + n: slowing(i, n) for n in range(14)}, [2028])["line"][0]
        assert abs(slow["2028"] - truth) < 0.6 * abs(steady - truth) and slow["2028"] == pytest.approx(truth, rel=0.08)


@pytest.mark.parametrize("heading,kept", [("Number of schools", True), ("Hospital beds", True), ("Health budget (Rs crore)", True),
                                          ("State code", False), ("LGD", False), ("Sl. No.", False)])
def test_a_figure_that_never_changes_is_not_taken_for_a_place_code(client, sector_id, heading, kept):
    upload(client, sector_id, [("s.csv", csv_of(table(heading, lambda i, k: 500 * (i + 1)),
                                                table("Literacy %", lambda i, k: 60.5 + i + k % 3)))])
    assert sorted(keys(client, sector_id)) == sorted(["Literacy %"] + [heading] * kept)


def test_a_shock_year_is_found_shaded_and_not_learned_from(client, sector_id):
    def enrolled(i, k):
        return 10_000 * (i + 1) * 1.02 ** k * (0.7 if k == 9 else 1) * (1 + 0.002 * ((i * 7 + k * 5) % 5 - 2))

    status = upload(client, sector_id, [("e.csv", csv_of(table("Number of students enrolled", enrolled)))])
    assert status["summary"]["unusual"]["years"] == ["2020"]
    [key] = keys(client, sector_id).values()
    v = read(client, sector_id, "view", figure=key, place="Kerala")
    shade = next(p for p in v["panels"] if p["type"] == "trend")["option"]["annotations"]["xaxis"]
    assert [(s["x"], s["x2"]) for s in shade] == [("2020", "2020")]
    assert series(v, "Actual")["2020"] < 0.75 * series(v, "Actual")["2019"]       # still shown as it was
    assert series(v, "Estimate")["2028"] == pytest.approx(20_000 * 1.02 ** 17, rel=0.02)


def planted(seed=3, strength=-0.6):
    rng = np.random.default_rng(seed)
    rows = []
    for i, s in enumerate(STATES + ["Jharkhand", "Uttarakhand", "Manipur", "Tripura"]):
        for k in range(14):
            ratio = rng.lognormal(0, 0.12)
            teachers = 50 * (1 + i / 10) * ratio
            rows.append((s, 2011 + k, teachers, 20 * (1 + i / 8) * 0.97 ** k * ratio ** strength * rng.lognormal(0, 0.015)))
    return pd.DataFrame(rows, columns=["State", "Year", "Teachers per 1000 children", "Dropout rate per 1000 children"])


def test_a_planted_pattern_is_found_at_its_real_strength_and_never_called_proof(client, sector_id, assistant):
    assistant(FakeAssistant(steps={"teachers": "resources", "dropout": "outcomes"}, directions={"teachers": "higher"}))
    status = upload(client, sector_id, [("d.csv", planted().to_csv(index=False).encode())])
    [arrow] = status["summary"]["arrows"]
    assert arrow["kind"] == "pattern" and "not proof" in arrow["text"]
    k = keys(client, sector_id)
    x, y = k["Teachers per 1000 children"], k["Dropout rate per 1000 children"]
    out = read(client, sector_id, "what-if", place="Bihar", changes=[{"figure": x, "percent": 10}])
    got = next(f for f in out["figures"] if f["key"] == y)["years"][0]
    assert got["change"]["percent"] == pytest.approx((1.1 ** -0.6 - 1) * 100, abs=0.6)      # planted: −5.6%
    assert got["after"]["low"] < got["after"]["value"] < got["after"]["high"]
    assert any("not proof" in n for n in out["notes"])


@pytest.mark.parametrize("seed", range(4))
def test_no_pattern_is_claimed_between_unrelated_figures(client, sector_id, assistant, seed):
    assistant(FakeAssistant(steps={"teachers": "resources", "dropout": "outcomes"}, directions={"teachers": "higher"}))
    status = upload(client, sector_id, [("d.csv", planted(seed, 0.0).to_csv(index=False).encode())])
    assert status["summary"]["arrows"] == []


# --- the flow around the numbers ----------------------------------------------------------------------------

def test_a_corrected_file_replaces_the_numbers_everywhere(client, sector_id):
    first, second = (csv_of(table("Number of schools", lambda i, k, m=m: m * (i + 1) * 1.02 ** k)) for m in (100, 300))
    upload(client, sector_id, [("schools.csv", first)])
    status = upload(client, sector_id, [("schools.csv", second)])
    assert len(status["files"]) == 1
    [key] = keys(client, sector_id).values()
    v = read(client, sector_id, "view", figure=key, place="Bihar")
    assert series(v, "Actual")["2011"] == 300 and cards(v)["value"]["value"] == pytest.approx(300 * 1.02 ** 13)
    exported = pd.read_csv(io.BytesIO(client.get(f"{at(sector_id)}/export.csv").content))
    assert len(exported[exported["kind"] == "actual"]) == len(STATES) * 14


def test_one_year_of_data_shows_values_without_inventing_a_trend(client, sector_id):
    one = csv_of(table("Literacy %", lambda i, k: 60.0 + i, years=range(2024, 2025)))
    status = upload(client, sector_id, [("l.csv", one)])
    assert status["status"] == "ready"
    [key] = keys(client, sector_id).values()
    v = read(client, sector_id, "view", figure=key, place="Kerala")
    assert cards(v)["value"]["text"] == "61.0%" and "estimate" not in cards(v)
    assert {p["type"] for p in v["panels"]} == {"ranking", "map"}
    assert any(re.search("No estimates for Literacy", n) for n in v["notes"])


def test_estimates_never_leave_what_a_share_can_be(client, sector_id):
    status = upload(client, sector_id, [("w.csv", csv_of(
        table("Schools with water %", lambda i, k: min(99.5, 40 + i + 5.0 * k)),
        table("Schools without toilets %", lambda i, k: max(0.0, 30 - i - 2.6 * k))))])
    assert status["status"] == "ready"
    df = pd.read_csv(io.BytesIO(client.get(f"{at(sector_id)}/export.csv").content))
    est = df[df["kind"] == "estimate"]
    assert len(est) and est[["value", "low", "high"]].to_numpy().min() >= 0 and est[["value", "low", "high"]].to_numpy().max() <= 100
    assert (est["low"] <= est["value"]).all() and (est["value"] <= est["high"]).all()


def test_an_empty_cell_stays_a_gap_in_the_chart(client, sector_id):
    t = table("Number of schools", lambda i, k: 100.0 * (i + 1) * 1.02 ** k)
    t.loc[(t["State"] == "Goa") & (t["Year"] == 2016), "Number of schools"] = None
    upload(client, sector_id, [("g.csv", csv_of(t))])
    [key] = keys(client, sector_id).values()
    actual = series(read(client, sector_id, "view", figure=key, place="Goa"), "Actual")
    assert actual.get("2016") is None, "a missing year was filled in"
    assert "2016" in actual, "the missing year was dropped, so the line joins 2015 to 2017 as if they were neighbours"
    assert list(actual) == [str(y) for y in range(2011, 2029)]
    out = read(client, sector_id, "what-if", place="Goa", changes=[{"figure": key, "percent": 10}])
    drawn = {p["x"]: p["y"] for p in out["panels"][0]["option"]["series"][0]["data"]}
    assert list(drawn) == list(actual) and drawn["2016"] is None


def test_a_missing_crop_year_is_written_like_the_others(client, sector_id):
    rows = [(s, y, 100.0 * (i + 1) * 1.02 ** k) for i, s in enumerate(STATES) for k, y in enumerate(CROP_YEARS) if y != "2016-17"]
    upload(client, sector_id, [("g.csv", pd.DataFrame(rows, columns=["State", "Year", "Number of farms"]).to_csv(index=False).encode())])
    [key] = keys(client, sector_id).values()
    actual = series(read(client, sector_id, "view", figure=key, place="Goa"), "Actual")
    assert list(actual)[3:6] == ["2015-2016", "2016-2017", "2017-2018"] and actual["2016-2017"] is None
