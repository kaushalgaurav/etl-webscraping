"""Website sources: re-scan the page and save its tables again with the saved mapping.

The mapping (district column, state, year...) is what the admin chose in the
Website tab the first time. Tables are found again by their locator; a table
that has moved or vanished is not guessed at — the source is marked
`needs_review` and the tables that were found are still saved. Saving replaces
the same survey + page + table + year, so a re-run updates rather than stacks.
"""
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.models import ScrapeFinding
from app.modules.scraping import feeds, importer, scan as scan_module, service as scraping_service
from app.modules.workflows.etl.config import WebSource
from app.modules.workflows.etl.fetch import SourceOutcome

ITEM_FIELDS = ("place_column", "state_name", "state_column", "year", "year_column",
               "indicator_column", "columns")


def refresh_web_source(db: Session, survey_id: int, source: WebSource,
                       progress: Callable[[str], None]) -> SourceOutcome:
    outcome = SourceOutcome(key=source.key, status="fetched", connector="web")
    try:
        progress(f"Searching {source.page_url}")
        scan = scraping_service.create_scan(db, source.page_url, include_files=True,
                                            render=source.render)
        scan_module.run_scan(db, scan.key, progress)
        findings = db.query(ScrapeFinding).filter(ScrapeFinding.scan_id == scan.id).all()
        items, missing = [], []
        for mapping in source.tables:
            finding = next((f for f in findings
                            if feeds.locator_matches(mapping.locator, f.locator)), None)
            if finding is None:
                missing.append(mapping.name)
                continue
            items.append({"finding_id": finding.key, "name": mapping.name,
                          **{k: getattr(mapping, k) for k in ITEM_FIELDS}})
        outcome.warnings = [f"The page changed; table '{name}' was not found." for name in missing]
        if not items:
            outcome.status = "failed"
            outcome.error = "None of the saved tables were found on the page any more."
            return outcome
        # The unsaved scan, if we stop here, expires on its own after 24h.
        importer.claim_for_import(db, scan.key, items)
        result = importer.run_import(db, scan.key, survey_id, items, progress)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        outcome.status = "failed"
        outcome.error = str(exc) or type(exc).__name__
        return outcome
    outcome.dataset_ids = [i["dataset_id"] for i in result.get("items", []) if i.get("dataset_id")]
    if missing:
        outcome.status = "needs_review"
    return outcome
