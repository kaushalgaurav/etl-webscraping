"""Warehouse endpoints for every connector: build and inspect raw/clean/master.

One set of routes, `/warehouse/{connector}/...`, instead of a copy per source.
Each connector plugs in its own service and schema module, and every service
exposes the same functions, so every route works for every connector.
"""
from enum import Enum
from types import ModuleType

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.crud import warehouse_rows
from app.crud import warehouse_survey as survey
from app.core.api_docs import errors, example
from app.db.session import get_db
from app.modules.census_warehouse import schema as census_schema
from app.modules.cleaning import quality
from app.modules.census_warehouse import service as census_service
from app.modules.hmis_warehouse import schema as hmis_schema
from app.modules.hmis_warehouse import service as hmis_service
from app.modules.jobs import lineage as job_lineage
from app.modules.upload_warehouse import schema as upload_schema
from app.modules.upload_warehouse import service as upload_service
from app.modules.web_warehouse import schema as web_schema
from app.modules.web_warehouse import service as web_service
from app.modules.web_warehouse.family import UPLOAD, WEB
from app.modules.web_warehouse.years import known_years

router = APIRouter(prefix="/warehouse", tags=["warehouse"])


class Connector(str, Enum):
    census = "census"
    hmis = "hmis"
    web = "web"
    upload = "upload"


# connector -> (service module, schema module)
_CONNECTORS: dict[Connector, tuple[ModuleType, ModuleType]] = {
    Connector.census: (census_service, census_schema),
    Connector.hmis: (hmis_service, hmis_schema),
    Connector.web: (web_service, web_schema),
    Connector.upload: (upload_service, upload_schema),
}
# Connectors made of saved tables (one value per row): `table` picks one, rows are scoped by
# the table, and Clean scores are kept per table.
_FAMILIES = {Connector.web: WEB, Connector.upload: UPLOAD}
_TABLE_CONNECTORS = tuple(_FAMILIES)

ConnectorParam = Path(..., description="Which source's warehouse to act on.")
SurveyParam = Query(
    default=None,
    description="Only act on this survey's rows. Omit to act on every survey.",
)
TableParam = Query(
    default=None,
    description="web / upload only: act on this one table (its web_table_id / upload_table_id).",
)


def _table_kwargs(connector: Connector, table: str | None) -> dict:
    """`table` is passed through for web and upload and refused for every other connector."""
    if table is None:
        return {}
    if connector not in _TABLE_CONNECTORS:
        raise HTTPException(status_code=400,
                            detail="'table' applies only to the web and upload connectors.")
    return {"table": table}


# Static web routes first, so "/web/tables" never reaches "/{connector}/...".
_WEB_TABLE_EXAMPLE = [{
    "web_table_id": "c3d4…", "name": "Bihar district deliveries", "page_url": "https://…",
    "kind": "table", "state_name": "Bihar", "state_column": None, "year": "2020-2021",
    "year_column": None, "indicator_column": None, "status": "saved", "rows": 38, "values": 37,
    "match_summary": {"matched": 37, "total": 38}, "mergeable": False, "reason": "not cleaned",
    "levels": [], "indicators": None, "latest_as_of": None,
    "created_at": "2026-11-30T10:20:00+05:30", "updated_at": "2026-11-30T10:20:00+05:30"}]


@router.get("/web/tables", summary="List a survey's saved Website tables",
            responses={200: example(_WEB_TABLE_EXAMPLE)})
