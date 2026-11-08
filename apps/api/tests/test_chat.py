import asyncio
import json
import re
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request
from test_auth_workspaces import HEADERS, register
from test_semantic_search import ready_source, search_stack  # noqa: F401 -- integration fixture
from test_source_ingestion import context  # noqa: F401 -- transitive integration fixture

from atlas_api import indexing
from atlas_api.chat_contracts import ChatInput
from atlas_api.chat_models import ChatTurn
from atlas_api.chat_service import events as stream_events
from atlas_api.chat_store import claim
from atlas_api.llm_provider import GenerationError
from atlas_api.models import Membership, User
from atlas_api.source_models import Source


class ScriptedProvider:
    def __init__(self):
        self.answer = "Cache validators avoid downloading unchanged representations [S1]."
        self.review_answer = None
        self.error = None
        self.after_delta = None
        self.messages = []

    def identity(self):
        return {
            "provider": "ollama",
            "model": "contract-fixture",
            "context_tokens": 8192,
            "output_tokens": 640,
        }

    async def check(self):
        if self.error == "offline":
            raise GenerationError()

    async def stream(self, messages, result, *, schema=None):
        self.messages.append(messages)
        answer = self.answer
        if "DRAFT" in json.loads(messages[-1]["content"]):
            reviewed = self.review_answer if self.review_answer is not None else self.answer
            labels = re.findall(r"\[(S[0-9]+)\]", reviewed)
            answer = json.dumps(
                {
                    "audit_findings": [],
                    "insufficient_evidence": False,
                    "statements": [
                        {"text": re.sub(r"\s*\[S[0-9]+\]", "", reviewed), "citations": labels}
                    ],
                }
            )
        for part in (answer[:20], answer[20:]):
            result.text += part
            yield part
            if self.after_delta:
                callback, self.after_delta = self.after_delta, None
                callback()
            if self.error == "interrupted":
                raise GenerationError("stream_interrupted")


@pytest.fixture
def chat(search_stack):  # noqa: F811
    client, engine, delivery, workspace = search_stack
    provider = ScriptedProvider()
    client.app.state.llm = provider
    source = ready_source(
        engine,
        workspace,
        ["ETag validators let a cache reuse an unchanged representation after a 304 response."],
    )
    indexing.reconcile(engine, delivery)
    indexing.process(engine, client.app.state.embedding_provider, source, 1)
    base = f"/workspaces/{workspace}"
    response = client.post(base + "/conversations", headers=HEADERS, json={})
    assert response.status_code == 201
    return client, engine, provider, workspace, source, response.json()["id"]


def send(
    chat,
    *,
    conversation=None,
    source_ids=None,
    question="How does cache validation work?",
    request_id=None,
):
    client, _, _, workspace, _, selected = chat
    return client.post(
        f"/workspaces/{workspace}/chat/stream",
        headers=HEADERS,
        json={
            "conversation_id": conversation or selected,
            "request_id": request_id or str(uuid4()),
            "question": question,
            "source_ids": source_ids or [],
        },
    )


def events(response):
    assert response.status_code == 200, response.text
    return [
        json.loads(frame[6:]) for frame in response.text.split("\n\n") if frame.startswith("data: ")
    ]


def test_stream_persists_verified_answer_and_removes_deleted_evidence(chat):
    client, engine, _, workspace, source, conversation = chat
    request_id = str(uuid4())
    stream = events(send(chat, request_id=request_id))
    assert [item["sequence"] for item in stream] == list(range(1, len(stream) + 1))
    assert stream[0]["type"] == "metadata" and stream[-1]["type"] == "done"
    references = next(item for item in stream if item["type"] == "citations")["citations"]
    assert references[0]["page_number"] == 1 and references[0]["source_id"] == str(source)
    path = f"/workspaces/{workspace}/conversations/{conversation}"
    history = client.get(path).json()
    assert history["turns"][0]["answer"] == stream[-1]["text"]
    assert send(chat, request_id=request_id).status_code == 409
    assert (
        client.patch(path, headers=HEADERS, json={"title": "Conditional requests"}).status_code
        == 200
    )
    assert client.get(path).json()["conversation"]["title"] == "Conditional requests"
    assert (
        client.request(
            "DELETE", f"/workspaces/{workspace}/sources/{source}", headers=HEADERS, json={}
        ).status_code
        == 204
    )
    removed = client.get(path).json()["turns"][0]
    assert removed["answer"] is None and removed["outcome"] == "evidence_removed"
    with Session(engine) as db:
        assert db.scalar(select(ChatTurn.answer)) is None
    assert client.request("DELETE", path, headers=HEADERS, json={}).status_code == 204
    assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    "failure,code",
    [
        ("offline", "model_unavailable"),
        ("interrupted", "stream_interrupted"),
        ("invalid", "invalid_citations"),
    ],
)
def test_failures_do_not_persist_success(chat, failure, code):
    client, _, provider, workspace, _, conversation = chat
    if failure == "invalid":
        provider.answer = "The response invents a nonexistent citation [S999]."
    else:
        provider.error = failure
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == code
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "failed" and turn["answer"] is None and turn["citations"] == []


