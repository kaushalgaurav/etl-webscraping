"""Predictive estimates ("Looking ahead"), end to end on a survey built by the real upload path:
upload → Save → Clean → master → Merge → (estimates queued by the merge) → Dashboard.
The Chronos worker is a fake: by default each series is answered "last value, 10% either side"."""
from datetime import date

import pandas as pd
import pytest

from app.core.config import settings
from app.models import DashForecast, DashForecastRun
from app.modules.dashboard import context as dashboard_context
from app.modules.forecast import estimate, runner, series
from app.modules.forecast.runner import ForecastUnavailable
from tests.e2e import flow
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import census

YEARS = ("2014-15", "2015-16", "2016-17", "2017-18", "2018-19", "2019-20")
BIHAR = ("Patna", "Gaya", "Nalanda", "Muzaffarpur", "Bhagalpur", "Darbhanga")
KERALA = ("Thrissur", "Wayanad", "Kozhikode")
COUNT = "high risk pregnancies"          # a name the dictionary knows as a count per year


def pregnancies_csv(years=YEARS, *, jump_at: str | None = None, count_name="High risk pregnancies",
                    rate_name="Coverage %") -> bytes:
    """State, District, Year, a count (+5 a year; ×10 from `jump_at` on = a recording break) and Coverage %."""
    rows = [f"State,District,Year,{count_name},{rate_name}"]
    for state, districts in (("Bihar", BIHAR), ("Kerala", KERALA)):
        for d, district in enumerate(districts):
            for y, year in enumerate(years):
                n = 100 + 10 * d + 5 * y
                if jump_at and years.index(year) >= years.index(jump_at):
                    n *= 10
                rows.append(f"{state},{district},{year},{n},{min(95, 40 + 2 * d + 3 * y)}")
    return "\n".join(rows).encode()


def build_survey(client, years=YEARS, **kw) -> int:
    s = new_survey()
    census(s)
    _, merged = flow.upload_to_merge(client, {"beds.csv": pregnancies_csv(years, **kw)}, s)
    assert merged["status"] == "succeeded", merged
    return s


def view(client, s, **filters) -> dict:
    answer = client.post(f"/dashboards/{s}/view", json={"filters": filters})
    assert answer.status_code == 200, answer.text
    return answer.json()


def status(client, s) -> dict:
    answer = client.get(f"/dashboards/{s}/forecast")
    assert answer.status_code == 200, answer.text
    return answer.json()


def rerun(client, s, expect="succeeded") -> dict:
    """POST /dashboards/{id}/forecast and the job behind it."""
    answer = client.post(f"/dashboards/{s}/forecast")
    assert answer.status_code == 202, answer.text
    job = client.get(f"/jobs/{answer.json()['job_id']}").json()
    assert job["status"] == expect, job
    dashboard_context.invalidate(s)
    return job


def panels(client, s, **filters) -> dict[str, dict]:
    return {p["title"].split(" · ")[-1].lower(): p for p in view(client, s, **filters)["sections"]["ahead"]}


def answer_with(backend):
    runner.set_backend(backend)


def scaled(lo, mid, hi):
    """A model that answers each series with its last value times these factors."""
    def backend(frame, timeout):
        rows = []
        for item, part in frame.groupby("item_id"):
            last = float(part["target"].iloc[-1])
            rows += [{"item_id": item, "step": k, "lo": lo * last, "mid": mid * last, "hi": hi * last}
                     for k in (1, 2)]
        return pd.DataFrame(rows, columns=["item_id", "step", "lo", "mid", "hi"]), False
    return backend


# --- the merge queues the estimates, the Dashboard shows them -------------------------------------

def test_a_merge_queues_estimates_and_the_dashboard_shows_them(client, fake_backend):
    s = build_survey(client)
    got = status(client, s)
    assert got["status"] == "succeeded" and got["up_to_date"] is True
    assert got["counts"]["estimated"] == 24 and got["counts"]["irregular"] == 0     # 2 figures × (India + 2 states + 9 districts)

    out = view(client, s, state="Bihar")
    assert out["ahead"]["status"] == "ready" and out["ahead"]["footnote"] == estimate.FOOTNOTE
    shown = panels(client, s, state="Bihar")
    assert set(shown) == {"high risk pregnancies", "coverage %"}
    for p in shown.values():
        assert p["type"] == "estimate" and p["renderer"] == "apexcharts"
        assert p["sentence"].startswith("Estimate for 2020-2021")
        assert [x["name"] for x in p["option"]["series"]] == ["Actual", "Estimate", "Likely low", "Likely high"]


