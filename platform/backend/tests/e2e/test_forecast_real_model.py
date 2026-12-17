"""The real Chronos model, end to end: upload → Merge → the estimates job runs the worker in the
forecast environment (a separate Python, as in production) → Dashboard.

Skipped unless that environment and the downloaded model are on this machine
(PLATFORM_FORECAST_PYTHON in .env, model in data/models). Takes ~10-30 s (model load on CPU).
Leave it out with `-m "not realmodel"`."""
import os
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.models import DashForecast, DashForecastRun
from app.modules.forecast import runner
from tests.e2e import flow
from tests.e2e.test_forecast_flow import BIHAR, KERALA, YEARS, pregnancies_csv, status, view
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import census

REAL_PYTHON = settings.forecast_python            # read before the e2e fixtures replace it
REAL_CHECK = runner.check_available
MODEL_DIR = Path(settings.forecast_model_dir)

pytestmark = [
    pytest.mark.realmodel,
    pytest.mark.skipif(not (REAL_PYTHON and os.path.isfile(REAL_PYTHON) and os.access(REAL_PYTHON, os.X_OK)),
                       reason="no forecast environment (PLATFORM_FORECAST_PYTHON)"),
    pytest.mark.skipif(not any(MODEL_DIR.glob("models--*")), reason=f"no model downloaded in {MODEL_DIR}"),
]


@pytest.fixture
def real_model(monkeypatch):
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_python", REAL_PYTHON)
    monkeypatch.setattr(runner, "check_available", REAL_CHECK)


def test_real_model_estimates_a_steady_trend_sensibly(client, db, real_model):
    s = new_survey()
    census(s)
    _, merged = flow.upload_to_merge(client, {"pregnancies.csv": pregnancies_csv(rate_name="Percent coverage")}, s)
    assert merged["status"] == "succeeded", merged

    got = status(client, s)
    assert got["status"] == "succeeded", got
    n_places = 1 + 2 + len(BIHAR) + len(KERALA)
    assert got["counts"]["series"] == 2 * n_places
    assert got["counts"]["estimated"] + got["counts"]["irregular"] == 2 * n_places

    run = db.query(DashForecastRun).filter_by(survey_id=s).one()
    rows = db.query(DashForecast).filter_by(run_id=run.id).all()
    for r in rows:
        if r.status in ("ok", "irregular"):
            assert r.low <= r.value <= r.high and r.low >= 0
        if "coverage" in r.figure_key and r.status == "ok":
            assert r.high <= 100

    # Patna's count rose by exactly 5 a year, 100 -> 125: the next year should be close to 130.
    patna = sorted((r for r in rows if r.place_key == "d:Bihar|Patna" and "pregnanc" in r.figure_key
                    and r.status == "ok"), key=lambda r: r.step)
    assert [r.target for r in patna] == ["2020-2021", "2021-2022"]
    assert 115 <= patna[0].value <= 145, patna[0].value
    assert patna[0].low <= 130 <= patna[0].high or abs(patna[0].value - 130) < 10

    out = view(client, s, state="Bihar")
    assert out["ahead"]["status"] == "ready" and out["sections"]["ahead"]
    assert all(p["sentence"].startswith(("Estimate for 2020-2021", "Too irregular")) for p in out["sections"]["ahead"])
    assert "torch" not in sys.modules and "chronos" not in sys.modules     # it ran in the worker only

