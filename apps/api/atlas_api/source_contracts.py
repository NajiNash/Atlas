"""Public source contracts deliberately omit storage keys and worker internals."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)


class IndexView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    status: str = "pending"
    indexed_chunks: int = 0
    error_code: str | None = None


class SourceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workspace_id: UUID
    kind: str
    title: str
    original_filename: str | None
    original_url: str | None
    final_url: str | None
    content_type: str | None
    checksum: str | None
    status: str
    attempts: int
    created_at: datetime
    updated_at: datetime
    processing_at: datetime | None
    completed_at: datetime | None
    error_code: str | None
    error_message: str | None
    page_count: int | None
    character_count: int
    chunk_count: int
    indexing: IndexView | None = None


class ChunkView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    source_id: UUID
    ordinal: int
    text: str
    start_offset: int
    end_offset: int
    page_number: int | None


class Page[T](BaseModel):
    items: list[T]
    next_offset: int | None
    pending: int = 0


class SourcePage(Page[SourceView]):
    indexing_pending: int = 0
