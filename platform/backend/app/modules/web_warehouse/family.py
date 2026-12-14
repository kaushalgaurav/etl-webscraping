"""A family of saved tables: its models and id column, so one warehouse code path serves
Website tables (web_*) and uploaded tables (upload_*) without mixing them (uploads spec §7).

The table logic in `service.py` (rebuild, Clean, master, counts, the tables list) takes a
family; the live-feed branches run only for a family with `feeds`.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType

from app.models import (UploadClean, UploadMaster, UploadRaw, UploadTable, WebClean, WebMaster,
                        WebRaw, WebTable)
from app.modules.merging.figure_kinds import TableKind, UPLOAD_KIND, WEB_KIND
from app.modules.upload_warehouse import schema as upload_schema
from app.modules.web_warehouse import schema as web_schema


@dataclass(frozen=True)
class TableFamily:
    connector: str      # the /warehouse/{connector} name, also clean_scores.connector
    noun: str           # how a message names one table: "Website table"
    table: type         # saved tables (web_tables / upload_tables)
    raw: type
    clean: type
    master: type
    id_column: str      # the layers' column naming their table, also the answers' key
    schema: ModuleType  # RAW / CLEAN / MASTER / LAYERS names
    export_folder: str  # data/exports/<folder>/ for layer CSVs (by how the data was got)
    figures: TableKind  # figure prefix, group, place columns, stable-key kind
    feeds: bool = False  # live feeds (kind "feed") exist only among Website tables

    def table_id(self, model: type):
        """The id column of one of the family's layer models (e.g. WebRaw.web_table_id)."""
        return getattr(model, self.id_column)

    @property
    def layers(self) -> dict[str, type]:
        return {self.schema.RAW: self.raw, self.schema.CLEAN: self.clean,
                self.schema.MASTER: self.master}

    def is_feed(self, table) -> bool:
        return self.feeds and table.kind == "feed"


WEB = TableFamily("web", "Website table", WebTable, WebRaw, WebClean, WebMaster, "web_table_id",
                  web_schema, "web", WEB_KIND, feeds=True)
UPLOAD = TableFamily("upload", "uploaded table", UploadTable, UploadRaw, UploadClean, UploadMaster,
                     "upload_table_id", upload_schema, "file", UPLOAD_KIND)
