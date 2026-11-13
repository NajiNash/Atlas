"""Short transactions for admission, durable progress, and fenced publication."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from atlas_api.chat_models import ChatTurn
from atlas_api.chat_service import lock_dependencies
from atlas_api.chat_store import CLAIM_LOCK, research_is_active
from atlas_api.hybrid_retrieval import live_passages
from atlas_api.llm_provider import GenerationError
from atlas_api.models import Membership, now
from atlas_api.research_models import (
    ACTIVE_STAGES,
    ACTIVE_STATUSES,
    ResearchEvidence,
    ResearchLease,
    ResearchRun,
)
from atlas_api.retrieval import Passage
from atlas_api.source_models import SourceChunk
from atlas_api.telemetry import count, duration, emit


def transition(run: ResearchRun, status: str, outcome: str | None = None) -> None:
    timestamp = now()
    previous = run.status
    run.status = status
    run.outcome = outcome
    run.stages = [*run.stages, {"status": status, "at": timestamp.isoformat()}]
    if status not in ACTIVE_STATUSES:
        run.finished_at = timestamp
    if previous == "queued" and status == "planning":
        wait = (timestamp - run.created_at).total_seconds()
        duration("atlas_queue_wait", wait, job_kind="research")
        emit("research.claimed", operation_id=run.id)


def terminal_outcome(status: str, outcome: str | None) -> str:
    if outcome in {"queue_expired", "interrupted", "deadline"}:
        return "expired" if outcome != "interrupted" else "interrupted"
    return status


def emit_terminal(run_id: UUID, outcome: str) -> None:
    """Record a terminal transition after its transaction has committed."""
    count("atlas_research_runs", outcome=outcome)
    emit("research.terminal", operation_id=run_id, outcome=outcome)


def claim_next(engine: Engine, model_identity: dict) -> UUID | None:
    terminals = []
    with Session(engine) as db, db.begin():
        db.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK)))
        timestamp = now()
        expired = db.scalars(select(ResearchRun).where(
            ResearchRun.status.in_(ACTIVE_STATUSES), ResearchRun.deadline <= timestamp,
        ).with_for_update(skip_locked=True))
        for run in expired:
            transition(run, "failed", "queue_expired" if run.status == "queued" else "interrupted")
            terminals.append((run.id, terminal_outcome(run.status, run.outcome)))
        db.execute(delete(ResearchLease).where(ResearchLease.expires_at <= timestamp))
        run_id = _claim_queued(db, timestamp, model_identity)
    for expired_id, outcome in terminals:
        emit_terminal(expired_id, outcome)
    return run_id


def _claim_queued(db: Session, timestamp: datetime, model_identity: dict) -> UUID | None:
    if db.scalar(select(ChatTurn.id).where(
        ChatTurn.status == "generating", ChatTurn.lease_until > timestamp,
    ).limit(1)) or research_is_active(db):
        return None
    run = db.scalar(select(ResearchRun).where(
        ResearchRun.status == "queued", ResearchRun.deadline > timestamp,
    ).order_by(ResearchRun.created_at, ResearchRun.id).limit(1)
        .with_for_update(skip_locked=True))
    if run is None:
        return None
    # Cancellation fences publication immediately, but the slot lasts until I/O stops.
    db.add(ResearchLease(run_id=run.id, expires_at=run.deadline + timedelta(seconds=15)))
    run.model_identity = model_identity
    transition(run, "planning")
    return run.id


def check_active(db: Session, run_id: UUID, *, lock: bool = False) -> ResearchRun:
    query = select(ResearchRun).where(ResearchRun.id == run_id)
    if lock:
        query = query.with_for_update()
    run = db.scalar(query)
    if run is None or run.status not in ACTIVE_STAGES:
        raise GenerationError("stopped")
    if run.deadline <= now():
        raise GenerationError("deadline")
    membership = select(Membership.user_id).where(
        Membership.workspace_id == run.workspace_id, Membership.user_id == run.user_id,
    )
    if lock:
        membership = membership.with_for_update(read=True, key_share=True)
    if db.scalar(membership) is None:
        raise GenerationError("access_revoked")
    return run


def lock_evidence(db: Session, workspace_id: UUID, items: list[Passage]) -> None:
    expected = {item.chunk_id: item.text for item in items}
    lock_dependencies(db, workspace_id, set(expected))
    if expected:
        live = dict(db.execute(select(SourceChunk.id, SourceChunk.text).where(
            SourceChunk.id.in_(expected),
        ).order_by(SourceChunk.id).with_for_update(read=True)).all())
        if live != expected:
            raise GenerationError("evidence_removed")


def record_search(
    engine: Engine, run_id: UUID, workspace_id: UUID, step: dict, items: list[Passage],
) -> None:
    with Session(engine) as db, db.begin():
        lock_evidence(db, workspace_id, items)
        run = check_active(db, run_id, lock=True)
        known = set(db.scalars(select(ResearchEvidence.chunk_id).where(
            ResearchEvidence.run_id == run.id,
        )))
        for item in items:
            if item.chunk_id not in known:
                db.add(ResearchEvidence(run_id=run.id, chunk_id=item.chunk_id))
                known.add(item.chunk_id)
        run.steps = [*run.steps, {**step, "chunks": [str(item.chunk_id) for item in items]}]


def finish(
    engine: Engine, run_id: UUID, workspace_id: UUID, observed: list[Passage],
    report: dict, *, insufficient: bool,
) -> None:
    with Session(engine) as db, db.begin():
        lock_evidence(db, workspace_id, observed)
        run = check_active(db, run_id, lock=True)
        scope = [UUID(value) for value in run.source_ids]
        if len(live_passages(db, run.user_id, workspace_id, observed, scope)) != len(observed):
            raise GenerationError("evidence_removed")
        run.report = report
        transition(run, "insufficient_evidence" if insufficient else "completed",
                   "insufficient_evidence" if insufficient else "grounded")
        outcome = terminal_outcome(run.status, run.outcome)
    emit_terminal(run_id, outcome)


def release(engine: Engine, run_id: UUID, error: str | None) -> str:
    transitioned = False
    with Session(engine) as db, db.begin():
        run = db.get(ResearchRun, run_id, with_for_update=True)
        if run is not None and run.status in ACTIVE_STAGES:
            transition(run, "failed", error or "interrupted")
            transitioned = True
        db.execute(delete(ResearchLease).where(ResearchLease.run_id == run_id))
        outcome = terminal_outcome(run.status, run.outcome) if run else "removed"
    if transitioned:
        emit_terminal(run_id, outcome)
    return outcome
