"""Run one read-only query over in-memory tables, and nothing else.

Nima's queries run in DuckDB, in this process, over the pandas tables of one
survey's view (`view.py`). The connection is fresh per query, holds only those
tables, and has external access switched off, so a query can't read files,
URLs, the real database or another survey. A query is parsed first
(`json_serialize_sql`, DuckDB's own parser): exactly one SELECT, only known
tables (or its own WITH names), no table functions. Time and memory are capped.
"""
import difflib
import json
import math
import re
import threading
from dataclasses import dataclass

import duckdb
import pandas as pd

MAX_ROWS = 200        # rows kept from a result
MAX_MODEL_ROWS = 50   # rows the model sees (tools cut further)
SECONDS = 10.0
CONFIG = {"enable_external_access": False, "memory_limit": "512MB", "threads": 2}

# Only these functions may run (operators such as + - * / || always may). DuckDB's memory cap
# doesn't cover list and string building, and an interrupt doesn't stop it: one
# `generate_series(1, 2e8)` took 7.6 GB and 28 s (final review, 2026-12-08). So anything that
# makes lists, repeats strings or reads elsewhere is simply not on the list.
ALLOWED_FUNCTIONS = frozenset({
    # aggregates
    "sum", "avg", "mean", "count", "count_star", "min", "max", "median", "mode", "quantile_cont",
    "quantile_disc", "stddev", "stddev_pop", "stddev_samp", "variance", "var_pop", "var_samp",
    "arg_max", "arg_min", "max_by", "min_by", "argmax", "argmin", "first", "last", "any_value",
    "bool_and", "bool_or", "fsum", "sumkahan", "product", "corr", "covar_pop", "covar_samp",
    # window
    "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag", "lead",
    "first_value", "last_value", "nth_value",
    # numbers
    "round", "abs", "ceil", "ceiling", "floor", "sqrt", "ln", "log", "log10", "log2", "exp", "power",
    "pow", "greatest", "least", "sign", "trunc", "divide", "mod",
    # nulls and conditions
    "coalesce", "nullif", "ifnull", "if", "isnan", "isfinite",
    # text
    "lower", "upper", "lcase", "ucase", "trim", "ltrim", "rtrim", "length", "strlen", "concat", "concat_ws",
    "contains", "starts_with", "ends_with", "prefix", "suffix", "replace", "substring", "substr", "left",
    "right", "strpos", "instr", "position", "like_escape", "ilike_escape", "regexp_matches",
    "string_agg", "group_concat",
})
# format / printf are left out: a width (`printf('%0100000d', 1)`) builds a string of any size.
# replace may not hold another replace: each level can multiply the length (10× per level).
GROWING = frozenset({"replace"})


class QueryRefused(Exception):
    """Why a query was not run, worded so the model can fix it."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict]
    total_rows: int
    truncated: bool


def parse(sql: str) -> dict:
    """DuckDB's parse tree of `sql`; refuses anything but exactly one SELECT."""
    con = duckdb.connect(":memory:", config=CONFIG)
    try:
        tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    finally:
        con.close()
    if tree.get("error"):
        message = tree.get("error_message") or "unreadable query"
        if "Only SELECT" in message:
            raise QueryRefused("Only one SELECT query is allowed (reading data, never changing it).")
        raise QueryRefused(f"The query could not be read: {message}")
    if len(tree.get("statements") or []) != 1:
        raise QueryRefused("Send exactly one SELECT query (no ';' between several).")
    if tree["statements"][0]["node"].get("type") not in ("SELECT_NODE", "SET_OPERATION_NODE"):
        raise QueryRefused("Only a SELECT query is allowed.")
    _check_functions(tree)
    return tree


def _check_functions(tree: dict) -> None:
    for node in nodes(tree):
        kind = node.get("type")
        if kind == "RECURSIVE_CTE_NODE":
            raise QueryRefused("Recursive queries are not allowed.")
        if node.get("class") in ("FUNCTION", "WINDOW") and not node.get("is_operator"):
            name = str(node.get("function_name") or "").lower()
            if name and name not in ALLOWED_FUNCTIONS:
                raise QueryRefused(f"The function {name}() is not allowed here. Use sums, counts, "
                                   "averages, rankings, ROUND/COALESCE/CASE and text matching.")
            if name in GROWING and any(
                    n is not node and str(n.get("function_name") or "").lower() in GROWING
                    for n in nodes(node.get("children") or [])):
                raise QueryRefused(f"{name}() inside another {name}() is not allowed here: "
                                   "use one replace per value.")


