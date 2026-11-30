"""The model-written report paragraph, behind the number guard (Plan 2, Task 3)."""
import pytest

from app.core.config import settings
from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply, LlmUnavailable
from app.modules.workflows.etl.narrative import model_summary

FACTS = {"diff": {"first_run": False, "new_periods": ["2024-2025 UpToDecember"],
                  "kpi_changes": [{"metric_name": "Institutional Deliveries", "previous": 100.0,
                                   "current": 106.2, "change_pct": 6.2}]},
         "headlines": [{"metric_name": "Institutional Deliveries", "value": 106.2, "unit": "%"}]}


@pytest.fixture
def fake(monkeypatch):
    def use(*replies):
        client = FakeLlm(list(replies))
        llm_client.set_client(client)
        return client
    yield use
    llm_client.set_client(None)


def test_summary_used_when_numbers_check_out(fake):
    text = ("New data arrived for 2024-2025 UpToDecember. Institutional deliveries rose "
            "6.2% to 106.2.")
    client = fake(LlmReply(content=text))
    assert model_summary(FACTS) == text
    system = client.calls[0][0]
    assert system["role"] == "system" and "Use only numbers present in the facts" in system["content"]
    assert "106.2" in client.calls[0][-1]["content"]


def test_summary_dropped_on_invented_number(fake, caplog):
    fake(LlmReply(content="Institutional deliveries rose 9.7% this quarter."))
    assert model_summary(FACTS) is None
    assert "9.7%" in caplog.text


def test_report_falls_back_when_model_unavailable(fake):
    fake(LlmUnavailable("down"))
    assert model_summary(FACTS) is None


def test_setting_off_skips_model(fake, monkeypatch):
    client = fake()
    monkeypatch.setattr(settings, "llm_report_summary", False)
    assert model_summary(FACTS) is None
    assert client.calls == []


def test_real_client_in_tests_has_no_key():
    llm_client.set_client(None)
    with pytest.raises(LlmUnavailable):
        llm_client.get_client().chat([{"role": "user", "content": "x"}], purpose="t")


def test_report_summary_section_puts_model_paragraph_first(db):
    from tests.workflows.test_report import _ctx
    from app.modules.workflows import snapshots
    from app.modules.workflows.etl.report import build_sections, headline_facts, summary_text
    from app.modules.workflows.snapshots import MetricRow

    ctx = _ctx(db, 1601)
    snapshots.write_snapshots(db, ctx.run, [
        MetricRow("KPI-01", "Total Population", "india", None, "India", "all", 0,
                  9_000_000.0, "persons", "dashboard", {"available": True})])
    frame = snapshots.load_run_frame(db, ctx.run.id)
    diff = {"first_run": True, "latest_period": "all", "sources": {}, "kpi_changes": [],
            "findings": [], "new_periods": []}
    facts = headline_facts(ctx, diff, frame)
    assert facts == [{"metric_key": "KPI-01", "metric_name": "Total Population",
                      "value": 9_000_000.0, "unit": "persons", "period": "all",
                      "previous_period_value": None}]
    summary = next(s for s in build_sections(ctx, diff, frame, model_text="Model words.")
                   if s.title == "Summary")
    assert summary.paragraphs == ["Model words.", summary_text(diff)]
    plain = next(s for s in build_sections(ctx, diff, frame) if s.title == "Summary")
    assert plain.paragraphs == [summary_text(diff)]

