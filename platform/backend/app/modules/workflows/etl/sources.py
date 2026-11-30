"""A refresh keeps up with its survey's sources.

An admin adds a source to a survey the usual way (Fetch Data or a Website
Save, then Clean and Master). Every refresh run first adds whatever the survey
fetched or saved since that the refresh doesn't cover yet (`sync`), with the
refresh policy its kind calls for, so the new source is refreshed from then
on. A new table saved on a page the refresh already reads (another figure from
the ABDM dashboard) joins that page's source instead of becoming a second one.

Removing a source from the refresh is remembered (`removed_sources`), so the
next run doesn't add it back; its data already stored is kept.
"""
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Workflow
from app.modules.scraping.feeds import locator_matches
from app.modules.workflows import service
from app.modules.workflows.etl.adopt import _dedupe_key, history_sources
from app.modules.workflows.etl.config import EtlConfig, FetchSource, WebSource, connector_for

ADD_TO = "add-to:"
WORDS = {"once": "Only once (it is already fetched)", "every_run": "Every run",
         "recent_years": "The latest years, every run"}


@dataclass
class Candidate:
    key: str
    source: FetchSource | WebSource
    state: dict | None
    options: list[str]
    adds_to: str | None = None
    new_tables: list = field(default_factory=list)


def _live(source: WebSource) -> bool:
    return any((t.locator or {}).get("source") == "feed" for t in source.tables)


def identity(source: FetchSource | WebSource) -> str:
    """The same source however its key was spelled: Census, HMIS, one fetch
    address, or one web page's tables / live feeds."""
    if source.kind == "fetch":
        return "fetch:" + (connector_for(source.request) or _dedupe_key(source.request))
    return f"web:{'feed' if _live(source) else 'table'}:{source.page_url}"


def _options(source: FetchSource | WebSource) -> list[str]:
    if source.kind == "web":
        return ["every_run", "once"] if _live(source) else ["once", "every_run"]
    connector = connector_for(source.request)
    if connector == "census":
        return ["once"]
    if connector == "hmis":
        return ["recent_years", "once"]
    return ["once", "every_run"]


def _unique(key: str, taken: set[str]) -> str:
    out, n = key, 2
    while out in taken:
        out, n = f"{key}-{n}", n + 1
    return out


def candidates(db: Session, workflow: Workflow, *, include_removed: bool = False) -> list[Candidate]:
    config = EtlConfig.model_validate(workflow.config)
    found, state = history_sources(db, workflow.survey_id)
    have = {identity(s): s for s in config.sources}
    removed = set() if include_removed else set(config.removed_sources)
    taken = {s.key for s in config.sources}
    out = []
    for source in found:
        ident = identity(source)
        if ident in removed:
            continue
        existing = have.get(ident)
        if existing is None:
            key = _unique(source.key, taken)
            taken.add(key)
            out.append(Candidate(key=key, source=source.model_copy(update={"key": key}),
                                 state=state.get(source.key), options=_options(source)))
        elif source.kind == "web":
            new = [t for t in source.tables
                   if not any(locator_matches(e.locator, t.locator) for e in existing.tables)]
            if new:
                # Shown under the refresh's own source for that page.
                out.append(Candidate(key=ADD_TO + existing.key, source=existing, state=None,
                                     options=[], adds_to=existing.key, new_tables=new))
    return out


def describe(candidate: Candidate) -> dict:
    source = candidate.source
    tables = candidate.new_tables if candidate.adds_to else getattr(source, "tables", [])
    return {
        "key": candidate.key, "label": source.label, "kind": source.kind,
        "connector": connector_for(source.request) if source.kind == "fetch" else "web",
        "address": source.request.get("url") if source.kind == "fetch" else source.page_url,
        "tables": [t.name for t in tables],
        "refresh": source.refresh, "recent_years": getattr(source, "recent_years", None),
        "options": [{"refresh": r, "label": WORDS[r]} for r in candidate.options],
        "adds_to": candidate.adds_to,
        "last_fetched_at": (candidate.state or {}).get("last_fetched_at"),
    }


