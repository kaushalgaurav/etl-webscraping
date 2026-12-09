"""Try a source on a small sample before it is added, writing nothing to the warehouse.

Census: one state. HMIS: the first folder, one file. CSV / API / web page
table: the connector's own read, public addresses only. Website: no live scan
(see `_web`).
"""
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

import pandas as pd
from sqlalchemy.orm import Session

from app.helpers.dataframe import json_safe_records
from app.modules.ingestion import service as ingestion_service
from app.modules.ingestion.connectors import hmis_reports
from app.modules.ingestion.service import FETCH_TYPE_CONNECTORS
from app.modules.workflows.etl.config import FetchSource, WebSource, connector_for

PREVIEW_ROWS = 20
PUBLIC_ONLY = ("Only public web addresses can be added as a source; this one is a private, "
               "local or non-http address.")


def check_public_url(url: str) -> None:
    """Refuse non-http(s) URLs and hosts that resolve to private, loopback or
    cloud-metadata addresses — the same address guard the Website tab uses.

    The sample runs while a change is only being proposed, and its rows go back
    to the model and the user, so without this a chat message could read
    internal services. (The generic connectors resolve again when fetching; a
    DNS-rebinding host could still differ — those connectors have no guard.)
    """
    from urllib.parse import urlsplit

    from app.modules.scraping import safety
    try:
        safety.check_url(url)
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        safety.resolve_checked(parts.hostname, port, safety.is_public_address)
    except OSError as exc:
        raise ValueError(f"Could not find the address {parts.hostname}.") from exc
    except (safety.ScrapeBlocked, ValueError) as exc:
        raise ValueError(PUBLIC_ONLY) from exc
DEFAULT_CENSUS_STATE = 10  # Bihar

# A sample is tried while the user waits for the reply, so it gets what is left
# of the reply's time minus what the model needs to answer, at most SAMPLE_SECONDS.
SAMPLE_SECONDS = 25
ANSWER_RESERVE_SECONDS = 12
MIN_SAMPLE_SECONDS = 5
# A sample that runs out of time can't be stopped (a fetch has no cancel); it
# finishes in the background, at most two at a time, and its result is dropped.
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agent-sample")


class SampleTooSlow(Exception):
    """The sample didn't finish in the reply's time; nothing was proposed."""


def seconds_left(scope) -> float:
    """Time this reply can give a sample (`deadline` is put in the scope by the chat turn)."""
    deadline = (scope.extras or {}).get("deadline")
    if deadline is None:
        return SAMPLE_SECONDS
    return min(SAMPLE_SECONDS, deadline - time.monotonic() - ANSWER_RESERVE_SECONDS)


def sample_within(survey_id: int, source, seconds: float) -> dict:
    """`sample_fetch` with a time limit. The sample reads no database, so it runs
    without the request's session (a session must not be shared between threads)."""
    if seconds < MIN_SAMPLE_SECONDS:
        raise SampleTooSlow("There is not enough time left in this reply to try a sample of "
                            "the source. Ask to add it again, on its own.")
    future = _pool.submit(sample_fetch, None, survey_id, source)
    try:
        return future.result(timeout=seconds)
    except FutureTimeout:
        raise SampleTooSlow(f"Trying a sample of this source took longer than {seconds:.0f} "
                            "seconds, so nothing was proposed. The site may be slow right "
                            "now; try again later.") from None


def _result(df: pd.DataFrame | None, warnings: list[str] | None = None) -> dict:
    df = df if df is not None else pd.DataFrame()
    return {"rows": int(len(df)), "columns": [str(c) for c in df.columns][:60],
            "preview": json_safe_records(df.head(PREVIEW_ROWS)), "warnings": warnings or []}


def _web(db: Session | None, source: WebSource) -> dict:
    """No live scan here: a scan can take minutes (and a browser), far too long
    for a chat request. The tables were chosen from a Website-tab scan already;
    the first refresh reads the page and reports any table it can't find."""
    check_public_url(source.page_url)
    return {"rows": 0, "columns": [], "preview": [], "warnings": [
        f"The page is read on the first refresh; {len(source.tables)} table(s) chosen: "
        + ", ".join(m.name for m in source.tables) + "."]}


def _first_hmis_folder(path: str, report_type: str | None, max_depth: int = 8) -> list[tuple[str, str]]:
    """[(label, folder)] for the first folder holding reports, in the report type's
    latest year: a handful of listings. Walking every folder first (plan_chunks)
    took hours on the real site and hung the chat (2026-11-27)."""
    report_type = report_type or hmis_reports.DEFAULT_REPORT_TYPE
    current = path
    for depth in range(max_depth):
        entries = hmis_reports.list_directory(current)
        if any(e.is_data_file for e in entries):
            return [(" / ".join(current.split("/")[1:]) or current, current)]
        folders = [e for e in entries if e.is_directory]
        level = len([p for p in current.strip("/").split("/") if p]) - 1
        if level == 0:  # the report-type folders
            folders = [e for e in folders if e.name == report_type] or folders[:0]
        elif level == 1:  # year folders, named "2019-2020": the latest one
            folders = sorted(folders, key=lambda e: e.name)[-1:]
        if not folders:
            return []
        child = hmis_reports.strip_basedir(folders[0].path).lstrip("/")
        if not child or child == current:
            return []
        current = child
    return []


def sample_fetch(db: Session | None, survey_id: int, source: FetchSource | WebSource) -> dict:
    if isinstance(source, WebSource):
        return _web(db, source)
    request = source.request
    connector = connector_for(request)
    if connector == "census":
        config = {"state": request.get("state") or DEFAULT_CENSUS_STATE,
                  "district": request.get("district"), "level": request.get("level") or "district",
                  "urbrur": request.get("urbrur", 0), "verify_ssl": request.get("verify_ssl", False)}
        result = ingestion_service.ingest_with_params("census_india", config)
        return _result(result.dataframe, result.warnings)
    if connector == "hmis":
        path = request.get("path") or hmis_reports.ROOT
        plan = _first_hmis_folder(path, request.get("report_type"))
        if not plan:
            raise ValueError(f"No HMIS report folders found under '{path}'.")
        for chunk in hmis_reports.iter_chunks(path, max_files_per_chunk=1, plan=plan,
                                              file_pattern=request.get("file_pattern")):
            return _result(chunk.dataframe)
        return _result(None, ["The first HMIS folder had no readable reports."])
    check_public_url(request["url"])
    override = None if request["type"] == "api" else FETCH_TYPE_CONNECTORS.get(request["type"])
    result = ingestion_service.ingest_from_url(request["url"], connector_override=override)
    return _result(result.dataframe, result.warnings)
