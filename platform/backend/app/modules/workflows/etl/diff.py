"""What a refresh run changed: sources, new periods, the biggest KPI moves.

This is `run.summary`. The report, the notification and the agent's "what's
new" answer are all written from it, so every number in them traces back to
a snapshot row.
"""
import pandas as pd

from app.modules.workflows import snapshots
from app.modules.workflows.checks import change_pct
from app.modules.workflows.context import RunContext


def _sources(ctx: RunContext) -> dict:
    labels = {s.key: s.label for s in ctx.config.sources}
    state = ctx.workflow.source_state or {}
    grouped = {"fetched": [], "skipped": [], "failed": [], "needs_review": []}
    for outcome in ctx.state.get("sources", []):
        key, status = outcome["key"], outcome["status"]
        if status == "failed":
            grouped["failed"].append({
                "key": key, "label": labels.get(key, key), "error": outcome.get("error"),
                "stale_since": (state.get(key) or {}).get("last_fetched_at"),
                # Census/HMIS/website data reach the dashboard; generic CSV/API
                # sources only fill their own tables.
                "feeds_dashboard": outcome.get("connector") is not None})
        else:
            grouped.setdefault(status, []).append(key)
    return grouped


def _kpi_changes(current: pd.DataFrame, previous: pd.DataFrame, limit: int) -> list[dict]:
    """India-level values that changed since the previous run, same period."""
    if current.empty or previous.empty:
        return []
    cur = current[current["group_level"] == "india"]
    prev = previous[previous["group_level"] == "india"]
    joined = cur.merge(prev[["metric_key", "period", "value"]], on=["metric_key", "period"],
                       suffixes=("", "_prev"))
    changes = []
    for row in joined.to_dict(orient="records"):
        now = None if pd.isna(row["value"]) else float(row["value"])
        before = None if pd.isna(row["value_prev"]) else float(row["value_prev"])
        if now is None or before is None or now == before:
            continue
        changes.append({"metric_key": row["metric_key"], "metric_name": row["metric_name"],
                        "period": row["period"], "unit": row.get("unit"), "previous": before,
                        "current": now, "change_pct": change_pct(before, now)})
    changes.sort(key=lambda c: abs(c["change_pct"]) if c["change_pct"] is not None
                 else float("inf"), reverse=True)
    return changes[:limit]


def build_diff(ctx: RunContext, findings: list[dict]) -> dict:
    current = snapshots.load_run_frame(ctx.db, ctx.run.id)
    previous = (snapshots.load_run_frame(ctx.db, ctx.previous_run.id)
                if ctx.previous_run is not None else pd.DataFrame())
    latest = None
    if not current.empty:
        latest = current.sort_values(["period_order", "period"]).iloc[-1]["period"]
    return {
        "first_run": ctx.previous_run is None,
        "added_sources": ctx.state.get("added_sources") or [],
        "new_periods": [f["period"] for f in findings if f.get("kind") == "new_period"],
        "latest_period": latest,
        "sources": _sources(ctx),
        "kpi_changes": _kpi_changes(current, previous, ctx.config.report.headline_count),
        "findings": findings,
    }
