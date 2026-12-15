"""Application entry point.

Thin by design: creates the app, wires middleware and lifecycle, and mounts
the aggregated router. All behaviour lives in app/modules/<section>/.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.api_docs import APP_DESCRIPTION, OPENAPI_TAGS
from app.core.log import setup_logging
from app.db.init_db import init_db
from app.modules.agent.rag.indexer import start_background_indexing
from app.modules.jobs.service import shutdown as shutdown_jobs
from app.modules.merging.store import StoreShapeError
from app.modules.workflows import lifecycle as workflows
from app.routes import api_router


setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    workflows.start()
    start_background_indexing()  # Nima's shared search lists, when missing or out of date
    yield
    workflows.stop()
    shutdown_jobs()


app = FastAPI(title="Data Ingestion & Analytics Platform", version="0.2.0", lifespan=lifespan,
              root_path="/etl", description=APP_DESCRIPTION, openapi_tags=OPENAPI_TAGS)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # local MVP; tighten before any real deployment
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.exception_handler(StoreShapeError)
def merged_tables_not_migrated(_request: Request, exc: StoreShapeError) -> JSONResponse:
    """New code on the old dashboard_master / dashboard_state shape: say which migration to apply
    rather than a bare 500 (the message is otherwise only in the server log)."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok"}