def test_the_last_actual_is_the_number_on_the_card_and_the_range_surrounds_the_estimate(client, db, fake_backend):
    s = build_survey(client)
    run = db.query(DashForecastRun).filter_by(survey_id=s).one()
    rows = db.query(DashForecast).filter_by(run_id=run.id, place_key="s:Bihar", status="ok").all()
    assert {r.target for r in rows} == {"2020-2021", "2021-2022"}
    for r in rows:
        assert r.low <= r.value <= r.high
    count_rows = sorted((r for r in rows if r.figure_key.endswith(":high_risk_pregnancies")
                         or "pregnanc" in r.figure_key.lower()), key=lambda r: r.step)
    # Bihar's six districts in 2019-20: 100 + 10d + 25
    assert count_rows[0].history[-1][1] == sum(125 + 10 * d for d in range(6))


def test_india_state_and_district_levels_each_get_estimates(client, db, fake_backend):
    s = build_survey(client)
    run = db.query(DashForecastRun).filter_by(survey_id=s).one()
    places = {r.place_key for r in db.query(DashForecast).filter_by(run_id=run.id)}
    assert {"india", "s:Bihar", "s:Kerala", "d:Bihar|Patna", "d:Kerala|Thrissur"} <= places
    assert view(client, s)["ahead"]["status"] == "ready"                                       # India
    assert view(client, s, state="Bihar", district="Patna")["ahead"]["status"] == "ready"      # one district


def test_the_sentence_says_the_next_value_and_up_or_down(client, fake_backend):
    s = build_survey(client)                                  # Bihar's count in 2019-20 is 900
    answer_with(scaled(1.1, 1.2, 1.3))
    rerun(client, s)
    sentence = panels(client, s, state="Bihar")["high risk pregnancies"]["sentence"]
    assert "about 1,080" in sentence.replace("1080", "1,080") and "up from 900" in sentence, sentence
    answer_with(scaled(0.6, 0.7, 0.8))
    rerun(client, s)
    sentence = panels(client, s, state="Bihar")["high risk pregnancies"]["sentence"]
    assert "about 630" in sentence and "down from 900" in sentence, sentence


def test_a_count_the_dictionary_does_not_know_is_a_running_total_and_not_estimated(client, fake_backend):
    """"Beds" could be a total up to a date, so it is never guessed to be a per-year figure."""
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": pregnancies_csv(count_name="Beds")}, s)
    shown = panels(client, s, state="Bihar")
    assert list(shown) == ["coverage %"]                        # the rate only, under its own header
    assert status(client, s)["counts"]["estimated"] == 12


# --- sanity of what is shown ----------------------------------------------------------------------

def test_a_percentage_is_never_estimated_past_100_and_a_count_never_below_0(client, db, fake_backend):
    s = build_survey(client)
    answer_with(scaled(-0.05, 1.8, 1.8))                      # the model says 180% and a negative low end
    rerun(client, s)
    run = db.query(DashForecastRun).filter_by(survey_id=s).order_by(DashForecastRun.id.desc()).first()
    db.expire_all()
    rows = db.query(DashForecast).filter_by(run_id=run.id, status="ok").all()
    rates = [r for r in rows if "coverage" in r.figure_key.lower()]
    counts = [r for r in rows if "coverage" not in r.figure_key.lower()]
    assert rates and counts
    for r in rates:
        assert 0 <= r.low <= r.value <= r.high <= 100, (r.low, r.value, r.high)
    for r in counts:
        assert 0 <= r.low <= r.value <= r.high


@pytest.mark.parametrize("header", ["Coverage %", "Coverage (%)", "% Coverage", "Coverage percentage",
                                    "Coverage pct", "Percent coverage"])
