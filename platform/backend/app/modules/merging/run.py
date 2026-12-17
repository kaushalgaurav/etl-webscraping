"""Execute a merge request.

Lives apart from the router because a merge runs too long to answer inside an
HTTP request: it reads whole master layers into pandas and joins them, which
on production-sized data takes minutes and had the proxy returning 503 before
the app ever replied. The endpoint enqueues a job and this is what the worker
runs.
"""
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.crud import dataset as dataset_crud
from app.models import Dataset
from app.modules.census_warehouse import schema as census_schema
from app.modules.cleaning.service import WAREHOUSE_OPERATIONS, clean_dataframe
from app.modules.live_feeds import state_dashboard
from app.modules.merging import survey, web_join
from app.modules.merging.service import MergeError, merge_dataframes
from app.modules.web_warehouse.family import UPLOAD, WEB


class DistrictMergeSkipped(Exception):
    """Only state-level sources (or fewer than two district-level ones): the state
    values were written to dashboard_state and there is nothing to join by district."""


class MergeRequestError(Exception):
    """A request that cannot be satisfied — reported back as the job's error."""


def run_clean(
    db: Session, request: dict, progress_callback: Callable[[str], None] | None = None
) -> tuple[Dataset, dict]:
    """Re-clean dashboard_master in place. Returns (dataset, summary).

    A merge already cleans what it writes, so this is for re-running cleaning
    after the operation list changes, or after rows were loaded by something
    other than a merge. It rewrites the same rows it read — scoped to one
    survey when given — so the other surveys are untouched.
    """
    def report_progress(message: str) -> None:
        if progress_callback:
            progress_callback(message)

    survey_id = request.get("survey_id")
    operations = request.get("operations") or list(WAREHOUSE_OPERATIONS)

    report_progress(f"loading {survey.DASHBOARD_TABLE}")
    try:
        df = survey.load_dashboard(db, survey_id)
    except survey.SurveyMergeError as exc:
        raise MergeRequestError(str(exc)) from exc

    before = df.shape
    # The bookkeeping columns are dropped before cleaning and re-stamped on
    # write. Left in, `standardize_columns` strips their leading underscore
    # (`_dataset_id` -> `dataset_id`), so the write adds a fresh `_dataset_id`
    # beside the renamed copy and the table gains two dead columns per clean.
    # survey_id stays: a clean of every survey must give each row back its own survey.
    df = df.drop(columns=[survey.DATASET_COL, survey.INGESTED_COL], errors="ignore")

    report_progress(f"cleaning {before[0]:,} row(s)")
    try:
        df, report = clean_dataframe(df, operations)
    except ValueError as exc:
        # An unknown operation name — a request problem, not a failure.
        raise MergeRequestError(str(exc)) from exc

    # The frame was read from the table it is about to replace, so the delete
    # has to happen after a successful clean, never before: a clean that raises
    # would otherwise have already destroyed the rows.
    report_progress("rewriting")
    # Not committed on its own: persist_dataframe commits the delete and the
    # rewrite together, so a failed write leaves the old rows in place.
    cleared = survey.clear_dashboard(db, survey_id, commit=False)
    report.append(f"Rewrote {cleared:,} {survey.DASHBOARD_TABLE} row(s).")

    dataset = dataset_crud.persist_dataframe(
        db,
        df,
        name=request.get("name") or (
            f"Dashboard master cleaned - survey {survey_id}" if survey_id is not None
            else "Dashboard master cleaned - all surveys"
        ),
        stage="master",
        connector=survey.CLEAN_CONNECTOR,
        source_ref=None,
        parent_ids=[],
        table_name=survey.DASHBOARD_TABLE,
        survey_id=survey_id,
    )
    dataset.notes = " | ".join(report)
    db.add(dataset)
    db.commit()
    db.refresh(dataset)

    return dataset, {
        "dataset_id": dataset.id,
        "table": dataset.table_name,
        "survey_id": survey_id,
        "operations": operations,
        "rows_before": before[0],
        "rows_after": dataset.row_count,
        "columns_before": before[1],
        "columns_after": dataset.column_count,
        "steps": report,
    }