def web_tables(survey_id: int = Query(..., description="The survey whose Website tables to list."),
               db: Session = Depends(get_db)) -> list[dict]:
    """A survey's saved Website tables: status, match summary, and whether Merge can use them.
    Used by Fetched Data → Website tables and by the Merge screen's tick boxes.

    `quality`: the table's latest data quality score (as in the Clean reply), `null` until cleaned.

    Columns to show: Name, Page (`page_url`), Year (for `kind: "feed"`: "latest copy" +
    `latest_as_of`), State (for feeds: `levels`, e.g. `state + district`), Values, Status,
    Places matched (`match_summary.matched` of `total`), Ready to merge (`mergeable` → "yes",
    else show `reason`).

    - `kind`: `table` or `feed` (live feed; `indicators` = `{field: {name, kind}}`).
    - `status`: `saved` (just saved) or `cleaned` (ready).
    - `reason`: `not cleaned`, `no district column`, `no district matched`,
      `no year recognised`, `no place matched`.

    To make a table ready: `POST /warehouse/web/clean?survey_id=…&table=<web_table_id>`, then
    `POST /warehouse/web/master?survey_id=…&table=<web_table_id>`, then reload this list.
    """
    return web_service.list_tables(db, survey_id)


@router.get("/web/state-values", summary="Live feeds' state figures",
            responses={200: example({"survey_id": 7, "values": [{
                "table": "ABHA numbers created", "web_table_id": "e5f6…",
                "indicator": "ABHA numbers created", "kind": "count", "state_id": "10",
                "state_name": "Bihar", "year": "2026-2027", "value": 81234567,
                "as_of": "2026-12-02T02:30:00+05:30"}]})})
def web_state_values(survey_id: int = Query(..., description="The survey whose live state values to read."),
                     indicator: str | None = Query(default=None, description="Only this figure name."),
                     history: bool = Query(default=False, description="Every snapshot instead of the latest."),
                     db: Session = Depends(get_db)) -> dict:
    """State-level live values (the sources' own state figures, never summed from districts):
    the latest per state, financial year and indicator, or every snapshot with `history=true`.
    Live feeds only."""
    return {"survey_id": survey_id,
            "values": web_service.state_values(db, survey_id, indicator=indicator, history=history)}


class FigureRename(BaseModel):
    name: str | None = Field(default=None, description="New figure name.")
    kind: str | None = Field(default=None, description="`count`, `rate` or `unknown`.")


class TableRename(BaseModel):
    name: str | None = Field(default=None, description="New table name (unique within the survey).")
    indicators: dict[str, FigureRename] | None = Field(default=None, description=(
        "Live feeds only (`kind: \"feed\"`): per figure field, its new name and/or kind. Current "
        "values are in the list's `indicators`."))

    model_config = {"json_schema_extra": {"examples": [
        {"name": "New table name",
         "indicators": {"abhaCount": {"name": "ABHA numbers", "kind": "count"}}}]}}


@router.patch("/web/tables/{web_table_id}", summary="Rename a Website table (and a feed's figures)",
              responses={200: example({
                  "web_table_id": "c3d4…", "name": "New table name",
                  "indicators": {"abhaCount": {"name": "ABHA numbers", "kind": "count"}},
                  "note": "Renamed. Merge again so the dashboard columns use the new names "
                          "(and update any KPI that used the old column)."}),
                         **errors(e404="No such Website table.",
                                  e409="Name already used in this survey.", e422="")})
def web_table_rename(web_table_id: str, body: TableRename, db: Session = Depends(get_db)) -> dict:
    """Rename a Website table and, for a live feed, its figures (name and kind).
    Show the reply's `note`: merge again afterwards so the dashboard columns pick up the new names."""
    try:
        return web_service.rename_table(
            db, web_table_id, name=body.name,
            indicators={f: c.model_dump() for f, c in (body.indicators or {}).items()} or None)
    except web_service.TableNotFound:
        raise HTTPException(status_code=404, detail="No such Website table.")
    except web_service.NameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/web/years", summary="Years a Website table can be saved under",
            responses={200: example(["2005-2006", "…", "2025-2026"])})
def web_years() -> list[str]:
    """The years a Website table can be saved under: calendar (2019) and April–March (2019-2020)."""
    return known_years()


