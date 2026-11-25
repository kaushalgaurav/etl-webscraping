"""The ETL refresh workflow type: fetch → clean/master → merge → KPIs → checks → report."""
from app.modules.workflows.etl.config import EtlConfig
from app.modules.workflows.etl.steps import STEPS
from app.modules.workflows.etl.validate import validate_against_db
from app.modules.workflows.registry import WorkflowType, register

TYPE_NAME = "etl_refresh"

register(WorkflowType(name=TYPE_NAME, config_model=EtlConfig, steps=STEPS,
                      validate_against_db=validate_against_db))