def test_deletion_during_generation_cannot_publish(chat):
    client, engine, provider, workspace, source, conversation = chat

    def remove():
        with Session(engine) as db, db.begin():
            db.delete(db.get(Source, source))

    provider.after_delta = remove
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "evidence_removed"
    history = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()
    assert history["turns"][0]["answer"] is None


def test_private_history_and_selected_source_authorization(chat):
    client, engine, provider, workspace, _, conversation = chat
    path = f"/workspaces/{workspace}/conversations/{conversation}"
    assert client.post(f"/workspaces/{workspace}/chat/stream", json={}).status_code == 403
    assert send(chat, source_ids=[str(uuid4())]).status_code == 404
    assert not provider.messages
    with TestClient(client.app) as other:
        assert other.get(path).status_code == 401
        email = f"other-{uuid4().hex}@example.com"
        register(other, email)
        with Session(engine) as db, db.begin():
            user_id = db.scalar(select(User.id).where(User.email == email))
            db.add(Membership(workspace_id=workspace, user_id=user_id, role="member"))
        assert other.get(path).status_code == 404
        assert other.get(f"/workspaces/{workspace}/conversations").json() == []
        assert other.request("DELETE", path, headers=HEADERS, json={}).status_code == 404
        assert send((other, engine, provider, workspace, None, conversation)).status_code == 404


def test_closing_stream_cancels_the_turn_without_success(chat):
    client, engine, _, workspace, source, conversation = chat
    token = client.cookies.get(client.app.state.settings.cookie_name)

    async def receive():
        return {"type": "http.request", "body": b""}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "app": client.app,
            "headers": [(b"cookie", f"atlas_session={token}".encode())],
        },
        receive,
    )
    body = ChatInput(
        conversation_id=UUID(conversation),
        request_id=uuid4(),
        question="Explain validators.",
        source_ids=[source],
    )
    with Session(engine) as db:
        turn_id = claim(db, request, workspace, body)

    async def cancel():
        stream = stream_events(request, workspace, body, turn_id)
        async for frame in stream:
            if '"type": "delta"' in frame:
                await stream.aclose()
                break

    asyncio.run(cancel())
    with Session(engine) as db:
        turn = db.get(ChatTurn, turn_id)
        assert turn.status == "cancelled" and turn.answer is None
    assert events(send(chat))[-1]["type"] == "done"


def test_busy_generation_and_expired_lease_recovery(chat):
    from datetime import timedelta

    from atlas_api.models import now

    client, engine, _, workspace, _, conversation = chat
    with Session(engine) as db, db.begin():
        turn = ChatTurn(
            conversation_id=UUID(conversation),
            request_id=uuid4(),
            question="Already answering",
            model="fixture",
            provider="ollama",
            prompt_version="test",
            lease_until=now() + timedelta(seconds=60),
        )
        db.add(turn)
        db.flush()
        turn_id = turn.id
    assert send(chat).status_code == 429
    with Session(engine) as db, db.begin():
        db.get(ChatTurn, turn_id).lease_until = now() - timedelta(seconds=1)
    assert events(send(chat))[-1]["type"] == "done"
    with Session(engine) as db:
        previous = db.get(ChatTurn, turn_id)
        assert previous.status == "failed" and previous.answer is None


def test_selected_unindexed_source_and_empty_workspace_abstain(chat):
    client, engine, provider, workspace, source, _ = chat
    pending = ready_source(engine, workspace, ["New source awaiting indexing."])
    stream = events(send(chat, source_ids=[str(source), str(pending)]))
    assert stream[-1]["type"] == "done" and stream[-1]["outcome"] == "sources_indexing"
    assert not provider.messages
    with Session(engine) as db, db.begin():
        db.delete(db.get(Source, source))
        db.delete(db.get(Source, pending))
    stream = events(send(chat))
    assert stream[-1]["outcome"] == "no_sources" and not provider.messages


