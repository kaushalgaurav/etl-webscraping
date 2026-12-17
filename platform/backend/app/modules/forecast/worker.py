"""The Chronos worker: a standalone script run by the separate forecast environment.

It imports nothing from `app` (that environment has no FastAPI, only PyTorch, Chronos and
pandas) and nothing here may be imported by the app process, which never loads torch.

    python worker.py --model amazon/chronos-3-mini --model-dir <dir> --input in.parquet --out-dir out/

Input columns: item_id, chunk (processing order), freq (year|quarter), timestamp, target,
horizon. For each chunk, in order, it makes one `predict_df` call per frequency present
and writes `chunk_<00000>.parquet` (item_id, step, lo, mid, hi). A chunk is written whole
or not at all, so a run cut short by the time budget leaves only finished chunks.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

import pandas as pd

QUANTILES = {"year": (0.05, 0.5, 0.95), "quarter": (0.1, 0.5, 0.9)}
GRID = {"year": "YS", "quarter": "QS-APR"}


def _regular(part: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Each series on a gap-free grid (Chronos needs one); a dropped point is NaN."""
    frames = []
    for item_id, g in part.groupby("item_id", sort=False):
        g = g.assign(timestamp=pd.to_datetime(g["timestamp"])).sort_values("timestamp")
        grid = pd.date_range(g["timestamp"].min(), g["timestamp"].max(), freq=GRID[freq])
        g = g.set_index("timestamp")["target"].reindex(grid)
        frames.append(pd.DataFrame({"item_id": item_id, "timestamp": grid, "target": g.to_numpy(dtype=float)}))
    return pd.concat(frames, ignore_index=True)


def _predict(pipeline, part: pd.DataFrame, freq: str, horizon: int) -> pd.DataFrame:
    lo_q, mid_q, hi_q = QUANTILES[freq]
    data = _regular(part, freq)
    pred = pipeline.predict_df(data, id_column="item_id", timestamp_column="timestamp", target="target",
                               prediction_length=horizon, quantile_levels=[lo_q, mid_q, hi_q], freq=GRID[freq])
    pred = pred.sort_values(["item_id", "timestamp"], kind="stable")
    cols = pred[[str(lo_q), str(mid_q), str(hi_q)]].to_numpy(dtype=float)
    cols.sort(axis=1)  # never let two quantiles cross
    return pd.DataFrame({"item_id": pred["item_id"].to_numpy(),
                         "step": pred.groupby("item_id", sort=False).cumcount().to_numpy() + 1,
                         "lo": cols[:, 0], "mid": cols[:, 1], "hi": cols[:, 2]})


def parent_gone(started_under: int) -> bool:
    """True once the server that started this worker has died (the worker was handed to another
    parent), so a killed server never leaves the model running on its own."""
    return os.getppid() != started_under


def _watch_parent(started_under: int, every: float = 5.0) -> None:
    while not parent_gone(started_under):
        time.sleep(every)
    os._exit(3)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)
    threading.Thread(target=_watch_parent, args=(os.getppid(),), daemon=True).start()

    from chronos import BaseChronosPipeline  # only this environment has it

    data = pd.read_parquet(args.input)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pipeline = BaseChronosPipeline.from_pretrained(args.model, device_map="cpu", cache_dir=args.model_dir)
    for chunk in sorted(data["chunk"].unique()):
        part = data[data["chunk"] == chunk]
        results = []
        for freq in ("year", "quarter"):
            sub = part[part["freq"] == freq]
            if len(sub):
                results.append(_predict(pipeline, sub, freq, int(sub["horizon"].max())))
        tmp = out_dir / f"chunk_{int(chunk):05d}.tmp"
        pd.concat(results, ignore_index=True).to_parquet(tmp, index=False)
        os.replace(tmp, out_dir / f"chunk_{int(chunk):05d}.parquet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
