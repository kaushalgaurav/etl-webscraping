"""Turning a table the reader found into a finding: shared by Website searches and uploads.

  staged_table  prepare one table for staging (row cap, Parquet-safe columns) and score it
  judge         across all tables of a search or upload: mark duplicates, suggest keep/skip

The caller writes the staged frame (`store.write_table`, under its own folder) and keeps the
summary on its own finding row (`scrape_findings` or `upload_findings`).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import pandas as pd

from app.core.config import settings
from app.modules.scraping import scoring, store, understand
from app.modules.scraping.items import TableItem

log = logging.getLogger(__name__)


@dataclass
class StagedTable:
    df: pd.DataFrame  # ready for Parquet, cut to `scrape_max_rows`
    signals: dict
    rows: int
    columns: int
    column_names: list[str]
    preview: list[list]
    content_hash: str


def preview(df: pd.DataFrame) -> list[list]:
    part = df.iloc[: settings.scrape_preview_rows, : settings.scrape_preview_cols]
    return json.loads(part.to_json(orient="values", date_format="iso", force_ascii=False))


def _proposal(df: pd.DataFrame, title: str) -> dict | None:
    """The server's Save choices for this table. Reading never fails because of it."""
    try:
        return understand.propose(df, title)
    except Exception:
        log.exception("proposal failed for %r", title)
        return None


def staged_table(item: TableItem) -> StagedTable:
    """The table ready to stage, with its signals. The item lets go of its frame, so only
    the staged copy stays in memory."""
    df = item.df
    truncated = len(df) > settings.scrape_max_rows
    if truncated:
        df = df.head(settings.scrape_max_rows)
    df = store.prepare_for_parquet(df)
    item.df = None
    signals = scoring.score(df)
    signals["truncated"] = truncated
    signals["proposal"] = _proposal(df, item.title)
    signals.update(item.extra_signals or {})
    return StagedTable(df=df, signals=signals, rows=int(df.shape[0]), columns=int(df.shape[1]),
                       column_names=[str(c) for c in df.columns], preview=preview(df),
                       content_hash=scoring.table_hash(df))


def judge(tables: list) -> None:
    """Mark each table's duplicate (signals.duplicate_of) and set `suggested`. `tables` are
    finding rows of either flow: `key`, `kind`, `content_hash`, `signals`, `rows`, `columns`."""
    duplicates = scoring.mark_duplicates([(t.key, t.kind, t.content_hash) for t in tables])
    for table in tables:
        table.signals = {**table.signals, "duplicate_of": duplicates.get(table.key)}
        table.suggested = scoring.suggest(table.signals, table.rows, table.columns)
