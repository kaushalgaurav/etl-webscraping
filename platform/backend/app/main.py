"""Application entry point.

Thin by design: creates the app, wires middleware and lifecycle, and mounts
the aggregated router. All behaviour lives in app/modules/<section>/.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.access import AccessDenied, access_denied_handler, log_startup
from app.core.api_docs import APP_DESCRIPTION, OPENAPI_TAGS
from app.core.config import settings
from app.core.log import setup_logging
from app.db.init_db import init_db
from app.modules.agent.rag.indexer import start_background_indexing
from app.modules.jobs.service import shutdown as shutdown_jobs
from app.modules.merging.store import StoreShapeError
from app.modules.sectors import repair as sector_repair
from app.modules.workflows import lifecycle as workflows
from app.routes import api_router


setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    log_startup()
    workflows.start()
    sector_repair.start()        # sectors built while the assistant was down
    start_background_indexing()  # Nima's shared search lists, when missing or out of date
    yield
    workflows.stop()
    sector_repair.stop()
    shutdown_jobs()


# No CORS: no browser calls this backend directly; Laravel calls it from its server
# (spec 2026-12-16 §7.2). The docs pages are off on the server (PLATFORM_API_DOCS=false).
_docs = settings.api_docs
app = FastAPI(title="Data Ingestion & Analytics Platform", version="0.2.0", lifespan=lifespan,
              root_path="/etl", description=APP_DESCRIPTION, openapi_tags=OPENAPI_TAGS,
              docs_url="/docs" if _docs else None, redoc_url="/redoc" if _docs else None,
              openapi_url="/openapi.json" if _docs else None)

app.add_exception_handler(AccessDenied, access_denied_handler)
app.include_router(api_router)


@app.exception_handler(StoreShapeError)
def merged_tables_not_migrated(_request: Request, exc: StoreShapeError) -> JSONResponse:
    """New code on the old dashboard_master / dashboard_state shape: say which migration to apply
    rather than a bare 500 (the message is otherwise only in the server log)."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok"}
