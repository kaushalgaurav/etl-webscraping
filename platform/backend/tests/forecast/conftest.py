import pandas as pd
import pytest

from app.modules.forecast import runner


class FakeBackend:
    """Stands in for the Chronos worker: answers each item from `reply[item_id]`."""

    def __init__(self):
        self.reply: dict[str, list[tuple[float, float, float]]] = {}
        self.timed_out_after_chunks: int | None = None
        self.last_input: pd.DataFrame | None = None

    def __call__(self, frame: pd.DataFrame, timeout: float):
        self.last_input = frame
        chunks = sorted(frame["chunk"].unique())
        timed_out = self.timed_out_after_chunks is not None
        if timed_out:
            chunks = chunks[: self.timed_out_after_chunks]
        rows = []
        for item_id in frame[frame["chunk"].isin(chunks)]["item_id"].unique():
            for step, (lo, mid, hi) in enumerate(self.reply.get(item_id, []), start=1):
                rows.append({"item_id": item_id, "step": step, "lo": lo, "mid": mid, "hi": hi})
        return pd.DataFrame(rows, columns=["item_id", "step", "lo", "mid", "hi"]), timed_out


@pytest.fixture
def fake_backend():
    backend = FakeBackend()
    runner.set_backend(backend)
    yield backend
    runner.set_backend(None)
