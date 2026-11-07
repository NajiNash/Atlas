"""Workspace-authorized exact cosine retrieval and owner-controlled reindexing."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from atlas_api.embedding_profile import MAX_QUERY_CHARS, QueryTooLong
from atlas_api.embedding_provider import InferenceUnavailable
from atlas_api.indexing import PROFILE_ID, reset_index
from atlas_api.retrieval import Passage, SearchResults, rank_passages  # noqa: F401 -- public contracts
from atlas_api.routes import Database, accessible
from atlas_api.security import authenticate
from atlas_api.source_routes import authorize, find_source

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Semantic search"])


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_CHARS)
    ]
    limit: int = Field(default=5, ge=1, le=20, strict=True)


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
        result = rank_passages(db, user.id, workspace_id, vector, body.limit)
    except DBAPIError as exc:
        raise HTTPException(503, "Search is temporarily unavailable. Try again shortly.") from exc
    return result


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
