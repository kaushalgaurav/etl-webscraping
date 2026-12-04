"""The ETL capability's tools: read the survey's refresh and history; propose changes.

Every handler gets the survey and partner from the request scope; the model
only chooses what to look at within it.
"""
import re
from urllib.parse import urlparse

import pandas as pd
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models import MetricSnapshot, WorkflowRun, WorkflowStep
from app.modules.agent import actions
from app.modules.agent.capabilities.etl import figures as etl_figures
from app.modules.agent.capabilities.etl import sample
from app.modules.agent.capabilities.etl.indexing import column_list, ensure_columns
from app.modules.agent.capabilities.etl.common import based_on, find_workflow, require_workflow
from app.modules.agent.capability import Tool, ToolError
from app.modules.agent.rag.store import get_store
from app.modules.agent.scope import AgentScope
from app.modules.kpi import explorer
from app.modules.kpi.service import KpiAggregateRequest, aggregate_for_survey
from app.modules.merging import survey
from app.modules.workflows import snapshots
from app.modules.workflows.etl.adopt import NothingToAdopt, _fetch_source, draft_from_history
from app.modules.workflows.etl.config import EtlConfig, WebSource, WebTableMapping
from app.modules.workflows.etl.metrics import (YEAR_COLUMNS, PERIOD_COLUMNS, period_slices,
                                              year_start)
from app.modules.workflows.etl.report import summary_text
from app.modules.workflows.schemas import Schedule

CAPABILITY_NAME = "etl"


def _error_text(exc: ValidationError) -> str:
    return "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())


def _iso(value) -> str | None:
    return value.isoformat() if value else None


# ---------------------------------------------------------------- read tools

def get_refresh_setup(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    state = wf.source_state or {}
    last = (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == wf.id)
            .order_by(WorkflowRun.created_at.desc()).first())
    return {"summary": f"Refresh setup of survey {scope.survey_id}",
            "name": wf.name, "enabled": wf.enabled, "version": wf.version,
            "sources": [{"key": s["key"], "label": s["label"], "kind": s.get("kind", "fetch"),
                         "refresh": s.get("refresh"),
                         "last_status": (state.get(s["key"]) or {}).get("last_status"),
                         "last_fetched_at": (state.get(s["key"]) or {}).get("last_fetched_at")}
                        for s in wf.config.get("sources", [])],
            "schedule": wf.schedule, "next_run_at": _iso(wf.next_run_at),
            "last_run": last and {"id": last.id, "status": last.status,
                                  "finished_at": _iso(last.finished_at)}}


def list_runs(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    limit = max(1, min(int(args.get("limit") or 10), 20))
    runs = (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == wf.id)
            .order_by(WorkflowRun.created_at.desc()).limit(limit).all())
    return {"summary": f"Last {len(runs)} refresh run(s)", "runs": [
        {"id": r.id, "date": _iso(r.finished_at or r.created_at), "status": r.status,
         "trigger": r.trigger,
         "summary": summary_text(r.summary) if r.summary else (r.error or r.status)}
        for r in runs]}


