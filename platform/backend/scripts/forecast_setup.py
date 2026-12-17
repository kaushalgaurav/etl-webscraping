"""Download the forecast model once, so the worker can run offline (HF_HUB_OFFLINE=1).

Run with the forecast environment's Python (it has huggingface_hub through transformers):

    venv-forecast/bin/python scripts/forecast_setup.py
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def main() -> int:
    try:
        from app.core.config import settings
        model, target = settings.forecast_model, settings.forecast_model_dir
    except Exception:  # the forecast environment has no pydantic-settings: use the defaults
        import os
        model = os.environ.get("PLATFORM_FORECAST_MODEL", "amazon/chronos-3-mini")
        target = Path(os.environ.get("PLATFORM_FORECAST_MODEL_DIR", BACKEND / "data" / "models"))
    from huggingface_hub import snapshot_download

    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    path = snapshot_download(repo_id=model, cache_dir=str(target))
    print(f"Model {model} saved under {target} ({path})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
