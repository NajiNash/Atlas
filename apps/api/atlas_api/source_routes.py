"""Source library HTTP endpoints with the existing workspace access policy."""

import re
from collections.abc import AsyncIterator
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import anyio
from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import and_, func, or_, select, text
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from atlas_api.config import Settings
from atlas_api.embedding_models import SourceIndex
from atlas_api.indexing import PROFILE_ID
from atlas_api.ingestion_errors import IngestionError
from atlas_api.ingestion_queue import enqueue
from atlas_api.models import Workspace, now
from atlas_api.routes import Database, accessible, require_owner
from atlas_api.safe_fetch import parse_url
from atlas_api.security import authenticate
from atlas_api.source_contracts import (
    ChunkView,
    IndexView,
    Page,
    SourceInput,
    SourcePage,
    SourceView,
)
from atlas_api.source_models import Source, SourceChunk
from atlas_api.source_storage import MULTIPART_OVERHEAD, storage_lock, store_pdf
from atlas_api.source_text import clean_text
from atlas_api.telemetry import emit

router = APIRouter(prefix="/workspaces/{workspace_id}/sources", tags=["Sources"])
UPLOAD_PATH = re.compile(r"/workspaces/[0-9a-fA-F-]{36}/sources/upload")
Offset = Annotated[int, Query(ge=0, le=100_000)]
Limit = Annotated[int, Query(ge=1, le=50)]
ACTIVE_INDEX = and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID)


def source_view(source: Source, index: SourceIndex | None) -> SourceView:
    view = SourceView.model_validate(source)
    if source.status == "ready":
        view.indexing = IndexView.model_validate(index) if index else IndexView()
    return view


def authorize(
    db: Database,
    request: Request,
    workspace_id: UUID,
    *,
    write: bool = False,
    lock: bool = False,
) -> Workspace:
    user, _ = authenticate(db, request)
    workspace, _ = accessible(db, user, workspace_id)
    if lock:
        workspace = db.get(Workspace, workspace.id, with_for_update=True, populate_existing=True)
        if workspace is None:
            raise HTTPException(404, "Workspace not found.")
    if write:
        require_owner(workspace, user)
    return workspace


def find_source(db: Database, workspace_id: UUID, source_id: UUID, *, lock: bool = False) -> Source:
    query = select(Source).where(Source.id == source_id, Source.workspace_id == workspace_id)
    if lock:
        query = query.with_for_update()
    source = db.scalar(query)
    if source is None:
        raise HTTPException(404, "Source not found.")
    return source


def check_capacity(
    db: Database, workspace_id: UUID, settings: Settings, *, adding: bool = False
) -> None:
    total, pending = db.execute(
        select(
            func.count(),
            func.count().filter(Source.status.in_(["queued", "processing"])),
        ).where(Source.workspace_id == workspace_id)
    ).one()
    if adding and total >= settings.max_workspace_sources:
        raise HTTPException(409, "This workspace has reached its source limit.")
    if pending >= settings.max_pending_sources:
        raise HTTPException(409, "Wait for processing to finish before adding or retrying sources.")


def deliver(db: Database, request: Request, source: Source) -> SourceView:
    db.flush()
    view = SourceView.model_validate(source)
    generation = source.generation
    db.commit()
    emit("ingestion.accepted", operation_id=view.id, generation=generation)
    enqueue(request.app.state.source_queue, request.app.state.settings, view.id, generation)
    return view


class UploadParser(MultiPartParser):
    """Close staged files on interruption and require the final multipart boundary."""

    complete = False

    def on_end(self) -> None:
        self.complete = True

    async def parse(self) -> FormData:
        try:
            form = await super().parse()
            if not self.complete:
                raise MultiPartException("Incomplete multipart upload.")
            return form
        except BaseException:
            # Starlette only handles its own parser exceptions. Closing the
            # spools synchronously also works inside a cancelled upload task.
            for staged in self._files_to_close_on_error:
                staged.close()
            raise


async def read_upload(request: Request, maximum: int) -> FormData:
    limit = maximum + MULTIPART_OVERHEAD
    size = request.headers.get("content-length")
    if size and (not size.isascii() or not size.isdecimal() or len(size) > 12 or int(size) > limit):
        raise HTTPException(413, "The PDF exceeds the upload limit.")

    async def bounded_stream() -> AsyncIterator[bytes]:
        total = 0
        async for block in request.stream():
            total += len(block)
            if total > limit:
                raise HTTPException(413, "The PDF exceeds the upload limit.")
            yield block

    try:
        with anyio.fail_after(45):
            return await UploadParser(
                request.headers, bounded_stream(), max_files=1, max_fields=0
            ).parse()
    except MultiPartException as exc:
        raise HTTPException(400, "Upload a single PDF in the file field.") from exc
    except TimeoutError as exc:
        raise HTTPException(408, "The upload took too long.") from exc


@router.get("", response_model=SourcePage)
def list_sources(
    workspace_id: UUID,
    request: Request,
    db: Database,
    offset: Offset = 0,
    limit: Limit = 20,
) -> SourcePage:
    # The page and poll counters must observe the same indexing checkpoint.
    db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    authorize(db, request, workspace_id)
    rows = db.execute(
        select(Source, SourceIndex)
        .outerjoin(SourceIndex, ACTIVE_INDEX)
        .where(Source.workspace_id == workspace_id)
        .order_by(Source.created_at.desc(), Source.id.desc())
        .offset(offset)
        .limit(limit + 1)
    ).all()
    pending, indexing_pending = db.execute(
        select(
            func.count().filter(Source.status.in_(["queued", "processing"])),
            func.count().filter(
                Source.status == "ready",
                or_(
                    SourceIndex.status.is_(None),
                    SourceIndex.status.in_(["pending", "processing"]),
                ),
            ),
        )
        .select_from(Source)
        .outerjoin(SourceIndex, ACTIVE_INDEX)
        .where(Source.workspace_id == workspace_id)
    ).one()
    return SourcePage(
        items=[source_view(source, index) for source, index in rows[:limit]],
        next_offset=offset + limit if len(rows) > limit else None,
        pending=pending,
        indexing_pending=indexing_pending,
    )


