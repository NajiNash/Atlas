"""Redis delivery. PostgreSQL owns retries and all visible state."""

from uuid import UUID

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from rq import Queue
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from atlas_api.config import Settings
from atlas_api.telemetry import count, emit

QUEUE_NAME = "atlas-ingestion"
DELIVERY_TTL = 90


def queue(settings: Settings, *, worker: bool = False, name: str = QUEUE_NAME) -> Queue:
    connection = Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=3,
        socket_timeout=420 if worker else 2,
        retry=Retry(NoBackoff(), 0),
    )
    return Queue(name, connection=connection, serializer=JSONSerializer)


def job_id(source_id: UUID, generation: int) -> str:
    return f"source-{source_id.hex}-{generation}"


def enqueue(delivery: Queue, settings: Settings, source_id: UUID, generation: int) -> bool:
    try:
        delivery.enqueue(
            "atlas_api.ingestion_jobs.run_job",
            str(source_id),
            generation,
            job_id=job_id(source_id, generation),
            unique=True,
            ttl=DELIVERY_TTL,
            job_timeout=settings.job_timeout_seconds,
            result_ttl=0,
            failure_ttl=DELIVERY_TTL,
        )
    except DuplicateJobError:
        count("atlas_job_events", job_kind="ingestion", outcome="duplicate_delivery")
    except RedisError:
        count("atlas_job_events", job_kind="ingestion", outcome="delivery_unavailable")
        emit("ingestion.delivery", operation_id=source_id, generation=generation,
             outcome="failure", category="redis_unavailable")
        return False
    return True


def cancel(delivery: Queue, source_id: UUID, generation: int) -> bool:
    try:
        job = Job.fetch(
            job_id(source_id, generation), connection=delivery.connection, serializer=JSONSerializer
        )
        if job.get_status() != JobStatus.STARTED:
            job.delete()
        return True
    except NoSuchJobError:
        return True
    except RedisError:
        return False
