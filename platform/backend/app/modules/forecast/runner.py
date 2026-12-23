"""Sends series to the Chronos worker (a separate Python environment) and reads quantiles back.

The app process never imports torch or chronos: the worker is run as a subprocess with
`settings.forecast_python`. Tests inject a fake with `set_backend`.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd

from app.core.config import settings
from app.core.log import get_logger
from app.modules.forecast.series import Series

log = get_logger(__name__)
WORKER = Path(__file__).with_name("worker.py")
COLUMNS = ["item_id", "chunk", "freq", "timestamp", "target", "horizon"]
_QUARTER_START = {1: (0, "04"), 2: (0, "07"), 3: (0, "10"), 4: (1, "01")}

Backend = Callable[[pd.DataFrame, float], "tuple[pd.DataFrame, bool]"]
_backend: Backend | None = None


class ForecastUnavailable(RuntimeError):
    """The forecast environment is missing or turned off: the previous run stays current."""


class ForecastFailed(RuntimeError):
    """The worker crashed before writing any estimate (a bug or out of memory, not a missing setup)."""


@dataclass(frozen=True)
class Stopped:
    """Why a run ended before every chunk was done: the time budget ("timeout") or the worker
    stopping with an error after some chunks ("crash", with the end of its error output)."""
    why: str
    detail: str = ""


# The worker's error output when the environment, not the data, is the problem.
_SETUP_PROBLEM = re.compile(r"No module named|ModuleNotFoundError|ImportError|LocalEntryNotFoundError|"
                            r"Cannot find the requested files|HF_HUB_OFFLINE", re.IGNORECASE)


def set_backend(fn: Backend | None) -> None:
    global _backend
    _backend = fn


def item_id(s: Series) -> str:
    return f"{s.figure_id}|{s.place_key}"


def _timestamp(label: str, freq: str) -> str:
    year = int(re.match(r"\d{4}", label).group(0))
    if freq == "year":
        return f"{year}-01-01"
    quarter = int(label.rsplit("Q", 1)[1])
    add, month = _QUARTER_START[quarter]
    return f"{year + add}-{month}-01"


def build_input(chunks: list[list[Series]]) -> pd.DataFrame:
    rows = []
    for number, chunk in enumerate(chunks):
        for s in chunk:
            for label, value in zip(s.labels, s.values):
                rows.append((item_id(s), number, s.freq, _timestamp(label, s.freq), float(value), s.horizon))
    return pd.DataFrame(rows, columns=COLUMNS)


def _roll_up(s: Series, steps: list[tuple[float, float, float]]):
    if len(steps) < s.horizon or not all(math.isfinite(x) for step in steps[:s.horizon] for x in step):
        return None
    if s.freq == "year":
        return [steps[0], steps[1]]
    first, second = s.quarter_steps
    out = []
    for part, known in ((steps[:first], s.known), (steps[first:first + second], 0.0)):
        out.append((known + sum(p[0] for p in part), known + sum(p[1] for p in part),
                    known + sum(p[2] for p in part)))
    return out


def run(chunks: list[list[Series]], timeout_seconds: float):
    """-> ({(figure id, place key): [(low, mid, high) per target year]}, Stopped or None).
    Raises ForecastUnavailable (no environment) or ForecastFailed (crashed with nothing written)."""
    frame = build_input(chunks)
    backend = _backend or _default_backend
    output, stopped = backend(frame, timeout_seconds)
    if stopped is True:              # a backend may answer True for "time budget reached"
        stopped = Stopped("timeout")
    stopped = stopped or None
    steps: dict[str, list[tuple[float, float, float]]] = {}
    if len(output):
        for key, g in output.sort_values(["item_id", "step"]).groupby("item_id", sort=False):
            steps[key] = list(zip(g["lo"].astype(float), g["mid"].astype(float), g["hi"].astype(float)))
    result = {}
    for chunk in chunks:
        for s in chunk:
            rolled = _roll_up(s, steps[item_id(s)]) if item_id(s) in steps else None
            if rolled:
                result[(s.figure_id, s.place_key)] = rolled
    return result, stopped


def predict(frame: pd.DataFrame, timeout_seconds: float):
    """Run the worker (or the test backend) on a prepared input frame (`COLUMNS`) ->
    (item_id/step/lo/mid/hi frame, Stopped or None). Used by sector insights, whose series are
    not dashboard figures."""
    return (_backend or _default_backend)(frame, timeout_seconds)


def enabled() -> bool:
    """Estimates are on: the setting, or a test backend in its place."""
    return _backend is not None or settings.forecast_enabled


def check_available() -> None:
    """Raises ForecastUnavailable unless estimates can run (a test backend counts as available).
    The job asks first, so nothing heavy is built for an environment that is not there."""
    if _backend is not None:
        return
    if not settings.forecast_enabled:
        raise ForecastUnavailable("Predictive estimates are turned off (PLATFORM_FORECAST_ENABLED).")
    python = settings.forecast_python
    if not python or not os.path.isfile(python) or not os.access(python, os.X_OK):
        raise ForecastUnavailable("The forecast environment is not set up: PLATFORM_FORECAST_PYTHON must be "
                                  "the interpreter itself (e.g. .../venv-forecast/bin/python), not its folder.")


def _default_backend(frame: pd.DataFrame, timeout_seconds: float):
    check_available()
    python = settings.forecast_python
    with tempfile.TemporaryDirectory(prefix="forecast-") as tmp:
        tmp_path = Path(tmp)
        frame.to_parquet(tmp_path / "in.parquet", index=False)
        out_dir = tmp_path / "out"
        env = {**os.environ, "HF_HUB_OFFLINE": "1"}
        cmd = [python, str(WORKER), "--model", settings.forecast_model, "--model-dir",
               str(settings.forecast_model_dir), "--input", str(tmp_path / "in.parquet"),
               "--out-dir", str(out_dir)]
        timed_out = False
        with open(tmp_path / "stderr.txt", "wb") as err:
            proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=err)
            total, started = frame["chunk"].nunique(), time.monotonic()
            log.info("forecast worker started: %s series in %s chunks (the first call loads the model)",
                     frame["item_id"].nunique(), total)
            done = 0
            while True:
                try:
                    code = proc.wait(timeout=min(5.0, max(0.1, timeout_seconds - (time.monotonic() - started))))
                    break
                except subprocess.TimeoutExpired:
                    now = len(list(out_dir.glob("chunk_*.parquet"))) if out_dir.exists() else 0
                    if now != done:
                        done = now
                        log.info("forecast worker: %s of %s chunks done (%.0fs)", done, total, time.monotonic() - started)
                    if time.monotonic() - started >= timeout_seconds:
                        log.warning("forecast worker: time budget of %ss reached, stopping it", timeout_seconds)
                        proc.kill()
                        proc.wait()
                        timed_out, code = True, None
                        break
        files = sorted(out_dir.glob("chunk_*.parquet")) if out_dir.exists() else []
        crashed = code not in (0, None)
        tail = (tmp_path / "stderr.txt").read_text(errors="replace")[-2000:].strip() if crashed else ""
        if crashed:
            log.error("forecast worker exited with code %s after %s of %s chunks: %s",
                      code, len(files), total, tail or "(no error output)")
        if crashed and not files:
            message = tail or f"The forecast worker exited with code {code}."
            raise (ForecastUnavailable if _SETUP_PROBLEM.search(message) else ForecastFailed)(message)
        output = (pd.concat([pd.read_parquet(f) for f in files], ignore_index=True) if files
                  else pd.DataFrame(columns=["item_id", "step", "lo", "mid", "hi"]))
        if timed_out:
            return output, Stopped("timeout")
        return output, Stopped("crash", tail or f"exit code {code}") if crashed else None
