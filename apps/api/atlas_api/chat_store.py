"""Authorization, idempotent generation claims, and live citation reconstruction."""

from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from atlas_api.chat_contracts import ChatInput, CitationView, TurnView
from atlas_api.chat_models import ChatCitation, ChatTurn, Conversation
from atlas_api.models import Membership, now
from atlas_api.rag_context import PROMPT_VERSION, passage
from atlas_api.research_models import ResearchLease
from atlas_api.routes import accessible
from atlas_api.security import authenticate, throttle
from atlas_api.source_models import Source, SourceChunk

CLAIM_LOCK = 0x41544C41534348


def research_is_active(db: Session) -> bool:
    return db.scalar(select(ResearchLease.run_id).where(
        ResearchLease.expires_at > now(),
    ).limit(1)) is not None


def owned(
    db: Session,
    request: Request,
    workspace_id: UUID,
    conversation_id: UUID,
    *,
    lock: bool = False,
) -> Conversation:
    user, _ = authenticate(db, request, lock=lock)
    accessible(db, user, workspace_id)
    if lock and db.scalar(
        select(Membership.user_id).where(
            Membership.workspace_id == workspace_id, Membership.user_id == user.id,
        ).with_for_update(read=True)
    ) is None:
        raise HTTPException(404, "Workspace not found.")
    statement = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.workspace_id == workspace_id,
        Conversation.user_id == user.id,
    )
    if lock:
        statement = statement.with_for_update()
    conversation = db.scalar(statement)
    if conversation is None:
        raise HTTPException(404, "Conversation not found.")
    return conversation


def citations(db: Session, turn: ChatTurn, workspace_id: UUID, user_id: UUID) -> list[CitationView]:
    rows = db.execute(
        select(ChatCitation, Source, SourceChunk)
        .join(SourceChunk, SourceChunk.id == ChatCitation.chunk_id)
        .join(Source, Source.id == SourceChunk.source_id)
        .join(Membership, Membership.workspace_id == Source.workspace_id)
        .where(
            ChatCitation.turn_id == turn.id,
            Source.workspace_id == workspace_id,
            Membership.user_id == user_id,
            Source.status == "ready",
        )
        .order_by(ChatCitation.label)
    )
    return [
        CitationView(
            **passage(source, chunk)
            .model_copy(update={"text": chunk.text[: reference.excerpt_chars]})
            .model_dump(),
            label=reference.label,
        )
        for reference, source, chunk in rows
    ]


def turn_view(db: Session, turn: ChatTurn, conversation: Conversation) -> TurnView:
    references = citations(db, turn, conversation.workspace_id, conversation.user_id)
    status, answer, outcome = turn.status, turn.answer, turn.outcome
    if status == "generating" and turn.lease_until <= now():
        status, answer, outcome = "failed", None, "stream_interrupted"
    if status == "complete" and len(references) != turn.citation_count:
        status, answer, outcome, references = "evidence_removed", None, "evidence_removed", []
    if status != "complete":
        answer, references = None, []
    return TurnView(
        id=turn.id,
        request_id=turn.request_id,
        question=turn.question,
        answer=answer,
        status=status,
        outcome=outcome,
        model=turn.model,
        provider=turn.provider,
        citations=references,
        created_at=turn.created_at,
    )


def claim(db: Session, request: Request, workspace_id: UUID, body: ChatInput) -> UUID:
    conversation = owned(db, request, workspace_id, body.conversation_id)
    user_id = conversation.user_id
    throttle(db, f"chat:{user_id}", 30)
    db.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK)))
    conversation = owned(db, request, workspace_id, body.conversation_id, lock=True)
    duplicate = db.scalar(
        select(ChatTurn.id).where(
            ChatTurn.conversation_id == conversation.id, ChatTurn.request_id == body.request_id
        )
    )
    if duplicate:
        raise HTTPException(409, "This request was already submitted. Reload the conversation.")
    db.execute(
        update(ChatTurn)
        .where(ChatTurn.status == "generating", ChatTurn.lease_until <= now())
        .values(status="failed", outcome="stream_interrupted", completed_at=now())
    )
    active = db.scalar(
        select(func.count())
        .select_from(ChatTurn)
        .where(ChatTurn.status == "generating", ChatTurn.lease_until > now())
    )
    if active >= 1 or research_is_active(db):
        raise HTTPException(429, "Atlas is answering another inquiry. Try again shortly.")
    total = db.scalar(
        select(func.count())
        .select_from(ChatTurn)
        .where(ChatTurn.conversation_id == conversation.id)
    )
    if total >= 100:
        raise HTTPException(409, "This conversation is full. Start a new inquiry.")
    if body.source_ids:
        selected = db.scalar(
            select(func.count())
            .select_from(Source)
            .where(Source.workspace_id == workspace_id, Source.id.in_(body.source_ids))
        )
        if selected != len(body.source_ids):
            raise HTTPException(404, "A selected source is unavailable in this workspace.")
    identity = request.app.state.llm.identity()
    turn = ChatTurn(
        conversation_id=conversation.id,
        request_id=body.request_id,
        question=body.question,
        model=identity["model"],
        provider=identity["provider"],
        prompt_version=PROMPT_VERSION,
        lease_until=now() + timedelta(seconds=request.app.state.settings.llm_timeout_seconds + 30),
        retrieval_metadata={
            "lineage_version": 1,
            "source_ids": [str(value) for value in body.source_ids],
            "model_revision": identity.get("revision", identity["model"]),
        },
    )
    db.add(turn)
    if conversation.title == "New inquiry":
        conversation.title = body.question[:100]
    conversation.updated_at = now()
    db.flush()
    turn_id = turn.id
    db.commit()
    return turn_id
