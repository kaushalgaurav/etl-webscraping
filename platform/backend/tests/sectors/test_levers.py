"""Which factor to work on, and what a goal would take (spec §5.10)."""
import numpy as np
import pytest

from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant
from tests.sectors.test_whatif import SAMPLE, SECTOR, sample  # noqa: F401 - the module's built sample

MATERNAL = "Maternal disorders"


def ask(sample, figure=MATERNAL, place="Bihar", goal=None, status=200):  # noqa: F811
    c, figs = sample
    r = c.post(f"{at(SECTOR)}/levers", json={"place": place, "figure": figs.get(figure, figure), "goal": goal})
    assert r.status_code == status, r.text
    return r.json()


def test_bihars_order_weighs_size_and_how_far_it_lags(client, sector_id, assistant, monkeypatch):
    """The spec's worked example (§3, §8): straight-line baselines for every part."""
    from app.modules.sectors import estimates

    def last_five(y, t, upto, targets):          # the example's own baseline: a line through the last 5 known years
        ok = ~np.isnan(y) & (t <= upto)
        slope, start = np.polyfit(t[ok][-5:], np.log(y[ok][-5:]), 1)
        return {m: np.exp(start + slope * targets) for m in ("line", "fading")}

    monkeypatch.setattr(estimates, "_trends", last_five)
    monkeypatch.setattr(estimates, "METHODS", ("line",))
    assistant(FakeAssistant())
    upload(client, sector_id, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    figs = {f["categories"]["Cause"]: f["key"] for g in client.get(f"{at(sector_id)}/filters").json()["figures"]
            for f in g["items"]}
    out = client.post(f"{at(sector_id)}/levers", json={"place": "Bihar", "figure": figs[MATERNAL]}).json()
    assert out["year"] == "2028" and len(out["levers"]) == 10
    top = out["levers"][:3]
    assert [x["short"] for x in top] == ["Other direct maternal disorders", "Indirect maternal deaths", "Maternal hemorrhage"]
    assert [round(-x["gain"]["difference"], 3) for x in top] == [0.018, 0.014, 0.013]
    assert top[0]["text"] == (
        "Other direct maternal disorders: almost flat in Bihar (−1% a year) while the best quarter of states cut it "
        "7.7% a year. At that pace, Maternal disorders in Bihar would be 0.0184 points lower in 2028 than estimated.")
    assert top[2]["pace"]["place"] == pytest.approx(-7.4, abs=0.05)


def test_the_contests_own_baselines_rank_the_levers_too(sample):  # noqa: F811
    # The fading trend won for all three. Bihar's haemorrhage is expected to slow from 7.4% to about 4.8% a year, so
    # the best quarter's steady 10.8% gains most there (0.027 points, against 0.018 and 0.008).
    top = ask(sample)["levers"][:3]
    assert [x["short"] for x in top] == ["Maternal hemorrhage", "Other direct maternal disorders", "Indirect maternal deaths"]


def test_levers_are_the_deepest_parts_only(sample):  # noqa: F811
    out = ask(sample, "Maternal and neonatal disorders")
    names = [x["short"] for x in out["levers"]]
    assert MATERNAL not in names and "Maternal hemorrhage" in names and len(names) == 10


def test_a_place_already_faster_than_most_is_said_so(sample):  # noqa: F811
    c, figs = sample
    states = next(p for p in c.get(f"{at(SECTOR)}/filters").json()["places"] if p["level"] == "state")["items"]
    ahead = [x for s in states[:8] for x in ask(sample, place=s["name"])["levers"] if x["status"] == "already_ahead"]
    assert ahead and all(x["gain"] is None and "already improving faster than most states" in x["text"] for x in ahead)


def test_a_goal_says_the_pace_each_lever_needs(sample):  # noqa: F811
    out = ask(sample, goal={"value": 0.251, "year": "2028"})
    goal = out["goal"]
    assert round(goal["needed_percent"]) == -36 and goal["met_by_estimates"] is False
    assert {x["goal"]["label"] for x in out["levers"]} <= {"best_quarter", "fastest", "faster_than_any", "not_enough"}
    small = next(x for x in out["levers"] if x["short"] == "Ectopic pregnancy")
    assert small["goal"]["label"] == "not_enough" and "not enough even if it fell to zero" in small["goal"]["text"]
    # the pace asked for really reaches the goal
    c, figs = sample
    hem = next(x for x in out["levers"] if x["short"] == "Maternal hemorrhage")
    if hem["goal"]["pace"] is not None:
        value = c.post(f"{at(SECTOR)}/view", json={"figure": hem["figure"], "place": "Bihar"}).json()["cards"][0]["value"]
        r = c.post(f"{at(SECTOR)}/what-if", json={"place": "Bihar", "changes": [
            {"figure": hem["figure"], "value": value * (1 + hem["goal"]["pace"] / 100) ** 5, "from_year": "2028"}]}).json()
        assert next(f for f in r["figures"] if f["short"] == MATERNAL)["years"][0]["after"]["value"] == \
            pytest.approx(0.251, abs=1e-3)
    together = goal["together"]
    assert together["reaches"] == (together["value"] <= 0.251)


def test_a_goal_the_estimates_already_reach(sample):  # noqa: F811
    out = ask(sample, goal={"value": 0.38, "year": "2028"})
    assert out["goal"]["met_by_estimates"] is True and all(x["goal"] is None for x in out["levers"])
    assert ask(sample, goal={"value": 0.5, "year": "2028"})["goal"]["met_now"] is True


def test_ready_made_goals_are_all_better_than_now(sample):  # noqa: F811
    out = ask(sample)
    assert [g["key"] for g in out["goals"]] == ["india", "best_place", "ten_percent"]
    assert all(g["value"] < out["latest"]["value"] for g in out["goals"])
    assert out["goals"][0]["value"] == pytest.approx(0.251, abs=5e-4)


@pytest.mark.parametrize("bad", [{"value": -1, "year": "2028"}, {"value": 101, "year": "2028"}, {"value": 0.2, "year": "2020"}])
def test_impossible_goals_are_refused(sample, bad):  # noqa: F811
    ask(sample, goal=bad, status=422)


def test_a_figure_nothing_leads_into_says_so(sample):  # noqa: F811
    out = ask(sample, "Maternal hemorrhage")
    assert out["levers"] == [] and "leads into" in out["reason"]


def _rates_csv(seed=1, places=("Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Sikkim")):
    rng, rows = np.random.default_rng(seed), ["State,Year,Number of births,Number of hospital births,Hospital births percent"]
    for i, p in enumerate(places):
        births, share = 5000 + 400 * i, 0.3 + 0.02 * i
        for y in range(2012, 2025):
            b = births * 1.01 ** (y - 2012) * rng.uniform(0.995, 1.005)
            h = b * min(0.95, share * (1.01 + 0.004 * i) ** (y - 2012))
            rows.append(f"{p},{y},{int(b)},{int(h)},{int(h) / int(b) * 100:.4f}")
    return "\n".join(rows).encode()


def _figs(client, sector):
    return {f["name"]: f["key"] for g in client.get(f"{at(sector)}/filters").json()["figures"] for f in g["items"]}


def test_background_figures_are_not_things_to_work_on(client, sector_id, assistant):
    assistant(FakeAssistant(steps={"number of births": "background", "hospital": "coverage"},
                            directions={"number of births": "neither", "hospital": "higher"}))
    upload(client, sector_id, [("b.csv", _rates_csv())])
    figs = _figs(client, sector_id)
    out = client.post(f"{at(sector_id)}/levers", json={"place": "Bihar", "figure": figs["Hospital births percent"]}).json()
    assert [x["name"] for x in out["levers"]] == ["Number of hospital births"]
    lever = out["levers"][0]
    assert lever["status"] == "helps" and lever["gain"]["difference"] > 0 and "raised it" in lever["text"]


def test_without_a_known_direction_a_goal_gives_it(client, sector_id, assistant):
    assistant(FakeAssistant(down=True))
    upload(client, sector_id, [("b.csv", _rates_csv())])
    figs = _figs(client, sector_id)
    body = {"place": "Bihar", "figure": figs["Hospital births percent"]}
    out = client.post(f"{at(sector_id)}/levers", json=body).json()
    assert out["levers"] == [] and "goal" in out["reason"]
    out = client.post(f"{at(sector_id)}/levers", json={**body, "goal": {"value": 60, "year": "2028"}}).json()
    assert [x["name"] for x in out["levers"]] == ["Number of hospital births"]      # the base is left out
    assert out["levers"][0]["goal"]["pace"] > 0
