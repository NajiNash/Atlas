"""Shared passage contract and unchanged M04 semantic candidate channel."""

from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from atlas_api.embedding_models import ChunkEmbedding, SourceIndex
from atlas_api.indexing import PROFILE_ID
from atlas_api.models import Membership
from atlas_api.source_models import Source, SourceChunk


class Passage(BaseModel):
    source_id: UUID
    chunk_id: UUID
    title: str
    kind: str
    text: str
    ordinal: int
    start_offset: int
    end_offset: int
    page_number: int | None
    url: str | None
    similarity: float
    ranking_score: float | None = Field(default=None, exclude=True)


class SearchResults(BaseModel):
    items: list[Passage]
    indexed_sources: int
    incomplete_sources: int
    rerank_status: str = Field(default="not_requested", exclude=True)


def rank_passages(
    db: Session,
    user_id: UUID,
    workspace_id: UUID,
    vector: list[float],
    limit: int = 5,
    source_ids: list[UUID] | None = None,
) -> SearchResults:
    # Membership and workspace scope are predicates on the ranked candidate set.
    scope = (
        Source.workspace_id == workspace_id,
        Source.status == "ready",
        Membership.user_id == user_id,
    )
    if source_ids:
        scope += (Source.id.in_(source_ids),)
    active_index = and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID)
    total, indexed = db.execute(
        select(func.count(), func.count().filter(SourceIndex.status == "indexed"))
        .select_from(Source)
        .join(Membership, Membership.workspace_id == Source.workspace_id)
        .outerjoin(SourceIndex, active_index)
        .where(*scope)
    ).one()
    distance = ChunkEmbedding.vector.cosine_distance(vector)
    ranked = db.execute(
        select(Source, SourceChunk, distance)
        .join(SourceChunk, SourceChunk.source_id == Source.id)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == SourceChunk.id)
        .join(SourceIndex, active_index)
        .join(Membership, Membership.workspace_id == Source.workspace_id)
        .where(*scope, SourceIndex.status == "indexed", ChunkEmbedding.profile_id == PROFILE_ID)
        .order_by(distance, Source.id, SourceChunk.ordinal)
        .limit(limit)
    )
    items = [
        Passage(
            source_id=source.id,
            chunk_id=chunk.id,
            title=source.title,
            kind=source.kind,
            text=chunk.text,
            ordinal=chunk.ordinal,
            start_offset=chunk.start_offset,
            end_offset=chunk.end_offset,
            page_number=chunk.page_number,
            url=source.final_url or source.original_url,
            similarity=max(-1.0, min(1.0, 1 - cosine_distance)),
        )
        for source, chunk, cosine_distance in ranked
    ]
    return SearchResults(items=items, indexed_sources=indexed, incomplete_sources=total - indexed)
