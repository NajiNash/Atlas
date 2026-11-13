"""RAG preparation, streamed generation, and atomic validated publication."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from time import monotonic
from uuid import UUID

import anyio
from fastapi import HTTPException, Request
from sqlalchemy import and_, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from atlas_api.chat_contracts import ChatInput, CitationView
from atlas_api.chat_models import ChatCitation, ChatTurn
from atlas_api.chat_store import owned, turn_view
from atlas_api.embedding_models import SourceIndex
from atlas_api.embedding_profile import QueryTooLong
from atlas_api.embedding_provider import InferenceUnavailable
from atlas_api.hybrid_retrieval import retrieve
from atlas_api.indexing import PROFILE_ID
from atlas_api.llm_provider import MAX_ANSWER_CHARS, Generation, GenerationError, token_bound
from atlas_api.models import now
from atlas_api.rag_context import (
    build_prompt,
    contextual_query,
    focused_schema,
    focused_sentences,
    is_overview,
    overview_messages,
    overview_passages,
    overview_schema,
    render_insight,
    resolve_selection,
    select_context,
    selection_prompt,
    selection_schema,
    validate_answer,
)
from atlas_api.retrieval import Passage
from atlas_api.source_models import Source, SourceChunk
from atlas_api.telemetry import duration, emit, operation

SAFE_ERRORS = {
    "model_unavailable": "The language model is temporarily unavailable. Try again shortly.",
    "model_not_ready": "The local model needs setup before it can answer.",
    "context_limit": "This inquiry exceeds the context budget. Narrow the question or sources.",
    "output_limit": "The answer exceeded its output budget. Try a narrower question.",
    "response_limit": "The model returned too much text. Try a narrower question.",
    "invalid_selection": "Atlas could not select relevant evidence. Try rephrasing.",
    "invalid_citations": "Atlas could not validate the references. Try rephrasing the question.",
    "stream_interrupted": "The answer was interrupted. Retry when the model is available.",
    "evidence_removed": "The source evidence or your access changed. Refresh the conversation.",
    "retrieval_unavailable": "Passage retrieval is temporarily unavailable.",
    "timeout": "The model took too long. Try a narrower question.",
}
ABSTENTIONS = {
    "no_sources": "Add a PDF or webpage to this workspace before asking a source-based question.",
    "sources_indexing": "The selected evidence needs a complete index. Check source status.",
    "insufficient_evidence": "The excerpts do not provide enough evidence to answer this question.",
}


@dataclass
class Prepared:
    evidence: list[Passage]
    messages: list[dict[str, str]]
    overview: bool
    incomplete: int
    abstention: str | None
    answer_evidence: list[Passage] | None = None
    dependency_chunks: set[UUID] = field(default_factory=set)


def check_live(
    request: Request,
    workspace_id: UUID,
    body: ChatInput,
    turn_id: UUID,
    evidence_sources: list[UUID],
) -> None:
    with Session(request.app.state.engine) as db:
        owned(db, request, workspace_id, body.conversation_id)
        turn = db.get(ChatTurn, turn_id)
        if turn and turn.outcome == "evidence_removed":
            raise GenerationError("evidence_removed")
        if not turn or turn.status != "generating" or turn.lease_until <= now():
            raise GenerationError("stream_interrupted")
        if evidence_sources:
            count = db.scalar(
                select(func.count())
                .select_from(Source)
                .where(Source.workspace_id == workspace_id, Source.id.in_(evidence_sources))
            )
            if count != len(evidence_sources):
                raise GenerationError("evidence_removed")


def prepare(request: Request, workspace_id: UUID, body: ChatInput, turn_id: UUID) -> Prepared:
    settings = request.app.state.settings
    with Session(request.app.state.engine) as db:
        conversation = owned(db, request, workspace_id, body.conversation_id)
        previous = db.scalars(
            select(ChatTurn)
            .where(
                ChatTurn.conversation_id == conversation.id,
                ChatTurn.status == "complete",
            )
            .order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc())
            .limit(3)
        ).all()
        history = []
        inherited: set[UUID] = set()
        for turn in reversed(previous):
            view = turn_view(db, turn, conversation)
            if view.status == "complete":
                history.append(
                    {"question": turn.question[:180], "answer": (view.answer or "")[:200]}
                )
                inherited.update(UUID(value) for value in turn.retrieval_metadata.get(
                    "context_chunks", []
                ))
        previous_question = history[-1]["question"] if history else None
        query = contextual_query(body.question, previous_question)
        user_id = conversation.user_id
        scope = (Source.workspace_id == workspace_id,)
        if body.source_ids:
            scope += (Source.id.in_(body.source_ids),)
        indexed = and_(Source.status == "ready", SourceIndex.status == "indexed")
        total, complete, source_titles = db.execute(
            select(
                func.count(),
                func.count().filter(indexed),
                func.array_agg(Source.title).filter(indexed),
            )
            .select_from(Source)
            .outerjoin(
                SourceIndex,
                and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID),
            )
            .where(*scope)
        ).one()
    if not total:
        return Prepared([], [], False, 0, "no_sources")
    if not complete or (body.source_ids and complete != total):
        return Prepared([], [], False, total - complete, "sources_indexing")
    overview = is_overview(body.question, source_titles or ())

    def live() -> None:
        check_live(request, workspace_id, body, turn_id, [])

    retrieval_status = 'overview'
    if not overview:
        try:
            with operation("query_embedding"):
                vector = request.app.state.embedding_provider.encode_query(query)
        except QueryTooLong as exc:
            raise GenerationError("context_limit") from exc
        except InferenceUnavailable as exc:
            raise GenerationError("retrieval_unavailable") from exc
        try:
            found = retrieve(request.app.state.engine, user_id, workspace_id, query, vector,
                             request.app.state.reranker, 24, body.source_ids, live, adjacent=True)
        except DBAPIError as exc:
            raise GenerationError('retrieval_unavailable') from exc
        candidates = found.items
        retrieval_status = found.rerank_status
    with Session(request.app.state.engine) as db:
        owned(db, request, workspace_id, body.conversation_id)
        if overview:
            candidates = overview_passages(db, user_id, workspace_id, body.source_ids)
    cover_sources = not overview and len(body.source_ids) > 1
    prompt_context = settings.llm_context_tokens - (0 if overview or cover_sources else 1024)
    output_budget = settings.llm_output_tokens
    while True:
        max_bytes = 4400 if overview else min(4400, settings.llm_context_tokens // 2)
        try:
            if cover_sources:
                base = build_prompt(
                    body.question, [], history, False, prompt_context, output_budget
                )
                selection_base = selection_prompt(base, prompt_context, output_budget)
                prompt_overhead = max(token_bound(base), token_bound(selection_base))
                max_bytes = min(max_bytes, prompt_context - output_budget - prompt_overhead)
            evidence = select_context(
                candidates, "" if overview else query, max_bytes=max_bytes,
                overview=overview, cover_sources=cover_sources,
            )
            break
        except GenerationError:
            if not (cover_sources and history):
                raise
            # Drop old wording before giving up a selected document's evidence.
            history.pop(0)
    if not evidence:
        return Prepared([], [], overview, total - complete, "insufficient_evidence")
    while evidence:
        try:
            messages = build_prompt(
                body.question,
                evidence,
                history,
                overview,
                prompt_context,
                output_budget,
            )
            break
        except GenerationError:
            if cover_sources:
                raise
            if overview and history:
                # Fresh document evidence takes priority over old conversational wording.
                history.pop(0)
            else:
                evidence.pop()
    if not evidence:
        raise GenerationError("context_limit")
    dependencies = inherited | {item.chunk_id for item in evidence}
    # Persist before inference so deletion also fences an in-flight dependent turn.
    with Session(request.app.state.engine) as db, db.begin():
        owned(db, request, workspace_id, body.conversation_id)
        lock_dependencies(db, workspace_id, dependencies)
        turn = db.get(ChatTurn, turn_id, with_for_update=True)
        if not turn or turn.status != "generating":
            raise GenerationError("evidence_removed")
        turn.retrieval_metadata = {
            **turn.retrieval_metadata,
            "context_chunks": sorted(map(str, dependencies)),
            "retrieval_strategy": 'overview' if overview else 'hybrid',
            "rerank_status": retrieval_status,
        }
    return Prepared(evidence, messages, overview, total - complete, None,
                    dependency_chunks=dependencies)


def lock_dependencies(db: Session, workspace_id: UUID, chunks: set[UUID]) -> None:
    """Lock every direct/inherited source against deletion, then check live chunks."""
    if not chunks:
        return
    sources = select(SourceChunk.source_id).where(SourceChunk.id.in_(chunks))
    db.scalars(select(Source).where(
        Source.id.in_(sources), Source.workspace_id == workspace_id, Source.status == "ready",
    ).order_by(Source.id).with_for_update(read=True, key_share=True)).all()
    count = db.scalar(select(func.count()).select_from(SourceChunk).join(Source).where(
        SourceChunk.id.in_(chunks), Source.workspace_id == workspace_id, Source.status == "ready",
    ))
    if count != len(chunks):
        raise GenerationError("evidence_removed")


def fail(request: Request, turn_id: UUID, code: str, status: str) -> None:
    with Session(request.app.state.engine) as db, db.begin():
        turn = db.get(ChatTurn, turn_id, with_for_update=True)
        if turn and turn.status == "generating":
            turn.status = status
            turn.outcome = code
            turn.completed_at = now()


def publish(
    request: Request,
    workspace_id: UUID,
    body: ChatInput,
    turn_id: UUID,
    prepared: Prepared,
    answer: str,
    labels: list[str],
    usage: dict,
) -> list[CitationView]:
    with Session(request.app.state.engine) as db, db.begin():
        conversation = owned(db, request, workspace_id, body.conversation_id, lock=True)
        lock_dependencies(db, workspace_id, prepared.dependency_chunks)
        turn = db.get(ChatTurn, turn_id, with_for_update=True)
        if not turn or turn.status != "generating" or turn.lease_until <= now():
            raise GenerationError("stream_interrupted")
        references = []
        for source_id in sorted({item.source_id for item in prepared.evidence}, key=str):
            source = db.scalar(
                select(Source)
                .where(
                    Source.id == source_id,
                    Source.workspace_id == workspace_id,
                    Source.status == "ready",
                )
                .with_for_update(read=True, key_share=True)
            )
            index = db.get(SourceIndex, (source_id, PROFILE_ID))
            if not source or not index or index.status != "indexed":
                raise GenerationError("evidence_removed")
        for label in labels:
            evidence = (
                prepared.evidence if prepared.answer_evidence is None else prepared.answer_evidence
            )
            item = evidence[int(label[1:]) - 1]
            # Keep deletion serialized with the final answer/citation transaction.
            source = db.scalar(
                select(Source)
                .where(
                    Source.id == item.source_id,
                    Source.workspace_id == workspace_id,
                    Source.status == "ready",
                )
                .with_for_update(read=True, key_share=True)
            )
            chunk = db.scalar(
                select(SourceChunk)
                .where(SourceChunk.id == item.chunk_id, SourceChunk.source_id == item.source_id)
                .with_for_update(read=True, key_share=True)
            )
            if not source or not chunk or not chunk.text.startswith(item.text):
                raise GenerationError("evidence_removed")
            db.add(
                ChatCitation(
                    turn_id=turn.id, label=label, chunk_id=chunk.id, excerpt_chars=len(item.text)
                )
            )
            references.append(CitationView(**item.model_dump(), label=label))
        turn.answer = answer
        turn.status = "complete"
        turn.outcome = prepared.abstention or ("overview" if prepared.overview else "grounded")
        turn.citation_count = len(labels)
        turn.usage = usage
        turn.completed_at = now()
        turn.retrieval_metadata = {
            **turn.retrieval_metadata,
            "overview": prepared.overview,
            "incomplete_sources": prepared.incomplete,
            "context_chunks": sorted(map(str, prepared.dependency_chunks)),
            "direct_context_chunks": [str(item.chunk_id) for item in prepared.evidence],
            "answer_context_chunks": [
                str(item.chunk_id)
                for item in (
                    prepared.evidence
                    if prepared.answer_evidence is None
                    else prepared.answer_evidence
                )
            ],
            "profile": PROFILE_ID,
        }
        conversation.updated_at = now()
        return references


async def events(
    request: Request, workspace_id: UUID, body: ChatInput, turn_id: UUID
) -> AsyncIterator[str]:
    started = monotonic()
    request.state.chat_outcome = "cancelled"
    first_output = False
    sequence = 0
    completed = False

    def event(kind: str, **data) -> str:
        nonlocal sequence, first_output
        if kind == "delta" and not first_output and data["text"].strip():
            first_output = True
            duration("atlas_chat_first_output", monotonic() - started)
            emit("chat.first_output", operation_id=turn_id)
        if kind in {"done", "error"}:
            request.state.chat_outcome = "success" if kind == "done" else "failure"
        sequence += 1
        payload = {"version": 1, "sequence": sequence, "type": kind, **data}
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    try:
        async with asyncio.timeout(request.app.state.settings.llm_timeout_seconds):
            yield event(
                "metadata",
                conversation_id=str(body.conversation_id),
                turn_id=str(turn_id),
                **request.app.state.llm.identity(),
            )
            yield event("status", message="Selecting source evidence")
            prepared = await anyio.to_thread.run_sync(prepare, request, workspace_id, body, turn_id)
            settings = request.app.state.settings
            evidence_sources = list({item.source_id for item in prepared.evidence})

            async def revalidate_output() -> None:
                await anyio.to_thread.run_sync(
                    check_live, request, workspace_id, body, turn_id, evidence_sources,
                )

            selection_usage = {}
            last_check = monotonic()
            if not prepared.abstention:
                await request.app.state.llm.check()
                if not prepared.overview:
                    yield event("status", message="Checking passage relevance")
                    selection = Generation()
                    messages = selection_prompt(
                        prepared.messages, settings.llm_context_tokens, settings.llm_output_tokens
                    )
                    async with aclosing(
                        request.app.state.llm.stream(
                            messages, selection, schema=selection_schema(len(prepared.evidence))
                        )
                    ) as upstream:
                        async for _ in upstream:
                            if await request.is_disconnected():
                                request.state.chat_outcome = "disconnected"
                                return
                            if monotonic() - last_check >= 1:
                                await anyio.to_thread.run_sync(
                                    check_live, request, workspace_id, body, turn_id,
                                    list({item.source_id for item in prepared.evidence}),
                                )
                                last_check = monotonic()
                    selected = resolve_selection(
                        selection.text, prepared.evidence, question=body.question
                    )
                    prepared.answer_evidence = selected
                    selection_usage = {
                        f"selection_{key}": value for key, value in selection.usage.items()
                    }
                    await anyio.to_thread.run_sync(
                        check_live, request, workspace_id, body, turn_id,
                        list({item.source_id for item in prepared.evidence}),
                    )
                    if not selected:
                        prepared.abstention = "insufficient_evidence"
                    else:
                        payload = json.loads(prepared.messages[-1]["content"])
                        prepared.messages = build_prompt(
                            body.question, selected, payload["untrusted_history"], False,
                            settings.llm_context_tokens, settings.llm_output_tokens,
                        )
            result = Generation()
            if prepared.abstention:
                result.text = ABSTENTIONS[prepared.abstention]
                labels = []
                yield event("delta", text=result.text)
            else:
                yield event(
                    "status",
                    message="Reading sampled excerpts"
                    if prepared.overview else "Writing from evidence",
                    incomplete_sources=prepared.incomplete,
                )
                plans = overview_messages(prepared.messages) if prepared.overview else [
                    prepared.messages
                ]
                for number, messages in enumerate(plans, 1):
                    piece = Generation()
                    visible_chars = 0
                    visible_sentences: list[str] = []
                    evidence = (prepared.evidence if prepared.answer_evidence is None
                                else prepared.answer_evidence)
                    prefix = (("\n\n" if result.text else "") + f"{number}. ") if (
                        prepared.overview
                    ) else ""
                    options = {
                        "output_tokens": settings.llm_output_tokens // len(plans),
                        "schema": overview_schema(
                            json.loads(messages[-1]["content"])["EVIDENCE"][0]["excerpt"]
                        ),
                    } if (
                        prepared.overview
                    ) else {"schema": focused_schema(len(evidence))}
                    async with aclosing(
                        request.app.state.llm.stream(messages, piece, **options)
                    ) as upstream:
                        async for _delta in upstream:
                            if await request.is_disconnected():
                                request.state.chat_outcome = "disconnected"
                                return
                            if monotonic() - last_check >= 1:
                                await anyio.to_thread.run_sync(
                                    check_live, request, workspace_id, body, turn_id,
                                    list({item.source_id for item in prepared.evidence}),
                                )
                                last_check = monotonic()
                            if len(result.text) + len(prefix) + len(piece.text) > MAX_ANSWER_CHARS:
                                raise GenerationError("response_limit")
                            if not prepared.overview:
                                sentences = focused_sentences(piece.text, evidence, partial=True)
                                for sentence in sentences[len(visible_sentences):]:
                                    await revalidate_output()
                                    yield event("delta", text=(" " if visible_sentences else "") +
                                                sentence)
                                    visible_sentences.append(sentence)
                                    visible_chars += len(sentence)
                    for key, value in piece.usage.items():
                        result.usage[key] = result.usage.get(key, 0) + value
                    if prepared.overview:
                        payload = json.loads(messages[-1]["content"])
                        piece.text = render_insight(piece.text, payload["EVIDENCE"][0])
                    else:
                        sentences = focused_sentences(piece.text, evidence)
                        if visible_sentences != sentences:
                            raise GenerationError("invalid_citations")
                        piece.text = " ".join(sentences) if sentences else "INSUFFICIENT_EVIDENCE"
                    if piece.text.strip().startswith("INSUFFICIENT_EVIDENCE"):
                        prepared.abstention = "insufficient_evidence"
                        result.text = ABSTENTIONS["insufficient_evidence"]
                        if not visible_chars:
                            yield event("delta", text=result.text)
                        break
                    evidence = (
                        prepared.evidence
                        if prepared.answer_evidence is None
                        else prepared.answer_evidence
                    )
                    if prepared.overview:
                        if len(result.text) + len(prefix) + len(piece.text) > MAX_ANSWER_CHARS:
                            raise GenerationError("response_limit")
                        await revalidate_output()
                        yield event("delta", text=prefix + piece.text)
                    result.text += prefix + piece.text
                labels = [] if prepared.abstention else validate_answer(
                    result.text, len(prepared.evidence if prepared.answer_evidence is None else
                                     prepared.answer_evidence)
                )
            result.usage = {
                **selection_usage,
                **{f"answer_{key}": value for key, value in result.usage.items()},
            }
            if await request.is_disconnected():
                request.state.chat_outcome = "disconnected"
                return
            references = await anyio.to_thread.run_sync(
                publish,
                request,
                workspace_id,
                body,
                turn_id,
                prepared,
                result.text,
                labels,
                result.usage,
            )
            completed = True
            yield event(
                "citations", citations=[item.model_dump(mode="json") for item in references]
            )
            yield event(
                "done",
                text=result.text,
                outcome=prepared.abstention or ("overview" if prepared.overview else "grounded"),
            )
    except TimeoutError:
        await anyio.to_thread.run_sync(fail, request, turn_id, "timeout", "failed")
        yield event("error", code="timeout", message=SAFE_ERRORS["timeout"])
    except (GenerationError, HTTPException) as exc:
        code = exc.code if isinstance(exc, GenerationError) else "evidence_removed"
        await anyio.to_thread.run_sync(fail, request, turn_id, code, "failed")
        yield event(
            "error", code=code, message=SAFE_ERRORS.get(code, SAFE_ERRORS["stream_interrupted"])
        )
    except Exception:
        await anyio.to_thread.run_sync(fail, request, turn_id, "stream_interrupted", "failed")
        yield event("error", code="stream_interrupted", message=SAFE_ERRORS["stream_interrupted"])
    finally:
        if not completed:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(fail, request, turn_id, "cancelled", "cancelled")
