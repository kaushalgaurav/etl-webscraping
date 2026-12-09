"""Daily usage limits for the chat, so one person (or a stuck script) can't run up the bill.

Two limits, both reset at midnight in `workflow_timezone` (IST), both 0 = no limit:
- per person: questions asked today (`PLATFORM_LLM_USER_DAILY_MESSAGES`);
- for everyone: model tokens used today by every purpose, as logged in
  `llm_calls` (`PLATFORM_LLM_DAILY_TOKENS`). New chat questions and the KPI page's
  model calls (Auto-generate, Ask, Suggest indicators: `check_tokens`) are refused;
  scheduled work (report summaries, dashboard preparation) carries on.
"""
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AgentConversation, AgentMessage, LlmCall
from app.modules.agent.scope import AgentScope


class LimitReached(Exception):
    """Shown to the user as it is."""


def day_start(now: datetime | None = None) -> datetime:
    """Today's midnight in the local time zone, in UTC."""
    zone = ZoneInfo(settings.workflow_timezone)
    local = (now or datetime.now(timezone.utc)).astimezone(zone)
    return datetime.combine(local.date(), time(0), tzinfo=zone).astimezone(timezone.utc)


def questions_today(db: Session, scope: AgentScope, since: datetime) -> int:
    return (db.query(func.count(AgentMessage.id))
            .join(AgentConversation, AgentConversation.id == AgentMessage.conversation_id)
            .filter(AgentConversation.partner_id == scope.partner_id,
                    AgentConversation.user_id == scope.user_id,
                    AgentMessage.role == "user",
                    AgentMessage.created_at >= since)
            .scalar() or 0)


def tokens_today(db: Session, since: datetime) -> int:
    return int(db.query(func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0))
               .filter(LlmCall.created_at >= since).scalar() or 0)


def check(db: Session, scope: AgentScope) -> None:
    """Raises LimitReached when this question would go over a limit."""
    since = day_start()
    per_user = settings.llm_user_daily_messages
    if per_user and questions_today(db, scope, since) >= per_user:
        raise LimitReached(f"You have asked Nima {per_user} questions today, the daily limit. "
                           "You can ask again after midnight (IST).")
    budget = settings.llm_daily_tokens
    if budget and tokens_today(db, since) >= budget:
        raise LimitReached("Nima has reached today's usage limit. You can ask again after "
                           "midnight (IST).")


def check_tokens(db: Session) -> None:
    """Only the shared daily token total (the KPI page's calls have no per-person count)."""
    budget = settings.llm_daily_tokens
    if budget and tokens_today(db, day_start()) >= budget:
        raise LimitReached("The assistant has reached today's usage limit. You can try again "
                           "after midnight (IST).")
