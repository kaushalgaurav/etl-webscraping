"""Aggregates every module's router into one API router.

Order matters: merging's /datasets/merge routes must be registered before
datasets' /datasets/{dataset_id}, or "merge" would be captured as an id.
"""
from fastapi import APIRouter, Depends

from app.core.access import make_check
from app.core.access_rules import rule_for
from app.modules.agent.router import router as agent_router
from app.modules.dashboard_report.router import router as dashboard_report_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.ai_data.router import router as ai_data_router
from app.modules.datasets.router import router as datasets_router
from app.modules.ingestion.router import router as ingestion_router
from app.modules.jobs.router import router as jobs_router
from app.modules.kpi.router import router as kpi_router
from app.modules.merging.router import router as merging_router
from app.modules.reports.router import router as reports_router
from app.modules.scraping.router import router as scraping_router
from app.modules.sectors.router import router as sectors_router
from app.modules.sources.router import router as sources_router
from app.modules.uploads.router import router as uploads_router
from app.modules.warehouse.router import router as warehouse_router
from app.modules.workflows.router import router as workflows_router

# Every call is checked against Laravel's signed note and the endpoint's rule
# (app/core/access.py, app/core/access_rules.py; off in local development and tests).
api_router = APIRouter(dependencies=[Depends(make_check(rule_for))])

api_router.include_router(ingestion_router)
api_router.include_router(warehouse_router)
api_router.include_router(sources_router)
api_router.include_router(jobs_router)
api_router.include_router(ai_data_router)
api_router.include_router(scraping_router)
api_router.include_router(uploads_router)
api_router.include_router(sectors_router)
api_router.include_router(workflows_router)
api_router.include_router(agent_router)
api_router.include_router(dashboard_report_router)
api_router.include_router(dashboard_router)
# Static /datasets/... paths first, parameterized last.
api_router.include_router(merging_router)
api_router.include_router(reports_router)
api_router.include_router(kpi_router)
api_router.include_router(datasets_router)

__all__ = ["api_router"]
