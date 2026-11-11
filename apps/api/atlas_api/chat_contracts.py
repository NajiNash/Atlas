from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from atlas_api.embedding_profile import validate_query_text
from atlas_api.retrieval import Passage

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ConversationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title = "New inquiry"


class ConversationView(ConversationInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime
    updated_at: datetime


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    request_id: UUID
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    source_ids: list[UUID] = Field(default_factory=list, max_length=8)

    @field_validator('question')
    @classmethod
    def valid_question(cls, value: str) -> str:
        return validate_query_text(value)

    @field_validator("source_ids")
    @classmethod
    def unique_sources(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("Select each source once")
        return value


class CitationView(Passage):
    label: str


class TurnView(BaseModel):
    id: UUID
    request_id: UUID
    question: str
    answer: str | None
    status: str
    outcome: str | None
    model: str
    provider: str
    citations: list[CitationView]
    created_at: datetime


class HistoryView(BaseModel):
    conversation: ConversationView
    turns: list[TurnView]
