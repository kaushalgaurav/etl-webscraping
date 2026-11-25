"""Checks on an ETL refresh setup that need the database (run when it is saved).

The config model alone can't tell whether a website table it counts towards the
"two sources to merge" minimum can actually be merged; when it can't, every
nightly merge would fail. A table not saved yet is allowed: nothing is known
about it until its first fetch.
"""
from sqlalchemy.orm import Session

from app.modules.web_warehouse import service as web_service
from app.modules.workflows.etl.config import EtlConfig, connector_for


def validate_against_db(db: Session, config: EtlConfig) -> None:
    warehouses = {connector_for(s.request) for s in config.sources if s.kind == "fetch"} - {None}
    if config.merge.connectors is not None:
        warehouses &= set(config.merge.connectors)
    web_sources = [s for s in config.sources if s.kind == "web"]
    if len(warehouses) >= 2 or not web_sources:
        return
    tables = web_service.list_tables(db, config.survey_id)
    named = [t for t in tables for s in web_sources
             if t["page_url"] == s.page_url and t["name"] in {m.name for m in s.tables}]
    if named and not any(t["mergeable"] for t in named):
        reasons = "; ".join(f"'{t['name']}': {t['reason']}" for t in named)
        raise ValueError("The merge needs a website table here, but none of the saved ones can "
                         f"be merged yet ({reasons}).")
