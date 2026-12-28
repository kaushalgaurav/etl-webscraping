"""Exact arrows beyond sums (spec §5.7): "contains" (the assistant's yes AND the data) and "ratio"."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import arrows, figures, reading
from tests.sectors.conftest import saved, upload
from tests.sectors.fake_assistant import IHME_CONTAINS, FakeAssistant

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"


def _assemble(df):
    return figures.assemble([figures.SourceFile("x.csv", 0, reading.read_tables("x.csv", df.to_csv(index=False).encode()))])


def _key(out, name):
    return next(k for k, f in out.figures.items() if f["name"] == name or f["name"].startswith(name + " ·"))


def _frame(places=12, years=3, **cols):
    n = places * years
    base = {"State": [f"Place {i // years}" for i in range(n)], "Year": [2020 + i % years for i in range(n)]}
    return pd.DataFrame({**base, **{k.replace("_", " "): v for k, v in cols.items()}})


def _links(out, yes=()):
    sums = arrows.find_sums(out.figures, out.values)
    pairs = arrows.contains_candidates(out.figures, out.values, sums)
    ratios = arrows.find_ratios(out.figures, out.values, sums)
    names = {p: (p.names[0], p.names[1]) for p in pairs}
    return arrows.link(out.figures, out.values, sums, [p for p in pairs if names[p] in yes], ratios), pairs


def test_the_sample_maternal_disorders_are_part_of_the_bigger_group():
    out = figures.assemble([figures.SourceFile("i", 0, reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes()))])
    links, pairs = _links(out, IHME_CONTAINS)
    big, maternal = _key(out, "Maternal and neonatal disorders"), _key(out, "Maternal disorders")
    assert links.contains == {big: [maternal]} and links.ratios == {}
    # the ten causes are inside "Maternal disorders" already: not asked about for the bigger group
    assert [p.smaller for p in pairs if p.bigger == big] == [maternal]
    arrow = next(a for a in links.arrows if a["kind"] == "contains")
    assert (arrow["from"], arrow["to"]) == (maternal, big) and arrow["rows_tested"] == arrow["rows_holding"] == 448


def _long(cats, heading, places=12, years=3):
    rows = [{"State": f"Place {p}", "Year": 2020 + y, "Group": c, heading: v[p * years + y]}
            for p in range(places) for y in range(years) for c, v in cats.items()]
    return _assemble(pd.DataFrame(rows))


def test_no_contains_without_the_data_or_without_the_yes():
    rng = np.random.default_rng(1)
    small, big = rng.uniform(10, 20, 36), rng.uniform(50, 60, 36)
    out = _long({"All": big, "Some": small, "Other": rng.uniform(5, 90, 36)}, "Number of cases")
    assert _links(out)[0].contains == {}
    small[0] = 99                                        # one row where the part is bigger
    out = _long({"All": big, "Some": small, "Other": rng.uniform(5, 90, 36)}, "Number of cases")
    assert _links(out, {("All", "Some")})[0].contains == {}


def test_groups_of_people_are_never_parts_of_a_rate():
    rng = np.random.default_rng(2)
    rural = rng.uniform(40, 60, 36)
    cats = {"Total": rural + 5, "Rural": rural, "Urban": rural + 20}
    assert _links(_long(cats, "Literacy %"), {("Total", "Rural")})[0].contains == {}
    assert _links(_long(cats, "Number of literates"), {("Total", "Rural")})[0].contains != {}


def test_parts_that_overlap_are_not_both_kept():
    rng = np.random.default_rng(5)
    a = rng.uniform(60, 70, 36)
    out = _long({"All": np.full(36, 100.0), "A": a, "B": a - 5}, "Number of cases")
    links, _ = _links(out, {("All", "A"), ("All", "B")})
    assert links.contains == {_key(out, "All"): [_key(out, "A")]}


def test_a_rate_from_two_counts():
    rng = np.random.default_rng(3)
    births = rng.integers(1000, 9000, 36)
    hosp = (births * rng.uniform(0.3, 0.9, 36)).astype(int)
    out = _assemble(_frame(Number_of_births=births, Hospital_births_number=hosp,
                           Hospital_births_percent=(hosp / births * 100).round(1), Other_cases=rng.integers(1, 9000, 36)))
    links, _ = _links(out)
    rate, a, b = (_key(out, n) for n in ("Hospital births percent", "Hospital births number", "Number of births"))
    assert links.ratios == {rate: {"numerator": a, "denominator": b, "k": 100}}
    assert {(x["from"], x["role"]) for x in links.arrows if x["kind"] == "ratio"} == {(a, "numerator"), (b, "denominator")}


def test_a_count_is_never_a_ratio_of_the_others():
    rng = np.random.default_rng(4)
    area, per = rng.uniform(100, 900, 36).round(2), rng.uniform(1, 5, 36).round(4)
    out = _assemble(_frame(Rice_area=area, Rice_yield_per_hectare=per, Rice_output=(area * per).round(6)))
    links, _ = _links(out)
    assert list(links.ratios) == [_key(out, "Rice yield per hectare")]


def test_the_build_stores_the_links(client, sector_id, assistant, db):
    
    assistant(FakeAssistant(contains=IHME_CONTAINS))
    status = upload(client, sector_id, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    kinds = [a["kind"] for a in status["summary"]["arrows"]]
    assert kinds.count("sum") == 10 and kinds.count("contains") == 1
    model = saved(db, sector_id).model
    assert len(model["contains"]) == 1 and model["ratios"] == {}


def test_a_rate_finds_its_own_counts_among_many_alike():
    rng, rows = np.random.default_rng(6), []
    for p in range(12):
        for y in range(2):
            for b in range(80):
                n = int(rng.integers(500, 9000))
                k = int(n * rng.uniform(0.2, 0.9))
                rows.append({"State": f"Place {p}", "Year": 2020 + y, "Subject": f"Subject {b}", "Number enrolled": n,
                             "Number passed": k, "Pass percent": round(k / n * 100, 3)})
    out = _assemble(pd.DataFrame(rows))
    links, _ = _links(out)
    assert len(links.ratios) == 80
    for r, x in links.ratios.items():
        assert out.figures[r]["categories"] == out.figures[x["numerator"]]["categories"] == \
            out.figures[x["denominator"]]["categories"]
