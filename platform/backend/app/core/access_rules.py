"""The rule of every endpoint (spec docs/superpowers/specs/2026-12-16-service-authentication-design.md §8).

Keyed (method, route path) exactly as FastAPI stores them. A new endpoint needs an entry here:
tests/auth/test_rules.py fails for any route without one, and a route without a rule is treated as
admin-only at run time (fail closed). Rules: app/core/access.py.
"""
from __future__ import annotations

from app.core.access import (ADMIN, LIST, OPEN, SIGNED_IN, SIGNED_IN_SURVEY, Rule, edit, obj_edit, obj_view, own,
                             sector_edit, sector_view, view)

RULES: dict[tuple[str, str], Rule] = {
    # --- no survey data: open, or the same for everyone ------------------------------------------
    ("GET", "/health"): OPEN,
    ("GET", "/dashboards/maps/{name}.geojson"): OPEN,
    ("GET", "/dashboard-report/designs"): OPEN,
    ("GET", "/dashboard-report/designs/{key}/{which}.png"): OPEN,
    ("GET", "/connectors"): SIGNED_IN,
    ("GET", "/census/districts"): SIGNED_IN,
    ("GET", "/census/geosearch"): SIGNED_IN,
    ("GET", "/kpi/catalog"): SIGNED_IN_SURVEY,
    ("GET", "/ai-data/columns"): SIGNED_IN,
    ("GET", "/warehouse/web/years"): SIGNED_IN,
    ("GET", "/sources"): SIGNED_IN,
    # makes our server visit an address / old upload with no survey: never for strangers
    ("POST", "/ingest/probe"): SIGNED_IN,
    ("POST", "/ingest/url"): SIGNED_IN,
    ("POST", "/ingest/upload"): SIGNED_IN,

    # --- Sector insights (the note names a sector instead of a survey) ------------------------------
    ("PUT", "/sectors/{sector_id}"): sector_edit(),
    ("GET", "/sectors/{sector_id}"): sector_view(),
    ("POST", "/sectors/{sector_id}/uploads"): sector_edit(),
    ("POST", "/sectors/{sector_id}/uploads/{upload_id}/files/{n}/local"): sector_edit(),
    ("POST", "/sectors/{sector_id}/uploads/{upload_id}/start"): sector_edit(),
    ("GET", "/sectors/{sector_id}/data/{data_id}"): sector_view(),
    ("PATCH", "/sectors/{sector_id}/data/{data_id}"): sector_edit(),
    ("DELETE", "/sectors/{sector_id}/data/{data_id}"): sector_edit(),
    ("DELETE", "/sectors/{sector_id}/data/{data_id}/files/{file_id}"): sector_edit(),
    ("POST", "/sectors/{sector_id}/data/{data_id}/rebuild"): sector_edit(),
    ("GET", "/sectors/{sector_id}/data/{data_id}/filters"): sector_view(),
    ("POST", "/sectors/{sector_id}/data/{data_id}/view"): sector_view(),
    ("POST", "/sectors/{sector_id}/data/{data_id}/what-if"): sector_view(),
    ("POST", "/sectors/{sector_id}/data/{data_id}/levers"): sector_view(),
    ("GET", "/sectors/{sector_id}/data/{data_id}/web"): sector_view(),
    ("GET", "/sectors/{sector_id}/data/{data_id}/export.csv"): sector_view(),

    # --- Dashboard ----------------------------------------------------------------------------------
    ("POST", "/dashboards/{survey_id}/view"): view(),
    ("POST", "/dashboards/{survey_id}/panel"): view(),
    ("GET", "/dashboards/{survey_id}/filters"): view(),
    ("GET", "/dashboards/{survey_id}/figures"): view(),
    ("GET", "/dashboards/{survey_id}/config"): view(),
    ("GET", "/dashboards/{survey_id}/forecast"): view(),
    ("GET", "/dashboards/{survey_id}/export.csv"): view(),
    ("PATCH", "/dashboards/{survey_id}/config"): edit(),
    ("POST", "/dashboards/{survey_id}/prepare"): edit(),
    ("POST", "/dashboards/{survey_id}/forecast"): edit(),

    # --- Report page and PDFs -----------------------------------------------------------------------
    ("GET", "/dashboard-report/options"): view(),
    ("POST", "/dashboard-report/summary"): view(),
    ("GET", "/dashboard-report/reports"): LIST,
    ("POST", "/dashboard-report/reports"): view(),  # a viewer may print what they can see
    ("GET", "/dashboard-report/reports/{job_id}"): obj_view("job", "job_id"),
    ("GET", "/dashboard-report/reports/{job_id}/all.zip"): obj_view("job", "job_id"),
    ("GET", "/dashboard-report/reports/{job_id}/files/{name}.pdf"): obj_view("job", "job_id"),
    # corrections are shared by every survey and hold other surveys' sentences
    ("GET", "/dashboard-report/translations"): ADMIN,
    ("PATCH", "/dashboard-report/translations/{translation_id}"): ADMIN,

    # --- KPIs ---------------------------------------------------------------------------------------
    ("GET", "/kpi"): LIST,
    ("POST", "/kpi/aggregate"): view(),
    ("POST", "/kpi/compute"): view(),
    ("POST", "/kpi/dimensions"): view(),
    ("GET", "/kpi/dashboard"): view(),
    ("GET", "/kpi/indicators"): view(),
    ("GET", "/kpi/template"): view(),
    ("GET", "/kpi/suggestions"): view(),
    ("POST", "/kpi"): edit(),
    ("POST", "/kpi/generate"): edit(),
    ("POST", "/kpi/suggestions"): edit(),
    ("POST", "/kpi/added"): edit(),
    ("POST", "/kpi/template/match"): edit(),
    ("PATCH", "/kpi/template/matches"): edit(),
    ("DELETE", "/kpi/added/{kpi_id}"): obj_edit("kpi_added", "kpi_id"),
    ("GET", "/kpi/{kpi_id}"): obj_view("kpi_request", "kpi_id"),
    ("GET", "/kpi/{kpi_id}/export/pdf"): obj_view("kpi_request", "kpi_id"),

    # --- Fetch, Merge, datasets, jobs ---------------------------------------------------------------
    ("POST", "/ingest/fetch"): edit(),
    ("POST", "/datasets/merge"): edit(body_objects=(("dataset_ids", "dataset"), ("web_tables", "web_table"),
                                                   ("upload_tables", "upload_table"))),
    ("POST", "/datasets/merge/clean"): edit(admin_without_survey=True),  # no survey = every survey
    ("GET", "/datasets/merge"): LIST,
    ("GET", "/datasets/merge/clean"): LIST,
    ("GET", "/datasets"): LIST,
    ("GET", "/datasets/{dataset_id}"): obj_view("dataset", "dataset_id"),
    ("GET", "/datasets/{dataset_id}/rows"): obj_view("dataset", "dataset_id"),
    ("POST", "/exports/csv"): LIST,  # exports by survey (query survey_id)
    ("GET", "/jobs"): LIST,
    ("GET", "/jobs/{job_id}"): obj_view("job", "job_id"),

    # --- warehouse (Census / HMIS / Website / uploads layers) ---------------------------------------
    # today "no survey" means every survey: non-admins must name theirs
    ("GET", "/warehouse/{connector}"): LIST,
    ("GET", "/warehouse/{connector}/rows"): Rule("list", access="view", query_objects=(("job_id", "job"),)),
    ("GET", "/warehouse/{connector}/quality"): LIST,
    ("GET", "/warehouse/web/tables"): LIST,
    ("GET", "/warehouse/web/state-values"): LIST,
    ("GET", "/warehouse/upload/tables"): LIST,
    ("POST", "/warehouse/{connector}/clean"): edit(admin_without_survey=True),
    ("POST", "/warehouse/{connector}/master"): edit(admin_without_survey=True),
    ("POST", "/warehouse/{connector}/rebuild"): edit(admin_without_survey=True),
    ("POST", "/warehouse/{connector}/export"): edit(admin_without_survey=True,
                                                    body_objects=(("job_id", "job"), ("dataset_ids", "dataset"))),
    ("PATCH", "/warehouse/web/tables/{web_table_id}"): obj_edit("web_table", "web_table_id"),
    ("PATCH", "/warehouse/upload/tables/{upload_table_id}"): obj_edit("upload_table", "upload_table_id"),

    # --- Website searches ---------------------------------------------------------------------------
    ("POST", "/scrape/scan"): edit(),  # the survey comes from the note
    ("GET", "/scrape/scans"): LIST,
    ("GET", "/scrape/scans/{scan_id}"): obj_view("scan", "scan_id"),
    ("GET", "/scrape/scans/{scan_id}/findings/{finding_id}/rows"): obj_view("scan", "scan_id"),
    ("GET", "/scrape/scans/{scan_id}/findings/{finding_id}/download"): obj_view("scan", "scan_id"),
    ("DELETE", "/scrape/scans/{scan_id}"): obj_edit("scan", "scan_id"),
    ("POST", "/scrape/scans/{scan_id}/import"): obj_edit("scan", "scan_id"),

    # --- uploads ------------------------------------------------------------------------------------
    ("POST", "/uploads"): edit(),  # the survey comes from the note
    ("GET", "/uploads/{upload_id}"): obj_view("upload", "upload_id"),
    ("GET", "/uploads/{upload_id}/files/{file_id}"): obj_view("upload", "upload_id"),
    ("GET", "/uploads/{upload_id}/findings/{finding_id}/rows"): obj_view("upload", "upload_id"),
    ("POST", "/uploads/{upload_id}/start"): obj_edit("upload", "upload_id"),
    ("POST", "/uploads/{upload_id}/files/{file_id}/local"): obj_edit("upload", "upload_id"),
    ("POST", "/uploads/{upload_id}/import"): obj_edit("upload", "upload_id"),
    ("DELETE", "/uploads/{upload_id}"): obj_edit("upload", "upload_id"),

    # --- Gemini (AI data) ---------------------------------------------------------------------------
    ("POST", "/ai-data/fetch"): edit(),
    ("POST", "/ai-data/rebuild"): edit(),
    ("GET", "/ai-data/fetches"): LIST,
    ("GET", "/ai-data/indicators"): view(),
    ("GET", "/ai-data/warehouse"): view(),
    ("GET", "/ai-data/warehouse/rows"): view(),
    ("GET", "/ai-data/export"): view(),
    ("GET", "/ai-data/fetches/{fetch_id}"): obj_view("ai_fetch", "fetch_id"),
    ("GET", "/ai-data/fetches/{fetch_id}/download"): obj_view("ai_fetch", "fetch_id"),
    ("DELETE", "/ai-data/fetches/{fetch_id}"): obj_edit("ai_fetch", "fetch_id"),

    # --- Auto refresh -------------------------------------------------------------------------------
    ("GET", "/workflows"): LIST,
    ("POST", "/workflows"): edit(),
    ("POST", "/workflows/etl_refresh/adopt"): edit(),
    ("GET", "/workflows/{workflow_id}"): obj_view("workflow", "workflow_id"),
    ("GET", "/workflows/{workflow_id}/runs"): obj_view("workflow", "workflow_id"),
    ("GET", "/workflows/{workflow_id}/snapshots"): obj_view("workflow", "workflow_id"),
    ("GET", "/workflows/{workflow_id}/sources/available"): obj_view("workflow", "workflow_id"),
    ("PUT", "/workflows/{workflow_id}"): obj_edit("workflow", "workflow_id"),
    ("POST", "/workflows/{workflow_id}/run"): obj_edit("workflow", "workflow_id"),
    ("POST", "/workflows/{workflow_id}/sources"): obj_edit("workflow", "workflow_id"),
    ("DELETE", "/workflows/{workflow_id}/sources/{key}"): obj_edit("workflow", "workflow_id"),
    ("GET", "/workflows/runs/{run_id}"): obj_view("run", "run_id"),
    ("GET", "/workflows/runs/{run_id}/report.pdf"): obj_view("run", "run_id"),

    # --- Nima ---------------------------------------------------------------------------------------
    ("POST", "/agent/chat"): view(),
    ("GET", "/agent/conversations"): own(),
    ("GET", "/agent/conversations/{conversation_id}"): own("conversation", "conversation_id"),
    ("POST", "/agent/actions/{action_id}/approve"): own("action", "action_id", access="edit"),
    ("POST", "/agent/actions/{action_id}/reject"): own("action", "action_id", access="edit"),
    ("POST", "/agent/index"): ADMIN,

    # --- shared registry of sources -----------------------------------------------------------------
    ("POST", "/sources"): ADMIN,
    ("POST", "/sources/seed"): ADMIN,
    ("POST", "/sources/run-all"): ADMIN,
    ("POST", "/sources/{source_id}/run"): ADMIN,
}


def rule_for(method: str, path: str) -> Rule | None:
    return RULES.get((method, path))
