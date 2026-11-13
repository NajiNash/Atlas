"""Authenticated private conversation CRUD and versioned SSE generation."""

from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from atlas_api.chat_contracts import (
    ChatInput,
    ConversationInput,
    ConversationView,
    HistoryView,
)
from atlas_api.chat_models import ChatTurn, Conversation
from atlas_api.chat_service import events
from atlas_api.chat_store import claim, owned, turn_view
from atlas_api.llm_provider import GenerationError
from atlas_api.models import User, now
from atlas_api.routes import Database, accessible
from atlas_api.security import authenticate

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Research conversations"])


@router.get("/chat/config")
async def config(workspace_id: UUID, request: Request) -> dict[str, str | int | bool]:
    # Use a short synchronous check through the existing DB dependency below.
    from sqlalchemy.orm import Session
    from starlette.concurrency import run_in_threadpool

    def authorize() -> None:
        with Session(request.app.state.engine) as db:
            user, _ = authenticate(db, request)
            accessible(db, user, workspace_id)

    await run_in_threadpool(authorize)
    available = True
    try:
        await request.app.state.llm.check()
    except GenerationError:
        available = False
    return {**request.app.state.llm.identity(), "available": available}


@router.get("/conversations", response_model=list[ConversationView])
def list_conversations(
    workspace_id: UUID, request: Request, db: Database
) -> Sequence[Conversation]:
    user, _ = authenticate(db, request)
    accessible(db, user, workspace_id)
    return db.scalars(
        select(Conversation)
        .where(Conversation.workspace_id == workspace_id, Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        .limit(50)
    ).all()


@router.post("/conversations", response_model=ConversationView, status_code=201)
def create_conversation(
    workspace_id: UUID,
    body: ConversationInput,
    request: Request,
    db: Database,
) -> Conversation:
    user, _ = authenticate(db, request)
    accessible(db, user, workspace_id)
    # Serialize the per-user capacity check across concurrent create requests.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    total = db.scalar(
        select(func.count())
        .select_from(Conversation)
        .where(Conversation.workspace_id == workspace_id, Conversation.user_id == user.id)
    )
    if total >= 50:
        raise HTTPException(409, "Delete an inquiry before creating another.")
    conversation = Conversation(workspace_id=workspace_id, user_id=user.id, title=body.title)
    db.add(conversation)
    db.commit()
    return conversation


@router.get("/conversations/{conversation_id}", response_model=HistoryView)
def history(
    workspace_id: UUID, conversation_id: UUID, request: Request, db: Database
) -> HistoryView:
    conversation = owned(db, request, workspace_id, conversation_id)
    turns = db.scalars(
        select(ChatTurn)
        .where(ChatTurn.conversation_id == conversation.id)
        .order_by(ChatTurn.created_at, ChatTurn.id)
        .limit(100)
    ).all()
    return HistoryView(
        conversation=ConversationView.model_validate(conversation),
        turns=[turn_view(db, turn, conversation) for turn in turns],
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationView)
def rename(
    workspace_id: UUID,
    conversation_id: UUID,
    body: ConversationInput,
    request: Request,
    db: Database,
) -> Conversation:
    conversation = owned(db, request, workspace_id, conversation_id, lock=True)
    conversation.title = body.title
    conversation.updated_at = now()
    db.commit()
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete(workspace_id: UUID, conversation_id: UUID, request: Request, db: Database) -> None:
    conversation = owned(db, request, workspace_id, conversation_id, lock=True)
    db.delete(conversation)
    db.commit()


@router.post("/chat/stream")
def stream(
    workspace_id: UUID, body: ChatInput, request: Request, db: Database
) -> StreamingResponse:
    turn_id = claim(db, request, workspace_id, body)
    request.state.chat_turn_id = turn_id
    return StreamingResponse(
        events(request, workspace_id, body, turn_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
