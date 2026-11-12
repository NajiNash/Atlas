"""User input, structured model output, and private run responses."""

import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from atlas_api.chat_contracts import CitationView
from atlas_api.embedding_profile import validate_query_text
from atlas_api.retrieval import Passage

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
ClaimText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=650)]
RunStatus = Literal[
    "queued", "planning", "retrieving", "synthesizing", "completed",
    "insufficient_evidence", "failed", "cancelled",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    question: Question
    source_ids: list[UUID] = Field(default_factory=list, max_length=8)

    @field_validator("question")
    @classmethod
    def valid_question(cls, value: str) -> str:
        return validate_query_text(value)

    @field_validator("source_ids")
    @classmethod
    def unique_sources(cls, value: list[UUID]) -> list[UUID]:
        if len(value) != len(set(value)):
            raise ValueError("Select each source once")
        return value


class SearchArguments(StrictModel):
    query: Question

    @field_validator("query")
    @classmethod
    def valid_query(cls, value: str) -> str:
        return validate_query_text(value)


class ToolCall(StrictModel):
    tool: Literal["search_workspace_sources"]
    arguments: SearchArguments


class Subquestion(StrictModel):
    question: Question
    search: ToolCall


class Plan(StrictModel):
    subquestions: list[Subquestion] = Field(min_length=1, max_length=3)
    follow_up: list[ToolCall] = Field(max_length=1)


class Claim(StrictModel):
    kind: Literal["finding", "inference", "disagreement"]
    text: ClaimText
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class DraftReport(StrictModel):
    outcome: Literal["grounded", "insufficient_evidence"]
    answer: list[Claim] = Field(max_length=2)
    findings: list[Claim] = Field(max_length=5)
    gaps: list[ClaimText] = Field(max_length=3)


class RunSummary(BaseModel):
    id: UUID
    question: str
    status: RunStatus
    outcome: str | None
    created_at: datetime
    finished_at: datetime | None


class RunStage(BaseModel):
    status: RunStatus
    at: datetime


class ToolStep(BaseModel):
    tool: Literal["search_workspace_sources"]
    query: str
    subquestion: str | None
    rerank_status: str
    passages: list[Passage]


class RunView(RunSummary):
    source_ids: list[UUID]
    plan: list[str]
    steps: list[ToolStep]
    stages: list[RunStage]
    report: DraftReport | None
    citations: list[CitationView]


def normalized_query(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split()).rstrip(".?!").rstrip()