def _ensure_etl(workflow: Workflow) -> None:
    if workflow.type != "etl_refresh":
        raise HTTPException(status_code=422, detail="Only an ETL refresh has data sources.")


def available(db: Session, workflow: Workflow) -> list[dict]:
    """What the next run will add (removed sources excluded)."""
    _ensure_etl(workflow)
    return [describe(c) for c in candidates(db, workflow)]


def _apply(config: dict, found: Candidate, refresh: str | None,
           recent_years: int | None) -> dict:
    sources = list(config["sources"])
    if found.adds_to:
        i = next(i for i, s in enumerate(sources) if s["key"] == found.adds_to)
        sources[i] = {**sources[i], "tables": [
            *sources[i]["tables"], *[t.model_dump(mode="json") for t in found.new_tables]]}
    else:
        refresh = refresh or found.source.refresh
        if refresh not in found.options:
            allowed = " or ".join(WORDS[o].lower() for o in found.options)
            raise HTTPException(status_code=422, detail=f"{found.source.label} can be refreshed "
                                f"{allowed}, not '{refresh}'.")
        update = {"refresh": refresh}
        if recent_years is not None and found.source.kind == "fetch":
            update["recent_years"] = recent_years
        sources.append(found.source.model_copy(update=update).model_dump(mode="json"))
    removed = [r for r in config.get("removed_sources", []) if r != identity(found.source)]
    return {**config, "sources": sources, "removed_sources": removed}


def _save(db: Session, workflow: Workflow, config: dict, added: list[Candidate]) -> Workflow:
    workflow = service.update_workflow(db, workflow, config=config)
    states = {c.key: c.state for c in added if c.state and not c.adds_to}
    if states:
        # Already fetched: shown as such, and a "once" source isn't fetched again.
        workflow.source_state = {**(workflow.source_state or {}), **states}
        db.commit()
        db.refresh(workflow)
    return workflow


def add(db: Session, workflow: Workflow, key: str, refresh: str | None = None,
        recent_years: int | None = None) -> Workflow:
    """Add one source now, instead of waiting for the next run (a removed one too)."""
    _ensure_etl(workflow)
    found = next((c for c in candidates(db, workflow, include_removed=True) if c.key == key), None)
    if found is None:
        raise HTTPException(status_code=404, detail=f"'{key}' is not a source this survey can "
                            "add; fetch or save it first.")
    return _save(db, workflow, _apply(workflow.config, found, refresh, recent_years), [found])


def label(candidate: Candidate) -> str:
    if candidate.adds_to:
        names = ", ".join(t.name for t in candidate.new_tables)
        return f"{names} (to {candidate.source.label})"
    return candidate.source.label


def sync(db: Session, workflow: Workflow) -> list[str]:
    """Add everything the survey fetched or saved since that the refresh doesn't
    cover, each with its usual refresh policy. Returns what was added."""
    found = candidates(db, workflow)
    if not found:
        return []
    config = workflow.config
    for candidate in found:
        config = _apply(config, candidate, None, None)
    _save(db, workflow, config, found)
    return [label(c) for c in found]


def remove(db: Session, workflow: Workflow, key: str) -> Workflow:
    """Stop refreshing a source, and don't add it back. Its data is kept."""
    _ensure_etl(workflow)
    source = next((s for s in EtlConfig.model_validate(workflow.config).sources if s.key == key),
                  None)
    if source is None:
        raise HTTPException(status_code=404, detail=f"No source '{key}' in this refresh.")
    removed = sorted({*workflow.config.get("removed_sources", []), identity(source)})
    return service.update_workflow(db, workflow, config={
        **workflow.config, "removed_sources": removed,
        "sources": [s for s in workflow.config["sources"] if s["key"] != key]})
