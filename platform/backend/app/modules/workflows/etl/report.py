"""The refresh report's content: built by code from snapshots and the run diff.

Every number here comes from a snapshot row or the diff; nothing is computed
from scratch and no model writes any of it (Plan 2 adds a model paragraph
beside `summary_text`, checked against these same facts).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from app.core.config import settings
from app.modules.upload_warehouse import service as upload_service
from app.modules.workflows import snapshots
from app.modules.workflows.context import RunContext
from app.modules.workflows.report_pdf import ReportSection, ReportTable

MISSING = "—"


def _is_missing(value) -> bool:
    return value is None or (isinstance(value, float) and pd.isna(value))


def indian_grouping(number: int) -> str:
    sign, digits = ("-" if number < 0 else ""), str(abs(number))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups + [tail])


def fmt(value, unit) -> str:
    if _is_missing(value):
        return MISSING
    value = float(value)
    if unit == "%":
        return f"{value:.1f}%"
    if unit == "pp":
        return f"{value:.1f} pp"
    if value.is_integer() or abs(value) >= 1000:
        return indian_grouping(int(round(value)))
    return f"{value:.2f}"


def _change(previous, current, unit) -> str:
    if _is_missing(previous) or _is_missing(current):
        return MISSING
    if unit in ("%", "pp"):
        return f"{current - previous:+.1f} pp"
    if previous == 0:
        return MISSING
    return f"{(current - previous) / abs(previous) * 100:+.1f}%"


def _date(iso: str | None) -> str:
    if not iso:
        return "unknown date"
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    if moment.tzinfo is not None:
        moment = moment.astimezone(ZoneInfo(settings.workflow_timezone))
    return f"{moment.day} {moment:%b %Y}"


def summary_text(diff: dict) -> str:
    if not diff or diff.get("first_run", True):
        parts = ["First refresh for this survey."]
    else:
        parts = []
        if diff.get("added_sources"):
            parts.append(f"Added to the refresh: {'; '.join(diff['added_sources'])}.")
        if diff.get("new_periods"):
            parts.append(f"New data: {', '.join(diff['new_periods'])}.")
        changes = diff.get("kpi_changes") or []
        rose = sum(1 for c in changes if c["current"] > c["previous"])
        fell = sum(1 for c in changes if c["current"] < c["previous"])
        if changes:
            top = changes[0]
            pct = (f" ({top['change_pct']:+.1f}%)" if top.get("change_pct") is not None else "")
            parts.append(f"{rose} KPI{'s' if rose != 1 else ''} rose and {fell} fell since the "
                         f"last refresh; the largest change was {top['metric_name']}{pct}.")
        else:
            parts.append("No KPI changed since the last refresh.")
    every_failed = (diff or {}).get("sources", {}).get("failed") or []
    failed = [f for f in every_failed if f.get("feeds_dashboard", True)]
    side = [f for f in every_failed if not f.get("feeds_dashboard", True)]
    if failed:
        names = ", ".join(f"{f['label']} (since {_date(f.get('stale_since'))})" for f in failed)
        parts.append(f"{len(failed)} source{'s' if len(failed) != 1 else ''} failed and "
                     f"{'are' if len(failed) != 1 else 'is'} shown with "
                     f"{'their' if len(failed) != 1 else 'its'} last good data: {names}.")
    if side:
        parts.append(f"Could not fetch {', '.join(f['label'] for f in side)} (not part of the "
                     "dashboard).")
    return " ".join(parts)


def _finding_text(f: dict) -> str | None:
    where = f.get("group_label") or f.get("group_key") or f.get("group_level") or ""
    name = f.get("metric_name") or f.get("metric_key")
    kind = f.get("kind")
    if kind == "jump":
        pct = f" ({f['change_pct']:+.1f}%)" if f.get("change_pct") is not None else ""
        return (f"{name}, {where}, {f.get('period')}: {fmt(f.get('previous'), None)} → "
                f"{fmt(f.get('current'), None)}{pct}. Check this change.")
    if kind == "became_unavailable":
        return (f"{name}, {where}, {f.get('period')}: had a value last time "
                f"({fmt(f.get('previous'), None)}) and has none now.")
    if kind == "fewer_groups":
        return f"Districts with data fell from {f.get('previous')} to {f.get('current')}."
    if kind == "row_drop":
        return (f"Source '{f.get('metric_key')}' returned {fmt(f.get('current'), None)} rows, "
                f"down from {fmt(f.get('previous'), None)}.")
    return None


def _survey_section(ctx: RunContext) -> ReportSection:
    now = datetime.now(ZoneInfo(settings.workflow_timezone))
    outcomes = {o["key"]: o for o in ctx.state.get("sources", [])}
    state = ctx.workflow.source_state or {}
    rows = []
    for source in ctx.config.sources:
        outcome = outcomes.get(source.key, {})
        rows.append([source.label, source.refresh.replace("_", " "),
                     outcome.get("status", "not run"),
                     fmt(outcome.get("rows"), None) if outcome.get("rows") else MISSING,
                     _date((state.get(source.key) or {}).get("last_fetched_at"))])
    return ReportSection("Survey", [
        f"Survey {ctx.config.survey_id}: {ctx.workflow.name}.",
        f"Run on {now.day} {now:%b %Y, %H:%M} IST ({ctx.run.trigger}); "
        f"setup version {ctx.run.workflow_version}."],
        [ReportTable(["Source", "Refresh", "This run", "Rows", "Last fetched"], rows)])


def _whats_new(ctx: RunContext, diff: dict) -> ReportSection:
    paragraphs = []
    if diff.get("first_run", True):
        paragraphs.append("This is the first refresh for this survey, so there is nothing to "
                          "compare with yet.")
    for added in diff.get("added_sources") or []:
        paragraphs.append(f"Added to the refresh: {added}. It was fetched into the survey since "
                          "the last run and is refreshed from now on.")
    for period in diff.get("new_periods") or []:
        paragraphs.append(f"New reporting period: {period}.")
    sources = diff.get("sources") or {}
    for failed in sources.get("failed") or []:
        paragraphs.append(f"{failed['label']} could not be fetched ({failed.get('error')}); "
                          f"its data from {_date(failed.get('stale_since'))} is still shown.")
    for key in sources.get("needs_review") or []:
        paragraphs.append(f"Source '{key}' needs review: its page changed.")
    if not paragraphs:
        paragraphs.append("No new periods and no source problems in this run.")
    return ReportSection("What's new", paragraphs)


def _india(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    return frame[(frame["group_level"] == "india") & frame["metric_key"].str.startswith("KPI-")]


def _previous_period(frame: pd.DataFrame, latest: str | None) -> str | None:
    if frame.empty or latest is None:
        return None
    periods = (frame[["period", "period_order"]].drop_duplicates()
               .sort_values(["period_order", "period"]))
    names = list(periods["period"])
    index = names.index(latest) if latest in names else -1
    return names[index - 1] if index > 0 else None


def _value(frame: pd.DataFrame, key: str, period: str | None, level="india", group=None):
    if frame.empty or period is None:
        return None
    hit = frame[(frame["metric_key"] == key) & (frame["period"] == period)
                & (frame["group_level"] == level)]
    if group is not None:
        hit = hit[hit["group_key"] == group]
    if hit.empty:
        return None
    value = hit.iloc[0]["value"]
    return None if _is_missing(value) else float(value)


def _chosen(ctx, diff, frame):
    """(latest period, its India KPI rows, the ones with a value, the headline ones)."""
    latest = diff.get("latest_period")
    india = _india(frame)
    current = india[india["period"] == latest] if latest is not None else india.iloc[0:0]
    available = current[current["value"].notna()].sort_values("metric_key")
    return latest, current, available, available.head(ctx.config.report.headline_count)


def headline_facts(ctx: RunContext, diff: dict, frame: pd.DataFrame) -> list[dict]:
    """The headline KPIs as plain facts, for the model-written summary."""
    latest, _, _, chosen = _chosen(ctx, diff, frame)
    before = _previous_period(frame, latest)
    return [{"metric_key": r["metric_key"], "metric_name": r["metric_name"],
             "value": float(r["value"]), "unit": r["unit"], "period": latest,
             "previous_period_value": _value(frame, r["metric_key"], before)}
            for r in chosen.to_dict(orient="records")]


def _headlines(ctx, diff, frame, previous_frame):
    latest, current, available, chosen = _chosen(ctx, diff, frame)
    before = _previous_period(frame, latest)
    rows = [[r["metric_name"], fmt(r["value"], r["unit"]),
             _change(_value(previous_frame, r["metric_key"], latest), r["value"], r["unit"]),
             _change(_value(frame, r["metric_key"], before), r["value"], r["unit"])]
            for r in chosen.to_dict(orient="records")]
    missing = len(current) - len(available)
    paragraphs = [f"India, {latest}." if latest else "No KPI values were computed."]
    if diff.get("first_run", True):
        paragraphs.append("First refresh: changes since the last refresh show as —.")
    if missing:
        paragraphs.append(f"{missing} KPI{'s' if missing != 1 else ''} could not be computed "
                          "from this survey's data and show as —.")
    section = ReportSection("Headline KPIs", paragraphs, [ReportTable(
        ["KPI", "Value", "Change since last refresh", "Change since previous period"], rows)])
    return section, list(chosen["metric_key"]), latest, before


def _movers(ctx, frame, keys, latest, before) -> ReportSection:
    if not keys or before is None:
        return ReportSection("Biggest movers", [
            "Needs two reporting periods to compare; this survey has one so far."])
    n = ctx.config.report.movers
    states = frame[frame["group_level"] == "state"]
    rows = []
    for key in keys:
        now = states[(states["metric_key"] == key) & (states["period"] == latest)]
        then = states[(states["metric_key"] == key) & (states["period"] == before)]
        joined = now.merge(then[["group_key", "value"]], on="group_key", suffixes=("", "_prev"))
        joined = joined[joined["value"].notna() & joined["value_prev"].notna()]
        if joined.empty:
            continue
        joined = joined.assign(delta=joined["value"] - joined["value_prev"]).sort_values("delta")
        unit = joined.iloc[0]["unit"]
        label = lambda r: f"{r['group_label']} ({_change(r['value_prev'], r['value'], unit)})"  # noqa: E731
        rising = [label(r) for r in joined.tail(n).iloc[::-1].to_dict(orient="records")
                  if r["delta"] > 0]
        falling = [label(r) for r in joined.head(n).to_dict(orient="records") if r["delta"] < 0]
        rows.append([joined.iloc[0]["metric_name"], ", ".join(rising) or MISSING,
                     ", ".join(falling) or MISSING])
    if not rows:
        return ReportSection("Biggest movers", ["No state-level changes between the last two periods."])
    return ReportSection("Biggest movers", [f"States, {before} → {latest}."],
                         [ReportTable(["KPI", "Rising most", "Falling most"], rows)])


def _issues(ctx: RunContext, diff: dict) -> ReportSection:
    paragraphs = []
    for step, result in ctx.steps_so_far:
        if result.status == "failed":
            paragraphs.append(f"Step '{step.name}' failed: {result.error}")
        paragraphs += [f"{step.name}: {w}" for w in result.warnings]
    paragraphs += [t for t in map(_finding_text, diff.get("findings") or []) if t]
    return ReportSection("Data issues", paragraphs or ["No issues found."])


def _sources_section(ctx: RunContext) -> ReportSection:
    state = ctx.workflow.source_state or {}
    rows = []
    for source in ctx.config.sources:
        where = source.page_url if source.kind == "web" else source.request.get("url")
        info = state.get(source.key) or {}
        rows.append([source.label, where or MISSING, _date(info.get("last_fetched_at")),
                     info.get("last_status") or MISSING])
    return ReportSection("Sources and timestamps", [], [
        ReportTable(["Source", "Address", "Last fetched", "Last status"], rows)])


def _uploads_section(ctx: RunContext) -> ReportSection | None:
    uploads = [t for t in upload_service.list_tables(ctx.db, ctx.config.survey_id)
               if t.get("mergeable")]
    if not uploads:
        return None
    rows = [[t["name"], t["file_name"]] for t in uploads]
    return ReportSection("Uploaded files (not refreshed)", [], [
        ReportTable(["Name", "File"], rows)])


def build_sections(ctx: RunContext, diff: dict, frame: pd.DataFrame,
                   model_text: str | None = None) -> list[ReportSection]:
    """The report's sections; `model_text` (already number-checked) leads the Summary."""
    head = [_survey_section(ctx), _whats_new(ctx, diff)]
    if ctx.status_so_far() == "failed":
        return head + [_issues(ctx, diff)]
    previous_frame = (snapshots.load_run_frame(ctx.db, ctx.previous_run.id)
                      if ctx.previous_run is not None else pd.DataFrame(columns=snapshots.FIELDS))
    headlines, keys, latest, before = _headlines(ctx, diff, frame, previous_frame)
    summary = ([model_text] if model_text else []) + [summary_text(diff)]
    sections = head + [ReportSection("Summary", summary), headlines,
                       _movers(ctx, frame, keys, latest, before), _issues(ctx, diff),
                       _sources_section(ctx)]
    uploads = _uploads_section(ctx)
    if uploads is not None:
        sections.append(uploads)
    return sections
