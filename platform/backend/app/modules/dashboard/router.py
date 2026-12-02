"""The dynamic dashboard (one per survey). The portal draws; we decide everything.

GET /dashboards/{survey_id}/filters   filter options with counts, and the defaults
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.dashboard import service
from app.modules.dashboard.schemas import FilterOptions
from app.modules.dashboard.scope import FilterError, Filters
from app.modules.dashboard_report.summary import SummaryError

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


def query_filters(period: str | None = Query(None, description="A period key from `periods`"),
                  state: str | None = Query(None, description="A state, or `All India`"),
                  district: str | None = Query(None, description="A district of `state`"),
                  level: str | None = Query(None, description="`state` or `district`"),
                  theme: str | None = Query(None),
                  indicator: str | None = Query(None, description="A figure id")) -> Filters:
    return Filters.from_dict({"period": period, "state": state, "district": district,
                              "level": level, "theme": theme, "indicator": indicator})


@router.get("/{survey_id}/filters", response_model=FilterOptions,
            summary="Filter options for a survey's dashboard")
def get_filters(survey_id: int, flt: Filters = Depends(query_filters), db: Session = Depends(get_db)):
    """Only options with values are listed; each carries a count (states: districts
    with values; periods and districts: figures with values). `defaults` is what
    the dashboard shows for the filters sent (a one-state survey opens at its state)."""
    try:
        return service.filters(db, survey_id, flt)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FilterError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
