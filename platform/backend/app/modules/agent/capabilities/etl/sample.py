"""Try a source on a small sample before it is added, writing nothing to the warehouse.

Census: one state. HMIS: the first folder, one file. CSV / API / web page
table: the connector's own read. Website: a scan (it stays in the scan
staging area and expires as usual).
"""
import pandas as pd
from sqlalchemy.orm import Session

from app.helpers.dataframe import json_safe_records
from app.modules.ingestion import service as ingestion_service
from app.modules.ingestion.connectors import hmis_reports
from app.modules.ingestion.service import FETCH_TYPE_CONNECTORS
from app.modules.workflows.etl.config import FetchSource, WebSource, connector_for

PREVIEW_ROWS = 20
DEFAULT_CENSUS_STATE = 10  # Bihar


def _result(df: pd.DataFrame | None, warnings: list[str] | None = None) -> dict:
    df = df if df is not None else pd.DataFrame()
    return {"rows": int(len(df)), "columns": [str(c) for c in df.columns][:60],
            "preview": json_safe_records(df.head(PREVIEW_ROWS)), "warnings": warnings or []}


def _web(db: Session, source: WebSource) -> dict:
    from app.models import ScrapeFinding
    from app.modules.scraping import scan as scan_module, service as scraping_service
    scan = scraping_service.create_scan(db, source.page_url, include_files=True,
                                        render=source.render)
    scan_module.run_scan(db, scan.key)
    findings = db.query(ScrapeFinding).filter(ScrapeFinding.scan_id == scan.id).all()
    wanted = [m.locator for m in source.tables]
    matched = [f for f in findings if (f.locator or {}) in wanted]
    missing = [m.name for m in source.tables if m.locator not in [f.locator for f in matched]]
    if not matched:
        raise ValueError("None of the chosen tables were found on the page.")
    first = matched[0]
    return {"rows": int(first.rows or 0), "columns": first.column_names or [],
            "preview": (first.preview or [])[:PREVIEW_ROWS],
            "warnings": [f"Table '{name}' was not found on the page." for name in missing]}


def sample_fetch(db: Session, survey_id: int, source: FetchSource | WebSource) -> dict:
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
        plan = hmis_reports.plan_chunks(path)[:1]
        if not plan:
            raise ValueError(f"No HMIS report folders found under '{path}'.")
        for chunk in hmis_reports.iter_chunks(path, max_files_per_chunk=1, plan=plan,
                                              file_pattern=request.get("file_pattern")):
            return _result(chunk.dataframe)
        return _result(None, ["The first HMIS folder had no readable reports."])
    override = None if request["type"] == "api" else FETCH_TYPE_CONNECTORS.get(request["type"])
    result = ingestion_service.ingest_from_url(request["url"], connector_override=override)
    return _result(result.dataframe, result.warnings)
