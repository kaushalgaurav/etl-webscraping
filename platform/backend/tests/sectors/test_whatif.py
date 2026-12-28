"""The what-if (spec §5.9): changed figures keep the person's value, and the exact arrows carry the
change on, step by step. No model runs."""
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.modules.sectors import whatif
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import IHME_CONTAINS, FakeAssistant

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
SECTOR = 7202


@pytest.fixture(scope="module")
def sample():
    from app.llm import client as llm
    from app.main import app
    from app.modules.jobs import service as jobs
    from app.modules.sectors import pipeline

    patch = pytest.MonkeyPatch()
    patch.setattr(jobs._forecast_executor, "submit", lambda fn, *args: fn(*args))
    patch.setattr(pipeline, "today", lambda: date(2026, 12, 22))
    llm.set_client(FakeAssistant(contains=IHME_CONTAINS))
    c = TestClient(app)
    assert upload(c, SECTOR, [("ihme_data.xlsx", SAMPLE.read_bytes())])["status"] == "ready"
    llm.set_client(None)
    patch.undo()
    figs = {f["categories"]["Cause"]: f["key"] for g in c.get(f"{at(SECTOR)}/filters").json()["figures"]
            for f in g["items"]}
    yield c, figs


def ask(sample, changes, status=200, **extra):
    c, figs = sample
    body = {"place": "Bihar", "changes": [{**x, "figure": figs.get(x["figure"], x["figure"])} for x in changes], **extra}
    r = c.post(f"{at(SECTOR)}/what-if", json=body)
    assert r.status_code == status, r.text
    return r.json()


def after(out, name, period="2023"):
    f = next(f for f in out["figures"] if f["short"] == name)
    return next(y for y in f["years"] if y["period"] == period)


def test_thirty_percent_less_haemorrhage_in_bihar(sample):
    out = ask(sample, [{"figure": "Maternal hemorrhage", "percent": -30, "from_year": "2023"}])
    y = after(out, "Maternal disorders")
    assert y["before"]["text"] == "0.390%" and y["after"]["text"] == "0.353%"
    assert [s["text"] for s in out["ripple"]] == [
        "Maternal hemorrhage −30% (your change)",
        "Maternal disorders −9.6% (exact: Maternal hemorrhage is one of its parts)",
        "Maternal and neonatal disorders −0.9% (exact: Maternal disorders is part of it)"]
    assert [y["period"] for y in out["figures"][0]["years"]] == ["2023", "2024", "2025", "2026", "2027", "2028"]
    big = after(out, "Maternal and neonatal disorders")
    fell = after(out, "Maternal disorders")
    assert big["before"]["value"] - big["after"]["value"] == pytest.approx(
        fell["before"]["value"] - fell["after"]["value"], abs=1e-6)


def test_the_same_cut_in_sepsis_moves_less(sample):
    out = ask(sample, [{"figure": "Maternal sepsis and other maternal infections", "percent": -30}])
    assert after(out, "Maternal disorders")["after"]["text"] == "0.382%"


def test_a_change_from_an_estimate_year_leaves_earlier_years_alone(sample):
    out = ask(sample, [{"figure": "Maternal hemorrhage", "value": 0.05, "from_year": "2026"}])
    assert out["year"] == "2026" and [y["period"] for y in out["figures"][0]["years"]] == ["2026", "2027", "2028"]
    y = after(out, "Maternal hemorrhage", "2027")
    assert y["after"]["text"] == "0.0500%" and y["after"]["low"] == y["after"]["high"] == y["after"]["value"]
    m = after(out, "Maternal disorders", "2027")
    assert m["after"]["low"] <= m["after"]["value"] <= m["after"]["high"]


def test_changing_a_total_shares_it_over_its_parts(sample):
    out = ask(sample, [{"figure": "Maternal disorders", "percent": -20}])
    parts = [f for f in out["figures"] if f["how"] == "shared"]
    assert len(parts) == 10 and all(f["years"][0]["change"]["percent"] == pytest.approx(-20) for f in parts)
    assert any("in proportion" in n for n in out["notes"])
    assert after(out, "Maternal and neonatal disorders")["change"]["percent"] < 0


