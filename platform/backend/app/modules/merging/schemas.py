"""Merge request models."""
from pydantic import BaseModel, Field, model_validator


class MergeRequest(BaseModel):
    """What to merge: either a survey across connectors, or explicit datasets.

    `survey_id` + `connectors` is the usual way — one survey's census and HMIS
    data joined on their shared geography. Always the master layer: raw and
    clean hold one row per pull, so merging them would multiply rows, while
    master is already one row per place. `dataset_ids` stays for merging two
    specific datasets unrelated to a survey.
    """

    survey_id: int | None = Field(
        default=None,
        description="Merge this survey's rows. The survey is what links the "
                    "sources across warehouses.",
    )
    connectors: list[str] | None = Field(
        default=None,
        description="Which warehouses to merge for the survey, e.g. ['census','hmis']. "
                    "Omit to use every warehouse holding that survey.",
        examples=[["census", "hmis"]],
    )
    dataset_ids: list[str] | None = Field(
        default=None,
        description="Explicit datasets to merge, instead of survey_id + connectors.",
    )
    web_tables: list[str] | None = Field(
        default=None,
        description="Website tables to merge (their web_table_id from GET /warehouse/web/tables). "
                    "Needs survey_id. They join HMIS on district and year, Census on district. "
                    "Tick only tables with `mergeable: true`, plus live feeds (`kind: \"feed\"`) "
                    "whose reason is `not cleaned` (call `POST /warehouse/web/master?survey_id=…` "
                    "once first). A merge with only website tables is allowed (`connectors: []`). "
                    "Their columns are named `web_<table name>_<indicator>`.",
        examples=[["c3d4…", "e5f6…"]],
    )
    upload_tables: list[str] | None = Field(
        default=None,
        description="Uploaded tables to merge (their upload_table_id from "
                    "GET /warehouse/upload/tables). Needs survey_id. They join HMIS on district "
                    "and year, Census on district. Their columns are named "
                    "`upload_<table>_<indicator>`.",
        examples=[["a1b2…"]],
    )
    join_key: str | None = Field(
        default=None,
        description="Column or canonical field name (e.g. 'district'); resolved per dataset.",
    )
    name: str | None = Field(default=None, description="Name of the merged data (the Merge screen's "
                                                       "\"Merged data name\").", examples=["HMIS + NFHS-5"])

    @model_validator(mode="after")
    def _one_way_or_the_other(self):
        if self.web_tables and not self.survey_id:
            raise ValueError("web_tables needs survey_id.")
        if self.upload_tables and not self.survey_id:
            raise ValueError("upload_tables needs survey_id.")
        if not self.survey_id and not self.dataset_ids:
            raise ValueError("Pass survey_id (with optional connectors) or dataset_ids.")
        return self

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"survey_id": 7, "connectors": ["census", "hmis"], "web_tables": ["c3d4…", "e5f6…"],
                 "name": "HMIS + NFHS-5"},
                {"survey_id": 7, "connectors": [], "web_tables": ["c3d4…"]},
                {"survey_id": 1, "connectors": ["census", "hmis"]},
                {"survey_id": 1},
                {"dataset_ids": ["<id a>", "<id b>"], "join_key": "district"},
            ]
        }
    }


class DashboardCleanRequest(BaseModel):
    """Re-clean the rows already in dashboard_master."""

    survey_id: int | None = Field(
        default=None,
        description="Only re-clean this survey's rows. Omit to re-clean every "
                    "survey in the table.",
        examples=[1],
    )
    operations: list[str] | None = Field(
        default=None,
        description="Cleaning operations in order. Omit for the standard warehouse "
                    "set. Available: standardize_columns, trim_whitespace, "
                    "normalize_nulls, drop_empty_columns, drop_empty_rows, "
                    "coerce_numeric, drop_duplicates, standardize_case, "
                    "standardize_states.",
        examples=[["standardize_columns", "trim_whitespace", "coerce_numeric"]],
    )
    name: str | None = Field(
        default=None, description="Dataset name for the audit row; auto-generated if omitted."
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"survey_id": 1},
                {},
                {"survey_id": 1, "operations": ["trim_whitespace", "coerce_numeric"]},
            ]
        }
    }


