"""API shapes for the assistant."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    survey_id: int | None = Field(default=None, description="The current survey. Always send it "
                                  "(when resuming, the chat's own survey_id).", examples=[7])
    conversation_id: str | None = Field(default=None, description=(
        "null / omitted → a new chat; an id → continue that chat. An unknown id, or one belonging "
        "to another user or survey, silently starts a fresh chat."), examples=["2277525bb8a9"])
    message: str = Field(min_length=1, max_length=4000, examples=["What's new since the last refresh?"])


class ActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    capability: str
    action_type: str
    summary: str
    preview: dict | None
    payload: dict
    status: str = Field(description="`approved` → green \"Done\" + link to Auto refresh; "
                                    "`failed` → red, show `error`; `rejected` → grey.")
    result: dict | None
    error: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str = Field(description="`user` or `assistant`.")
    content: str = Field(description="Assistant content is Markdown.")
    created_at: datetime


class ConversationItem(BaseModel):
    id: str
    survey_id: int | None = Field(description="Send this with GET /agent/conversations/{id} and "
                                              "POST /agent/chat when resuming.")
    title: str = Field(description="The chat's first question, cut to 80 characters.")
    created_at: datetime
    updated_at: datetime


class ConversationOut(BaseModel):
    id: str
    survey_id: int | None
    messages: list[MessageOut]
