"""The dynamic dashboard (one per survey). The portal draws; the backend decides
figures, panels, chart types (ApexCharts options, Leaflet maps), findings and every number.

GET  /dashboards/maps/{name}.geojson   map outlines (lon/lat GeoJSON) for Leaflet
GET  /dashboards/{survey_id}/filters   filter options with counts, and the defaults
POST /dashboards/{survey_id}/view      the whole dashboard for one set of filters
POST /dashboards/{survey_id}/panel     one panel (lazy load, or another chart type)
GET  /dashboards/{survey_id}/figures   every figure with its meaning and where it came from
GET  /dashboards/{survey_id}/export.csv  the Explore data table (UTF-8 with BOM)
GET  /dashboards/{survey_id}/config    the survey's dashboard settings and version
PATCH /dashboards/{survey_id}/config   change settings (409 when based on an old version)
POST /dashboards/{survey_id}/prepare   re-run preparation (202 + job id; poll GET /jobs/{id})
POST /dashboards/{survey_id}/forecast  re-run the predictive estimates (202 + job id)
GET  /dashboards/{survey_id}/forecast  the current estimates run: status, up to date or not
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.dashboard import config as cfg
from app.modules.dashboard import service
from app.modules.dashboard.schemas import ConfigPatch, FilterOptions, PanelRequest, ViewRequest
from app.modules.dashboard.scope import FilterError, Filters
from app.modules.dashboard_report.summary import SummaryError
from app.modules.kpi.explorer import ExplorerError

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


def query_filters(period: str | None = Query(None, description="A period key from `periods`"),
                  state: str | None = Query(None, description="A state, or `All India`"),
                  district: str | None = Query(None, description="A district of `state`"),
                  level: str | None = Query(None, description="`state` or `district`"),
                  theme: str | None = Query(None),
                  indicator: str | None = Query(None, description="A figure id")) -> Filters:
    return Filters.from_dict({"period": period, "state": state, "district": district,
                              "level": level, "theme": theme, "indicator": indicator})


def _call(fn, *args):
    try:
        return fn(*args)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (FilterError, ExplorerError, service.PanelError, cfg.ConfigError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/maps/{name}.geojson", summary="Map outlines (GeoJSON) for a dashboard map")
def get_map(name: str, request: Request):
    """`in-states` (India's states) or `in-<state_id>-districts` (one state's districts),
    as named in a panel's `maps`, in longitude/latitude for Leaflet's `L.geoJSON`.
    Census 2011 boundaries (DataMeet, CC BY 2.5 India). Cached for a day."""
    try:
        etag = service.map_etag(name)
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        body = service.map_geojson(name)
    except service.PanelError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(body, headers={"Cache-Control": "public, max-age=86400", "ETag": etag})


@router.get("/{survey_id}/filters", response_model=FilterOptions,
            summary="Filter options for a survey's dashboard")
def get_filters(survey_id: int, flt: Filters = Depends(query_filters), db: Session = Depends(get_db)):
    """Only options with values are listed; each carries a count (states: districts
    with values; periods and districts: figures with values). `defaults` is what
    the dashboard shows for the filters sent (a one-state survey opens at its state)."""
    return _call(service.filters, db, survey_id, flt)


@router.post("/{survey_id}/view", summary="The whole dashboard for one set of filters")
def post_view(survey_id: int, body: ViewRequest, db: Session = Depends(get_db)):
    """Findings (top 5, one sentence + a small proof chart each), cards, "where to act"
    panels, Explore panels for `filters.indicator` (default: the headline figure),
    data notes and meta. Each panel says its `renderer`: `apexcharts` (an `option`
    for `new ApexCharts(el, option)`), `leaflet` (a `map` payload) or `table` (`rows`); clicking an item with a `filter` merges it into the filters
    and asks again. `sections` limits what is built (findings, cards, act, explore, notes).
    No model is called; the same filters give the same answer."""
    return _call(service.view, db, survey_id, Filters.from_dict(body.filters), body.sections)


@router.post("/{survey_id}/panel", summary="One panel, optionally as another chart type")
def post_panel(survey_id: int, body: PanelRequest, db: Session = Depends(get_db)):
    """`key` from a panel (e.g. `explore.ranking`); `chart` one of that panel's
    `alternatives` (e.g. a map as `ranking`). 422 for an unknown panel or chart type."""
    return _call(service.panel, db, survey_id, body.key, Filters.from_dict(body.filters), body.chart)


@router.get("/{survey_id}/figures", summary="Every figure with its meaning")
def get_figures(survey_id: int, db: Session = Depends(get_db)):
    """For Configure: label, theme, direction, kind and, in `how`, where each came
    from (`person` > `dictionary` > `assistant` > `default`). `key` is the stable key
    used for saved settings (Website figures keep it when a table is renamed)."""
    return _call(service.figures, db, survey_id)


@router.get("/{survey_id}/export.csv", summary="The Explore data table as CSV")
def get_export(survey_id: int, flt: Filters = Depends(query_filters), db: Session = Depends(get_db)):
    """The chosen indicator's values for the scope's places, with previous value,
    change, rank and flags. UTF-8 with BOM so Excel shows Indian place names."""
    data = _call(service.export_csv, db, survey_id, flt)
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="dashboard_{survey_id}.csv"'})


@router.get("/{survey_id}/config", summary="The survey's dashboard settings")
def get_config(survey_id: int, db: Session = Depends(get_db)):
    """One dashboard per survey: hidden figures, headline, cards, panel settings
    (hidden / pinned / chart) and dismissed findings, in figure ids, with `version`."""
    return _call(service.get_config, db, survey_id)


@router.patch("/{survey_id}/config", summary="Change the survey's dashboard settings")
def patch_config(survey_id: int, body: ConfigPatch, db: Session = Depends(get_db)):
    """Send `based_on_version` (from GET) and only what changes. A figure's `label`,
    `direction` (up / down / neutral), `theme` or `kind` becomes a person's correction
    and beats the dictionary and the assistant; an empty value clears it. At most 8
    cards. 409 with the current `version` when someone saved in between: reload."""
    try:
        return _call(service.patch_config, db, survey_id, body.model_dump(exclude_unset=True))
    except cfg.ConfigConflict as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "version": exc.version})


@router.post("/{survey_id}/prepare", status_code=202, summary="Re-run the dashboard's preparation")
def post_prepare(survey_id: int, db: Session = Depends(get_db)):
    """Runs by itself after every merge. Asks the assistant what the figures the
    dictionary doesn't know mean (direction, theme, label, kind); it never sees
    values. Poll `GET /jobs/{job_id}`."""
    return _call(service.start_prepare, db, survey_id)


@router.post("/{survey_id}/forecast", status_code=202, summary="Re-run the predictive estimates")
def post_forecast(survey_id: int, db: Session = Depends(get_db)):
    """Runs by itself after every merge: estimates the next two years of each figure at each
    place with a forecasting model (Chronos). Poll `GET /jobs/{job_id}`."""
    from app.modules.forecast import job as forecast_job
    return _call(forecast_job.start, db, survey_id)


@router.get("/{survey_id}/forecast", summary="The current predictive estimates run")
def get_forecast(survey_id: int, db: Session = Depends(get_db)):
    from app.modules.forecast import job as forecast_job
    return forecast_job.summary(db, survey_id)
