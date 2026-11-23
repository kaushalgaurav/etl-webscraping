"""Workflow engine: saved, scheduled flows run step by step.

Generic on purpose. A workflow *type* (the ETL refresh in `etl/`, monitoring
later) supplies a config model and its steps; this package stores workflows,
runs them on its own worker, records every step, and keeps metric history.
Modules here must not import from `etl/` or name ETL concepts.
"""
