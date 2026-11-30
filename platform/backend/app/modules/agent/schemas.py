"""API shapes for the assistant."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    survey_id: int | None = None
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


class ActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    capability: str
    action_type: str
    summary: str
    preview: dict | None
    payload: dict
    status: str
    result: dict | None
    error: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str
    content: str
    created_at: datetime


class ConversationItem(BaseModel):
    id: str
    survey_id: int | None
    title: str  # the chat's first question, cut to 80 characters
    created_at: datetime
    updated_at: datetime


class ConversationOut(BaseModel):
    id: str
    survey_id: int | None
    messages: list[MessageOut]
