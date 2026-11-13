"""PostgreSQL checkpoints and fenced, bounded RQ indexing deliveries."""

from dataclasses import asdict, dataclass
from datetime import timedelta
from uuid import UUID

from redis.exceptions import RedisError
from rq import Queue
from rq.exceptions import DuplicateJobError
from sqlalchemy import delete, exists, insert, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from atlas_api.config import get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_models import ChunkEmbedding, EmbeddingProfile, SourceIndex
from atlas_api.embedding_profile import ACTIVE_PROFILE, BATCH_SIZE, JOB_SECONDS, MAX_ATTEMPTS
from atlas_api.embedding_provider import (
    EmbeddingProvider,
    HttpEmbeddingProvider,
    InferenceUnavailable,
)
from atlas_api.ingestion_queue import DELIVERY_TTL, queue
from atlas_api.models import now
from atlas_api.source_models import Source, SourceChunk
from atlas_api.telemetry import (
    Operation,
    count,
    duration,
    emit,
    operation,
    start_export,
    stop_export,
)

QUEUE_NAME = "atlas-indexing"
PROFILE_ID = ACTIVE_PROFILE.fingerprint
RECONCILE_BATCH = 32


@dataclass(frozen=True)
class Claim:
    source_id: UUID
    generation: int
    offset: int
    attempt: int
    queue_seconds: float
    chunks: list[tuple[UUID, str]]


def register_profile(db: Session) -> None:
    db.execute(
        pg_insert(EmbeddingProfile)
        .values(fingerprint=PROFILE_ID, **asdict(ACTIVE_PROFILE))
        .on_conflict_do_nothing()
    )


def enqueue(delivery: Queue, source_id: UUID, generation: int) -> bool:
    try:
        delivery.enqueue(
            "atlas_api.indexing.run_job",
            str(source_id),
            PROFILE_ID,
            generation,
            job_id=f"index-{source_id.hex}-{PROFILE_ID}-{generation}",
            unique=True,
            ttl=DELIVERY_TTL,
            job_timeout=JOB_SECONDS,
            result_ttl=0,
            failure_ttl=DELIVERY_TTL,
        )
    except DuplicateJobError:
        count("atlas_job_events", job_kind="indexing", outcome="duplicate_delivery")
    except RedisError:
        count("atlas_job_events", job_kind="indexing", outcome="delivery_unavailable")
        emit("indexing.delivery", operation_id=source_id, generation=generation,
             outcome="failure", category="redis_unavailable")
        return False
    return True


def fail(index: SourceIndex, code: str) -> None:
    index.lease_until = None
    index.error_code = code
    index.generation += 1
    if index.attempts >= MAX_ATTEMPTS:
        index.status = "failed"
        index.completed_at = now()
    else:
        index.status = "pending"
        index.available_at = now() + timedelta(seconds=min(120, 5 * 2**index.attempts))


def reconcile(engine: Engine, delivery: Queue) -> None:
    timestamp = now()
    with Session(engine) as db, db.begin():
        register_profile(db)
        missing = (
            select(Source.id, literal(PROFILE_ID))
            .where(
                Source.status == "ready",
                ~exists().where(
                    SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID
                ),
            )
            .order_by(Source.id)
            .limit(RECONCILE_BATCH)
        )
        db.execute(
            pg_insert(SourceIndex)
            .from_select(["source_id", "profile_id"], missing)
            .on_conflict_do_nothing()
        )
        expired = db.scalars(
            select(SourceIndex)
            .where(
                SourceIndex.profile_id == PROFILE_ID,
                SourceIndex.status == "processing",
                SourceIndex.lease_until <= timestamp,
            )
            .limit(RECONCILE_BATCH)
            .with_for_update(skip_locked=True)
        )
        for index in expired:
            generation = index.generation
            fail(index, "worker_interrupted")
            outcome = "retry" if index.status == "pending" else "failure"
            count("atlas_job_events", job_kind="indexing", outcome=f"recovered_{outcome}")
            emit("indexing.recovered", operation_id=index.source_id, generation=generation,
                 outcome=outcome)

    with Session(engine) as db:
        due = db.execute(
            select(SourceIndex.source_id, SourceIndex.generation)
            .where(
                SourceIndex.profile_id == PROFILE_ID,
                SourceIndex.status == "pending",
                SourceIndex.available_at <= now(),
            )
            .order_by(SourceIndex.available_at, SourceIndex.source_id)
            .limit(RECONCILE_BATCH)
        ).all()
    for source_id, generation in due:
        if not enqueue(delivery, source_id, generation):
            break


