"""Workspace-authorized exact cosine retrieval and owner-controlled reindexing."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, func, select, text
from sqlalchemy.exc import DBAPIError

from atlas_api.embedding_models import ChunkEmbedding, SourceIndex
from atlas_api.embedding_profile import MAX_QUERY_CHARS, QueryTooLong
from atlas_api.embedding_provider import InferenceUnavailable
from atlas_api.indexing import PROFILE_ID, reset_index
from atlas_api.models import Membership
from atlas_api.routes import Database, accessible
from atlas_api.security import authenticate
from atlas_api.source_models import Source, SourceChunk
from atlas_api.source_routes import authorize, find_source

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Semantic search"])


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_CHARS)
    ]
    limit: int = Field(default=5, ge=1, le=20, strict=True)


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


class SearchResults(BaseModel):
    items: list[Passage]
    indexed_sources: int
    incomplete_sources: int


@router.post("/search", response_model=SearchResults)
def search(workspace_id: UUID, body: SearchInput, request: Request, db: Database) -> SearchResults:
    authorize(db, request, workspace_id)
    db.rollback()  # Release the database connection while inference runs.
    if not request.app.state.search_slots.acquire(blocking=False):
        raise HTTPException(503, "Search is busy. Try again shortly.")
    try:
        provider = request.app.state.embedding_provider
        if provider.profile.fingerprint != PROFILE_ID:
            raise InferenceUnavailable
        vector = provider.encode_query(body.query)
    except QueryTooLong as exc:
        raise HTTPException(
            422, "This query is too long for the model. Shorten it and try again."
        ) from exc
    except InferenceUnavailable as exc:
        raise HTTPException(503, "Search is temporarily unavailable. Try again shortly.") from exc
    finally:
        request.app.state.search_slots.release()

    try:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '3s'"))
        user, _ = authenticate(db, request)
        accessible(db, user, workspace_id)
        # Membership and workspace scope are predicates on the ranked candidate set.
        scope = (
            Source.workspace_id == workspace_id,
            Source.status == "ready",
            Membership.user_id == user.id,
        )
        active_index = and_(
            SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID
        )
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
            .limit(body.limit)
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
    except DBAPIError as exc:
        raise HTTPException(503, "Search is temporarily unavailable. Try again shortly.") from exc
    return SearchResults(items=items, indexed_sources=indexed, incomplete_sources=total - indexed)


@router.post("/sources/{source_id}/reindex", status_code=202)
def reindex(workspace_id: UUID, source_id: UUID, request: Request, db: Database) -> None:
    authorize(db, request, workspace_id, write=True)
    source = find_source(db, workspace_id, source_id, lock=True)
    if source.status != "ready":
        raise HTTPException(409, "Only extracted sources can be indexed.")
    if not request.app.state.settings.embedding_url:
        raise HTTPException(503, "Indexing is temporarily unavailable.")
    reset_index(db, source)
    db.commit()
