"""Register the assistant's capabilities. Survey creation and monitoring go here later."""
from app.modules.agent import registry
from app.modules.agent.capabilities import etl
from app.modules.agent.capabilities.etl.indexing import index_run
from app.modules.workflows import runner

registry.register(etl.CAPABILITY)
runner.add_listener(index_run)
