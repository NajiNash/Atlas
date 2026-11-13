"""Workspace-authorized passage search and owner-controlled reindexing."""

from functools import partial
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from atlas_api.embedding_profile import MAX_QUERY_CHARS, QueryTooLong, validate_query_text
from atlas_api.embedding_provider import InferenceUnavailable
from atlas_api.hybrid_retrieval import live_passages, retrieve
from atlas_api.indexing import PROFILE_ID, reset_index
from atlas_api.retrieval import Passage, SearchResults, rank_passages  # noqa: F401 -- public contracts
from atlas_api.routes import Database, accessible
from atlas_api.security import authenticate
from atlas_api.source_routes import authorize, find_source
from atlas_api.telemetry import emit, operation

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Semantic search"])


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_CHARS)
    ]
    limit: int = Field(default=5, ge=1, le=20, strict=True)
    source_ids: list[UUID] = Field(default_factory=list, max_length=8)

    @field_validator('query')
    @classmethod
    def valid_query(cls, value: str) -> str:
        return validate_query_text(value)

    @field_validator('source_ids')
    @classmethod
    def unique_sources(cls, value: list[UUID]) -> list[UUID]:
        if len(value) != len(set(value)):
            raise ValueError('Select each source once')
        return value


@router.post("/search", response_model=SearchResults)
async def search(workspace_id: UUID, body: SearchInput, request: Request, response: Response,
                 db: Database) -> SearchResults:
    result = None
    error = None
    async with anyio.create_task_group() as group:
        async def disconnected() -> None:
            while not await request.is_disconnected():
                await anyio.sleep(0.1)
            group.cancel_scope.cancel()

        group.start_soon(disconnected)
        try:
            result = await anyio.to_thread.run_sync(
                partial(search_sync, workspace_id, body, request, response, db),
            )
        except HTTPException as exc:
            error = exc
        finally:
            group.cancel_scope.cancel()
    if error is not None:
        raise error
    if result is None:
        raise HTTPException(499, 'Search cancelled')
    return result


def search_sync(workspace_id: UUID, body: SearchInput, request: Request, response: Response,
           db: Database) -> SearchResults:
    authorize(db, request, workspace_id)
    db.rollback()  # Release the database connection while inference runs.
    if not request.app.state.search_slots.acquire(blocking=False):
        raise HTTPException(503, "Search is busy. Try again shortly.")
    try:
        provider = request.app.state.embedding_provider
        if provider.profile.fingerprint != PROFILE_ID:
            raise InferenceUnavailable
        with operation("query_embedding"):
            with operation("query_embedding"):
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
        user, _ = authenticate(db, request)
        accessible(db, user, workspace_id)
        user_id = user.id
        db.rollback()
        result = retrieve(request.app.state.engine, user_id, workspace_id, body.query,
                          vector, request.app.state.reranker, body.limit, body.source_ids)
        # A fresh authorization snapshot after inference catches revocation/deletion.
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '3s'"))
        user, _ = authenticate(db, request)
        accessible(db, user, workspace_id)
        result.items = live_passages(db, user.id, workspace_id, result.items, body.source_ids)
    except DBAPIError as exc:
        raise HTTPException(503, "Search is temporarily unavailable. Try again shortly.") from exc
    response.headers['X-Atlas-Retrieval'] = 'hybrid'
    response.headers['X-Atlas-Rerank'] = result.rerank_status
    return result


@router.post("/sources/{source_id}/reindex", status_code=202)
def reindex(workspace_id: UUID, source_id: UUID, request: Request, db: Database) -> None:
    authorize(db, request, workspace_id, write=True)
    source = find_source(db, workspace_id, source_id, lock=True)
    if source.status != "ready":
        raise HTTPException(409, "Only extracted sources can be indexed.")
    if not request.app.state.settings.embedding_url:
        raise HTTPException(503, "Indexing is temporarily unavailable.")
    index = reset_index(db, source)
    generation = index.generation
    db.commit()
    emit("indexing.requested", operation_id=source_id, generation=generation)
