import pytest

from app.core.config import settings
from app.modules.forecast import runner
from app.modules.forecast.series import Series


def _yearly(place, figure="f"):
    return Series(figure_id=figure, place_key=place, freq="year",
                  labels=["2015-2016", "2016-2017", "2017-2018", "2018-2019", "2019-2020"],
                  values=[1.0, 2.0, 3.0, 4.0, 5.0], unit="", targets=["2020-2021", "2021-2022"],
                  known=0.0, horizon=2, quarter_steps=[1, 1])


def _quarterly(known=30.0, quarter_steps=(2, 4), place="s1"):
    labels = [f"{y} Q{q}" for y in ("2017-2018", "2018-2019") for q in (1, 2, 3, 4)]
    return Series(figure_id="g", place_key=place, freq="quarter", labels=labels,
                  values=[float(i + 1) for i in range(8)], unit="", targets=["2019-2020", "2020-2021"],
                  known=known, horizon=sum(quarter_steps), quarter_steps=list(quarter_steps))


def test_yearly_quantiles_mapped_to_targets(fake_backend):
    fake_backend.reply = {"f|s1": [(90, 100, 110), (85, 105, 125)]}
    out, timed_out = runner.run([[_yearly("s1")]], 60)
    assert out[("f", "s1")] == [(90, 100, 110), (85, 105, 125)] and not timed_out


def test_quarterly_rolls_up_with_known(fake_backend):
    s = _quarterly(known=30.0, quarter_steps=(2, 4))     # 2 quarters left this year, 4 next year
    fake_backend.reply = {f"{s.figure_id}|{s.place_key}": [(8, 10, 12)] * 6}
    out, _ = runner.run([[s]], 60)
    assert out[(s.figure_id, s.place_key)] == [(46, 50, 54), (32, 40, 48)]


def test_timeout_returns_partial(fake_backend):
    fake_backend.timed_out_after_chunks = 1
    fake_backend.reply = {"f|s1": [(1, 2, 3)] * 2, "f|s2": [(1, 2, 3)] * 2}
    out, timed_out = runner.run([[_yearly("s1")], [_yearly("s2")]], 60)
    assert timed_out and ("f", "s1") in out and ("f", "s2") not in out


def test_unavailable_without_python(monkeypatch):
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_enabled", True)
    monkeypatch.setattr(settings, "forecast_python", "")
    with pytest.raises(runner.ForecastUnavailable):
        runner.run([[_yearly("s1")]], 60)


def test_unavailable_when_disabled(monkeypatch):
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_enabled", False)
    monkeypatch.setattr(settings, "forecast_python", "/usr/bin/python3")
    with pytest.raises(runner.ForecastUnavailable):
        runner.run([[_yearly("s1")]], 60)


def test_input_frame_shape(fake_backend):
    fake_backend.reply = {}
    runner.run([[_yearly("a")], [_quarterly(place="b")]], 60)
    frame = fake_backend.last_input
    assert list(frame.columns) == ["item_id", "chunk", "freq", "timestamp", "target", "horizon"]
    assert list(frame["chunk"].unique()) == [0, 1]
    yearly = frame[frame["item_id"] == "f|a"]
    assert list(yearly["timestamp"])[:2] == ["2015-01-01", "2016-01-01"] and set(yearly["freq"]) == {"year"}
    q = frame[frame["item_id"] == "g|b"]
    # Q1 = April of the start year, Q4 = January of the next
    assert list(q["timestamp"])[:4] == ["2017-04-01", "2017-07-01", "2017-10-01", "2018-01-01"]
    assert set(q["horizon"]) == {6} and set(yearly["horizon"]) == {2}


def test_worker_crash_is_unavailable_with_its_message(monkeypatch):
    """The real subprocess path: the app's own Python has no chronos, so the worker dies."""
    import sys
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_enabled", True)
    monkeypatch.setattr(settings, "forecast_python", sys.executable)
    with pytest.raises(runner.ForecastUnavailable, match="chronos"):
        runner.run([[_yearly("s1")]], 60)


def test_a_folder_is_not_a_python(monkeypatch, tmp_path):
    """PLATFORM_FORECAST_PYTHON set to the venv folder (not .../bin/python) must read as unavailable, not crash."""
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_enabled", True)
    monkeypatch.setattr(settings, "forecast_python", str(tmp_path))
    with pytest.raises(runner.ForecastUnavailable, match="bin/python"):
        runner.check_available()