# Static upload routes, also before "/{connector}/...".
_UPLOAD_TABLE_EXAMPLE = [{
    "upload_table_id": "d4e5…", "name": "district_data.xlsx - Beds", "file_name": "district_data.xlsx",
    "file_id": "f6a7…", "file_link": "/uploads/a1b2…/files/f6a7…", "state_name": "Bihar",
    "state_column": None, "year": "2023-2024", "year_column": None, "indicator_column": None,
    "status": "saved", "rows": 38, "values": 37, "match_summary": None, "mergeable": False,
    "reason": "not cleaned", "quality": None,
    "created_at": "2026-12-14T10:20:00+05:30", "updated_at": "2026-12-14T10:20:00+05:30"}]


@router.get("/upload/tables", summary="List a survey's uploaded tables",
            responses={200: example(_UPLOAD_TABLE_EXAMPLE)})
def upload_tables(survey_id: int = Query(..., description="The survey whose uploaded tables to list."),
                  db: Session = Depends(get_db)) -> list[dict]:
    """A survey's uploaded tables (saved from `POST /uploads/{id}/import`): status, match
    summary, quality, and whether Merge can use them. Same fields as `/warehouse/web/tables`
    for ordinary tables, plus `file_name` and `file_link` (our API's link to the original file,
    a 302 to a short-lived S3 link). To make a table ready: `POST /warehouse/upload/clean?
    survey_id=…&table=<upload_table_id>`, then `POST /warehouse/upload/master?…`.
    """
    return upload_service.list_tables(db, survey_id)


class UploadTableRename(BaseModel):
    name: str = Field(description="New table name (unique within the survey).")


@router.patch("/upload/tables/{upload_table_id}", summary="Rename an uploaded table",
              responses={200: example({"upload_table_id": "d4e5…", "name": "New table name"}),
                         **errors(e404="No such uploaded table.",
                                  e409="Name already used in this survey.", e422="")})
def upload_table_rename(upload_table_id: str, body: UploadTableRename,
                        db: Session = Depends(get_db)) -> dict:
    """Rename an uploaded table; its record card is renamed with it."""
    try:
        return upload_service.rename_table(db, upload_table_id, body.name)
    except upload_service.TableNotFound:
        raise HTTPException(status_code=404, detail="No such uploaded table.")
    except upload_service.NameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _service(connector: Connector) -> ModuleType:
    return _CONNECTORS[connector][0]


def _schema(connector: Connector) -> ModuleType:
    return _CONNECTORS[connector][1]