@router.post(
    "/upload",
    response_model=SourceView,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                        },
                    },
                }
            },
        }
    },
)
async def upload(workspace_id: UUID, request: Request, db: Database) -> SourceView:
    def preauthorize() -> None:
        authorize(db, request, workspace_id, write=True)
        db.rollback()

    await run_in_threadpool(preauthorize)
    settings = request.app.state.settings
    slots = request.app.state.upload_slots
    try:
        slots.acquire_nowait()
    except anyio.WouldBlock as exc:
        raise HTTPException(429, "Uploads are busy. Try again shortly.") from exc
    try:
        form = await read_upload(request, settings.pdf_max_bytes)
        try:
            file = form.get("file")
            if not isinstance(file, UploadFile) or len(form) != 1:
                raise HTTPException(400, "Upload a single PDF in the file field.")
            return await run_in_threadpool(
                persist_upload, workspace_id, request, db, file, settings
            )
        finally:
            await form.close()
    finally:
        slots.release()


def persist_upload(
    workspace_id: UUID, request: Request, db: Database, file: UploadFile, settings: Settings
) -> SourceView:
    if file.size is not None and file.size > settings.pdf_max_bytes:
        raise HTTPException(413, "The PDF exceeds the upload limit.")
    authorize(db, request, workspace_id, write=True, lock=True)
    check_capacity(db, workspace_id, settings, adding=True)
    name = clean_text(re.split(r"[/\\]", file.filename or "")[-1]).replace("\n", " ")[:240]
    name = name or "Untitled PDF"
    key = uuid4()
    storage_lock(db, key)
    try:
        checksum = store_pdf(settings.source_storage, key, file.file, settings.pdf_max_bytes)
    except IngestionError as exc:
        status = 413 if exc.code == "upload_too_large" else 415
        raise HTTPException(status, exc.message) from exc
    source = Source(
        id=key,
        workspace_id=workspace_id,
        kind="pdf",
        title=name,
        original_filename=name,
        storage_key=key,
        checksum=checksum,
        content_type="application/pdf",
    )
    db.add(source)
    return deliver(db, request, source)


@router.post("/url", response_model=SourceView, status_code=202)
def add_url(workspace_id: UUID, body: SourceInput, request: Request, db: Database) -> SourceView:
    authorize(db, request, workspace_id, write=True, lock=True)
    settings = request.app.state.settings
    raw = body.url.strip()
    try:
        destination = parse_url(raw)
    except IngestionError as exc:
        raise HTTPException(422, exc.message) from exc
    check_capacity(db, workspace_id, settings, adding=True)
    source = Source(
        workspace_id=workspace_id,
        kind="url",
        title=urlsplit(destination.url).hostname[:240],
        original_url=raw,
    )
    db.add(source)
    return deliver(db, request, source)


@router.get("/{source_id}", response_model=SourceView)
def detail(workspace_id: UUID, source_id: UUID, request: Request, db: Database) -> SourceView:
    authorize(db, request, workspace_id)
    source = find_source(db, workspace_id, source_id)
    return source_view(source, db.get(SourceIndex, (source.id, PROFILE_ID)))


@router.get("/{source_id}/chunks", response_model=Page[ChunkView])
def chunks(
    workspace_id: UUID,
    source_id: UUID,
    request: Request,
    db: Database,
    offset: Offset = 0,
    limit: Limit = 10,
) -> Page[ChunkView]:
    authorize(db, request, workspace_id)
    source = find_source(db, workspace_id, source_id)
    if source.status != "ready":
        return Page[ChunkView](items=[], next_offset=None)
    rows = db.scalars(
        select(SourceChunk)
        .where(SourceChunk.source_id == source.id, SourceChunk.ordinal >= offset)
        .order_by(SourceChunk.ordinal)
        .limit(limit + 1)
    ).all()
    return Page[ChunkView](
        items=[ChunkView.model_validate(row) for row in rows[:limit]],
        next_offset=rows[limit].ordinal if len(rows) > limit else None,
    )


@router.post("/{source_id}/retry", response_model=SourceView, status_code=202)
def retry(workspace_id: UUID, source_id: UUID, request: Request, db: Database) -> SourceView:
    authorize(db, request, workspace_id, write=True, lock=True)
    source = find_source(db, workspace_id, source_id, lock=True)
    settings = request.app.state.settings
    if source.status != "failed" or source.attempts >= settings.max_source_attempts:
        raise HTTPException(409, "This source cannot be retried.")
    check_capacity(db, workspace_id, settings)
    source.status = "queued"
    source.generation += 1
    source.available_at = now()
    source.lease_until = source.processing_at = source.completed_at = None
    source.error_code = source.error_message = None
    return deliver(db, request, source)


@router.delete("/{source_id}", status_code=204)
def remove(workspace_id: UUID, source_id: UUID, request: Request, db: Database) -> None:
    authorize(db, request, workspace_id, write=True)
    source = find_source(db, workspace_id, source_id, lock=True)
    db.delete(source)
    db.commit()
