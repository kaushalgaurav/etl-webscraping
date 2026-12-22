"""The assistant reads names and picks from lists; code checks every answer (spec §5.8, §5.13)."""
from datetime import timedelta
from pathlib import Path

import pandas as pd

from app.llm.client import FakeLlm, LlmReply
from app.models import Job
from app.models.common import utcnow
from app.modules.sectors import assistant as rules
from app.modules.sectors import repair
from tests.sectors.conftest import DATA, at, saved, upload
from tests.sectors.fake_assistant import IHME_CONTAINS, FakeAssistant

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
CSV = b"State,Year,Trained staff,Yield\nBihar,2020,50,3.5\nKerala,2020,90,4.5\n"


def _fig(name, unit="percent", measure="Coverage %"):
    return {"name": name, "unit": unit, "measure": measure}


def test_steps_and_directions_are_cached_by_name_unit_and_topic(assistant):
    fake = assistant(FakeAssistant(steps={"births": "coverage"}, directions={"births": "higher"}))
    cache = {}
    figs = {"a": _fig("Hospital births %")}
    out = rules.classify(figs, "health", cache)
    assert out.complete and out.answers["a"] == {"step": "coverage", "direction": "higher"}
    assert rules.classify(figs, "health", cache).answers == out.answers and len(fake.asked) == 1
    rules.classify(figs, "climate", cache)
    assert len(fake.asked) == 2


def test_answers_outside_the_lists_are_not_used(assistant):
    assistant(FakeLlm([LlmReply(content='{"answers": [{"id": 1, "step": "magic", "direction": "sideways"},'
                                        '{"id": 2, "step": "Impact!", "direction": "down"},'
                                        '{"id": 99, "step": "impact", "direction": "lower"}]}')]))
    out = rules.classify({"a": _fig("X"), "b": _fig("Y")}, None, {})
    assert out.answers == {"a": {"step": None, "direction": None}, "b": {"step": None, "direction": None}}


def test_with_the_assistant_down_nothing_is_cached_and_it_is_said(assistant):
    assistant(FakeAssistant(down=True))
    cache = {}
    out = rules.classify({"a": _fig("X")}, None, cache)
    assert not out.complete and out.answers["a"] == {"step": None, "direction": None} and cache == {}


def test_a_unit_is_checked_against_the_values(assistant):
    figs = {"a": _fig("Share", "number", "Reach"), "b": _fig("Staff", "number", "Staff on roll")}
    values = pd.DataFrame({"figure_key": ["a", "a", "b"], "value": [40.0, 180.0, 12.0]})
    assistant(FakeAssistant(units={"Reach": "percent", "Staff on roll": "count"}))
    out = rules.units(figs, values, None, {})
    assert out.answers == {"b": "count"}          # a "percent" of 180 is refused


def test_a_build_keeps_the_answers_and_a_rebuild_does_not_ask_again(client, sector_id, db, assistant):
    fake = assistant(FakeAssistant(contains=IHME_CONTAINS))
    status = upload(client, sector_id, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    assert status["summary"]["classification"] == {"complete": True, "note": None}
    model = saved(db, sector_id).model
    assert all(f["step"] == "impact" and f["direction"] == "lower" for f in model["figures"].values())
    asked = len(fake.asked)
    client.post(f"{at(sector_id)}/rebuild")
    assert len(fake.asked) == asked


def test_an_assistant_unit_does_not_change_the_figures_key(client, sector_id, db, assistant):
    assistant(FakeAssistant(down=True))
    upload(client, sector_id, [("a.csv", CSV)])
    before = saved(db, sector_id).model["figures"]
    assistant(FakeAssistant(units={"Trained staff": "count", "Yield": "index"}))
    client.post(f"{at(sector_id)}/rebuild")
    db.expire_all()
    after = saved(db, sector_id).model["figures"]
    assert set(before) == set(after) and "index" in {f["unit"] for f in after.values()}


def test_a_build_without_the_assistant_works_and_repairs_itself(client, sector_id, db, assistant):
    fake = assistant(FakeAssistant(down=True))
    status = upload(client, sector_id, [("a.csv", CSV)])
    assert status["current_build"]["status"] == "succeeded"
    assert status["summary"]["classification"]["note"] == \
        "Some figures couldn't be classified yet; trying again automatically."
    now = utcnow()
    assert DATA[sector_id] in repair.tick(db, now)                          # still down: one repair, then wait
    assert DATA[sector_id] not in repair.tick(db, now + timedelta(hours=1))
    fake.down = False
    assert DATA[sector_id] in repair.tick(db, now + timedelta(hours=7))
    db.expire_all()
    sector = saved(db, sector_id)
    assert sector.model["missing_answers"] is False
    assert db.get(Job, sector.last_job_id).result["request"]["reason"] == "repair"
    assert DATA[sector_id] not in repair.tick(db, now + timedelta(hours=20))


def test_a_reply_in_the_wrong_shape_is_never_kept_as_a_no(assistant):
    """The real model once wrote `answer` for `yes`; it must be asked again, not stored as "no"."""
    pair = ("Crops", "Rice", "Area", "number")
    wrong, right = '{"answers": [{"id": 1, "answer": true}]}', '{"answers": [{"id": 1, "yes": true}]}'
    cache = {}
    assistant(FakeLlm([LlmReply(content=wrong), LlmReply(content=wrong)]))
    out = rules.part_of([pair], None, cache)
    assert out.unread == 1 and cache == {}
    assistant(FakeLlm([LlmReply(content=wrong), LlmReply(content=right)]))
    assert rules.part_of([pair], None, cache).answers == {pair: True}


def test_a_figure_the_reply_skips_is_asked_about_again(assistant):
    assistant(FakeLlm([LlmReply(content='{"answers": [{"id": 1, "step": "impact", "direction": "lower"}]}'),
                       LlmReply(content='{"answers": [{"id": 1, "step": "coverage", "direction": "higher"}]}')]))
    out = rules.classify({"a": _fig("X"), "b": _fig("Y")}, None, {})
    assert out.complete and out.answers["a"]["step"] == "impact" and out.answers["b"]["step"] == "coverage"
