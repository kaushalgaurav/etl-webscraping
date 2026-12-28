"""Figures worked out from others of their table (spec §5.16): what was planted is found, with its own
weights, and nothing is found where nothing was planted."""
import numpy as np
import pandas as pd
import pytest

from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant

STATES = ["Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Rajasthan", "Haryana", "Tamil Nadu"]
YEARS = range(2012, 2025)


def base(seed=1, names=("A", "B", "C"), low=100, high=900, digits=0):
    rng = np.random.default_rng(seed)
    d = pd.DataFrame([(s, y) for s in STATES for y in YEARS], columns=["State", "Year"])
    for n in names:
        d[n] = rng.uniform(low, high, len(d)).round(digits)
    return d


def build(client, sector, assistant, d):
    assistant(FakeAssistant())
    status = upload(client, sector, [("d.csv", d.to_csv(index=False).encode())])
    assert status["current_build"]["status"] == "succeeded", status
    rows = client.get(f"{at(sector)}/web").json()["panel"]["rows"]
    keys = {i["name"]: i["key"] for g in client.get(f"{at(sector)}/filters").json()["figures"] for i in g["items"]}
    return [r for r in rows if r["kind"] == "Exact"], keys


def what_if(client, sector, figure, percent, place="Bihar"):
    r = client.post(f"{at(sector)}/what-if", json={"place": place, "changes": [{"figure": figure, "percent": percent}]})
    assert r.status_code == 200, r.text
    return {f["name"]: f["years"][0] for f in r.json()["figures"]}, r.json()


def test_a_total_whose_parts_are_columns(client, sector_id, assistant):
    d = base(names=("Primary schools", "Middle schools", "High schools"))
    d["All schools"] = d[["Primary schools", "Middle schools", "High schools"]].sum(axis=1)
    rows, keys = build(client, sector_id, assistant, d)
    assert {(r["from"], r["to"], r["kind_key"]) for r in rows} == {(n, "All schools", "sum") for n in d.columns[2:5]}
    v = client.post(f"{at(sector_id)}/view", json={"figure": keys["All schools"], "place": "Goa"}).json()
    parts = next(p for p in v["panels"] if p["type"] == "parts")["option"]["series"][0]["data"]
    last = d[(d["State"] == "Goa") & (d["Year"] == 2024)].iloc[0]
    assert {p["x"]: p["y"] for p in parts} == {n: last[n] for n in d.columns[2:5]}
    out, _ = what_if(client, sector_id, keys["Primary schools"], 10, "Goa")
    assert out["All schools"]["after"]["value"] == pytest.approx(last["All schools"] + 0.1 * last["Primary schools"])


@pytest.mark.parametrize("divided", [1, 100_000])
def test_a_product_and_its_what_if(client, sector_id, assistant, divided):
    d = base(names=("Visits", "Cost of a visit (Rs)"))
    d["Total spending (Rs)"] = d["Visits"] * d["Cost of a visit (Rs)"] / divided
    [row], keys = build(client, sector_id, assistant, d)
    assert row["kind_key"] == "product" and row["to"] == "Total spending (Rs)"
    assert row["text"].startswith("Total spending (Rs) = Visits × Cost of a visit (Rs)" + (" ÷ 100,000." if divided > 1 else "."))
    out, body = what_if(client, sector_id, keys["Visits"], 20)
    assert out["Total spending (Rs)"]["change"]["percent"] == pytest.approx(20)
    assert any("exact: worked out as Visits" in r["text"] for r in body["ripple"])


def test_a_product_of_three(client, sector_id, assistant):
    d = base(names=("Workers", "Days", "Daily wage (Rs)"), low=10, high=300)
    d["Wage bill (Rs)"] = d["Workers"] * d["Days"] * d["Daily wage (Rs)"]
    [row], _ = build(client, sector_id, assistant, d)
    assert row["kind_key"] == "product" and len(row["from_keys"]) == 3


@pytest.mark.parametrize("weights,constant,digits", [((0.5, 0.3, 0.2), 0, 1), ((1 / 3, 1 / 3, 1 / 3), 0, 2), ((0.6, 0.4, 0.1), 5, 1)])
def test_a_weighted_index_even_when_rounded(client, sector_id, assistant, weights, constant, digits):
    d = base(names=("Access score", "Quality score", "Equity score"), low=20, high=90, digits=1)
    d["Education index"] = (d[d.columns[2:5]] @ np.array(weights) + constant).round(digits)
    rows, keys = build(client, sector_id, assistant, d)
    assert [r["kind_key"] for r in rows] == ["weighted"] and rows[0]["to"] == "Education index"
    now = d[(d["State"] == "Bihar") & (d["Year"] == 2024)].iloc[0]
    out, _ = what_if(client, sector_id, keys["Access score"], 10)
    moved = out["Education index"]["after"]["value"] - now["Education index"]
    assert moved == pytest.approx(weights[0] * 0.1 * now["Access score"], rel=0.02)


@pytest.mark.parametrize("seed", range(6))
def test_nothing_is_found_between_unrelated_figures(client, sector_id, assistant, seed):
    """Independent figures, and figures that only grow together."""
    d = base(seed, names=("Alpha", "Beta", "Gamma", "Delta", "Omega"), digits=seed % 3)
    if seed % 2:
        rng, k = np.random.default_rng(seed), d["Year"] - 2012
        for i, n in enumerate(d.columns[2:]):
            d[n] = ((i + 2) * 50 * (1 + d["State"].map(STATES.index)) * 1.03 ** k * rng.uniform(0.98, 1.02, len(d))).round(1)
    rows, _ = build(client, sector_id, assistant, d)
    assert rows == []


@pytest.mark.parametrize("made", ["product", "weighted"])
def test_a_formula_that_breaks_on_some_rows_is_not_exact(client, sector_id, assistant, made):
    d = base(names=("Alpha score", "Beta score"), low=20, high=90, digits=1)
    d["Result score"] = d["Alpha score"] * d["Beta score"] if made == "product" else 0.6 * d["Alpha score"] + 0.4 * d["Beta score"]
    d.loc[d.index % 10 == 0, "Result score"] *= 1.3
    rows, _ = build(client, sector_id, assistant, d)
    assert rows == []


def test_an_index_that_only_nearly_follows_is_not_called_exact(client, sector_id, assistant):
    d = base(names=("Access score", "Quality score", "Equity score"), low=20, high=90, digits=1)
    noise = np.random.default_rng(3).normal(0, 1.5, len(d))
    d["Education index"] = (0.5 * d["Access score"] + 0.3 * d["Quality score"] + 0.2 * d["Equity score"] + noise).round(1)
    rows, _ = build(client, sector_id, assistant, d)
    assert rows == []
