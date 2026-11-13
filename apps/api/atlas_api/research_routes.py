"""Private research run creation, history, detail, and cancellation."""

from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import and_, func, select

from atlas_api.chat_contracts import CitationView
from atlas_api.chat_store import CLAIM_LOCK
from atlas_api.embedding_models import SourceIndex
from atlas_api.indexing import PROFILE_ID
from atlas_api.models import now
from atlas_api.rag_context import passage
from atlas_api.research_contracts import RunInput, RunSummary, RunView
from atlas_api.research_models import ACTIVE_STATUSES, ResearchEvidence, ResearchRun
from atlas_api.research_store import emit_terminal, terminal_outcome, transition
from atlas_api.routes import Database, accessible
from atlas_api.security import authenticate
from atlas_api.source_models import Source, SourceChunk
from atlas_api.telemetry import emit

router = APIRouter(prefix="/workspaces/{workspace_id}/research-runs", tags=["Research runs"])


def private_runs(db: Database, request: Request, workspace_id: UUID):
    user, _ = authenticate(db, request)
    accessible(db, user, workspace_id)
    return user.id, select(ResearchRun).where(
        ResearchRun.workspace_id == workspace_id, ResearchRun.user_id == user.id,
    )


def summary(run: ResearchRun) -> RunSummary:
    result = RunSummary.model_validate(run, from_attributes=True)
    if run.status in ACTIVE_STATUSES and run.deadline <= now():
        return result.model_copy(update={
            "status": "failed", "finished_at": run.deadline,
            "outcome": "queue_expired" if run.status == "queued" else "interrupted",
        })
    return result


def find_run(db: Database, request: Request, workspace_id: UUID, run_id: UUID, *,
             write: bool = False) -> ResearchRun:
    _, query = private_runs(db, request, workspace_id)
    run = db.scalar(query.where(ResearchRun.id == run_id).with_for_update(read=not write))
    if run is None:
        raise HTTPException(404, "Research run not found.")
    return run


@router.post("", response_model=RunSummary, status_code=202)
def start_run(workspace_id: UUID, body: RunInput, request: Request, db: Database) -> RunSummary:
    user_id, query = private_runs(db, request, workspace_id)
    settings = request.app.state.settings
    db.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK)))
    existing = db.scalar(query.where(ResearchRun.request_id == body.request_id))
    source_ids = sorted(str(source_id) for source_id in body.source_ids)
    if existing:
        if existing.question != body.question or existing.source_ids != source_ids:
            raise HTTPException(409, "This request ID belongs to a different research run.")
        return summary(existing)
    if settings.llm_provider != "ollama" or not settings.embedding_url:
        raise HTTPException(503, "Research runs require local Qwen and indexed sources.")
    timestamp = now()
    queued = db.scalar(select(func.count()).select_from(ResearchRun).where(
        ResearchRun.status.in_(ACTIVE_STATUSES), ResearchRun.deadline > timestamp,
    ))
    own_run = db.scalar(query.where(
        ResearchRun.status.in_(ACTIVE_STATUSES), ResearchRun.deadline > timestamp,
    ).limit(1))
    if queued >= settings.research_queue_limit or own_run:
        raise HTTPException(429, "Research is busy. Try again shortly.")
    eligible = select(Source.id).join(SourceIndex, and_(
        SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID,
    )).where(Source.workspace_id == workspace_id, Source.status == "ready",
             SourceIndex.status == "indexed")
    if source_ids:
        eligible = eligible.where(Source.id.in_(body.source_ids))
    indexed = set(db.scalars(eligible))
    if not indexed or (source_ids and indexed != set(body.source_ids)):
        raise HTTPException(409, "Choose indexed sources from this workspace.")
    run = ResearchRun(
        workspace_id=workspace_id, user_id=user_id, request_id=body.request_id,
        question=body.question, source_ids=source_ids, stages=[],
        deadline=timestamp + timedelta(seconds=settings.research_deadline_seconds),
    )
    transition(run, "queued")
    db.add(run)
    db.flush()
    response = summary(run)
    db.commit()
    emit("research.accepted", operation_id=run.id)
    return response


@router.get("", response_model=list[RunSummary])
def list_runs(workspace_id: UUID, request: Request, db: Database) -> list[RunSummary]:
    _, query = private_runs(db, request, workspace_id)
    return [summary(run) for run in db.scalars(
        query.order_by(ResearchRun.created_at.desc(), ResearchRun.id.desc()).limit(50),
    )]


@router.get("/{run_id}", response_model=RunView)
def read_run(workspace_id: UUID, run_id: UUID, request: Request, db: Database) -> RunView:
    run = find_run(db, request, workspace_id, run_id)
    rows = db.execute(select(Source, SourceChunk).join(SourceChunk).join(
        ResearchEvidence, ResearchEvidence.chunk_id == SourceChunk.id,
    ).where(ResearchEvidence.run_id == run.id, Source.workspace_id == workspace_id,
            Source.status == "ready")).all()
    passages = {str(chunk.id): passage(source, chunk) for source, chunk in rows}
    current = summary(run)
    if any(chunk_id not in passages for step in run.steps for chunk_id in step["chunks"]):
        return RunView(
            **current.model_copy(update={"status": "failed", "outcome": "evidence_removed"})
            .model_dump(), source_ids=run.source_ids, plan=run.plan, steps=[],
            stages=run.stages, report=None, citations=[],
        )
    steps = [
        {**step, "passages": [passages[chunk_id] for chunk_id in step["chunks"]
                              if chunk_id in passages]}
        for step in run.steps
    ]
    report = run.report
    citations = []
    if report:
        for label, reference in report["citations"].items():
            chunk_id = reference["chunk_id"]
            if chunk_id not in passages:
                report = None
                citations = []
                break
            excerpt = passages[chunk_id]
            citations.append(CitationView(**excerpt.model_copy(update={
                "text": excerpt.text[:reference["excerpt_chars"]],
            }).model_dump(), label=label))
    return RunView(
        **current.model_dump(), source_ids=run.source_ids, plan=run.plan,
        steps=steps, stages=run.stages, report=report["draft"] if report else None,
        citations=citations,
    )


@router.post("/{run_id}/cancel", response_model=RunSummary)
def cancel_run(workspace_id: UUID, run_id: UUID, request: Request, db: Database) -> RunSummary:
    run = find_run(db, request, workspace_id, run_id, write=True)
    transitioned = run.status in ACTIVE_STATUSES
    if transitioned:
        current = summary(run)
        if current.status == "failed":
            transition(run, "failed", current.outcome)
        else:
            transition(run, "cancelled", "cancelled")
    response = summary(run)
    db.commit()
    if transitioned:
        emit_terminal(run_id, terminal_outcome(response.status, response.outcome))
    return response