def _join_with_web(db: Session, survey_id: int, request: dict, web_tables: list[str],
                   upload_tables: list[str], report: list[str],
                   report_progress: Callable[[str], None]):
    """The survey merge when Website or uploaded tables are ticked: district + year joins."""
    requested = request.get("connectors")
    chosen = list(requested) if requested is not None else survey.available_connectors(db, survey_id)
    unknown = [c for c in chosen if c not in survey.WAREHOUSES]
    if unknown:
        raise MergeRequestError(f"Unknown connector(s): {', '.join(unknown)}. "
                                f"Available: {', '.join(survey.WAREHOUSES)}")
    masters = {}
    for connector in chosen:
        report_progress(f"loading {connector} master")
        try:
            masters[connector] = survey.load_master(db, connector, survey_id)
        except survey.SurveyMergeError as exc:
            raise MergeRequestError(str(exc)) from exc
    web_frames, web_places = [], None
    upload_frames, upload_places = [], None
    try:
        if web_tables:
            report_progress(f"loading {len(web_tables)} Website table(s)")
            web_frames, web_places = web_join.load_table_frames(db, survey_id, web_tables, WEB)
        if upload_tables:
            report_progress(f"loading {len(upload_tables)} uploaded table(s)")
            upload_frames, upload_places = web_join.load_table_frames(
                db, survey_id, upload_tables, UPLOAD)
    except web_join.WebMergeError as exc:
        raise MergeRequestError(str(exc)) from exc
    state_rows = request.get("_state_rows", 0)
    total_sources = len(chosen) + len(web_frames) + len(upload_frames)
    # A live dashboard's district figures are enough on their own (it needs no
    # Census or HMIS); otherwise merging still needs two sources.
    if web_frames and web_join.has_live_feed(db, survey_id, web_tables):
        pass
    elif total_sources >= 2:
        pass
    elif state_rows:
        raise DistrictMergeSkipped(
            f"Survey {survey_id}: district merge skipped ({', '.join(chosen) or 'no warehouse'}, "
            f"{len(web_frames)} district-level Website table name(s) and "
            f"{len(upload_frames)} uploaded table name(s)); "
            f"{state_rows} state row(s) written to dashboard_state.")
    else:
        raise MergeRequestError(
            f"Merging needs at least two sources; survey {survey_id} has "
            f"{', '.join(chosen) or 'no warehouse'}, {len(web_frames)} Website table name(s) "
            f"and {len(upload_frames)} uploaded table name(s) ticked.")
    report_progress(f"joining {total_sources} source(s)")
    places = [p for p in (web_places, upload_places) if p is not None and not p.empty]
    master_df, merge_report = web_join.join_with_web(
        masters.get("census"), masters.get("hmis"), web_frames, places, uploads=upload_frames)
    source_labels = (chosen
                     + (["Website"] if web_frames else [])
                     + (["uploads"] if upload_frames else []))
    source_names = chosen + (["web"] if web_frames else []) + (["upload"] if upload_frames else [])
    report.append(f"Survey {survey_id}: merged {', '.join(source_labels)} on district and year.")
    report += merge_report
    return master_df, [], source_names


