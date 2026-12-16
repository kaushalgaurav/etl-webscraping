"""Central configuration.

All paths resolve relative to this file so the app can be launched from any
working directory (uvicorn, pytest, scripts).
"""
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
EXPORTS_DIR = DATA_DIR / "exports"
WAREHOUSE_DIR = DATA_DIR / "warehouse"
DB_PATH = WAREHOUSE_DIR / "platform.db"

for _dir in (RAW_DIR, EXPORTS_DIR, WAREHOUSE_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    """Runtime settings, overridable via environment variables."""

    # Terminal logging (app/core/log.py): DEBUG, INFO, WARNING or ERROR.
    log_level: str = "INFO"

    # These two intentionally use the plain (unprefixed) env var names since
    # ANTHROPIC_API_KEY is the conventional name used across the ecosystem.
    anthropic_api_key: str | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    claude_model: str = Field(default="claude-opus-5-5", validation_alias="CLAUDE_MODEL")
    # Google Gemini, for POST /ai-data/fetch only. Plain names like the above.
    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.8-flash", validation_alias="GEMINI_MODEL")
    # Free-tier pacing: calls allowed per minute from this process, and how
    # often a "too many requests" / "busy" answer is retried before giving up.
    gemini_requests_per_minute: int = Field(default=10, validation_alias="GEMINI_RPM")
    gemini_retries: int = Field(default=3, validation_alias="GEMINI_RETRIES")
    # Sarvam AI, for reports in Indian languages only (dashboard_report/sarvam.py).
    # No key = reports are offered in English only. Plain names like the above.
    sarvam_api_key: str | None = Field(default=None, validation_alias="SARVAM_API_KEY")
    sarvam_base_url: str = Field(default="https://api.sarvam.ai", validation_alias="SARVAM_BASE_URL")
    # Calls per minute from this process (Sarvam's pay-as-you-go limit is 60).
    sarvam_requests_per_minute: int = Field(default=60, validation_alias="SARVAM_RPM")
    # Google Cloud Translation (Basic, v2), for the same reports (dashboard_report/
    # google_translate.py). Used instead of Sarvam when its key is set.
    google_translate_api_key: str | None = Field(default=None, validation_alias="GOOGLE_TRANSLATE_API_KEY")
    google_translate_base_url: str = Field(
        default="https://translation.googleapis.com/language/translate/v2",
        validation_alias="GOOGLE_TRANSLATE_BASE_URL")
    google_translate_requests_per_minute: int = Field(default=300, validation_alias="GOOGLE_TRANSLATE_RPM")
    # Set PLATFORM_DATABASE_URL (env var or .env) to use PostgreSQL, e.g.
    # postgresql+psycopg2://user:password@host:5432/dbname
    database_url: str = f"sqlite:///{DB_PATH.as_posix()}"
    max_upload_mb: int = 50
    request_timeout_seconds: int = 30
    max_profile_sample_rows: int = 20
    job_workers: int = 2
    # Delete a downloaded .xls/.csv once its rows are committed; the database
    # is the record from then on, and an HMIS crawl otherwise leaves gigabytes
    # on disk. The .meta.json sidecar is kept either way, so a purged file
    # still says which version of the report produced its rows.
    # Set PLATFORM_DELETE_SOURCE_FILES_AFTER_INGEST=false to keep the files —
    # rebuild_hmis_raw.py needs them to rebuild hmis_raw without re-downloading.
    delete_source_files_after_ingest: bool = True

    # Website tab (app/modules/scraping). Limits from the design spec §4.8.
    # Staging lives outside RAW_DIR so cleanup.purge_all() never touches a
    # scan the admin is still reviewing.
    scrape_dir: Path = DATA_DIR / "scrape_staging"
    # A normal desktop Chrome: many government firewalls refuse unknown agents.
    scrape_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    # robots.txt is ignored unless this is on (PLATFORM_SCRAPE_OBEY_ROBOTS=true):
    # an admin asks for one public page, and pacing (below) keeps the load light.
    scrape_obey_robots: bool = False
    scrape_scan_seconds: int = 600
    scrape_host_interval_seconds: float = 1.0
    scrape_max_files: int = 100
    scrape_file_mb: int = 100
    scrape_total_mb: int = 500
    scrape_zip_max_files: int = 50
    scrape_zip_max_mb: int = 300
    scrape_max_rows: int = 1_000_000
    scrape_preview_rows: int = 20
    scrape_preview_cols: int = 30
    scrape_snippet_chars: int = 1000
    # Unsaved scans (rows + staged files) are deleted this long after Search.
    scrape_hold_hours: int = 24
    # Phase 2: JavaScript pages in a headless Chromium (spec §4.3).
    scrape_browser_enabled: bool = True
    # False only where Chromium's sandbox can't start (e.g. running as root in Docker).
    scrape_browser_sandbox: bool = True
    scrape_browser_seconds: int = 120
    scrape_browser_mb: int = 100
    scrape_feed_max: int = 100  # JSON replies kept per browser Search (tabs add theirs)
    scrape_feed_mb: int = 10
    scrape_feed_pages: int = 50
    # Ask the assistant (PLATFORM_LLM_*) to match live feed figures to the page's chart titles.
    scrape_suggest_names: bool = True
    # Ask the assistant for the Save choices the rules left open (one call per table, capped).
    scrape_suggest_choices: bool = True
    scrape_suggest_choices_max: int = 20

    # File uploads (app/modules/uploads). Files go to S3 under `uploads_s3_prefix`
    # (same bucket and keys as the reports), or to `uploads_local_dir` with no bucket.
    # Staging lives outside RAW_DIR for the same reason as the scrape staging.
    upload_max_files: int = 20  # files in one upload
    upload_max_pending: int = 50  # unsaved batches held at once
    upload_max_seconds: int = 1800  # time for reading one batch
    upload_max_cells: int = 2_000_000  # rows x kept columns of one saved table
    uploads_s3_prefix: str = "nimbli-uploads/"
    upload_link_seconds: int = 900
    upload_staging_dir: Path = DATA_DIR / "upload_staging"
    uploads_local_dir: Path = DATA_DIR / "uploads"

    # Workflow engine (scheduled refreshes). The scheduler thread checks for
    # due workflows every `workflow_tick_seconds`; schedule times are read in
    # `workflow_timezone`. Turn the scheduler off where another process runs it.
    # Nimbli's row in the partners table (that table lives outside this
    # backend). A request or job that names no partner belongs to Nimbli.
    default_partner_id: int = 1
    # Login check (app/core/access.py; spec docs/superpowers/specs/2026-12-16-service-authentication-design.md).
    # Every call must carry Laravel's signed note. off = no checks (local development, tests);
    # report = check and log what would be refused, let it through (the switch-over); enforce =
    # refuse. Default enforce: a server without keys refuses instead of quietly staying open.
    auth_mode: Literal["off", "report", "enforce"] = "enforce"
    # Public halves of Laravel's signing keys, "kid:base64[,kid:base64]" (scripts/make_service_keys.py).
    auth_public_keys: str = ""
    # The `aud` a note must carry to be accepted here.
    auth_audience: str = "etl"
    # /docs, /redoc and /openapi.json; false on the server so the endpoint list isn't public.
    api_docs: bool = True
    workflow_scheduler_enabled: bool = True
    workflow_tick_seconds: int = 60
    workflow_timezone: str = "Asia/Kolkata"
    reports_dir: Path = EXPORTS_DIR / "reports"
    # Predictive estimates (modules/forecast/): Chronos runs in a separate Python
    # environment; empty `forecast_python` = unavailable.
    forecast_enabled: bool = True
    forecast_python: str = ""
    forecast_model: str = "amazon/chronos-3-mini"
    forecast_model_dir: Path = DATA_DIR / "models"
    forecast_timeout_seconds: int = 1800
    # Report PDFs on S3 (dashboard_report/storage.py). Same names as the Laravel
    # portal; an empty bucket keeps PDFs in reports_dir. Keys only in .env / the
    # server environment (boto3 doesn't read .env, so they are passed through).
    aws_bucket: str = Field(default="", validation_alias="AWS_BUCKET")
    aws_region: str = Field(default="ap-south-1", validation_alias="AWS_DEFAULT_REGION")
    aws_access_key_id: str | None = Field(default=None, validation_alias="AWS_ACCESS_KEY_ID")
    aws_secret_access_key: str | None = Field(default=None, validation_alias="AWS_SECRET_ACCESS_KEY")
    reports_s3_prefix: str = "nimbli-reports/"
    reports_link_seconds: int = 300
    # How long a design preview picture's signed S3 link lasts (the report picker).
    reports_preview_link_seconds: int = 3600

    # The agent's model: gpt-oss-120b on AWS Bedrock Mantle (Mumbai). The key
    # is a standard Bedrock API key (starts "ABSK"); never log it.
    llm_base_url: str = "https://bedrock-mantle.ap-south-1.api.aws/v1"
    llm_model: str = "openai.gpt-oss-120b"
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("PLATFORM_LLM_API_KEY", "AWS_BEARER_TOKEN_BEDROCK"))
    llm_timeout_seconds: int = 60
    # One chat turn (routing, tool rounds, answer) must finish within this, or
    # the user gets "unavailable" instead of a gateway timeout.
    llm_chat_turn_seconds: float = 45
    # How Nima answers data questions: "lookups" (list_columns / find_indicator / aggregate) or
    # "query" (describe_data / run_query: a read-only SQL query over the survey's view, checked
    # and run by code; agent/query/). Switch after the eval shows which answers better.
    agent_data_tools: Literal["lookups", "query"] = "lookups"
    # Check each data answer before it is sent (one short model call): every part of the
    # question answered, the data's cautions said; if not, Nima finishes it once (agent/review.py).
    agent_review_answers: bool = True
    # Daily chat limits (agent/limits.py), reset at midnight IST; 0 = no limit.
    # Questions one person may ask Nima per day:
    llm_user_daily_messages: int = 100
    # Model tokens (in + out, every purpose, from llm_calls) per day; past it new
    # chat questions are refused. ~5M/day is about twice the expected use.
    llm_daily_tokens: int = 5_000_000
    # Fill the assistant's shared search lists (indicators, sources) at startup
    # when they are missing or out of date (agent/rag/indexer.py).
    agent_index_on_startup: bool = True
    # Let the model write the report's summary paragraph (checked by the number guard).
    llm_report_summary: bool = True
    # Assistant search (RAG). "auto" uses pgvector when the database is Postgres
    # with the `vector` extension and sentence-transformers is installed
    # (requirements-rag.txt); otherwise a keyword search over the same table.
    embedding_model: str = "intfloat/multilingual-e5-small"
    rag_backend: str = Field(default="auto", pattern="^(auto|pgvector|keyword)$")

    model_config = {
        "env_prefix": "PLATFORM_",
        "env_file": BACKEND_DIR / ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


settings = Settings()
