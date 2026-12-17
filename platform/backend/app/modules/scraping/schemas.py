"""Request and response shapes for /scrape (spec §7)."""
from typing import Literal

from pydantic import BaseModel, Field


class ScanRequest(BaseModel):
    url: str = Field(description="Any public web page, or a direct link to a data file.",
                     examples=["https://rbi.org.in/Scripts/AnnualPublications.aspx"])
    include_files: bool = Field(default=True,
                                description="Also download and read files the page links to.")
    render: Literal["auto", "always", "never"] = Field(
        default="auto",
        description="Open the page in a headless browser: 'auto' only when the plain read "
                    "finds a JavaScript shell or no tables, 'always', or 'never'.")


class ImportItem(BaseModel):
    """One ticked table. An ordinary table needs a district column, a state (column or one
    state) and a year (column or one year); a live feed (`signals.live` on the finding) needs
    none of them, only `name` and optionally `indicators`."""

    finding_id: str = Field(description="`finding_id` of a table on the review screen.")
    name: str | None = Field(default=None, max_length=200,
                             description="Table name; defaults to '<site> - <title>'. Also names its "
                                         "columns after Merge, so the same table across years keeps one name.")
    place_column: str | None = Field(default=None, description=(
        "Column holding the districts. Defaults to the review screen's guess "
        "(signals.joinable.place_column)."))
    state_name: str | None = Field(default=None, description=(
        "One state for all rows, when the table has no state column. Send this or state_column."),
        examples=["Bihar"])
    state_column: str | None = Field(default=None, description=(
        "Column holding each row's state. Defaults to the guessed signals.joinable.state_column. "
        "Send this or state_name."))
    year: str | None = Field(default=None, description=(
        "A calendar year like 2019 or a financial year like 2019-2020 (see GET /warehouse/web/years). Give this or year_column."),
        examples=["2019-2020"])
    year_column: str | None = Field(default=None, description="Column holding each row's year.")
    indicator_column: str | None = Field(default=None, description=(
        "Long tables only (one row per district per indicator, e.g. NFHS district files): the "
        "column naming each row's indicator. Each value is then filed under that name instead "
        "of its column heading, so every indicator survives Clean and Master."))
    indicators: dict[str, dict] | None = Field(default=None, description=(
        "Live feeds only: per figure field (the keys of `signals.live.indicators`), "
        "{name, kind (count|rate|unknown), keep}. Defaults: name from `signals.live.labels`, kind "
        "from `signals.live.indicators`. Omit to keep every detected figure under its own field "
        "name. Only `count` figures are ever added up."),
        examples=[{"abhaCount": {"name": "ABHA numbers created", "kind": "count", "keep": True},
                   "linkedPct": {"name": "Linked %", "kind": "rate", "keep": False}}])
    fill_merged: list[Literal["state", "year"]] = Field(default=[], description=(
        "Fill cells that were merged in the source (a state or year printed once over several "
        "rows) from the table's own labels. Needs the district column, plus the state column "
        "for \"state\" and the year column for \"year\". The proposal suggests it."))
    years_in_headings: bool = Field(default=False, description=(
        "The value columns' headings are the years (2019-20, 2020-21): send no `year` or "
        "`year_column`; each kept heading must be a year."))
    columns: list[str] | None = Field(default=None, description=(
        "Value columns to keep (e.g. one year's columns when years are in the headings). "
        "Omit to keep all."))


class ImportRequest(BaseModel):
    survey_id: int = Field(description="Survey the saved tables are filed under.", examples=[7])
    items: list[ImportItem] = Field(min_length=1, description="Every ticked table, in one Save.")

    model_config = {"json_schema_extra": {"examples": [
        {"survey_id": 7, "items": [{
            "finding_id": "a1b2…", "name": "Bihar district deliveries", "place_column": "District",
            "state_name": "Bihar", "year": "2020-2021", "columns": ["2020-21"]}]},
        {"survey_id": 7, "items": [{
            "finding_id": "e5f6…", "name": "ABHA numbers created",
            "indicators": {"abhaCount": {"name": "ABHA numbers created", "kind": "count", "keep": True},
                           "linkedPct": {"name": "Linked %", "kind": "rate", "keep": False}}}]},
    ]}}


class BlockedEntry(BaseModel):
    """Something the search could not read. Show `message` (+ `suggestion`) as a yellow notice;
    don't hard-code texts per `code`."""

    what: str = Field(description="The page or file address it concerns.")
    code: str = Field(description=(
        "bot_protection, captcha, login_required, form_gated, needs_browser, browser_unavailable, "
        "browser_failed, private_address, too_large, timeout, slow_response, too_many_files, "
        "unsupported, http_error, fetch_failed, certificate_error, robots_disallowed."))
    message: str = Field(description="What happened, in plain words.")
    suggestion: str | None = Field(default=None, description="What the user can try.")