def run_merge(
    db: Session, request: dict, progress_callback: Callable[[str], None] | None = None
) -> tuple[Dataset, dict]:
    """Merge, clean, and persist. Returns (dataset, summary)."""
    def report_progress(message: str) -> None:
        if progress_callback:
            progress_callback(message)

    report: list[str] = []
    survey_id = request.get("survey_id")
    join_key = request.get("join_key")
    web_tables = request.get("web_tables") or []
    upload_tables = request.get("upload_tables") or []

    state_rows = 0
    if survey_id and (web_tables or upload_tables):
        if web_tables:
            report_progress("writing dashboard_state")
            state_rows = state_dashboard.build(db, survey_id, web_tables)
            if state_rows:
                report.append(f"Wrote {state_rows} state row(s) to dashboard_state.")
        try:
            master_df, parents, names = _join_with_web(
                db, survey_id, {**request, "_state_rows": state_rows}, web_tables,
                upload_tables, report, report_progress)
        except DistrictMergeSkipped as skipped:
            report.append(str(skipped))
            return None, {"dataset_id": None, "table": None, "rows": 0, "columns": 0,
                          "steps": report, "state_rows": state_rows}
    elif survey_id:
        chosen = request.get("connectors") or survey.available_connectors(db, survey_id)
        unknown = [c for c in chosen if c not in survey.WAREHOUSES]
        if unknown:
            raise MergeRequestError(
                f"Unknown connector(s): {', '.join(unknown)}. "
                f"Available: {', '.join(survey.WAREHOUSES)}"
            )
        if len(chosen) < 2:
            raise MergeRequestError(
                f"Survey {survey_id} has master data in {chosen or 'no'} warehouse(s); "
                "merging needs at least two. Fetch the other source under the same "
                "survey_id and build its master."
            )

        frames = []
        for index, connector in enumerate(chosen, start=1):
            report_progress(f"[{index}/{len(chosen)}] loading {connector} master")
            try:
                frames.append(survey.load_master(db, connector, survey_id))
            except survey.SurveyMergeError as exc:
                raise MergeRequestError(str(exc)) from exc
        names = list(chosen)
        parents: list[str] = []
        report.append(f"Survey {survey_id}: merged master layers of {', '.join(chosen)}.")
    else:
        dataset_ids = request.get("dataset_ids") or []
        datasets = [dataset_crud.get_dataset_or_404(db, did) for did in dataset_ids]
        frames = [dataset_crud.load_dataframe(d) for d in datasets]
        names = [d.name for d in datasets]
        parents = list(dataset_ids)

    if not (survey_id and (web_tables or upload_tables)):
        report_progress(f"joining {len(frames)} source(s)")
        try:
            master_df, merge_report = merge_dataframes(frames, names, join_key=join_key)
        except MergeError as exc:
            raise MergeRequestError(str(exc)) from exc
        report += merge_report

    # Clean after merging, not before: the join introduces its own problems —
    # suffixed duplicate columns, nulls where a source had no row for a place.
    report_progress("cleaning merged frame")
    master_df, clean_report = clean_dataframe(master_df, list(WAREHOUSE_OPERATIONS))
    report += clean_report

    table = survey.DASHBOARD_TABLE if survey_id else None
    if survey_id:
        master_df[census_schema.SURVEY_COL] = survey_id
        # Progress first: on SQLite a progress update from another session
        # would wait on the write lock the delete below takes.
        report_progress("writing")
        # The delete is committed together with the new rows (persist_dataframe),
        # so a write that fails leaves this survey's dashboard as it was.
        cleared = survey.replace_survey(db, survey_id)
        if cleared:
            report.append(f"Replaced {cleared:,} existing {table} row(s) for this survey.")
    else:
        report_progress("writing")
    dataset = dataset_crud.persist_dataframe(
        db,
        master_df,
        name=request.get("name") or (
            f"Dashboard master - survey {survey_id}" if survey_id
            else f"Master ({' + '.join(names)})"
        ),
        stage="master",
        connector=survey.MERGE_CONNECTOR,
        source_ref=None,
        parent_ids=parents,
        table_name=table,
        survey_id=survey_id,
    )
    dataset.notes = " | ".join(report)
    db.add(dataset)
    db.commit()
    db.refresh(dataset)

    return dataset, {
        "dataset_id": dataset.id,
        "table": dataset.table_name,
        "rows": dataset.row_count,
        "columns": dataset.column_count,
        "steps": report,
        "state_rows": state_rows,
    }
