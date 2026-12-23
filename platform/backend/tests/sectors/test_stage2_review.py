"""Findings of the stage 2 review, each reproduced first."""
import numpy as np
import pandas as pd
import pytest

from app.llm.client import FakeLlm, LlmReply
from app.modules.sectors import arrows, assistant as rules, figures, reading, whatif
from tests.sectors.conftest import at, saved, upload
from tests.sectors.fake_assistant import FakeAssistant
from tests.sectors.test_levers import _figs, _rates_csv
from tests.sectors.test_links import _assemble, _frame, _links

STATES = ("Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Sikkim")


def _csv(columns, years=range(2012, 2025), states=STATES):
    """columns: {heading: f(state index, year index)}"""
    rows = [",".join(["State", "Year", *columns])]
    rows += [",".join(str(x) for x in (s, y, *(f(i, y - years[0]) for f in columns.values())))
             for i, s in enumerate(states) for y in years]
    return "\n".join(rows).encode()


def _post(client, sector, call, **body):
    r = client.post(f"{at(sector)}/{call}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_1_crossed_categories_are_counted_once():
    rng, rows = np.random.default_rng(1), []
    for p in range(12):
        for y in range(3):
            total = int(rng.integers(8000, 9000))
            cells = {("All levels", "All areas"): total, ("Primary", "All areas"): int(total * .4),
                     ("All levels", "Rural"): int(total * .5), ("Primary", "Rural"): int(total * .2)}
            rows += [{"State": f"Place {p}", "Year": 2020 + y, "Level": a, "Sector": b, "Number of students": v}
                     for (a, b), v in cells.items()]
    out = _assemble(pd.DataFrame(rows))
    links, _ = _links(out, {("All levels", "Primary"), ("All areas", "Rural")})
    web = whatif.Web({"figures": out.figures, "totals": links.totals, "contains": links.contains, "ratios": links.ratios})
    key = {tuple(f["categories"].values()): k for k, f in out.figures.items()}
    base = {key[c]: whatif.Num(float(v)) for c, v in cells.items()}
    bottom, top = key["Primary", "Rural"], key["All levels", "All areas"]
    after = whatif.solve(web, base, {bottom: whatif.Num(base[bottom].value + 100)}).after
    assert after[top].value - base[top].value == pytest.approx(100)


def test_2_the_worst_place_is_never_called_faster_than_most(client, sector_id, assistant, monkeypatch):
    from app.modules.sectors import estimates

    def level(y, t, upto, targets):              # estimates that stay at the latest value while every place rises
        known = y[~np.isnan(y) & (t <= upto)]
        return {m: np.full(len(targets), known[-1]) for m in ("line", "fading")}

    monkeypatch.setattr(estimates, "_trends", level)
    monkeypatch.setattr(estimates, "METHODS", ("line",))
    assistant(FakeAssistant(directions={"": "lower"}))
    data = _csv({"Number of road deaths": lambda i, t: round((500 + 50 * i) * (1.05 - 0.004 * i) ** t),
                 "Number of rail deaths": lambda i, t: round((300 + 20 * i) * (1.05 - 0.004 * i) ** t)})
    long = pd.read_csv(__import__("io").BytesIO(data)).melt(["State", "Year"], var_name="Cause", value_name="Number of deaths")
    both = long.groupby(["State", "Year"], as_index=False)["Number of deaths"].sum().assign(Cause="All")
    upload(client, sector_id, [("d.csv", pd.concat([long, both]).to_csv(index=False).encode())])
    figs = _figs(client, sector_id)
    out = _post(client, sector_id, "levers", place="Bihar", figure=next(k for n, k in figs.items() if n.startswith("All")))
    assert out["levers"] and all(x["status"] == "estimate_ahead" for x in out["levers"])
    assert all("faster than most" not in x["text"] and "estimate already assumes" in x["text"] for x in out["levers"])


def test_3_a_coarse_rate_is_not_linked_by_its_rounding():
    for seed in range(5):
        rng = np.random.default_rng(seed)
        schools = rng.integers(200, 900, 36)
        rooms = rng.choice([2, 3, 3, 3, 4], 36)
        out = _assemble(_frame(Rooms_per_school=rooms, Number_of_schools=schools,
                               Number_of_school_toilets=(schools * (rooms + rng.uniform(-.45, .45, 36))).astype(int)))
        assert _links(out)[0].ratios == {}


def test_4_a_goal_never_asks_to_worsen_a_lever(client, sector_id, assistant):
    assistant(FakeAssistant(steps={"": "services"}, directions={"per doctor": "lower", "treated": "higher", "doctors": "higher"}))
    doctors, treated = (lambda i, t: round((400 + 30 * i) * (1.01 + .002 * i) ** t)), (lambda i, t: round((90000 + 900 * i) * (1.02 + .003 * i) ** t))
    upload(client, sector_id, [("p.csv", _csv({"Number of patients treated": treated, "Number of doctors": doctors,
                                               "Patients treated per doctor": lambda i, t: round(treated(i, t) / doctors(i, t), 4)}))])
    figs = _figs(client, sector_id)
    fig = figs["Patients treated per doctor"]
    now = _post(client, sector_id, "levers", place="Bihar", figure=fig)
    goal = {"value": now["latest"]["value"] * .8, "year": now["year"]}
    out = _post(client, sector_id, "levers", place="Bihar", figure=fig, goal=goal)
    row = next(x for x in out["levers"] if x["short"] == "Number of patients treated")
    assert row["status"] == "works_against" and row["goal"]["label"] == "works_against" and row["goal"]["pace"] is None
    assert "which is worse" in row["goal"]["text"]


def test_5_counts_only_get_the_ten_percent_goal(client, sector_id, assistant):
    assistant(FakeAssistant(directions={"": "higher"}))
    upload(client, sector_id, [("b.csv", _rates_csv())])
    figs = _figs(client, sector_id)
    goals = lambda name: [g["key"] for g in _post(client, sector_id, "levers", place="Bihar", figure=figs[name])["goals"]]  # noqa: E731
    assert goals("Number of hospital births") == ["ten_percent"]
    assert goals("Hospital births percent") == ["best_place", "ten_percent"]


def _whatif_web(**kw):
    units = kw.pop("units", {})
    return whatif.Web({"figures": {k: {"unit": units.get(k, "count")} for k in "abcdrtu"}, **kw})


def test_6_results_that_cannot_be_are_flagged():
    n = lambda v: whatif.Num(float(v))  # noqa: E731
    out = whatif.solve(_whatif_web(contains={"u": ["t"]}), {"t": n(40), "u": n(100)}, {"u": n(5)})
    assert out.below == ["u"]
    web = _whatif_web(units={"r": "percent"}, ratios={"r": {"numerator": "a", "denominator": "b", "k": 100}})
    out = whatif.solve(web, {"a": n(40), "b": n(100), "r": n(40)}, {"a": n(200)})
    assert out.after["r"].value == 100 and out.capped == ["r"]
    crossed = _whatif_web(totals={"t": ["a", "b"], "u": ["a", "c"]})
    base = {"a": n(10), "b": n(10), "c": n(10), "t": n(20), "u": n(20)}
    out = whatif.solve(crossed, base, {"t": n(10), "u": n(20)})
    assert set(out.clash) == {"u"}
    # and an ordinary change flags nothing
    fine = whatif.solve(crossed, base, {"a": n(5)})
    assert not (fine.below or fine.capped or fine.clash)


def test_6_the_answer_says_a_rate_was_held_at_100(client, sector_id, assistant):
    assistant(FakeAssistant())
    upload(client, sector_id, [("b.csv", _rates_csv())])
    figs = _figs(client, sector_id)
    out = _post(client, sector_id, "what-if", place="Bihar",
                changes=[{"figure": figs["Number of hospital births"], "percent": 400}])
    assert any("held at 100%" in x for x in out["notes"])


class _OneBadName(FakeAssistant):
    def chat(self, messages, **kwargs):
        if "| Cursed" in messages[1]["content"]:
            return LlmReply(content="sorry")
        return super().chat(messages, **kwargs)


def test_7_one_unreadable_name_does_not_block_the_others(assistant):
    assistant(_OneBadName())
    names = [f"Figure {i}" for i in range(159)]
    names.insert(60, "Cursed")
    figs = {n: {"name": n, "unit": "count", "measure": "x"} for n in names}
    cache = {}
    out = rules.classify(figs, None, cache)
    assert len(cache) == 159 and out.answers["Cursed"]["step"] is None
    assert out.unread == 1 and out.complete       # nothing a repair could add: said, not retried for ever


def test_8_an_unexpected_error_while_classifying_is_repaired_later(client, sector_id, db, assistant, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("boom")

    assistant(FakeAssistant())
    monkeypatch.setattr(rules, "classify", broken)
    status = upload(client, sector_id, [("b.csv", _rates_csv())])
    assert status["summary"]["classification"]["complete"] is False
    assert saved(db, sector_id).model["missing_answers"] is True