def get_run(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    run_id = args.get("run_id") or "latest"
    q = db.query(WorkflowRun).filter(WorkflowRun.workflow_id == wf.id)
    run = (q.order_by(WorkflowRun.created_at.desc()).first() if run_id == "latest"
           else q.filter(WorkflowRun.id == run_id).first())
    if run is None:
        raise ToolError("No run with that id for this survey.")
    steps = (db.query(WorkflowStep).filter(WorkflowStep.run_id == run.id)
             .order_by(WorkflowStep.position).all())
    return {"summary": f"Refresh run {run.id} ({run.status})", "id": run.id,
            "status": run.status, "trigger": run.trigger, "error": run.error,
            "started_at": _iso(run.started_at), "finished_at": _iso(run.finished_at),
            "steps": [{"name": s.name, "status": s.status, "error": s.error,
                       "warnings": s.warnings} for s in steps],
            "diff": run.summary, "report_available": bool(run.report_path)}


def query_history(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    rows = snapshots.query(db, wf.id, metric_key=args.get("metric_key"),
                           group_level=args.get("group_level"), group_key=args.get("group_key"),
                           period=args.get("period"), run_id=args.get("run_id"), limit=200)
    for row in rows:
        row.pop("flags", None)
    return {"summary": f"History of {args.get('metric_key')} ({args.get('group_level')})",
            "rows": rows}


def _survey_columns(db: Session, scope: AgentScope) -> set[str]:
    return get_store(db).keys(db, "columns", partner_id=scope.partner_id,
                              survey_id=scope.survey_id)


LIST_LIMIT = 60


def list_columns(db: Session, scope: AgentScope, args: dict) -> dict:
    columns = column_list(db, scope.partner_id, scope.survey_id)
    if not columns:
        raise ToolError("This survey has no merged data yet; merge its sources first.")
    figures = etl_figures.survey_figures(db, scope.survey_id)
    columns = [dict(c) for c in columns] + [
        {"column": f.id, "name": f.label, "source": "web"} for f in figures.values() if f.derived]
    for c in columns:
        f = figures.get(c["column"])
        if f is not None:
            c.update(name=f.label if f.group == "Website" else c["name"], kind=f.kind,
                     direction=f.direction, period=f.period_text)
    by_source: dict[str, int] = {}
    for c in columns:
        by_source[c["source"] or "other"] = by_source.get(c["source"] or "other", 0) + 1
    source = str(args.get("source") or "").strip().lower()
    text = str(args.get("text") or "").strip().lower()
    # Every word must appear, compared on its stem: "literacy" finds "literate".
    stems = [w[:5] for w in re.findall(r"[a-z0-9]+", text)]

    def matches(c: dict) -> bool:
        hay = f"{c['name']} {c['column']}".lower()
        return all(stem in hay for stem in stems)

    picked = [c for c in columns
              if (not source or (c["source"] or "") == source)
              and (not text or matches(c))
              and (text or not c["column"].endswith("_prev_hmis"))]  # previous-year copies only on request
    shown = [{k: c[k] for k in ("column", "name", "source", "kind", "direction", "period") if c.get(k) is not None}
             for c in picked[:LIST_LIMIT]]
    out = {"summary": f"{len(columns)} data column(s) in this survey; {len(picked)} match",
           "by_source": by_source, "columns": shown}
    if len(picked) > LIST_LIMIT:
        out["more"] = (f"{len(picked) - LIST_LIMIT} more; narrow with source (census, hmis, web) "
                       "or text")
    return out


def find_indicator(db: Session, scope: AgentScope, args: dict) -> dict:
    query = str(args.get("text") or "")
    ensure_columns(db, scope.partner_id, scope.survey_id)
    store = get_store(db)
    columns = _survey_columns(db, scope)
    wf = find_workflow(db, scope)
    # Every metric this survey's refresh has stored (distinct keys: a survey holds tens of
    # thousands of snapshot rows, so a row sample would miss some).
    snapped = ({k for (k,) in db.query(MetricSnapshot.metric_key)
                .filter(MetricSnapshot.workflow_id == wf.id).distinct()} if wf else set())
    hits = (store.search(db, "indicators", query, partner_id=scope.partner_id,
                         survey_id=scope.survey_id, k=5)
            + store.search(db, "columns", query, partner_id=scope.partner_id,
                           survey_id=scope.survey_id, k=5))
    hits.sort(key=lambda h: h.score, reverse=True)
    out = []
    for hit in hits[:5]:
        meta = hit.doc.metadata or {}
        key = hit.doc.doc_key
        if hit.doc.collection == "columns":
            here, column = True, key
        elif meta.get("kind") == "hmis":
            column = f"{meta.get('variable')}_hmis"
            here = column in columns
        else:
            column, here = None, key in snapped or key.removeprefix("template:") in snapped
        out.append({"key": key, "text": hit.doc.text, "column": column,
                    "kind": meta.get("kind") or hit.doc.collection, "in_this_survey": here})
    return {"summary": f"Indicators matching '{query}'", "matches": out}


def aggregate(db: Session, scope: AgentScope, args: dict) -> dict:
    """Totals and averages from the merged data. A known figure decides how it adds
    up (a count is summed, a rate averaged, a derived rate is a ratio of sums), not
    the model; its readable name, direction and honest period go with the result."""
    column = str(args.get("column") or "")
    figures = etl_figures.survey_figures(db, scope.survey_id)
    figure = figures.get(column)
    args = dict(args)
    if figure is not None and not figure.derived and not args.get("denominator"):
        args["agg"] = "sum" if figure.kind == "count" else "mean"
    out = _aggregate(db, scope, args, figure.spec if figure is not None and figure.derived else None)
    out["groups"] = [_group_row(g, column) for g in out.get("groups") or []]
    if figure is not None:
        out.update(name=figure.label, kind=figure.kind, direction=figure.direction)
        if figure.derived:
            out["based_on"] = figure.note
        if figure.period_text:
            out["period"] = figure.period_text
            out["summary"] = out["summary"].rsplit(", ", 1)[0] + f", {figure.period_text}"
        for fid in sorted(figures, key=len, reverse=True):  # readable names, never column ids
            if fid in out["summary"]:
                out["summary"] = out["summary"].replace(fid, figures[fid].label)
        if figure.kind == "rate" and args.get("state") and out["groups"]:
            # Each place against the state's own value, so the answer can quote it, not compute it.
            state_value = ((out.get("overall") or {}).get(column) or {}).get("value")
            if state_value is not None:
                for row in out["groups"]:
                    if row.get("value") is not None:
                        row["difference_from_state"] = round(row["value"] - state_value, 2)
        rate = _rate_for(figure, figures)
        if rate is not None and (args.get("group_by") or "none") != "none" and out["groups"]:
            # Comparing places on a count mostly shows which place is biggest: put the
            # matching rate beside it so the comparison can be fair.
            rated = _aggregate(db, scope, {**args, "column": rate.id, "agg": None}, rate.spec)
            by_name = {r["name"]: r["value"] for r in (_group_row(g, rate.id) for g in rated.get("groups") or [])}
            for row in out["groups"]:
                row[rate.label] = by_name.get(row.get("name"))
            out["compare_with"] = {"column": rate.id, "name": rate.label, "based_on": rate.note,
                                   "why": f"{rate.label} is the fairer way to compare places than the raw "
                                          f"{figure.label.lower()}, which mostly reflects each place's size."}
    return out


def _rate_for(figure, figures: dict):
    """The derived rate that has this count as its numerator, if any."""
    if figure.kind != "count" or figure.derived:
        return None
    return next((f for f in figures.values() if f.derived and f.columns and f.columns[0] == figure.id), None)


def _group_row(g: dict, column: str) -> dict:
    """One place's value, named; never the place's code."""
    if "kpis" not in g:  # a source's own state figure: {"state", "value"}
        return {"name": g["state"], **g} if "state" in g and "name" not in g else g
    labels, key = g.get("labels") or {}, g.get("key") or {}
    name = labels.get("name") or next(iter(key.values()), None)
    k = (g.get("kpis") or {}).get(column) or {}
    row = {"name": name, "value": k.get("value")}
    if k.get("denominator") is not None:
        row.update(numerator=k.get("numerator"), denominator=k.get("denominator"))
    return row


def _aggregate(db: Session, scope: AgentScope, args: dict, derived: dict | None) -> dict:
    column = str(args.get("column") or "")
    agg = args.get("agg") or "sum"
    group = args.get("group_by") or "none"
    denominator = str(args.get("denominator") or "") or None
    scale = float(args.get("scale") or (100 if denominator else 1))
    if derived is not None:  # a rate built from two figures: its own numerator and base
        denominator, scale = derived["denominator"], float(derived["scale"])
    if agg not in ("sum", "mean") or group not in ("none", "state", "district"):
        raise ToolError("agg must be sum or mean; group_by none, state or district.")
    try:
        df = survey.load_dashboard(db, scope.survey_id)
    except survey.SurveyMergeError as exc:
        raise ToolError(str(exc))
    data_column = derived["numerator"] if derived is not None else column
    for name in (data_column, denominator):
        if name and name not in df.columns:
            raise ToolError(f"Column '{name}' is not in this survey's data; use find_indicator.")
    year_col = next((c for c in YEAR_COLUMNS if c in df.columns), None)
    period_col = next((c for c in PERIOD_COLUMNS if c in df.columns), None)
    if data_column.startswith("web_") and "year" in df.columns:
        # Website figures are kept per district per year: one year at a time.
        years = sorted(df.loc[df[data_column].notna(), "year"].dropna().astype(str).unique(),
                       key=lambda y: (year_start(y), y))
        if not years:
            raise ToolError(f"Column '{column}' has no values in this survey.")
        wanted = str(args.get("period") or years[-1]).split(" ")[0]
        if wanted not in years:
            raise ToolError(f"Unknown period '{args.get('period')}'. Known: {', '.join(years)}")
        period, time = wanted, {"year": wanted}
    else:
        slices = period_slices(df)
        period = args.get("period") or slices[-1][0]
        time = None
        if period != "all" and year_col and period_col:
            if period not in [s[0] for s in slices]:
                raise ToolError(f"Unknown period '{period}'. Known: {', '.join(s[0] for s in slices)}")
            year, _, name = period.partition(" ")
            time = {year_col: year, period_col: name}
    state_names = [c for c in ("state_name_census", "state_name_hmis", "web_state_name")
                   if c in df.columns]
    district_names = [c for c in ("district_name_census", "district_name_hmis", "web_district_name")
                      if c in df.columns]
    dims = {"state": {"columns": state_names or ["unique_id"]},
            "district": {"columns": ["unique_id"]}}
    filters = {}
    if args.get("state"):
        wanted = str(args["state"]).strip().lower()
        known = {str(v).strip() for c in state_names for v in df[c].dropna().unique()}
        match = next((v for v in known if v.lower() == wanted), None)
        if match is None:
            raise ToolError(f"Unknown state '{args['state']}' in this survey's data.")
        filters = {"state": [match]}
    place = None
    if args.get("district"):
        wanted = str(args["district"]).strip().lower()
        hit = pd.Series(False, index=df.index)
        for c in district_names:
            hit |= df[c].astype(str).str.strip().str.lower() == wanted
        ids = sorted({int(v) for v in df.loc[hit, "unique_id"].dropna()})
        if not ids:
            raise ToolError(f"Unknown district '{args['district']}' in this survey's data.")
        place = str(df.loc[hit, district_names].bfill(axis=1).iloc[0, 0])
        filters["district"] = ids
    kpi = {"id": column, "aggregation": "ratio_of_sums" if denominator else agg, "numerator": data_column}
    if denominator:
        kpi.update(denominator=denominator, scale=scale)
    body = KpiAggregateRequest(
        survey_id=scope.survey_id,
        kpis=[kpi],
        sources=[{"suffix": "_census", "place_key": ["unique_id"]},
                 {"suffix": "_hmis", "place_key": ["unique_id"],
                  "time": [c for c in (year_col, period_col) if c]},
                 {"suffix": "", "place_key": ["unique_id"]}],
        # A named state is asked for by state: the sources' own state figures come back per state.
        dimensions=dims, filters=filters, time=time,
        group_by=[group] if group != "none" else (["state"] if "state" in filters and not place else []),
        labels={"name": district_names} if group == "district" and district_names else {})
    try:
        result = aggregate_for_survey(db, body)
    except explorer.ExplorerError as exc:
        raise ToolError(str(exc))
    what = (f"{column} per {scale:g} {denominator}" if denominator else f"{agg} of {column}")
    where = place or (filters["state"][0] if "state" in filters else None)
    summary = what + (f" by {group}" if group != "none" else "") + (f" in {where}" if where else "") \
        + f", {period}"
    own = (result.get("state_values") or {}).get(column)
    if own is not None and not place:
        # A live feed's own state figures (never summed from districts).
        note = f"the source's own state figures for {own.get('year')}"
        groups = own.get("groups")
        if groups is None:
            return {"summary": summary, "period": period, "overall": {}, "groups": [],
                    "groups_total": 0, "note": own.get("note") or "state level only"}
        if "state" in filters:
            hit = next((g for g in groups if g["state_name"].lower() == filters["state"][0].lower()), None)
            return {"summary": summary, "period": own.get("year") or period,
                    "overall": {column: {"value": hit["value"] if hit else None}},
                    "groups": [], "groups_total": 0, "note": note.replace("figures", "figure")}
        rows = [{"state": g["state_name"], "value": g["value"]} for g in groups]
        return {"summary": summary, "period": own.get("year") or period,
                "overall": {column: {"value": (own.get("overall") or {}).get("value"),
                                     "note": (own.get("overall") or {}).get("note")}},
                "groups": rows[:50] if group == "state" else [],
                "groups_total": len(rows) if group == "state" else 0, "note": note}
    groups = result.get("groups") or [] if group != "none" else []
    return {"summary": summary, "period": period, "overall": result.get("overall"),
            "groups": groups[:50], "groups_total": len(groups)}


KNOWN_HOSTS = [
    {"name": "Census of India 2011 (API)", "url": "https://censusindia.gov.in/nada/index.php/api/",
     "type": "api", "notes": "District-level population and literacy. Fetched once."},
    {"name": "HMIS Standard Reports", "url": "https://hmis.mohfw.gov.in/", "type": "api",
     "notes": "Monthly health service data; the latest years are re-pulled each refresh."},
    {"name": "data.gov.in", "url": "https://data.gov.in/", "type": "api",
     "notes": "Open government datasets (needs an API key)."},
    {"name": "Any web page", "url": None, "type": "web",
     "notes": "A page with tables or linked files; pick the tables and how to file them."},
]


def find_source(db: Session, scope: AgentScope, args: dict) -> dict:
    query = str(args.get("text") or "")
    hits = get_store(db).search(db, "sources", query, partner_id=scope.partner_id,
                                survey_id=scope.survey_id, k=5)
    return {"summary": f"Sources matching '{query}'",
            "registered": [{"name": h.doc.doc_key, "text": h.doc.text, **h.doc.metadata}
                           for h in hits],
            "known_hosts": KNOWN_HOSTS}


# ---------------------------------------------------------------- propose tools

def _pending(db, scope, wf, action_type, payload, summary, preview=None) -> dict:
    action = actions.create_pending(db, scope, capability=CAPABILITY_NAME,
                                    action_type=action_type, payload=payload, summary=summary,
                                    preview=preview, based_on=based_on(wf))
    return {"pending_action": {"id": action.id, "summary": action.summary,
                               "preview": action.preview},
            "note": "Proposed. Nothing changes until the user approves it."}


def _source_names(source) -> tuple[set[str], str]:
    """(exact names, free text) a person or the model may call a source by."""
    url = (source.request.get("url") if source.kind == "fetch" else source.page_url) or ""
    host = (urlparse(url).hostname or "").lower()
    exact = {source.key.lower(), source.label.lower(), host, host.removeprefix("www."),
             url.lower()} - {""}
    return exact, f"{source.label} {url}".lower()


def _pick_sources(sources: list, include: list[str], exclude: list[str]) -> list:
    """Keep the sources named in `include` (all when empty), minus those in `exclude`.

    A name is a source key, its label or its address (host or full URL). A name
    that matches nothing is an error, so a typo can't silently keep a source.
    """
    def matching(name: str) -> list:
        wanted = name.strip().lower()
        hits = [s for s in sources if wanted in _source_names(s)[0]]
        return hits or [s for s in sources if wanted and wanted in _source_names(s)[1]]

    def resolve(names: list[str]) -> set[str]:
        keys: set[str] = set()
        for name in names:
            hits = matching(str(name))
            if not hits:
                listed = "; ".join(f"{s.key} ({s.label})" for s in sources)
                raise ToolError(f"No source matches '{name}'. This survey's sources: {listed}.")
            keys |= {s.key for s in hits}
        return keys

    keep = resolve(include) if include else {s.key for s in sources}
    keep -= resolve(exclude)
    return [s for s in sources if s.key in keep]


def propose_setup_refresh(db: Session, scope: AgentScope, args: dict) -> dict:
    if find_workflow(db, scope) is not None:
        raise ToolError("This survey already has an automatic refresh.")
    try:
        draft, state = draft_from_history(db, scope.survey_id)
    except NothingToAdopt as exc:
        raise ToolError(str(exc))
    except ValidationError as exc:
        raise ToolError(_error_text(exc))
    picked = _pick_sources(draft.sources, list(args.get("include") or []),
                           list(args.get("exclude") or []))
    try:
        config = EtlConfig.model_validate({**draft.model_dump(mode="json"),
                                           "sources": [s.model_dump(mode="json") for s in picked]})
    except ValidationError as exc:
        raise ToolError(_error_text(exc))
    schedule = _schedule(args.get("schedule") or {"kind": "daily"})
    preview = {"sources": [{"key": s.key, "label": s.label, "refresh": s.refresh}
                           for s in config.sources], "schedule": schedule}
    left_out = [s.label for s in draft.sources if s.key not in {p.key for p in picked}]
    if left_out:
        preview["left_out"] = left_out
    labels = ", ".join(s.label for s in config.sources)
    # The exact setup is stored, so Approve creates what was previewed even if
    # the survey's history changes in between.
    payload = {"schedule": schedule, "config": config.model_dump(mode="json"),
               "source_state": {k: v for k, v in state.items()
                                if k in {s.key for s in config.sources}}}
    return _pending(db, scope, None, "setup_refresh", payload,
                    f"Set up an automatic {schedule['kind']} refresh of {labels}", preview)


def _new_source(db, scope, wf, args):
    taken = {s["key"] for s in wf.config.get("sources", [])}
    if args.get("request"):
        request = {**args["request"], "survey_id": scope.survey_id}
        try:
            return _fetch_source(request, taken)
        except ValidationError as exc:
            raise ToolError(f"That request is not valid: {_error_text(exc)}")
    if args.get("page_url") and args.get("tables"):
        host = urlparse(args["page_url"]).hostname or "page"
        key, n = f"web-{host}", 2
        while key in taken:
            key, n = f"web-{host}-{n}", n + 1
        try:
            return WebSource(key=key, label=host, page_url=args["page_url"],
                             tables=[WebTableMapping(**t) for t in args["tables"]])
        except (ValidationError, TypeError) as exc:
            raise ToolError(f"Those tables are not valid: {exc}")
    raise ToolError("Give either a fetch `request`, or a `page_url` with its `tables`.")


def propose_add_source(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    source = _new_source(db, scope, wf, args)
    try:
        EtlConfig.model_validate({**wf.config, "sources": [*wf.config["sources"],
                                                          source.model_dump(mode="json")]})
    except ValidationError as exc:
        raise ToolError(_error_text(exc))
    try:
        preview = sample.sample_fetch(db, scope.survey_id, source)
    except Exception as exc:  # noqa: BLE001 — the reason goes back to the user
        db.rollback()
        raise ToolError(f"Trying a sample of this source failed: {exc}")
    return _pending(db, scope, wf, "add_source", {"source": source.model_dump(mode="json")},
                    f"Add source '{source.label}' to the refresh ({source.refresh})", preview)


def propose_remove_source(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    key = args.get("key")
    source = next((s for s in wf.config.get("sources", []) if s["key"] == key), None)
    if source is None:
        raise ToolError(f"No source '{key}' in this refresh.")
    out = _pending(db, scope, wf, "remove_source", {"key": key},
                   f"Remove source '{source['label']}' from the refresh")
    out["note"] += (" Approving only stops future refreshes from fetching this source; data "
                    "already stored is kept. Nothing can delete stored data from this chat.")
    return out


def _schedule(raw: dict) -> dict:
    try:
        return Schedule(**raw).model_dump()
    except (ValidationError, TypeError) as exc:
        raise ToolError(f"That schedule is not valid: {exc}")


def propose_schedule(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    schedule = _schedule({k: args.get(k) for k in ("kind", "time", "weekday") if k in args})
    when = schedule["kind"] if schedule["kind"] == "manual" else \
        f"{schedule['kind']} at {schedule['time'] or 'a night-time slot'} IST"
    return _pending(db, scope, wf, "set_schedule", {"schedule": schedule},
                    f"Change the refresh schedule to {when}")


def propose_run_now(db: Session, scope: AgentScope, args: dict) -> dict:
    wf = require_workflow(db, scope)
    return _pending(db, scope, wf, "run_now", {}, f"Refresh '{wf.name}' now")


NO_ARGS = {"type": "object", "properties": {}}
FETCH_REQUEST = {"type": "object", "description":
                 "A fetch request as POST /ingest/fetch takes it (type api/csv/html, url, and "
                 "for Census level/state, for HMIS path), without survey_id.",
                 "properties": {"type": {"type": "string", "enum": ["api", "csv", "html"]},
                                "url": {"type": "string"},
                                "level": {"type": "string", "description": "Census/HMIS: district, subdistrict, …"},
                                "state": {"type": "integer", "description": "Census: one state's code"},
                                "path": {"type": "string", "description": "HMIS: a folder under Standard Reports"},
                                "report_type": {"type": "string", "description": "HMIS: the report-type folder"},
                                "batch_by": {"type": "string", "enum": ["report_type", "year", "period"]},
                                "last_years": {"type": "integer", "description": "HMIS: how many latest years"}},
                 "required": ["type", "url"]}
TABLE_MAPPING = {"type": "object", "required": ["locator", "name"], "properties": {
    "locator": {"type": "object"}, "name": {"type": "string"},
    "place_column": {"type": "string"}, "state_name": {"type": "string"},
    "state_column": {"type": "string"}, "year": {"type": "string"},
    "year_column": {"type": "string"}, "indicator_column": {"type": "string"}}}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    out = {"type": "object", "properties": properties}
    if required:
        out["required"] = required
    return out


TOOLS = (
    Tool("get_refresh_setup", "This survey's automatic refresh: sources, schedule, last run.",
         NO_ARGS, get_refresh_setup),
    Tool("list_runs", "Recent refresh runs with a one-line summary each.",
         _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 20}}), list_runs),
    Tool("get_run", "One refresh run: steps, findings and what changed. run_id or 'latest'.",
         _obj({"run_id": {"type": "string"}}), get_run),
    Tool("query_history", "Stored KPI values over time. group_level: india, state or district. "
         "Periods look like '2024-2025 UpToMarch'; HMIS periods are cumulative within a year.",
         _obj({"metric_key": {"type": "string"}, "group_level": {"type": "string"},
               "group_key": {"type": "string"}, "period": {"type": "string"},
               "run_id": {"type": "string"}}, ["metric_key", "group_level"]), query_history),
    Tool("list_columns", "The data columns this survey has (Census, HMIS and website figures) "
         "with readable names, and how many per source. Use it when asked what data or "
         "indicators exist; narrow a long list with source or text.",
         _obj({"source": {"type": "string", "enum": ["census", "hmis", "web"]},
               "text": {"type": "string", "description": "Words the name contains, e.g. literacy."}}),
         list_columns),
    Tool("find_indicator", "Find indicators or data columns by meaning, and whether this "
         "survey has them.", _obj({"text": {"type": "string"}}, ["text"]), find_indicator),
    Tool("aggregate", "Sum or average one data column of this survey, or a rate (column per "
         "denominator), overall or by state or district, for one period (default: the latest). "
         "Website figures (web_...) are per year: period is a year like '2026-2027'.",
         _obj({"column": {"type": "string"}, "agg": {"type": "string", "enum": ["sum", "mean"]},
               "group_by": {"type": "string", "enum": ["none", "state", "district"]},
               "state": {"type": "string", "description": "Only this state, e.g. Meghalaya."},
               "district": {"type": "string", "description": "Only this district, e.g. Hyderabad."},
               "denominator": {"type": "string", "description": "For a rate: the column to divide "
                               "by (sums divided), e.g. live births for infant deaths."},
               "scale": {"type": "number", "description": "With denominator: 100 for %, 1000 "
                         "for per 1,000, 100000 for per 100,000."},
               "period": {"type": "string"}}, ["column"]), aggregate),
    Tool("find_source", "Find a data source to add (registered sources and known sites).",
         _obj({"text": {"type": "string"}}, ["text"]), find_source),
    Tool("propose_setup_refresh", "Propose an automatic refresh built from this survey's past "
         "fetches. By default every past source is included; to leave sources out pass "
         "`exclude`, or pass `include` to keep only some. Names are source keys, labels or "
         "website addresses (e.g. raw.githubusercontent.com).",
         _obj({"schedule": {"type": "object"},
               "include": {"type": "array", "items": {"type": "string"}},
               "exclude": {"type": "array", "items": {"type": "string"}}}),
         propose_setup_refresh, kind="propose"),
    Tool("propose_add_source", "Propose adding a data source. A small sample is fetched first "
         "and shown to the user.",
         _obj({"request": FETCH_REQUEST, "page_url": {"type": "string"},
               "tables": {"type": "array", "items": TABLE_MAPPING}}),
         propose_add_source, kind="propose"),
    Tool("propose_remove_source", "Propose removing a source by its key.",
         _obj({"key": {"type": "string"}}, ["key"]), propose_remove_source, kind="propose"),
    Tool("propose_schedule", "Propose a new refresh schedule (daily/weekly/manual, time HH:MM "
         "IST, weekday 0=Monday).",
         _obj({"kind": {"type": "string", "enum": ["daily", "weekly", "manual"]},
               "time": {"type": "string"}, "weekday": {"type": "integer"}}, ["kind"]),
         propose_schedule, kind="propose"),
    Tool("propose_run_now", "Propose refreshing the dashboard now.", NO_ARGS, propose_run_now,
         kind="propose"),
)
