"""State reports and the dashboard overview: cards, insights, PDFs.

Works on whatever a survey merged (Census, HMIS, Website tables, live feeds'
state figures). Every number comes from the explorer's aggregation rules
(`kpi/explorer.py`, `kpi/aggregation.py`); every sentence is a fixed template
filled by code. Spec: docs/superpowers/specs/2026-12-01-state-reports-design.md.
"""
