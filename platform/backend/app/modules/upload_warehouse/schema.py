"""Names of the uploaded-files warehouse tables, in the shape the warehouse router expects.

A sibling of web_warehouse.schema: ORM tables (app/models/upload.py) with fixed columns, one
value per row. Uploads keep their own tables, never the Website ones (spec §4).
"""
TABLES = "upload_tables"
RAW = "upload_raw"
CLEAN = "upload_clean"
MASTER = "upload_master"
LAYERS = (RAW, CLEAN, MASTER)

SURVEY_COL = "survey_id"
# What the generic row reader scopes a layer by: a dataset's rows are found through
# upload_tables.dataset_id.
DATASET_COL = "upload_table_id"
YEAR_COL = "year"


def is_layer_table(table_name: str | None) -> bool:
    return table_name in LAYERS