def _job_dataset_ids(db: Session, job_id: str) -> list[str]:
    try:
        ids = job_lineage.dataset_ids_for_job(db, job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not ids:
        raise HTTPException(
            status_code=400,
            detail=f"Job '{job_id}' produced no dataset yet — check it has succeeded.",
        )
    return ids


@router.get("/{connector}")
def warehouse_summary(connector: Connector = ConnectorParam,
                      survey_id: int | None = SurveyParam,
                      db: Session = Depends(get_db)) -> dict:
    """Row counts and breakdowns of the connector's raw / clean / master layers."""
    return _service(connector).summary(db, survey_id=survey_id)


@router.post("/{connector}/clean")
def warehouse_clean(
    connector: Connector = ConnectorParam,
    survey_id: int | None = SurveyParam,
    operations: list[str] | None = Body(default=None, embed=True),
    table: str | None = TableParam,
    db: Session = Depends(get_db),
) -> dict:
    """Rebuild the clean layer from raw. `operations` defaults to the standard set.

    With `survey_id`, only that survey's rows are rebuilt.

    **Data quality score**: the reply carries `quality` (Census, HMIS) or
    `tables[].quality` (Website, one per table), the score before and after this Clean:
    `{before, after, change, rows_before, rows_after, checks: {filled, numbers, unique, places}}`.
    Scores are 0-100; each check is `{label, before, after}` in % (`null` = doesn't apply, left
    out of the score), `unique` adds `removed` (copies removed), `places` adds `unrecognised`
    (places not in the district list after cleaning). Show e.g. "Data quality 62 → 91 (+29)" with
    the four lines under it. It is also saved (when the Clean is for one survey; Website tables
    always): read it later with `GET /warehouse/{connector}/quality`. A live feed with nothing
    new to clean gets `quality: null` and keeps its last score.

    **Website tables** (`connector = web`): call `clean`, then `master`, per table
    (`table=<web_table_id>`) or for all of the survey's tables (omit `table`). Both return a
    summary (`{"rows": …, …}`); then reload `GET /warehouse/web/tables`, where the table should
    be `cleaned` / `mergeable: true`.
    """
    try:
        extra = _table_kwargs(connector, table)
        return _service(connector).build_clean(db, operations, survey_id=survey_id, **extra)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_QUALITY_EXAMPLE = {
    "connector": "census", "survey_id": 7,
    "latest": {"connector": "census", "survey_id": 7, "web_table_id": None,
               "cleaned_at": "2026-12-08T10:20:00+05:30", "before": 62, "after": 91, "change": 29,
               "rows_before": 654, "rows_after": 640, "checks": {
                   "filled": {"label": "Filled-in cells", "before": 78.0, "after": 96.0},
                   "numbers": {"label": "Numbers readable", "before": 70.0, "after": 99.0},
                   "unique": {"label": "Unique rows", "before": 97.9, "after": 100.0, "removed": 14},
                   "places": {"label": "Places recognised", "before": 97.0, "after": 97.0,
                              "unrecognised": 19}}},
    "history": ["… the same, newest first"]}


@router.get("/{connector}/quality", summary="Data quality score before and after Clean",
            responses={200: example(_QUALITY_EXAMPLE), **errors(e404="No such Website table.")})
def warehouse_quality(connector: Connector = ConnectorParam,
                      survey_id: int = Query(..., description="The survey whose Clean scores to read."),
                      table: str | None = TableParam,
                      limit: int = Query(default=10, ge=1, le=100, description="How many past Cleans."),
                      db: Session = Depends(get_db)) -> dict:
    """The saved data quality scores of this survey's Cleans, newest first.

    For Fetched Data's Cleaning column: show `latest` as "cleaned <date> · quality 62 → 91",
    and its `checks` on click (fields as in the Clean reply). `latest` is `null` when the
    source hasn't been cleaned since scores were added. Website tables: pass `table` for one
    table (each entry has `web_table_id`); `GET /warehouse/web/tables` also gives each table's
    latest score as `quality`.
    """
    one_table = {}
    if table is not None:
        _table_kwargs(connector, table)
        found = _service(connector).select_tables_or_none(db, survey_id, table)
        if found is None:
            raise HTTPException(status_code=404, detail=f"No such {_FAMILIES[connector].noun}.")
        one_table = {_schema(connector).DATASET_COL: found.id}
    rows = quality.history(db, connector.value, survey_id, limit=limit, **one_table)
    return {"connector": connector.value, "survey_id": survey_id,
            "latest": rows[0] if rows else None, "history": rows}


@router.post("/{connector}/master")
def warehouse_master(connector: Connector = ConnectorParam,
                     survey_id: int | None = SurveyParam,
                     table: str | None = TableParam,
                     db: Session = Depends(get_db)) -> dict:
    """Rebuild the master layer from clean — one row per entity per survey, newest wins.

    With `survey_id`, only that survey's rows are rebuilt. For Website tables, call it after
    `clean`; for live feeds, call it once before merging.
    """
    try:
        extra = _table_kwargs(connector, table)
        return _service(connector).build_master(db, survey_id=survey_id, **extra)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{connector}/rebuild")
def warehouse_rebuild(connector: Connector = ConnectorParam,
                      survey_id: int | None = SurveyParam,
                      table: str | None = TableParam,
                      db: Session = Depends(get_db)) -> dict:
    """Run clean and master back to back, the usual step after a new fetch."""
    service = _service(connector)
    extra = _table_kwargs(connector, table)
    try:
        return {"clean": service.build_clean(db, survey_id=survey_id, **extra),
                "master": service.build_master(db, survey_id=survey_id, **extra)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{connector}/export")
def warehouse_export(
    connector: Connector = ConnectorParam,
    survey_id: int | None = SurveyParam,
    layers: list[str] | None = Body(default=None, embed=True),
    job_id: str | None = Body(default=None, embed=True),
    dataset_ids: list[str] | None = Body(default=None, embed=True),
    db: Session = Depends(get_db),
) -> dict:
    """Write the warehouse to CSV — a directory per layer.

    `layers` defaults to all of the connector's layers. Pass `survey_id` to
    export one survey, `job_id` to export only what that job fetched (a crawl
    job follows its child jobs too), or `dataset_ids` when you already know
    the datasets. Omit all of them and the full layer is written, which on a
    multi-million-row table is slow.

    Every column is written, so all files of a layer share the same header.
    """
    ids = list(dataset_ids or [])
    if job_id:
        ids += _job_dataset_ids(db, job_id)

    service, schema = _CONNECTORS[connector]
    try:
        return {l: service.export_layer(db, l, dataset_ids=ids or None, survey_id=survey_id)
                for l in (layers or list(schema.LAYERS))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{connector}/rows")
def read_warehouse_rows(
    request: Request,
    connector: Connector = ConnectorParam,
    survey_id: int | None = SurveyParam,
    layer: str | None = Query(default=None,
                              description="Which layer table to read. Defaults to the raw layer."),
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    job_id: str | None = Query(default=None, description="Only rows this job produced."),
    count: bool = Query(default=True, description="Set false to skip COUNT(*) on huge layers."),
    order_by: list[str] | None = Query(
        default=None,
        description="Columns to sort by. Paging is only reproducible with a stable "
                    "sort; omit it and the layer's key columns are used.",
    ),
    db: Session = Depends(get_db),
) -> dict:
    """Read raw rows from a warehouse layer — every column, one object per row.

    Paged in SQL, so a preview of a multi-million-row layer costs nothing.
    Scope to one survey with `survey_id` or one ingest with `job_id`, and
    filter on any real column by adding it as a query parameter, e.g.
    `?level=district` or `?area=Bihar`. An unknown column name is rejected
    rather than passed through to SQL.

    Website data preview: `connector = web`, `layer` = `web_raw`, `web_clean` or `web_master`,
    e.g. `?survey_id=7&layer=web_clean&limit=50&offset=0&state_name=Bihar` →
    `{total, columns, rows: [{…}]}`. Uploaded tables the same with `connector = upload` and
    `upload_raw`, `upload_clean` or `upload_master`.
    """
    schema = _schema(connector)
    reserved = {"layer", "limit", "offset", "job_id", "count", "order_by", "survey_id"}
    filters: dict = {k: v for k, v in request.query_params.items() if k not in reserved}
    if survey_id is not None:
        # Passed as an int, not the raw query string, so it compares against
        # the BIGINT column rather than as text.
        filters[survey.SURVEY_COL] = survey_id
    ids = _job_dataset_ids(db, job_id) if job_id else None
    if connector in _TABLE_CONNECTORS:
        # Website / upload layer rows are scoped by their table, not by a dataset id.
        if ids is not None:
            ids = _service(connector).layer_ids_for_datasets(db, ids) or [-1]
        order_by = order_by or ["id"]
    try:
        return warehouse_rows.read_rows(
            db, layer or schema.RAW, allowed_layers=schema.LAYERS,
            dataset_col=schema.DATASET_COL, limit=limit, offset=offset,
            dataset_ids=ids, filters=filters, count=count, order_by=order_by,
        )
    except warehouse_rows.LayerReadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