class TableFinding(BaseModel):
    """A table the search found: one row/card with a tick box on the review screen."""

    finding_id: str
    kind: str = Field(description=(
        "html_table, rendered_table, embedded, file_table, pdf_table, docx_table, or feed "
        "(a data feed behind a chart)."))
    title: str
    locator: dict = Field(description="Where on the page it was found (used by re-scans); not for display.")
    parent_id: str | None = Field(default=None, description="Tables read from a file: the file's finding_id.")
    rows: int | None = None
    columns: int | None = None
    column_names: list[str] | None = None
    preview: list[list] | None = Field(default=None, description=(
        "First rows, each an array in `column_names` order, for a small preview table."))
    signals: dict | None = Field(default=None, description=(
        "Can be null. `joinable` (can be null): the backend's guess of the place columns, "
        "`{place_column, state_column, level, matched, total, unmatched[]}`; use place_column / "
        "state_column as picker defaults and show \"37 of 38 places match a district\". "
        "`live` (null unless this is a live feed): `{name, suggested_name, summary, level, "
        "indicators: {field: count|rate|unknown}, labels: {field: {name, how: page|assistant, "
        "evidence}}, sample[], dropped[], code_list, replay: http|browser, needs_token}`. "
        "`code_list: true` = the page's state drop-down, not data: warn and leave unticked. "
        "A `feed` with no `live` is a feed without places: list under \"Other data feeds\", unticked."))
    suggested: str | None = Field(default=None, description="`keep` → tick by default; `skip` → leave unticked.")
    default_name: str = Field(description="Default for the Save form's name box.")
    imported_dataset_id: str | None = Field(default=None, description=(
        "Not null → already saved: show \"already saved\" and disable the tick box."))

    model_config = {"json_schema_extra": {"examples": [{
        "finding_id": "a1b2…", "kind": "html_table", "title": "District-wise institutional deliveries",
        "default_name": "example.gov.in - District-wise institutional deliveries",
        "rows": 38, "columns": 6, "column_names": ["S.No", "District", "2019-20", "2020-21"],
        "preview": [["1", "Araria", "12345", "13002"]], "suggested": "keep",
        "imported_dataset_id": None, "parent_id": None, "locator": {"source": "page", "table_index": 0},
        "signals": {"joinable": {"place_column": "District", "state_column": None, "level": "district",
                                 "matched": 37, "total": 38, "unmatched": ["Kaimur (Bhabua)"]},
                    "live": None}}]}}


class FileFinding(BaseModel):
    """A file the page linked to. Read-only on the review screen."""

    finding_id: str
    name: str | None = None
    url: str | None = None
    content_type: str | None = None
    bytes: int | None = None
    extracted: str | None = None
    flags: list[str] = Field(default=[], description="e.g. scanned, timeout, zip_truncated.")
    produced: list[str] = Field(default=[], description="finding_ids of the tables read from this file.")


class TextFinding(BaseModel):
    """Page text kept with the search. Read-only."""

    finding_id: str
    title: str
    source: str | None = None
    characters: int | None = None
    snippet: str | None = None


class Manifest(BaseModel):
    """Everything one search found: the review screen."""

    scan_id: str
    url: str
    final_url: str | None = Field(default=None, description="Address after redirects; show in the header.")
    status: str = Field(description="running, done, failed, importing, imported (everything ticked "
                                    "was saved), expired.")
    rendered_in_browser: bool = Field(default=False, description="Show an \"opened in a browser\" badge.")
    error: str | None = Field(default=None, description="Show in red when present.")
    job_id: str | None = None
    created_at: str | None = None
    finished_at: str | None = None
    expires_at: str | None = None
    summary: dict | None = None
    tables: list[TableFinding] = Field(description="Tables found. Put live feeds first.")
    files: list[FileFinding]
    text: list[TextFinding]
    blocked: list[BlockedEntry] = Field(description="Problems: one yellow notice each.")


class ScanListItem(BaseModel):
    scan_id: str
    url: str
    status: str = Field(description="running, done, failed, importing, imported, expired.")
    created_at: str | None = None
    expires_at: str | None = None
    summary: dict | None = None


class RowsPage(BaseModel):
    """One page of a table: rows are objects keyed by column name."""

    total: int
    columns: list[str]
    rows: list[dict]