def claim(engine: Engine, source_id: UUID, generation: int) -> Claim | None:
    with Session(engine) as db, db.begin():
        source = db.get(Source, source_id, with_for_update=True)
        if not source or source.status != "ready":
            return None
        index = db.get(SourceIndex, (source_id, PROFILE_ID), with_for_update=True)
        timestamp = now()
        if (
            not index
            or index.status != "pending"
            or index.generation != generation
            or index.available_at > timestamp
        ):
            return None
        index.status = "processing"
        index.attempts += 1
        index.processing_at = timestamp
        index.lease_until = timestamp + timedelta(seconds=JOB_SECONDS + 15)
        chunks = (
            db.execute(
                select(SourceChunk.id, SourceChunk.text)
                .where(
                    SourceChunk.source_id == source_id, SourceChunk.ordinal >= index.indexed_chunks
                )
                .order_by(SourceChunk.ordinal)
                .limit(BATCH_SIZE)
            )
            .tuples()
            .all()
        )
        return Claim(
            source_id, generation, index.indexed_chunks, index.attempts,
            (timestamp - index.available_at).total_seconds(), list(chunks),
        )


def finish(engine: Engine, job: Claim, vectors: list[list[float]] | None,
           *, measurement: Operation | None = None) -> int | None:
    if measurement is not None:
        measurement.outcome = "superseded"
    with Session(engine) as db, db.begin():
        source = db.get(Source, job.source_id, with_for_update=True)
        if not source or source.status != "ready":
            return None
        index = db.get(SourceIndex, (job.source_id, PROFILE_ID), with_for_update=True)
        timestamp = now()
        if (
            not index
            or index.status != "processing"
            or index.generation != job.generation
            or index.indexed_chunks != job.offset
            or not index.lease_until
            or index.lease_until <= timestamp
        ):
            return None
        if vectors is None:
            fail(index, "inference_unavailable")
            if measurement is not None:
                measurement.outcome = "retry" if index.status == "pending" else "failure"
            return None
        if not job.chunks and index.indexed_chunks != source.chunk_count:
            fail(index, "index_data_unavailable")
            if measurement is not None:
                measurement.outcome = "retry" if index.status == "pending" else "failure"
            return None
        if job.chunks:
            db.execute(
                insert(ChunkEmbedding),
                [
                    {"chunk_id": chunk_id, "profile_id": PROFILE_ID, "vector": vector}
                    for (chunk_id, _), vector in zip(job.chunks, vectors, strict=True)
                ],
            )
        if measurement is not None:
            measurement.outcome = "success"
        index.indexed_chunks += len(job.chunks)
        index.lease_until = None
        index.attempts = 0
        index.error_code = None
        if index.indexed_chunks == source.chunk_count:
            index.status = "indexed"
            index.completed_at = timestamp
            return None
        index.status = "pending"
        index.available_at = timestamp
        index.generation += 1
        return index.generation


def process(
    engine: Engine, provider: EmbeddingProvider, source_id: UUID, generation: int
) -> int | None:
    job = claim(engine, source_id, generation)
    if not job:
        count("atlas_job_events", job_kind="indexing", outcome="unclaimed")
        return None
    with operation("indexing_execute", operation_id=source_id, generation=generation) as work:
        duration("atlas_queue_wait", job.queue_seconds, job_kind="indexing")
        emit("indexing.claimed", operation_id=source_id, generation=generation, attempt=job.attempt)
        try:
            if provider.profile.fingerprint != PROFILE_ID:
                raise InferenceUnavailable
            texts = [chunk_text for _, chunk_text in job.chunks]
            if texts:
                with operation("document_embedding"):
                    vectors = provider.encode_documents(texts)
            else:
                vectors = []
        except InferenceUnavailable:
            vectors = None
        return finish(engine, job, vectors, measurement=work)


def reset_index(db: Session, source: Source) -> SourceIndex:
    """Caller holds the source lock, the same lock order as publication."""
    register_profile(db)
    index = db.get(SourceIndex, (source.id, PROFILE_ID), with_for_update=True)
    if index is None:
        index = SourceIndex(source_id=source.id, profile_id=PROFILE_ID)
        db.add(index)
    else:
        db.execute(
            delete(ChunkEmbedding).where(
                ChunkEmbedding.profile_id == PROFILE_ID,
                ChunkEmbedding.chunk_id.in_(
                    select(SourceChunk.id).where(SourceChunk.source_id == source.id)
                ),
            )
        )
        index.generation += 1
        index.indexed_chunks = index.attempts = 0
        index.status = "pending"
        index.available_at = now()
        index.lease_until = index.processing_at = index.completed_at = index.error_code = None
    db.flush()
    return index


def run_job(source_id: str, profile_id: str, generation: int) -> None:
    if profile_id != PROFILE_ID:
        return
    start_export(forked_job=True)
    settings = get_settings()
    engine = make_engine(settings)
    try:
        next_generation = process(
            engine, HttpEmbeddingProvider(settings.embedding_url), UUID(source_id), generation
        )
        if next_generation is not None:
            delivery = queue(settings, name=QUEUE_NAME)
            try:
                enqueue(delivery, UUID(source_id), next_generation)
            finally:
                delivery.connection.close()
    except Exception:
        emit("indexing.interrupted", operation_id=UUID(source_id), generation=generation,
             outcome="failure")
    finally:
        engine.dispose()
        stop_export()