def test_a_part_the_person_also_set_keeps_its_value(sample):
    out = ask(sample, [{"figure": "Maternal disorders", "percent": -20}, {"figure": "Maternal hemorrhage", "percent": 0}])
    total = after(out, "Maternal disorders")["after"]["value"]
    hem = after(out, "Maternal hemorrhage")
    assert hem["after"]["value"] == hem["before"]["value"]
    others = [y["after"]["value"] for f in out["figures"] if f["how"] == "shared" for y in f["years"] if y["period"] == "2023"]
    assert sum(others) + hem["after"]["value"] == pytest.approx(total, rel=1e-3)


def test_the_chart_shows_before_and_after(sample):
    out = ask(sample, [{"figure": "Maternal hemorrhage", "percent": -30}])
    assert [p["figures"] for p in out["panels"]] == [[sample[1]["Maternal hemorrhage"]], [sample[1]["Maternal disorders"]]]
    panel = out["panels"][0]
    assert panel["renderer"] == "apexcharts" and [s["name"] for s in panel["option"]["series"]] == ["Actual", "Before", "After"]


@pytest.mark.parametrize("changes", [
    [{"figure": "nope", "percent": 1}],
    [{"figure": "Maternal hemorrhage"}],
    [{"figure": "Maternal hemorrhage", "percent": 1, "value": 1}],
    [{"figure": "Maternal hemorrhage", "percent": -101}],
    [{"figure": "Maternal hemorrhage", "value": 101}],
    [{"figure": "Maternal hemorrhage", "value": -1}],
    [{"figure": "Maternal hemorrhage", "percent": 5, "from_year": "2015"}],
    [{"figure": "Maternal hemorrhage", "percent": 5}, {"figure": "Maternal hemorrhage", "percent": 6}],
    [],
])
def test_changes_that_make_no_sense_are_refused(sample, changes):
    ask(sample, changes, status=422)


# --- the arithmetic on a made-up web --------------------------------------------------------------

def _web(**kw):
    return whatif.Web({"figures": {k: {"unit": "count"} for k in "abcrtu"}, **kw})


def _n(v):
    return whatif.Num(v)


def test_a_ratio_follows_both_its_counts():
    web = _web(ratios={"r": {"numerator": "a", "denominator": "b", "k": 100}})
    base = {"a": _n(50.0), "b": _n(100.0), "r": _n(50.0)}
    assert whatif.solve(web, base, {"a": _n(60.0)}).after["r"].value == pytest.approx(60)
    assert whatif.solve(web, base, {"b": _n(200.0)}).after["r"].value == pytest.approx(25)
    # an estimated rate that isn't exactly a ÷ b moves by the same share, and a change of nothing moves nothing
    base["r"] = _n(48.0)
    assert whatif.solve(web, base, {"a": _n(50.0)}).after["r"].value == pytest.approx(48)


def test_a_chain_is_counted_once():
    web = _web(totals={"t": ["a", "b"]}, contains={"u": ["t"]})
    base = {"a": _n(10.0), "b": _n(20.0), "t": _n(30.0), "u": _n(100.0)}
    out = whatif.solve(web, base, {"a": _n(5.0), "b": _n(15.0)}).after
    assert out["t"].value == 20 and out["u"].value == 90


def test_a_nested_total_keeps_the_grandchild_the_person_set():
    web = _web(totals={"t": ["r", "c"], "r": ["a", "b"]})
    base = {"a": _n(10.0), "b": _n(10.0), "r": _n(20.0), "c": _n(20.0), "t": _n(40.0)}
    out = whatif.solve(web, base, {"t": _n(20.0), "a": _n(8.0)}).after
    assert out["r"].value == 10 and out["c"].value == 10 and out["a"].value == 8 and out["b"].value == 2


def test_parts_set_above_their_total_are_said_not_to_fit():
    web = _web(totals={"t": ["a", "b"]})
    base = {"a": _n(10.0), "b": _n(20.0), "t": _n(30.0)}
    out = whatif.solve(web, base, {"t": _n(5.0), "a": _n(9.0)})
    assert out.after["b"].value == 0 and out.clash == ["t"]


def test_the_sample_has_no_patterns_because_every_figure_is_on_one_step(sample):
    rows = sample[0].get(f"{at(SECTOR)}/web").json()["panel"]["rows"]
    assert rows and all(r["kind"] == "Exact" for r in rows)
