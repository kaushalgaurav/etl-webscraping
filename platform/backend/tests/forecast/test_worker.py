"""Runs the real Chronos worker. Skipped in the app's environment (no chronos installed);
run it in the forecast environment, which has no FastAPI, so without the app's conftest:

    venv-forecast/bin/python -m pytest --noconftest -m forecast tests/forecast/test_worker.py
"""
import importlib.util
import os
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("chronos")
pytestmark = pytest.mark.forecast


BACKEND = Path(__file__).resolve().parents[2]


def _worker():
    spec = importlib.util.spec_from_file_location("forecast_worker", BACKEND / "app/modules/forecast/worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)       # standalone: it imports nothing from `app`
    return module


def test_worker_writes_ordered_quantiles(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    worker = _worker()

    rows = []
    for item in ("a|india", "a|s:Bihar", "a|s:Goa"):
        for i in range(6):
            rows.append({"item_id": item, "chunk": 0, "freq": "year", "timestamp": f"{2014 + i}-01-01",
                         "target": 100.0 + 10 * i, "horizon": 2})
    inp = tmp_path / "in.parquet"
    pd.DataFrame(rows).to_parquet(inp)
    out = tmp_path / "out"
    code = worker.main(["--model", os.environ.get("PLATFORM_FORECAST_MODEL", "amazon/chronos-3-mini"),
                        "--model-dir", os.environ.get("PLATFORM_FORECAST_MODEL_DIR", str(BACKEND / "data" / "models")),
                        "--input", str(inp), "--out-dir", str(out)])
    assert code == 0
    files = sorted(out.glob("chunk_*.parquet"))
    assert [f.name for f in files] == ["chunk_00000.parquet"]
    got = pd.read_parquet(files[0])
    assert set(got["step"]) == {1, 2} and (got["lo"] <= got["mid"]).all() and (got["mid"] <= got["hi"]).all()