def test_timeout_fails_without_complete_answer(chat):
    client, _, provider, workspace, _, conversation = chat

    async def stalled(messages, result, *, schema=None):
        await asyncio.sleep(1)
        yield "never"

    provider.stream = stalled
    client.app.state.settings.llm_timeout_seconds = 0.05
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "timeout"
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "failed" and turn["answer"] is None


def test_workspace_deletion_cascades_answers_and_citations(chat):
    from atlas_api.chat_models import ChatCitation, Conversation
    from atlas_api.source_models import SourceChunk

    client, engine, _, workspace, source, conversation = chat
    assert events(send(chat))[-1]["type"] == "done"
    response = client.request(
        "DELETE", f"/workspaces/{workspace}", headers=HEADERS, json={"confirmation": "Field notes"}
    )
    assert response.status_code == 204
    with Session(engine) as db:
        assert db.get(Conversation, UUID(conversation)) is None
        assert db.get(Source, source) is None
        assert not db.scalars(select(ChatTurn)).all()
        assert not db.scalars(select(ChatCitation)).all()
        assert not db.scalars(select(SourceChunk)).all()


def test_deleting_uncited_context_also_redacts_the_answer(chat):
    client, engine, _, workspace, source, conversation = chat
    other = ready_source(
        engine,
        workspace,
        ["Coastal researchers study wetland vegetation and the movement of high water."],
    )
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    assert events(send(chat))[-1]["type"] == "done"
    path = f"/workspaces/{workspace}/conversations/{conversation}"
    turn = client.get(path).json()["turns"][0]
    assert len(turn["citations"]) == 1
    cited = UUID(turn["citations"][0]["source_id"])
    uncited = other if cited == source else source
    with Session(engine) as db:
        assert len(db.scalar(select(ChatTurn.retrieval_metadata))["context_chunks"]) == 2
    response = client.request(
        "DELETE", f"/workspaces/{workspace}/sources/{uncited}", headers=HEADERS, json={}
    )
    assert response.status_code == 204
    turn = client.get(path).json()["turns"][0]
    assert turn["answer"] is None and turn["outcome"] == "evidence_removed"
    assert turn["citations"] == []


def test_evidence_edit_is_canonical_and_revalidated_before_publication(chat):
    client, _, provider, workspace, _, conversation = chat
    provider.review_answer = "A matching ETag enables a 304 response and cache reuse. [S1]"
    stream = events(send(chat))
    assert stream[-1]["type"] == "done" and stream[-1]["text"] == provider.review_answer
    assert len(provider.messages) == 2
    history = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()
    assert history["turns"][0]["answer"] == provider.review_answer
    provider.review_answer = "An editor must not invent this reference [S999]."
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "invalid_citations"
    history = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()
    assert history["turns"][-1]["answer"] is None


def test_model_abstention_streams_friendly_text_without_internal_marker(chat):
    _, _, provider, _, _, _ = chat
    provider.answer = "INSUFFICIENT_EVIDENCE: this topic is absent from the supplied source."
    stream = events(send(chat))
    deltas = "".join(item["text"] for item in stream if item["type"] == "delta")
    assert "INSUFFICIENT_EVIDENCE" not in deltas
    assert deltas == stream[-1]["text"] and stream[-1]["outcome"] == "insufficient_evidence"
    assert len(provider.messages) == 1


def test_overview_samples_source_order_without_ranking_generic_question_words(chat):
    client, engine, provider, workspace, _, _ = chat
    source = ready_source(
        engine,
        workspace,
        [
            "ETag validators allow reuse of unchanged representations after a 304 response.",
            "Safe methods are defined by requested semantics, and are also idempotent methods.",
        ],
    )
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, source, 1)
    stream = events(
        send(
            chat,
            source_ids=[str(source)],
            question="What are the most interesting insights in this document?",
        )
    )
    assert stream[-1]["type"] == "done" and stream[-1]["outcome"] == "overview"
    evidence = json.loads(provider.messages[0][-1]["content"])["EVIDENCE"]
    assert [item["page"] for item in evidence] == [1, 2]


def test_embedding_query_limit_is_distinct_from_inference_outage(chat):
    from atlas_api.embedding_profile import QueryTooLong

    client, _, provider, _, _, _ = chat

    def too_long(query):
        raise QueryTooLong

    client.app.state.embedding_provider.encode_query = too_long
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "context_limit"
    assert not provider.messages
