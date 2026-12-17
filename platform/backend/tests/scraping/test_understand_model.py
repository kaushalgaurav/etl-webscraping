import io
import json

import pandas as pd

from app.core.config import settings
from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.modules.scraping import staging, understand, understand_model
from app.modules.scraping.items import TableItem
from app.modules.uploads import reading, service, storage
from tests.web_warehouse.helpers import new_survey  # noqa: F401


class Finding:
    def __init__(self, df, title="Beds"):
        self.df, self.title, self.suggested = df, title, "keep"
        self.signals = staging.staged_table(TableItem("file_table", title, {}, df.copy())).signals


def odd_year():
    return pd.DataFrame({"State": ["Bihar", "Bihar"], "District": ["Patna", "Gaya"],
                         "Sess.": ["2019", "2019"], "Beds": ["1", "2"]})


def reply(**choices):
    return LlmReply(content=json.dumps({"choices": choices}))


def run(findings, fake, monkeypatch, max_calls=20):
    monkeypatch.setattr(settings, "scrape_suggest_choices", True)
    monkeypatch.setattr(settings, "scrape_suggest_choices_max", max_calls)
    llm_client.set_client(fake)
    try:
        return understand_model.complete(findings, lambda f: f.df)
    finally:
        llm_client.set_client(None)


def test_open_year_filled_by_assistant(monkeypatch):
    f = Finding(odd_year())
    assert f.signals["proposal"]["needs"] == ["year"]
    assert run([f], FakeLlm([reply(year_column="Sess.")]), monkeypatch) == 1
    p = f.signals["proposal"]
    assert p["choices"]["year_column"]["how"] == "assistant" and p["needs"] == []
    assert p["years"] == ["2019"]


def test_answer_naming_missing_column_dropped(monkeypatch):
    f = Finding(odd_year())
    run([f], FakeLlm([reply(year_column="Nope")]), monkeypatch)
    assert f.signals["proposal"]["needs"] == ["year"]
    assert "year_column" not in f.signals["proposal"]["choices"]


def test_answer_with_non_year_column_dropped(monkeypatch):
    f = Finding(odd_year())
    run([f], FakeLlm([reply(year_column="Beds")]), monkeypatch)
    assert f.signals["proposal"]["needs"] == ["year"]


def test_no_client_leaves_needs(monkeypatch):
    f = Finding(odd_year())
    monkeypatch.setattr(settings, "scrape_suggest_choices", True)
    llm_client.set_client(None)   # the test key is empty: the real client is unavailable
    understand_model.complete([f], lambda x: x.df)
    assert f.signals["proposal"]["needs"] == ["year"]


def test_cap(monkeypatch):
    fs = [Finding(odd_year()) for _ in range(3)]
    fake = FakeLlm([reply(), reply(), reply()])
    assert run(fs, fake, monkeypatch, max_calls=2) == 2 and len(fake.calls) == 2


def test_not_called_when_rules_settled_everything(monkeypatch):
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "Beds": ["1", "2"]})
    f = Finding(df, "Bihar beds 2023")
    assert f.signals["proposal"]["needs"] == []
    assert run([f], FakeLlm([]), monkeypatch) == 0


def test_setting_off_does_nothing(monkeypatch):
    f = Finding(odd_year())
    assert understand_model.complete([f], lambda x: x.df) == 0


def test_model_error_does_not_fail_reading(db, monkeypatch):
    content = b"State,District,Sess.,Beds\nBihar,Patna,2019,1\nBihar,Gaya,2019,2\n"
    monkeypatch.setattr(settings, "scrape_suggest_choices", True)
    llm_client.set_client(FakeLlm([RuntimeError("boom")]))
    try:
        batch, files = service.create_batch(db, [{"name": "b.csv", "size": len(content)}])
        storage.save_local(files[0], io.BytesIO(content), 10_000_000)
        service.start(db, batch.key)
        reading.run_read(db, batch.key, lambda _m: None)
    finally:
        llm_client.set_client(None)
    tables = service.manifest(db, batch.key)["tables"]
    assert len(tables) == 1 and tables[0]["signals"]["proposal"]["needs"] == ["year"]


def test_assistant_cannot_invent_a_state_or_year(monkeypatch):
    f = Finding(odd_year().drop(columns=["State"]), "Beds")
    f.signals["proposal"]["needs"] = ["state", "year"]
    run([f], FakeLlm([reply(state_name="Bihar", year="2019")]), monkeypatch)
    p = f.signals["proposal"]
    assert p["needs"] == ["state", "year"] and "year" not in p["choices"]
    assert p["choices"].get("state_name", {}).get("how") != "assistant"


def test_assistant_cannot_clear_the_year_need_with_the_chosen_column():
    """Review: when the year labels can't be spread safely, echoing the chosen Year column cleared the need."""
    names = ["Patna", "Gaya", "Nalanda", "Gaya", "Bhojpur", "Patna", "Gaya", "Nalanda", "Bhojpur"]
    rows = [["Bihar", n, "", "1"] for n in names]
    rows[0][2], rows[5][2] = "2000", "2001"
    df = pd.DataFrame(rows, columns=["State", "District", "Year", "Cases"])
    p = understand.propose(df, "Malaria cases")
    assert "year" in p["needs"]
    after = understand_model._apply(df, p, understand_model.Answer(choices={"year_column": "Year"}))
    assert "year" in after["needs"] and after["choices"]["year_column"]["how"] == "rule"


def test_a_district_column_the_assistant_picks_still_needs_the_state():
    # review 2026-12-16: the proposal then had neither a state nor a need, and Save refused it
    df = pd.DataFrame({"Area": ["Patna", "Gaya", "Nalanda"], "Beds": ["1", "2", "3"]})
    proposal = {"choices": {"year": {"value": "2023", "how": "rule", "evidence": "x"},
                            "columns": {"value": ["Beds"], "how": "rule", "evidence": "x"}},
                "needs": ["place_column"], "years": ["2023"], "part_note": None}
    out = understand_model._apply(df, proposal, understand_model.Answer(choices={"place_column": "Area"}))
    assert out["choices"]["place_column"]["value"] == "Area" and out["needs"] == ["state"]


def test_year_headed_columns_are_not_taken_as_plain_figures():
    df = pd.DataFrame({"District": ["Patna", "Gaya"], "2019": ["1", "2"], "2020": ["3", "4"]})
    proposal = {"choices": {"place_column": {"value": "District", "how": "rule", "evidence": "x"},
                            "state_name": {"value": "Bihar", "how": "rule", "evidence": "x"}},
                "needs": ["columns"], "years": [], "part_note": None}
    out = understand_model._apply(df, proposal, understand_model.Answer(choices={"columns": ["2019", "2020"]}))
    assert "columns" not in out["choices"] and out["needs"] == ["columns"]
