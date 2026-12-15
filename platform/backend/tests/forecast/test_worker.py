"""Runs the real Chronos worker. Skipped in the app's environment (no chronos installed);
run it in the forecast environment: venv-forecast/bin/python -m pytest tests/forecast/test_worker.py -m forecast"""
import pandas as pd
import pytest

pytest.importorskip("chronos")
pytestmark = pytest.mark.forecast


def test_worker_writes_ordered_quantiles(tmp_path):
    from app.core.config import settings
    from app.modules.forecast import worker

    rows = []
    for item in ("a|india", "a|s:Bihar", "a|s:Goa"):
        for i in range(6):
            rows.append({"item_id": item, "chunk": 0, "freq": "year", "timestamp": f"{2014 + i}-01-01",
                         "target": 100.0 + 10 * i, "horizon": 2})
    inp = tmp_path / "in.parquet"
    pd.DataFrame(rows).to_parquet(inp)
    out = tmp_path / "out"
    code = worker.main(["--model", settings.forecast_model, "--model-dir", str(settings.forecast_model_dir),
                        "--input", str(inp), "--out-dir", str(out)])
    assert code == 0
    files = sorted(out.glob("chunk_*.parquet"))
    assert [f.name for f in files] == ["chunk_00000.parquet"]
    got = pd.read_parquet(files[0])
    assert set(got["step"]) == {1, 2} and (got["lo"] <= got["mid"]).all() and (got["mid"] <= got["hi"]).all()
