"""Periodic repair of stale leases, missing deliveries, and deleted originals."""

import logging
import re
import signal
from threading import Event
from time import monotonic, time
from uuid import UUID

from rq import Queue
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from atlas_api.config import Settings, get_settings
from atlas_api.database import make_engine
from atlas_api.indexing import QUEUE_NAME as INDEX_QUEUE
from atlas_api.indexing import reconcile as reconcile_index
from atlas_api.ingestion_errors import IngestionError
from atlas_api.ingestion_jobs import fail
from atlas_api.ingestion_queue import cancel, enqueue, queue
from atlas_api.models import now
from atlas_api.source_models import Source, SourceCleanup
from atlas_api.source_storage import delete_files, storage_lock
from atlas_api.telemetry import configure_logs, count, emit, start_export, stop_export

logger = logging.getLogger("atlas.ingestion")
MANAGED_FILE = re.compile(r"([0-9a-f]{32})\.(?:pdf|part)")


def reconcile(engine: Engine, settings: Settings, delivery: Queue) -> None:
    timestamp = now()
    with Session(engine) as db, db.begin():
        expired = db.scalars(
            select(Source)
            .where(Source.status == "processing", Source.lease_until <= timestamp)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
        for source in expired:
            generation = source.generation
            fail(
                source,
                settings,
                IngestionError(
                    "worker_interrupted",
                    "Processing was interrupted and its retry budget was exhausted.",
                    transient=True,
                ),
            )
            outcome = "retry" if source.status == "queued" else "failure"
            count("atlas_job_events", job_kind="ingestion", outcome=f"recovered_{outcome}")
            emit("ingestion.recovered", operation_id=source.id, generation=generation,
                 outcome=outcome)

    with Session(engine) as db, db.begin():
        receipts = db.scalars(
            select(SourceCleanup)
            .order_by(SourceCleanup.source_id)
            .limit(100)
            .with_for_update(skip_locked=True)
        ).all()
        redis_available = True
        for receipt in receipts:
            try:
                if receipt.storage_key:
                    storage_lock(db, receipt.storage_key)
                    delete_files(settings.source_storage, receipt.storage_key)
                if redis_available:
                    redis_available = cancel(delivery, receipt.source_id, receipt.generation)
                    if redis_available:
                        db.delete(receipt)
            except OSError:
                logger.warning("source_cleanup_pending source=%s", receipt.source_id)

    with Session(engine) as db:
        # Cycle through all due deliveries rather than starving later workspaces.
        due = db.execute(
            select(Source.id, Source.generation)
            .where(Source.status == "queued", Source.available_at <= timestamp)
            .order_by(Source.available_at, Source.id)
        ).all()
    for source_id, generation in due:
        if not enqueue(delivery, settings, source_id, generation):
            break


def sweep_orphans(engine: Engine, settings: Settings) -> None:
    root = settings.source_storage
    if not root.exists():
        return
    cutoff = time() - settings.orphan_retention_seconds
    for path in root.iterdir():
        match = MANAGED_FILE.fullmatch(path.name)
        if not match:
            continue
        try:
            if path.stat().st_mtime > cutoff:
                continue
            key = UUID(hex=match[1])
            with Session(engine) as db, db.begin():
                if not storage_lock(db, key, wait=False):
                    continue
                owned = db.scalar(select(Source.id).where(Source.storage_key == key))
                if owned is None:
                    delete_files(root, key)
        except OSError:
            logger.warning("source_orphan_cleanup_pending")


def main() -> None:
    configure_logs("atlas-recovery")
    start_export()
    settings = get_settings()
    engine = make_engine(settings)
    delivery = queue(settings)
    indexing = queue(settings, name=INDEX_QUEUE) if settings.embedding_url else None
    stop = Event()

    def shutdown(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    last_sweep = float("-inf")
    try:
        while not stop.is_set():
            try:
                reconcile(engine, settings, delivery)
                if monotonic() - last_sweep >= 60:
                    sweep_orphans(engine, settings)
                    last_sweep = monotonic()
            except Exception:
                logger.error("source_reconciliation_interrupted")
            if indexing is not None:
                try:
                    reconcile_index(engine, indexing)
                except Exception:
                    logger.error("index_reconciliation_interrupted")
            stop.wait(settings.recovery_interval_seconds)
    finally:
        delivery.connection.close()
        if indexing is not None:
            indexing.connection.close()
        engine.dispose()
        stop_export()


if __name__ == "__main__":
    main()
