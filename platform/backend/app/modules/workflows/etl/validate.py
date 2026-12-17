"""Checks on an ETL refresh setup that need the database (run when it is drafted and saved).

- Two sources to merge: the fetched warehouses, each website source, and each of the
  survey's mergeable uploaded tables (merged on every run, never fetched; spec §10).
- The config model alone can't tell whether a website table it counts towards that
  minimum can actually be merged; when it can't, every nightly merge would fail. A table
  not saved yet is allowed: nothing is known about it until its first fetch.
"""
from sqlalchemy.orm import Session

from app.modules.merging import figure_kinds
from app.modules.upload_warehouse import service as upload_service
from app.modules.web_warehouse import service as web_service
from app.modules.workflows.etl.config import EtlConfig, connector_for


def validate_against_db(db: Session, config: EtlConfig) -> None:
    """ValueError with the reason when this setup could never merge."""
    warehouses = {connector_for(s.request) for s in config.sources if s.kind == "fetch"} - {None}
    if config.merge.connectors is not None:
        warehouses &= set(config.merge.connectors)
    web_sources = [s for s in config.sources if s.kind == "web"]
    web = len(web_sources)
    # The merge joins tables of one name (one file saved for several years) into one source
    # (`web_join.load_table_frames`), so they count once here too (review 2026-12-16).
    uploads = len({figure_kinds.slug(t["name"])
                   for t in upload_service.list_tables(db, config.survey_id) if t.get("mergeable")})
    if len(warehouses) + web + uploads < 2:
        have = sorted(warehouses) + (["website"] * web) + (["uploaded file"] * uploads)
        raise ValueError(
            "A dashboard needs at least two sources to merge (e.g. Census + HMIS, or "
            f"HMIS + a website table). This survey has: {', '.join(have) or 'none'}.")
    if len(warehouses) + uploads >= 2 or not web_sources:
        return
    tables = web_service.list_tables(db, config.survey_id)
    named = [t for t in tables for s in web_sources
             if t["page_url"] == s.page_url and t["name"] in {m.name for m in s.tables}]
    if named and not any(t["mergeable"] for t in named):
        reasons = "; ".join(f"'{t['name']}': {t['reason']}" for t in named)
        raise ValueError("The merge needs a website table here, but none of the saved ones can "
                         f"be merged yet ({reasons}).")
