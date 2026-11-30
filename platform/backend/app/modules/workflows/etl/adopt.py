"""Draft a refresh setup for a survey from what was already fetched into it.

So an existing survey can be put on a schedule without anyone re-entering its
sources: every successful fetch job and saved Website table for the survey
becomes a source, with the refresh policy its kind of data calls for.
"""
import re
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.models import Job, WebTable
from app.modules.ingestion.schemas import FetchRequest
from app.modules.workflows.etl.config import (EtlConfig, FetchSource, WebSource,
                                              WebTableMapping, connector_for)


class NothingToAdopt(ValueError):
    """The survey has no successful fetches or saved Website tables."""


def _dedupe_key(request: dict) -> str:
    host = (urlparse(request.get("url") or "").hostname or "").lower()
    parts = [host, request.get("path"), request.get("level"), request.get("state"),
             request.get("district"), request.get("url")]
    return "|".join("" if p is None else str(p) for p in parts)


def _unique_key(base: str, taken: set[str]) -> str:
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    taken.add(key)
    return key


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "source"


def _fetch_source(request: dict, taken: set[str]) -> FetchSource:
    connector = connector_for(request)
    host = (urlparse(request.get("url") or "").hostname or "source").lower()
    if connector == "census":
        key, label, refresh = "census", f"Census 2011 ({request.get('level') or 'district'})", "once"
    elif connector == "hmis":
        key, label, refresh = "hmis", "HMIS", "recent_years"
    else:
        # Generic sources land in their own ds_<id> tables, not the dashboard;
        # re-pulling them nightly would only pile up unused tables.
        key, label, refresh = _slug(host), request.get("name") or host, "once"
    return FetchSource(key=_unique_key(key, taken), label=label, request=request,
                       refresh=refresh)


def _web_sources(db: Session, survey_id: int, taken: set[str]) -> list[tuple[WebSource, object]]:
    """One source per page and kind: live feeds refresh every run, tables found
    on a page or in a file once. (source, when last saved)."""
    groups: dict[tuple[str, str], list[WebTable]] = {}
    for table in (db.query(WebTable).filter(WebTable.survey_id == survey_id)
                  .order_by(WebTable.id).all()):
        groups.setdefault((table.page_url, table.kind or "table"), []).append(table)
    out = []
    for (page_url, kind), tables in groups.items():
        host = urlparse(page_url).hostname or page_url
        live = kind == "feed"
        source = WebSource(
            key=_unique_key(f"web-{_slug(host)}{'-live' if live else ''}", taken),
            label=f"{host} (live)" if live else host, page_url=page_url,
            refresh="every_run" if live else "once",
            tables=[WebTableMapping(
                locator=t.source_locator or {}, name=t.name, place_column=t.place_column,
                state_name=t.state_name, state_column=t.state_column, year=t.year,
                year_column=t.year_column, indicator_column=t.indicator_column,
                columns=t.kept_columns) for t in tables])
        out.append((source, max(t.updated_at or t.created_at for t in tables)))
    return out


def web_sources(db: Session, survey_id: int, taken: set[str]) -> list[WebSource]:
    return [source for source, _ in _web_sources(db, survey_id, taken)]


def _when(job: Job):
    return job.finished_at or job.created_at


def draft_from_history(db: Session, survey_id: int) -> tuple[EtlConfig, dict]:
    """(config, source_state) for the survey. Raises NothingToAdopt or a validation error."""
    sources, state = history_sources(db, survey_id)
    if not sources:
        raise NothingToAdopt(f"Survey {survey_id} has no successful fetches or saved "
                             "Website tables to build a refresh from.")
    return EtlConfig(survey_id=survey_id, sources=sources), state


def history_sources(db: Session, survey_id: int) -> tuple[list, dict]:
    """([source], source_state) for everything the survey fetched or saved, each
    with the refresh policy its kind calls for. Not checked as a whole setup."""
    jobs = (db.query(Job)
            .filter(Job.job_type.in_(("fetch", "hmis_crawl")), Job.status == "succeeded")
            .all())
    newest: dict[str, tuple[Job, dict]] = {}
    for job in jobs:
        request = (job.result or {}).get("request") or {}
        # JSON operators differ between SQLite and Postgres, so filter here.
        if request.get("survey_id") != survey_id:
            continue
        # HMIS crawl children: the crawl's own request stands for them.
        if request.get("replace_survey") is False:
            continue
        key = _dedupe_key(request)
        kept = newest.get(key)
        if kept is None or _when(job) > _when(kept[0]):
            newest[key] = (job, request)

    # Each Census or (top-level) HMIS fetch replaces the survey's rows from that
    # source, so only the newest one is in the data (and a setup may hold one
    # Census source).
    for connector in ("census", "hmis"):
        same = [k for k, (_, request) in newest.items() if connector_for(request) == connector]
        if len(same) > 1:
            keep = max(same, key=lambda k: _when(newest[k][0]))
            for k in same:
                if k != keep:
                    del newest[k]

    taken: set[str] = set()
    sources: list = []
    state: dict = {}
    for job, request in sorted(newest.values(), key=lambda pair: pair[0].created_at):
        clean = FetchRequest(**request).model_dump(mode="json")
        source = _fetch_source(clean, taken)
        sources.append(source)
        state[source.key] = {"last_fetched_at": _when(job).isoformat(), "last_status": "fetched"}

    for source, latest in _web_sources(db, survey_id, taken):
        sources.append(source)
        state[source.key] = {"last_fetched_at": latest.isoformat(), "last_status": "fetched"}
    return sources, state
