"""The ETL capability: the survey's dashboard data, its refreshes and history, its sources."""
from app.modules.agent.capabilities.etl import actions, prompt, tools
from app.modules.agent.capability import Capability

CAPABILITY = Capability(
    name="etl",
    description=("Questions about this survey's dashboard data, its refreshes and history; "
                 "adding or removing data sources; refresh schedule."),
    tools=tools.all_tools(),
    tools_now=tools.tools_now,
    action_handlers=actions.HANDLERS,
    context=prompt.context,
    available=lambda scope: scope.survey_id is not None,
)
