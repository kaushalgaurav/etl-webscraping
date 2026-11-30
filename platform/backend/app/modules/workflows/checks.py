"""Compare a run's numbers with the previous run's and flag what looks wrong.

Findings are facts for a person to look at (a KPI jumped, a value vanished,
a source returned far fewer rows); nothing here blocks a run.
"""
import pandas as pd

KEY = ["metric_key", "group_level", "group_key", "period"]


def _finding(kind: str, row: dict | None = None, **extra) -> dict:
    row = row or {}
    out = {"kind": kind, "metric_key": row.get("metric_key"),
           "metric_name": row.get("metric_name"), "group_level": row.get("group_level"),
           "group_key": row.get("group_key"), "group_label": row.get("group_label"),
           "period": row.get("period"), "previous": None, "current": None, "change_pct": None}
    out.update(extra)
    return out


def _num(value) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


def change_pct(previous: float | None, current: float | None) -> float | None:
    if previous is None or current is None or previous == 0:
        return None
    return (current - previous) / abs(previous) * 100


def compare_runs(current: pd.DataFrame, previous: pd.DataFrame | None, *, jump_pct: float,
                 levels: tuple[str, ...] = ("india", "state")) -> list[dict]:
    if previous is None or previous.empty or current is None or current.empty:
        return []
    findings: list[dict] = []

    prev_periods = set(previous["period"])
    for period in sorted(set(current["period"]) - prev_periods):
        findings.append(_finding("new_period", period=period))

    cur = current[current["group_level"].isin(levels)].fillna({"group_key": ""})
    prev = previous[previous["group_level"].isin(levels)].fillna({"group_key": ""})
    joined = cur.merge(prev[KEY + ["value"]], on=KEY, how="inner", suffixes=("", "_prev"))
    for row in joined.to_dict(orient="records"):
        now, before = _num(row["value"]), _num(row["value_prev"])
        row["group_key"] = row["group_key"] or None
        if before is not None and now is None:
            findings.append(_finding("became_unavailable", row, previous=before))
        elif before is not None and now is not None and now != before:
            pct = change_pct(before, now)
            if pct is None or abs(pct) > jump_pct:
                findings.append(_finding("jump", row, previous=before, current=now,
                                         change_pct=pct))

    prev_d = set(previous.loc[previous["group_level"] == "district", "group_key"].dropna())
    cur_d = set(current.loc[current["group_level"] == "district", "group_key"].dropna())
    if prev_d and cur_d and prev_d - cur_d:
        findings.append(_finding("fewer_groups", group_level="district",
                                 previous=len(prev_d), current=len(cur_d),
                                 change_pct=change_pct(len(prev_d), len(cur_d))))
    return findings


def count_drops(previous: dict[str, int], current: dict[str, int], *,
                drop_pct: float) -> list[dict]:
    """Sources whose row count fell by more than `drop_pct` since the last run."""
    findings = []
    for key in sorted(set(previous) & set(current)):
        before, now = previous[key], current[key]
        if before and now < before * (1 - drop_pct / 100):
            findings.append(_finding("row_drop", {"metric_key": key, "metric_name": key},
                                     previous=before, current=now,
                                     change_pct=change_pct(before, now)))
    return findings