def test_a_rate_header_that_says_percent_keeps_its_unit(client, fake_backend, header):
    """Clean names an indicator in snake_case ("Coverage %" -> coverage), which drops the sign:
    the label takes the header as written, and a trailing "percentage"/"pct" is read too."""
    s = build_survey(client, years=YEARS[-2:], rate_name=header)
    figures = client.get(f"/dashboards/{s}/figures").json()
    figures = figures["figures"] if isinstance(figures, dict) else figures
    coverage = next(f for f in figures if "coverage" in f["id"])
    assert coverage["unit"] == "%"
    if "%" in header:
        assert "%" in coverage["label"]


def test_a_percent_column_over_100_is_flagged_and_estimates_stay_under_100(client, db, fake_backend):
    s = new_survey()
    census(s)
    body = pregnancies_csv(rate_name="Coverage %").replace(b"Patna,2019-20,125,55", b"Patna,2019-20,125,112")
    assert b",112" in body
    flow.upload_to_merge(client, {"c.csv": body}, s)
    out = view(client, s, state="Bihar")
    assert "over_100" in [n["type"] for n in out["notes"]]
    answer_with(scaled(-0.05, 1.8, 1.8))
    rerun(client, s)
    run = db.query(DashForecastRun).filter_by(survey_id=s).order_by(DashForecastRun.id.desc()).first()
    db.expire_all()
    rates = [r for r in db.query(DashForecast).filter_by(run_id=run.id, status="ok") if "coverage" in r.figure_key]
    assert rates and all(r.high <= 100 for r in rates)


def test_a_range_wider_than_the_estimate_is_called_irregular_and_no_estimate_is_shown(client, fake_backend):
    s = build_survey(client)
    answer_with(scaled(0.01, 0.5, 5.0))
    rerun(client, s)
    got = status(client, s)
    assert got["counts"]["irregular"] > 0 and got["counts"]["estimated"] == 0
    shown = view(client, s, state="Bihar")["sections"]["ahead"]
    assert shown and all(p["status"] == "irregular" and p["sentence"].startswith("Too irregular to estimate")
                         for p in shown)
    assert all([x["name"] for x in p["option"]["series"]] == ["Actual"] for p in shown)   # history only


def test_a_model_answer_that_is_not_a_number_is_dropped(client, fake_backend):
    s = build_survey(client)
    nan = float("nan")
    answer_with(lambda frame, timeout: (pd.DataFrame(
        [{"item_id": i, "step": k, "lo": nan, "mid": nan, "hi": nan}
         for i in frame["item_id"].unique() for k in (1, 2)],
        columns=["item_id", "step", "lo", "mid", "hi"]), False))
    client.post(f"/dashboards/{s}/forecast")
    dashboard_context.invalidate(s)
    shown = view(client, s, state="Bihar")["sections"]["ahead"]
    assert all(p["status"] != "ok" for p in shown) or not shown


# --- when there is not enough to estimate from -----------------------------------------------------

def test_too_few_years_gives_no_estimates_and_leaves_the_rest_alone(client, fake_backend):
    s = build_survey(client, years=YEARS[-3:])
    got = status(client, s)
    assert got["status"] == "succeeded" and got["counts"]["estimated"] == 0 and got["counts"]["too_few"] > 0
    out = view(client, s, state="Bihar")
    assert out["sections"]["ahead"] == [] and out["cards"]


def test_a_single_year_is_not_estimated(client, fake_backend):
    s = build_survey(client, years=YEARS[-1:])
    assert status(client, s)["counts"]["estimated"] == 0
    assert view(client, s)["sections"]["ahead"] == []


def test_a_recording_break_leaves_too_little_history(client, fake_backend):
    """The count is ×10 from 2018-19: only two comparable years remain, too few to estimate from."""
    s = build_survey(client, jump_at="2018-19")
    got = status(client, s)
    assert got["counts"]["break"] > 0
    assert "high risk pregnancies" not in panels(client, s, state="Bihar")


def test_data_that_ended_before_the_year_to_estimate_is_never_estimated(client, monkeypatch, fake_backend):
    s = build_survey(client)
    monkeypatch.setattr(series, "today", lambda: date(2023, 6, 1))     # 2020-21 is already over
    rerun(client, s)
    got = status(client, s)
    assert got["counts"]["outdated"] > 0 and got["counts"]["estimated"] == 0
    out = view(client, s, state="Bihar")
    assert out["ahead"]["status"] == "outdated" and out["sections"]["ahead"] == []
    assert out["ahead"]["notes"] and "2019" in out["ahead"]["notes"][0]


