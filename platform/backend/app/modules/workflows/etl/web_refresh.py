"""Website sources: re-scan the page and save its tables again with the saved mapping.

The mapping (district column, state, year...) is what the admin chose in the
Website tab the first time. Tables are found again by their locator; a table
that has moved or vanished is not guessed at — the source is marked
`needs_review` and the tables that were found are still saved. Saving replaces
the same survey + page + table + year, so a re-run updates rather than stacks.
"""
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.modules.web_warehouse import unmatched
from app.core.config import settings
from app.models import ScrapeFinding, WebTable
from app.models.common import utcnow
from app.modules.live_feeds import replay as live_replay, snapshot as live_snapshot
from app.modules.live_feeds.template import FeedTemplate
from app.modules.scraping.fetcher import Deadline, Fetcher
from app.modules.scraping import feeds, importer, scan as scan_module, service as scraping_service
from app.modules.workflows.etl.config import WebSource
from app.modules.workflows.etl.fetch import SourceOutcome

HTTP_FAILURES_BEFORE_BROWSER = 2
ITEM_FIELDS = ("place_column", "state_name", "state_column", "year", "year_column",
               "indicator_column", "columns")


def feed_fetcher() -> Fetcher:
    """The Fetcher feed replays use (tests swap it)."""
    return Fetcher(deadline=Deadline(settings.scrape_scan_seconds))


def _feed_table(db: Session, survey_id: int, mapping) -> WebTable | None:
    return next((t for t in db.query(WebTable).filter(WebTable.survey_id == survey_id,
                                                      WebTable.kind == "feed")
                 if feeds.locator_matches(t.source_locator, mapping.locator)), None)


def _refresh_feed(db: Session, table: WebTable, progress) -> list[str]:
    """Replay one feed table and append a snapshot; raises when the feed can't be read."""
    template = FeedTemplate(**table.template)
    progress(f"Reading live feed '{table.name}'")
    fetched = live_replay.fetch_all(template, feed_fetcher())
    snap = live_snapshot.write(db, table, fetched, utcnow())
    unmatched.remember_dropped(table, snap.dropped)  # names the district list doesn't know
    table.status = "saved"  # its clean/master are rebuilt by the run
    template_json = dict(table.template)
    template_json["http_failures"] = 0
    table.template = template_json
    db.commit()
    warnings = []
    total = len(template.state_param.values) if template.state_param else 0
    if snap.states_failed:
        warnings.append(f"'{table.name}': {len(snap.states_failed)} of {total} states not "
                        "refreshed (their previous values are kept)")
    return warnings


def refresh_web_source(db: Session, survey_id: int, source: WebSource,
                       progress: Callable[[str], None]) -> SourceOutcome:
    outcome = SourceOutcome(key=source.key, status="fetched", connector="web")
    rescan, failed, fed = [], [], 0
    for mapping in source.tables:
        table = _feed_table(db, survey_id, mapping)
        if table is None:
            rescan.append(mapping)
            continue
        if (table.template or {}).get("replay") == "browser":
            rescan.append(mapping)
            continue
        try:
            outcome.warnings += _refresh_feed(db, table, progress)
            fed += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            template_json = dict(table.template)
            template_json["http_failures"] = int(template_json.get("http_failures") or 0) + 1
            if template_json["http_failures"] >= HTTP_FAILURES_BEFORE_BROWSER:
                template_json["replay"] = "browser"
                outcome.warnings.append(f"'{table.name}': calling the feed directly failed "
                                        f"twice ({exc}); reading it through the browser from now on")
                rescan.append(mapping)
            else:
                failed.append(f"'{table.name}': {exc}")
            table.template = template_json
            db.commit()
    outcome.warnings += failed
    if rescan:
        frozen = [t.name for t in (_feed_table(db, survey_id, m) for m in rescan)
                  if t is not None and (t.template or {}).get("state_param")]
        outcome = _rescan_page(db, survey_id, source, rescan, progress, outcome,
                               had_success=bool(fed))
        if frozen:
            outcome.warnings += [f"'{name}': district figures can't be refreshed while the feed "
                                 "is read through the browser; they keep their last values"
                                 for name in frozen]
            if outcome.status == "fetched":
                outcome.status = "needs_review"
        return outcome
    if failed and not fed:
        outcome.status = "failed"
        outcome.error = "; ".join(failed)
    return outcome


def rescan_item(mapping, finding_key: str, table) -> dict:
    """The Save item for a table found again by a re-scan. A saved table keeps
    its current name and figure names (it may have been renamed since)."""
    item = {"finding_id": finding_key, "name": table.name if table is not None else mapping.name,
            **{k: getattr(mapping, k) for k in ITEM_FIELDS}}
    if table is not None and table.indicator_meta:
        item["indicators"] = table.indicator_meta
    return item


def _rescan_page(db: Session, survey_id: int, source: WebSource, mappings: list,
                 progress: Callable[[str], None], outcome: SourceOutcome,
                 had_success: bool = False) -> SourceOutcome:
    """Search the page again (in the browser when needed) and save the mapped
    tables from what is found, like the first Save."""
    try:
        progress(f"Searching {source.page_url}")
        scan = scraping_service.create_scan(db, source.page_url, include_files=True,
                                            render=source.render)
        scan_module.run_scan(db, scan.key, progress)
        findings = db.query(ScrapeFinding).filter(ScrapeFinding.scan_id == scan.id).all()
        items, missing = [], []
        for mapping in mappings:
            finding = next((f for f in findings
                            if feeds.locator_matches(mapping.locator, f.locator)), None)
            if finding is None:
                missing.append(mapping.name)
                continue
            items.append(rescan_item(mapping, finding.key, _feed_table(db, survey_id, mapping)))
        outcome.warnings += [f"The page changed; table '{name}' was not found." for name in missing]
        if not items:
            if not had_success:
                outcome.status = "failed"
                outcome.error = "None of the saved tables were found on the page any more."
            return outcome
        # The unsaved scan, if we stop here, expires on its own after 24h.
        importer.claim_for_import(db, scan.key, items)
        result = importer.run_import(db, scan.key, survey_id, items, progress)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if not had_success:
            outcome.status = "failed"
        outcome.error = str(exc) or type(exc).__name__
        return outcome
    outcome.dataset_ids = [i["dataset_id"] for i in result.get("items", []) if i.get("dataset_id")]
    if missing:
        outcome.status = "needs_review"
    return outcome
