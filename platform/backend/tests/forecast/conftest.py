import pandas as pd
import pytest

from app.modules.forecast import runner


class FakeBackend:
    """Stands in for the Chronos worker: answers each item from `reply[item_id]`."""

    def __init__(self):
        self.reply: dict[str, list[tuple[float, float, float]]] = {}
        self.timed_out_after_chunks: int | None = None
        self.last_input: pd.DataFrame | None = None
        self.auto = False      # answer items with no `reply` entry: last value -10% / +10%

    def __call__(self, frame: pd.DataFrame, timeout: float):
        self.last_input = frame
        chunks = sorted(frame["chunk"].unique())
        timed_out = self.timed_out_after_chunks is not None
        if timed_out:
            chunks = chunks[: self.timed_out_after_chunks]
        rows = []
        for item_id in frame[frame["chunk"].isin(chunks)]["item_id"].unique():
            steps = self.reply.get(item_id)
            if steps is None and self.auto:
                part = frame[frame["item_id"] == item_id]
                last = float(part["target"].iloc[-1])
                steps = [(last * 0.9, last, last * 1.1)] * int(part["horizon"].iloc[0])
            for step, (lo, mid, hi) in enumerate(steps or [], start=1):
                rows.append({"item_id": item_id, "step": step, "lo": lo, "mid": mid, "hi": hi})
        return pd.DataFrame(rows, columns=["item_id", "step", "lo", "mid", "hi"]), timed_out


@pytest.fixture
def fake_backend():
    backend = FakeBackend()
    runner.set_backend(backend)
    yield backend
    runner.set_backend(None)


@pytest.fixture(autouse=True)
def _today_is_mid_2020(monkeypatch):
    """The helper surveys end in 2019-2020, so "today" is set where 2020-2021 is the upcoming year."""
    from datetime import date

    from app.modules.forecast import series
    monkeypatch.setattr(series, "today", lambda: date(2020, 6, 1))


SIX = ("2014-2015", "2015-2016", "2016-2017", "2017-2018", "2018-2019", "2019-2020")


@pytest.fixture
def six_year_ctx(monkeypatch):
    """The dashboard's context and latest merge replaced by a six-year helper survey (merge "m1")."""
    from app.modules.dashboard import context
    from tests.dashboard import helpers as h

    box = {"ctx": h.context(h.merged_frame(years=SIX)), "merge": "m1"}
    monkeypatch.setattr(context, "get_context", lambda db, sid: box["ctx"])
    monkeypatch.setattr(context, "latest_merge", lambda db, sid: box["merge"])
    return box


@pytest.fixture
def ctx_with_run(db, six_year_ctx, fake_backend, monkeypatch):
    """The six-year survey with a finished estimates run for merge "m1" (replies ±10% round each last value)."""
    from app.modules.dashboard import service
    from app.modules.forecast import display, job

    monkeypatch.setattr(service, "get_context", lambda db_, sid: six_year_ctx["ctx"])
    monkeypatch.setattr(display, "latest_merge", lambda db_, sid: six_year_ctx["merge"])
    fake_backend.auto = True
    assert job.run(db, 1)["status"] == "succeeded"
    return six_year_ctx
