"""Pattern arrows on a made-up sector (spec §5.8, §8): staff → hospital births → two kinds of deaths, the
two deaths also moved by something not in the file. The true links are found near their strength;
nothing links the two deaths, and nothing runs backwards."""
from datetime import date

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.modules.sectors import whatif
from tests.sectors.conftest import at, saved, upload
from tests.sectors.fake_assistant import FakeAssistant

SECTOR = 7203
STATES = ("Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Sikkim", "Haryana", "Tripura", "Manipur",
          "Rajasthan", "Karnataka", "Mizoram", "Nagaland", "Meghalaya")
STAFF, BIRTHS, INFANT, MATERNAL, RAIN = ("Nurses on duty", "Hospital births rate", "Infant death rate", "Maternal death rate",
                                         "Rainfall index")
STEPS = {"nurses": "resources", "hospital": "coverage", "death": "impact", "rainfall": "background"}
WAYS = {"nurses": "higher", "hospital": "higher", "death": "lower", "rainfall": "neither"}


def made_up(seed=11, years=range(2010, 2025)):
    rng, n, t = np.random.default_rng(seed), len(STATES), len(years)
    own = lambda s: rng.normal(0, s, (n, 1))  # noqa: E731
    yearly = lambda s: np.cumsum(rng.normal(0, s, (1, t)), 1)  # noqa: E731
    noise = lambda s: rng.normal(0, s, (n, t))  # noqa: E731
    staff = own(.4) + yearly(.02) + np.cumsum(noise(.06), 1)
    births = own(.2) + yearly(.02) + .5 * staff + np.cumsum(noise(.04), 1)
    hidden = np.cumsum(noise(.02), 1)
    infant = own(.2) + yearly(.02) - .8 * births + hidden + noise(.01)
    maternal = own(.2) + yearly(.02) - .4 * births + hidden + noise(.01)
    rain = own(.3) + noise(.1)
    cols = {STAFF: 200 * np.exp(staff), BIRTHS: 300 * np.exp(births), INFANT: 40 * np.exp(infant),
            MATERNAL: 9 * np.exp(maternal), RAIN: 50 * np.exp(rain)}
    return pd.DataFrame([{"State": s, "Year": y, **{k: round(float(v[i, j]), 5) for k, v in cols.items()}}
                         for i, s in enumerate(STATES) for j, y in enumerate(years)])


def build(sector, frame, fake):
    from app.llm import client as llm
    from app.main import app
    from app.modules.jobs import service as jobs
    from app.modules.sectors import pipeline

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(jobs._forecast_executor, "submit", lambda fn, *args: fn(*args))
        patch.setattr(pipeline, "today", lambda: date(2026, 12, 22))
        llm.set_client(fake)
        c = TestClient(app)
        status = upload(c, sector, [("m.csv", frame.to_csv(index=False).encode())])
        llm.set_client(None)
    assert status["status"] == "ready", status
    figs = {f["name"]: f["key"] for g in c.get(f"{at(sector)}/filters").json()["figures"] for f in g["items"]}
    return c, figs, status


@pytest.fixture(scope="module")
def made():
    fake = FakeAssistant(steps=STEPS, directions=WAYS)
    return (*build(SECTOR, made_up(), fake), fake)


@pytest.fixture
def model(made, db):
    return saved(db, SECTOR).model


def _arrows(model):
    name = {k: f["name"] for k, f in model["figures"].items()}
    return {(name[a["from"]], name[a["to"]]): a for a in model["arrows"] if a["kind"] == "pattern"}


def test_the_true_links_are_found_near_their_strength(model):
    found = _arrows(model)
    for pair, true in {(STAFF, BIRTHS): .5, (BIRTHS, INFANT): -.8, (BIRTHS, MATERNAL): -.4}.items():
        a = found[pair]
        assert a["strength"] == pytest.approx(true, abs=.2) and a["low"] <= a["strength"] <= a["high"]
        assert a["scale"] == "log" and a["places"] == 16


def test_no_link_between_siblings_backwards_or_twice_over_a_chain(model):
    assert set(_arrows(model)) == {(STAFF, BIRTHS), (BIRTHS, INFANT), (BIRTHS, MATERNAL)}


def test_only_names_that_passed_the_data_are_asked_about(made):
    asked = [t for t in made[3].asked if t.startswith("Ways")]
    assert len(asked) == 1 and RAIN not in asked[0]


def test_the_assistants_no_removes_a_link_the_data_backs(db):
    build(SECTOR + 1, made_up(), FakeAssistant(steps=STEPS, directions=WAYS, ways=[("Nurses", "Hospital")]))
    assert set(_arrows(saved(db, SECTOR + 1).model)) == {(STAFF, BIRTHS)}


def test_without_the_assistant_there_are_no_patterns_and_the_build_is_repaired_later(db):
    build(SECTOR + 2, made_up(), FakeAssistant(down=True))
    model = saved(db, SECTOR + 2).model
    assert _arrows(model) == {} and model["missing_answers"] is True


def test_too_few_places_give_no_pattern(db):
    frame = made_up()
    build(SECTOR + 3, frame[frame["State"].isin(STATES[:7])], FakeAssistant(steps=STEPS, directions=WAYS))
    assert _arrows(saved(db, SECTOR + 3).model) == {}