def nodes(tree):
    """Every dict in a parse tree, depth first."""
    stack = [tree]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _cte_names(tree: dict) -> set[str]:
    names = set()
    for node in nodes(tree):
        for entry in (node.get("cte_map") or {}).get("map") or []:
            if isinstance(entry, dict) and entry.get("key"):
                names.add(str(entry["key"]).lower())
    return names


def _check_tables(tree: dict, tables: dict) -> None:
    known = {name.lower() for name in tables} | _cte_names(tree)
    for node in nodes(tree):
        kind = node.get("type")
        if kind == "TABLE_FUNCTION":
            raise QueryRefused("Table functions (reading files or other sources) are not allowed; "
                               f"query the tables: {', '.join(sorted(tables))}.")
        if kind == "BASE_TABLE":
            name = str(node.get("table_name") or "")
            if node.get("schema_name") or node.get("catalog_name") or name.lower() not in known:
                raise QueryRefused(f"Unknown table '{name}'. The tables are: {', '.join(sorted(tables))}. {FIND_NAMES}")


def _plain(value):
    if value is None:
        return None
    if hasattr(value, "item"):  # numpy scalar
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    return value


_MISSING_COLUMN = re.compile(r'Referenced column "([^"]+)" not found|column "?([^"\s]+)"? (?:does not|not) exist'
                             r'|does not have a column named "([^"]+)"', re.IGNORECASE)
FIND_NAMES = ("Find names with describe_data(text=…), or SELECT name, label FROM figures WHERE label ILIKE "
              "'%…%'.")


def _explain_error(exc: Exception, tables: dict) -> QueryRefused:
    text = str(exc).split("\n")[0]
    found = _MISSING_COLUMN.search(str(exc))
    if found:
        wrong = found.group(1) or found.group(2) or found.group(3)
        columns = sorted({str(c) for df in tables.values() for c in df.columns})
        if wrong.endswith("_flag") and wrong[:-len("_flag")] in columns:
            return QueryRefused(f"{wrong[:-len('_flag')]} has no flagged values, so there is no {wrong}: "
                                "drop that condition.")
        close = difflib.get_close_matches(wrong, columns, n=5, cutoff=0.4)
        if not close:  # an original id ("inst_del_hmis") shares words, not spelling
            words = set(re.findall(r"[a-z]+", wrong.lower())) - {"hmis", "census", "web", "upload", "uploads", "pct"}
            close = [c for c in columns if words & set(re.findall(r"[a-z]+", c))][:5]
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        return QueryRefused(f"Unknown column '{wrong}'.{hint} {FIND_NAMES}")
    return QueryRefused(f"The query failed: {text}")


def run(tables: dict[str, pd.DataFrame], sql: str, *, max_rows: int = MAX_ROWS,
        seconds: float = SECONDS) -> QueryResult:
    """Run one SELECT over `tables`; raises QueryRefused with a fixable reason."""
    tree = parse(sql)
    _check_tables(tree, tables)
    con = duckdb.connect(":memory:", config=CONFIG)
    outcome: dict = {}

    def work():
        try:
            for name, frame in tables.items():
                con.register(name, frame)
            cursor = con.execute(sql)
            columns = [d[0] for d in cursor.description]
            rows = cursor.fetchmany(max_rows + 1)
            total = len(rows)
            if total > max_rows:  # counted by DuckDB, never loaded into Python
                total = con.execute(f"SELECT count(*) FROM ({sql.strip().rstrip(';')}) AS q").fetchone()[0]
            outcome["result"] = (columns, rows[:max_rows], total)
        except Exception as exc:  # noqa: BLE001 — reported to the model below
            outcome["error"] = exc

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        con.interrupt()
        worker.join(5)
        con.close()
        raise QueryRefused(f"The query took too long (over {seconds:g} s). Narrow it: filter, "
                           "group, or avoid joining large tables without a join condition.")
    con.close()
    if "error" in outcome:
        raise _explain_error(outcome["error"], tables)
    columns, rows, total = outcome["result"]
    return QueryResult(columns=columns,
                       rows=[{c: _plain(v) for c, v in zip(columns, row)} for row in rows],
                       total_rows=total, truncated=total > max_rows)