# --- freshness, failure, time budget --------------------------------------------------------------

def test_after_a_new_merge_old_estimates_are_never_shown_as_current(client, monkeypatch, fake_backend):
    from app.modules.jobs import service as jobs_service
    s = build_survey(client)
    assert view(client, s, state="Bihar")["ahead"]["status"] == "ready"
    run_now = jobs_service._forecast_executor.submit
    monkeypatch.setattr(jobs_service._forecast_executor, "submit", lambda *a, **k: None)   # queued, not started
    keys = [t["upload_table_id"] for t in client.get("/warehouse/upload/tables", params={"survey_id": s}).json()]
    flow.merge(client, s, connectors=["census"], upload_tables=keys)
    assert status(client, s)["up_to_date"] is False
    stale = view(client, s, state="Bihar")
    assert stale["ahead"]["status"] == "updating" and stale["sections"]["ahead"] == []
    assert stale["cards"]                                               # the rest of the Dashboard is fine
    from app.db.session import SessionLocal
    from app.models import Job
    with SessionLocal() as db:                                          # the queued run starts and finishes
        queued = [(j.id, (j.result or {}).get("request")) for j in
                  db.query(Job).filter_by(job_type="dashboard_forecast", status="queued").all()
                  if ((j.result or {}).get("request") or {}).get("survey_id") == s]
    assert queued
    for job_id, payload in queued:
        run_now(jobs_service._run, job_id, payload)
    dashboard_context.invalidate(s)
    assert view(client, s, state="Bihar")["ahead"]["status"] == "ready"
    assert status(client, s)["up_to_date"] is True


def test_no_forecast_environment_means_no_estimates_but_nothing_else_breaks(client, monkeypatch, fake_backend):
    def missing():
        raise ForecastUnavailable("the forecast environment is not installed")
    monkeypatch.setattr(runner, "check_available", missing)
    s = build_survey(client)                                           # the merge itself succeeds
    got = status(client, s)
    assert got["status"] == "unavailable" and "not installed" in got["error"]
    out = view(client, s, state="Bihar")
    assert out["ahead"]["status"] == "none" and out["sections"]["ahead"] == [] and out["cards"]


def test_a_failed_rerun_keeps_the_previous_good_estimates(client, monkeypatch, fake_backend):
    s = build_survey(client)
    monkeypatch.setattr(runner, "check_available",
                        lambda: (_ for _ in ()).throw(ForecastUnavailable("gone")))
    rerun(client, s)
    assert view(client, s, state="Bihar")["ahead"]["status"] == "ready"


def test_a_first_run_that_runs_out_of_time_keeps_what_came_back(client, fake_backend):
    fake_backend.timed_out_after_chunks = 1
    s = build_survey(client)
    got = status(client, s)
    assert got["status"] == "partial" and got["counts"]["estimated"] > 0 and "Time budget" in got["error"]


def test_a_slower_weaker_rerun_never_replaces_a_better_run(client, fake_backend):
    s = build_survey(client)
    before = status(client, s)["counts"]
    fake_backend.timed_out_after_chunks = 1
    rerun(client, s, expect="failed")                          # the job says so ...
    after = status(client, s)
    assert after["status"] == "succeeded" and after["counts"] == before     # ... the good run stays
    assert view(client, s, state="Bihar")["ahead"]["status"] == "ready"


def test_a_crash_in_the_model_never_breaks_the_merge_or_the_view(client, fake_backend):
    def crash(frame, timeout):
        raise RuntimeError("model blew up")
    answer_with(crash)
    s = build_survey(client)
    assert status(client, s)["status"] == "failed"
    out = view(client, s, state="Bihar")
    assert out["sections"]["ahead"] == [] and out["cards"]


def test_asking_for_estimates_of_an_unmerged_survey_is_refused(client):
    assert client.post(f"/dashboards/{new_survey()}/forecast").status_code in (404, 409, 422)


def test_the_model_never_runs_inside_the_app_process():
    import sys
    assert "torch" not in sys.modules and "chronos" not in sys.modules