def test_the_summary_words_a_pattern_as_a_pattern(made):
    row = next(a for a in made[2]["summary"]["arrows"] if a["to"] == INFANT)
    assert row["kind"] == "pattern" and row["text"].startswith(f"Where {BIRTHS} was 10% higher than usual, {INFANT} was usually about ")
    assert row["text"].endswith(f"This is a pattern in past data, not proof that {BIRTHS} causes it.") and "lower (between" in row["text"]


# --- what-if, levers, links ------------------------------------------------------------------------------

def _post(made, call, status=200, **body):
    r = made[0].post(f"{at(SECTOR)}/{call}", json={"place": "Bihar", **body})
    assert r.status_code == status, r.text
    return r.json()


def test_a_change_runs_down_the_chain_with_a_range_and_the_caution(made, model):
    out = _post(made, "what-if", changes=[{"figure": made[1][STAFF], "percent": 10}])
    assert [s["kind"] for s in out["ripple"]] == ["your change", "pattern", "pattern", "pattern"]
    a = _arrows(model)
    moved = {f["name"]: f["years"][0] for f in out["figures"]}
    first = 1.1 ** a[STAFF, BIRTHS]["strength"]
    assert moved[BIRTHS]["change"]["percent"] == pytest.approx((first - 1) * 100, abs=1e-3)
    assert moved[INFANT]["change"]["percent"] == pytest.approx((first ** a[BIRTHS, INFANT]["strength"] - 1) * 100, abs=1e-3)
    y = moved[INFANT]["after"]
    assert y["low"] < y["value"] < y["high"]           # today's value has no range of its own: this one is the pattern's
    assert "likely" in out["ripple"][1]["text"] and "exact" not in out["ripple"][1]["text"]
    assert sum("not proof that" in n for n in out["notes"]) == 3


def test_a_change_bigger_than_ever_seen_is_said(made):
    small = _post(made, "what-if", changes=[{"figure": made[1][STAFF], "percent": 5}])
    big = _post(made, "what-if", changes=[{"figure": made[1][STAFF], "percent": 900}])
    say = lambda out: any("than any place in the files has seen" in n for n in out["notes"])  # noqa: E731
    assert say(big) and not say(small)


def test_levers_say_a_pattern_is_not_proof(made):
    out = _post(made, "levers", figure=made[1][INFANT])
    by = {x["short"]: x for x in out["levers"]}
    assert set(by) == {STAFF, BIRTHS}                  # rainfall isn't linked, and is background anyway
    for x in by.values():
        assert x["basis"] == "pattern"
        if x["gain"]:
            assert "if the past pattern holds" in x["text"] and x["text"].endswith("A pattern is not proof.")
    now = out["latest"]["value"]
    goal = _post(made, "levers", figure=made[1][INFANT], goal={"value": now * .5, "year": out["year"]})["goal"]
    if goal["together"]:
        assert goal["together"]["sentence"].startswith("If the past patterns hold, ")


def test_the_links_table_shows_patterns_apart(made):
    rows = made[0].get(f"{at(SECTOR)}/web").json()["panel"]["rows"]
    assert {r["kind"] for r in rows} == {"Pattern"} and all("not proof that" in r["text"] for r in rows)


# --- the arithmetic -----------------------------------------------------------------------------------------

def _web(**patterns):
    return whatif.Web({"figures": {k: {"unit": "count"} for k in "xyzpt"}, "patterns": patterns, "totals": {"t": ["y", "p"]}})


def _p(figure, b, lo, hi, scale="log"):
    return {"figure": figure, "scale": scale, "strength": b, "low": lo, "high": hi, "widest": 1.0}


def test_a_pattern_feeds_an_exact_total_and_its_doubt_goes_with_it():
    n = lambda v: whatif.Num(float(v))  # noqa: E731
    base = {"x": n(10), "y": n(100), "p": n(50), "t": n(150)}
    out = whatif.solve(_web(y=[_p("x", -.5, -.8, -.2)]), base, {"x": n(20)}).after
    y = 100 * 2 ** -.5
    assert out["y"].value == pytest.approx(y) and out["t"].value == pytest.approx(y + 50)
    assert out["t"].low == pytest.approx(100 * 2 ** -.8 + 50) and out["t"].high == pytest.approx(100 * 2 ** -.2 + 50)


def test_raw_scale_and_two_patterns_into_one_figure():
    n = lambda v: whatif.Num(float(v))  # noqa: E731
    web = _web(y=[_p("x", 2, 1, 3, "raw"), _p("z", -1, -1, -1, "raw")])
    out = whatif.solve(web, {"x": n(10), "z": n(5), "y": n(100)}, {"x": n(12), "z": n(6)}).after["y"]
    assert (out.value, out.low, out.high) == (103, 101, 105)


def test_a_log_pattern_says_nothing_about_zero():
    n = lambda v: whatif.Num(float(v))  # noqa: E731
    out = whatif.solve(_web(y=[_p("x", .5, .4, .6)]), {"x": n(10), "y": n(100)}, {"x": n(0)})
    assert "y" not in out.after and out.silent == ["y"]


def test_patterns_and_exact_links_never_form_a_circle():
    from app.modules.sectors import patterns

    exact = [{"from": "b", "to": "c"}, {"from": "d", "to": "a"}]
    ab, cd = {"from": "a", "to": "b", "tests": {"miss_cut": .3}}, {"from": "c", "to": "d", "tests": {"miss_cut": .2}}
    assert patterns.no_circles([cd, ab], exact) == [ab]
    assert patterns.no_circles([cd, ab], exact[:1]) == [ab, cd]
