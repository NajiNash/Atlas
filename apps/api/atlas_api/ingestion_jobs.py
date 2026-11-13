"""Lease claims, bounded extraction and atomic fenced publication."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, func, insert, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from atlas_api.config import Settings, get_settings
from atlas_api.database import make_engine
from atlas_api.ingestion_errors import IngestionError
from atlas_api.models import now
from atlas_api.safe_fetch import fetch_html
from atlas_api.source_extract import Extracted, extract_html, extract_pdf
from atlas_api.source_models import Source, SourceChunk
from atlas_api.source_storage import original_path
from atlas_api.source_text import Chunk, chunk_text
from atlas_api.telemetry import count, duration, emit, operation, start_export, stop_export

CLAIM_LOCK = 0x41544C4153


@dataclass(frozen=True)
class Claim:
    source_id: UUID
    generation: int
    kind: str
    storage_key: UUID | None
    original_url: str | None
    attempt: int
    queue_seconds: float | None


def claim(engine: Engine, settings: Settings, source_id: UUID, generation: int) -> Claim | None:
    with Session(engine) as db, db.begin():
        db.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK)))
        source = db.get(Source, source_id, with_for_update=True)
        timestamp = now()
        if (
            not source
            or source.generation != generation
            or source.status != "queued"
            or source.available_at > timestamp
        ):
            return None
        if source.attempts >= settings.max_source_attempts:
            fail(
                source, settings, IngestionError("attempt_limit", "Processing attempts exhausted.")
            )
            return None
        active = db.scalar(
            select(func.count())
            .select_from(Source)
            .where(Source.status == "processing", Source.lease_until > timestamp)
        )
        if active >= settings.max_processing_jobs:
            return None
        source.status = "processing"
        source.attempts += 1
        source.processing_at = timestamp
        source.lease_until = timestamp + timedelta(seconds=settings.job_timeout_seconds + 15)
        return Claim(
            source.id, generation, source.kind, source.storage_key, source.original_url,
            source.attempts, (timestamp - source.available_at).total_seconds(),
        )


def current_claim(db: Session, job: Claim) -> Source | None:
    source = db.get(Source, job.source_id, with_for_update=True)
    if (
        source
        and source.generation == job.generation
        and source.status == "processing"
        and source.lease_until
        and source.lease_until > now()
    ):
        return source
    return None


def fail(source: Source, settings: Settings, error: IngestionError) -> None:
    source.lease_until = None
    if error.transient and source.attempts < settings.max_source_attempts:
        source.status = "queued"
        source.generation += 1
        source.available_at = now() + timedelta(seconds=min(120, 5 * 2**source.attempts))
    else:
        source.status = "failed"
        source.completed_at = now()
        source.error_code = error.code
        source.error_message = error.message


def publish(engine: Engine, job: Claim, result: Extracted, chunks: list[Chunk]) -> bool:
    with Session(engine) as db, db.begin():
        source = current_claim(db, job)
        if source is None:
            return False
        db.execute(delete(SourceChunk).where(SourceChunk.source_id == source.id))
        db.execute(
            insert(SourceChunk),
            [
                {
                    "source_id": source.id,
                    "ordinal": item.ordinal,
                    "text": item.text,
                    "start_offset": item.start_offset,
                    "end_offset": item.end_offset,
                    "page_number": item.page_number,
                }
                for item in chunks
            ],
        )
        source.title = result.title or source.title
        source.content_type = result.content_type
        source.final_url = result.final_url
        source.checksum = result.checksum or source.checksum
        source.page_count = result.page_count
        source.character_count = sum(len(segment.text) for segment in result.segments)
        source.chunk_count = len(chunks)
        source.status = "ready"
        source.lease_until = None
        source.completed_at = now()
        source.error_code = None
        source.error_message = None
        return True


def process(engine: Engine, settings: Settings, source_id: UUID, generation: int) -> None:
    job = claim(engine, settings, source_id, generation)
    if job is None:
        count("atlas_job_events", job_kind="ingestion", outcome="unclaimed")
        return
    with operation("ingestion_execute", operation_id=source_id, generation=generation) as work:
        if job.queue_seconds is not None:
            duration("atlas_queue_wait", job.queue_seconds, job_kind="ingestion")
        emit("ingestion.claimed", operation_id=source_id, generation=generation,
             attempt=job.attempt)
        try:
            if job.kind == "pdf" and job.storage_key:
                result = extract_pdf(
                    original_path(settings.source_storage, job.storage_key), settings,
                )
            elif job.original_url:
                body, final_url, media = fetch_html(job.original_url, settings)
                result = extract_html(body, final_url, media, settings)
            else:
                raise IngestionError("source_invalid", "The source could not be processed.")
            chunks = chunk_text(result.segments, settings.chunk_chars, settings.chunk_overlap)
            if not publish(engine, job, result, chunks):
                work.outcome = "superseded"
        except IngestionError as error:
            work.outcome = "failure"
            with Session(engine) as db, db.begin():
                if source := current_claim(db, job):
                    fail(source, settings, error)
                    work.outcome = "retry" if source.status == "queued" else "failure"
                else:
                    work.outcome = "superseded"


def run_job(source_id: str, generation: int) -> None:
    start_export(forked_job=True)
    settings = get_settings()
    engine = make_engine(settings)
    try:
        process(engine, settings, UUID(source_id), generation)
    except Exception:
        # A crashed transaction is rolled back. Recovery reclaims the expired lease.
        # Database driver errors may include extracted content, so omit the exception.
        emit("ingestion.interrupted", operation_id=UUID(source_id), generation=generation,
             outcome="failure")
    finally:
        engine.dispose()
        stop_export()
