"""Nima, the Nimbli assistant: a chat that answers from stored data and proposes changes.

Capability-agnostic core. Each capability (the ETL refresh now; survey
creation and monitoring later) brings its own tools and action handlers and
registers itself; nothing here knows what a survey refresh is. Core modules
must not import from `capabilities/`.
"""
