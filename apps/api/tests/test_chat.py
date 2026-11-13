import asyncio
import json
import re
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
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
from atlas_api.models import AuthSession, Membership, User, now
from atlas_api.source_models import Source, SourceChunk
from atlas_api.source_text import Segment, chunk_text


class ScriptedProvider:
    def __init__(self):
        self.answer = "Cache validators avoid downloading unchanged representations [S1]."
        self.selection_ids = None
        self.error = None
        self.after_delta = None
        self.after_selection = None
        self.messages = []
        self.output_budgets = []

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

    async def stream(self, messages, result, *, schema=None, output_tokens=None):
        self.messages.append(messages)
        self.output_budgets.append(output_tokens)
        answer = self.answer
        payload = json.loads(messages[-1]["content"])
        selecting = schema is not None and "evidence_ids" in schema.get("properties", {})
        if payload.get("coverage") == "sampled excerpts":
            quote_id = next(iter(payload["QUOTATIONS"]), "")
            answer = json.dumps({
                "quote_id": quote_id,
                "meaning": "This is a source fact.",
                "implication": "This could help a reader inspect the cited passage.",
            })
        elif selecting:
            answer = json.dumps(
                {
                    "evidence_ids": self.selection_ids
                    if self.selection_ids is not None
                    else [item["id"] for item in payload["EVIDENCE"]],
                }
            )
        else:
            labels = re.findall(r"\[S([0-9]+)\]|Source S([0-9]+)", answer)
            if answer.startswith("INSUFFICIENT_EVIDENCE"):
                answer = json.dumps({"sentences": []})
            else:
                text = re.sub(r"\[S[0-9]+\]", "", answer).strip()
                text = re.sub(r"Source S[0-9]+", "Source", text)
                answer = json.dumps({"sentences": [{"text": text,
                    "evidence_ids": [f"S{a or b}" for a, b in labels]}]})
        for part in (answer[:20], answer[20:]):
            result.text += part
            yield part
            if self.after_selection and selecting:
                callback, self.after_selection = self.after_selection, None
                callback()
            if self.after_delta and not selecting:
                callback, self.after_delta = self.after_delta, None
                callback()
            if self.error == "interrupted" and not selecting:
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
        ("invalid_source_mention", "invalid_citations"),
    ],
)
def test_failures_do_not_persist_success(chat, failure, code):
    client, _, provider, workspace, _, conversation = chat
    if failure == "invalid":
        provider.answer = "The response invents a nonexistent citation [S999]."
    elif failure == "invalid_source_mention":
        provider.answer = "Source S999 invents an unsupported reference."
    else:
        provider.error = failure
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == code
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "failed" and turn["answer"] is None and turn["citations"] == []


def test_explicit_source_selection_is_rendered_in_events_and_history(chat):
    client, _, provider, workspace, _, conversation = chat
    provider.answer = "Source S1 explains how validators allow cache reuse."
    stream = events(send(chat))
    assert stream[-1]["type"] == "done"
    assert stream[-1]["text"] == "Source explains how validators allow cache reuse [S1]."
    assert next(item for item in stream if item["type"] == "citations")["citations"][0][
        "label"
    ] == "S1"
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["answer"] == stream[-1]["text"]


@pytest.mark.parametrize("phase", ["selection", "answer"])
def test_deletion_during_generation_cannot_publish(chat, phase):
    client, engine, provider, workspace, source, conversation = chat

    def remove():
        with Session(engine) as db, db.begin():
            db.delete(db.get(Source, source))

    if phase == "selection":
        provider.after_selection = remove
    else:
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
            retrieval_metadata={"lineage_version": 1},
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
    client, engine, provider, workspace, source, conversation = chat
    provider.selection_ids = ["S1"]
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


def test_relevance_selection_narrows_answer_context_and_rejects_unknown_ids(chat):
    client, engine, provider, workspace, _, conversation = chat
    other = ready_source(engine, workspace, ["Wetland vegetation follows seasonal high water."])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    provider.selection_ids = ["S2"]
    provider.answer = "The selected excerpt describes this source fact [S1]."
    stream = events(send(chat))
    assert stream[-1]["type"] == "done" and stream[-1]["text"] == provider.answer
    assert len(provider.messages) == 2
    candidates = json.loads(provider.messages[0][-1]["content"])["EVIDENCE"]
    supplied = json.loads(provider.messages[1][-1]["content"])["EVIDENCE"]
    assert len(candidates) == 2 and len(supplied) == 1
    assert supplied[0]["id"] == "S1" and supplied[0]["excerpt"] == candidates[1]["excerpt"]
    references = next(item for item in stream if item["type"] == "citations")["citations"]
    assert references[0]["text"] == candidates[1]["excerpt"]
    with Session(engine) as db:
        metadata = db.scalar(select(ChatTurn.retrieval_metadata))
        assert len(metadata["context_chunks"]) == 2
        assert len(metadata["answer_context_chunks"]) == 1
    provider.selection_ids = ["S999"]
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
    assert len(provider.messages) == 2


def test_selection_abstention_does_not_generate_a_provisional_claim(chat):
    client, _, provider, workspace, _, conversation = chat
    provider.selection_ids = []
    stream = events(send(chat))
    assert len(provider.messages) == 1
    assert stream[-1]["type"] == "done"
    assert stream[-1]["outcome"] == "insufficient_evidence"
    assert next(item for item in stream if item["type"] == "citations")["citations"] == []
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["answer"] == stream[-1]["text"] and turn["citations"] == []
    assert provider.answer not in turn["answer"]


@pytest.mark.parametrize("question", [
    "What are the most interesting insights in this document?",
    "Give an overview of this document's main ideas.",
    "Summarize HTTP Field Guide.",
])
def test_overview_samples_source_order_without_ranking_generic_question_words(chat, question):
    client, engine, provider, workspace, _, _ = chat
    def unavailable(_query):
        pytest.fail("Whole-document overview should not call query embedding")

    client.app.state.embedding_provider.encode_query = unavailable
    source = ready_source(
        engine,
        workspace,
        [
            "ETag validators allow reuse of unchanged representations after a 304 response.",
            "Safe methods are defined by requested semantics, and are also idempotent methods.",
        ],
    )
    with Session(engine) as db, db.begin():
        db.get(Source, source).title = "HTTP Field Guide"
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, source, 1)
    stream = events(
        send(
            chat,
            source_ids=[str(source)],
            question=question,
        )
    )
    assert stream[-1]["type"] == "done" and stream[-1]["outcome"] == "overview"
    evidence = [item for messages in provider.messages
                for item in json.loads(messages[-1]["content"])["EVIDENCE"]]
    assert [item["page"] for item in evidence] == [1, 2]


@pytest.mark.parametrize(("filler", "context_tokens"), [
    ("Personnel must review the schedule before leaving. ", 8192),
    ('Use <internal> and "verified" labels in the schedule. ', 8192),
    ('Use <internal> and "verified" labels in the schedule. ', 4096),
])
def test_focused_prompt_keeps_short_selected_source_when_first_chunk_is_long(
    chat, filler, context_tokens
):
    client, engine, provider, workspace, _, conversation = chat
    client.app.state.settings.chunk_chars = 4000
    client.app.state.settings.llm_context_tokens = context_tokens
    long_text = ("The Aurora laboratory opens at 08:00 on weekdays. " + filler * 100)[:3970]
    (chunk,) = chunk_text([Segment(long_text, 1)], 4000, 150)
    short_text = "The second schedule says the laboratory opens at 09:00 on weekdays."
    large = ready_source(engine, workspace, [chunk.text])
    small = ready_source(engine, workspace, [short_text])
    indexing.reconcile(engine, client.app.state.source_queue)
    for source_id in (large, small):
        indexing.process(engine, client.app.state.embedding_provider, source_id, 1)

    class RankLongFirst:
        def score(self, query, texts):
            assert chunk.text in texts and short_text in texts
            return [float(text == chunk.text) for text in texts]

    client.app.state.reranker = RankLongFirst()
    provider.answer = "The schedules disagree between 08:00 and 09:00 [S1] [S2]."
    stream = events(send(chat, source_ids=[str(large), str(small)],
                         question="Compare both laboratory schedules and give both opening times."))
    assert stream[-1]["type"] == "done", stream[-1]
    evidence = json.loads(provider.messages[0][-1]["content"])["EVIDENCE"]
    assert len(evidence) == 2
    assert evidence[0]["excerpt"].startswith("The Aurora laboratory opens at 08:00")
    assert chunk.text.startswith(evidence[0]["excerpt"])
    assert evidence[1]["excerpt"] == short_text
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "complete"
    assert {item["source_id"] for item in turn["citations"]} == {str(large), str(small)}


def test_embedding_query_limit_is_distinct_from_inference_outage(chat):
    from atlas_api.embedding_profile import QueryTooLong

    client, _, provider, _, _, _ = chat

    def too_long(query):
        raise QueryTooLong

    client.app.state.embedding_provider.encode_query = too_long
    stream = events(send(chat))
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "context_limit"
    assert not provider.messages


@pytest.mark.parametrize("question", [
    "Give three useful or surprising insights, explaining meaning and practical importance.",
    "Identify three important insights from RFC 9110. Explain each insight, "
    "why it matters, and cite its source.",
])
def test_three_insight_request_retains_three_distant_substantive_passages(chat, question):
    client, engine, provider, workspace, _, _ = chat
    source = ready_source(engine, workspace, [
        " ".join(f"Topic{index}term{word}" for word in range(12)) + ".\n\n" +
        " ".join(f"topic{index}term{word}" for word in range(12, 75)) for index in range(8)
    ])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, source, 1)
    provider.answer = ("Earlier conversational wording " * 12).strip() + " [S1]."
    for index in range(3):
        assert events(send(
            chat, source_ids=[str(source)], question=f"Earlier research question {index}?"
        ))[-1]["type"] == "done"
    provider.messages.clear()
    stream = events(send(chat, source_ids=[str(source)], question=question))
    assert stream[-1]["type"] == "done" and stream[-1]["outcome"] == "overview"
    assert len(provider.messages) == 3
    evidence = [item for messages in provider.messages
                for item in json.loads(messages[-1]["content"])["EVIDENCE"]]
    assert [item["page"] for item in evidence[:3]] == [1, 8, 4]
    assert sum(provider.output_budgets[-3:]) <= client.app.state.settings.llm_output_tokens


def test_failed_second_insight_cannot_publish_a_partial_overview(chat):
    client, engine, provider, workspace, source, conversation = chat
    other = ready_source(
        engine, workspace, ["Other researchers document seasonal wetland changes."]
    )
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    original = provider.stream
    calls = 0

    async def interrupted(messages, result, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GenerationError("stream_interrupted")
        async for delta in original(messages, result, **kwargs):
            yield delta

    provider.stream = interrupted
    stream = events(send(
        chat, source_ids=[str(source), str(other)], question="Give three insights."
    ))
    assert any(item["type"] == "delta" for item in stream)
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "stream_interrupted"
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "failed" and turn["answer"] is None and turn["citations"] == []


@pytest.mark.parametrize("quote", ["A plausible but fabricated statement about caching.",
                                   "Unverified statement [S999]"])
def test_unverified_insight_is_neither_streamed_nor_published(chat, quote):
    client, _, provider, workspace, source, conversation = chat

    async def fabricated(messages, result, **kwargs):
        result.text = json.dumps({"quote": quote, "meaning": "A fabricated explanation.",
                                  "implication": "This could mislead the reader."})
        yield result.text

    provider.stream = fabricated
    stream = events(send(chat, question="Give one useful insight."))
    assert not any(item["type"] == "delta" for item in stream)
    assert stream[-1]["type"] == "error" and stream[-1]["code"] == "invalid_citations"
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["status"] == "failed" and turn["answer"] is None and turn["citations"] == []


def test_large_document_overview_samples_sixteen_positions_within_evidence_budget(chat):
    client, engine, provider, workspace, _, _ = chat
    document = ready_source(engine, workspace, [
        " ".join(f"Topic{index}term{word}" for word in range(12)) + ".\n\n" +
        " ".join(f"topic{index}term{word}" for word in range(12, 45)) for index in range(32)
    ])
    indexing.reconcile(engine, client.app.state.source_queue)
    generation = 1
    while generation is not None:
        generation = indexing.process(
            engine, client.app.state.embedding_provider, document, generation
        )
    stream = events(send(chat, source_ids=[str(document)], question="Give three useful insights."))
    assert stream[-1]["type"] == "done" and stream[-1]["outcome"] == "overview"
    items = [json.loads(messages[-1]["content"])["EVIDENCE"][0]
             for messages in provider.messages]
    assert [item["page"] for item in items] == [1, 31, 15]
    assert len(items) == 3 and sum(provider.output_budgets) <= 640
    assert "".join(item["text"] for item in stream if item["type"] == "delta") == (
        stream[-1]["text"]
    )


def test_real_html_quote_failure_is_terminal_before_error_and_retry_preserves_history(chat):
    client, engine, provider, workspace, _, conversation = chat
    fixture_path = Path(__file__).parent / "fixtures/rfc9110-overview-excerpts.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    html_source = ready_source(engine, workspace, [
        item["text"] for item in fixture["excerpts"]
    ], kind="url")
    with Session(engine) as db, db.begin():
        source = db.get(Source, html_source)
        source.original_url = source.final_url = fixture["source_url"]
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, html_source, 1)
    broken = True
    calls = 0

    async def html_provider(messages, result, *, schema=None, output_tokens=None):
        nonlocal calls
        calls += 1
        payload = json.loads(messages[-1]["content"])
        if broken and calls == 3:
            # Actual failed Qwen quotation: removing the parenthetical/alternative
            # and inserting a period must still be rejected, even if it sounds plausible.
            data = {"quote": "A server that responds with a final status code before reading "
                    "the entire request content SHOULD indicate whether it intends to "
                    "close the connection.", "meaning": "A plausible interpretation.",
                    "implication": "This could mislead a client."}
        else:
            assert payload["QUOTATIONS"]
            assert schema["properties"]["quote_id"]["enum"] == ["", *payload["QUOTATIONS"]]
            data = {"quote_id": next(iter(payload["QUOTATIONS"])),
                    "meaning": "The cited source explains an operational constraint.",
                    "implication": "This could help readers apply the stated rule."}
        result.text = json.dumps(data)
        yield result.text

    provider.stream = html_provider
    token = client.cookies.get(client.app.state.settings.cookie_name)

    async def receive():
        return {"type": "http.request", "body": b""}

    request = Request({"type": "http", "method": "POST", "path": "/", "app": client.app,
                       "headers": [(b"cookie", f"atlas_session={token}".encode())]}, receive)
    from scripts.evaluate_overview import HTML_QUESTION

    body = ChatInput(conversation_id=UUID(conversation), request_id=uuid4(),
                     question=HTML_QUESTION, source_ids=[html_source])
    with Session(engine) as db:
        turn_id = claim(db, request, workspace, body)

    async def fail_and_close_reader():
        stream = stream_events(request, workspace, body, turn_id)
        deltas = 0
        async for frame in stream:
            value = json.loads(frame.removeprefix("data: "))
            deltas += value["type"] == "delta"
            if value["type"] == "error":
                assert value["code"] == "invalid_citations" and deltas == 2
                with Session(engine) as db:
                    turn = db.get(ChatTurn, turn_id)
                    assert turn.status == "failed" and turn.completed_at is not None
                    assert turn.answer is None and turn.citation_count == 0
                # The frontend cancels its reader after this terminal frame.
                await stream.aclose()
                return
        pytest.fail("Missing terminal error")

    asyncio.run(fail_and_close_reader())
    broken = False
    retry = events(send(chat, source_ids=[str(html_source)], question=HTML_QUESTION))
    assert retry[-1]["type"] == "done" and retry[-1]["outcome"] == "overview"
    references = next(item["citations"] for item in retry if item["type"] == "citations")
    assert len(references) == 3
    assert all(
        item["kind"] == "url" and item["url"] == fixture["source_url"] for item in references
    )
    history = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"]
    assert [turn["status"] for turn in history] == ["failed", "complete"]
    assert history[0]["outcome"] == "invalid_citations" and history[0]["answer"] is None
    assert history[0]["citations"] == [] and history[1]["answer"] == retry[-1]["text"]


def test_retrieval_database_failure_is_terminal_and_does_not_expose_internal_text(
    chat, monkeypatch,
):
    from sqlalchemy.exc import DBAPIError

    def unavailable(*args, **kwargs):
        raise DBAPIError('private query', {}, Exception('private database details'))

    monkeypatch.setattr('atlas_api.chat_service.retrieve', unavailable)
    stream = events(send(chat))
    assert stream[-1]['type'] == 'error' and stream[-1]['code'] == 'retrieval_unavailable'
    assert 'private' not in json.dumps(stream)
    client, _, _, workspace, _, conversation = chat
    turn = client.get(f'/workspaces/{workspace}/conversations/{conversation}').json()['turns'][-1]
    assert turn['status'] == 'failed' and turn['answer'] is None and turn['citations'] == []

def test_revocation_before_answer_fragment_withholds_output(chat, monkeypatch):
    _, engine, provider, _, _, _ = chat

    def revoke():
        with Session(engine) as db, db.begin():
            db.execute(update(AuthSession).values(revoked_at=now()))

    # Hold the polling clock still so this tests the output boundary directly.
    monkeypatch.setattr("atlas_api.chat_service.monotonic", lambda: 0)
    provider.after_delta = revoke
    stream = events(send(chat))
    assert stream[-1]["type"] == "error"
    assert not any(item["type"] in {"delta", "citations", "done"} for item in stream)
    with Session(engine) as db:
        turn = db.scalar(select(ChatTurn))
        assert turn.status == "failed"
        assert turn.answer is None

def test_real_foreign_ids_are_rejected_across_workspace_routes(chat):
    client, engine, _, workspace, source, conversation = chat
    assert events(send(chat))[-1]["type"] == "done"
    with Session(engine) as db:
        chunk_id = db.scalar(select(SourceChunk.id).where(SourceChunk.source_id == source))
    with TestClient(client.app) as other:
        assert register(other, "m10-other@example.com").status_code == 201
        created = other.post("/workspaces", headers=HEADERS, json={"name": "Other workspace"})
        assert created.status_code == 201
        foreign = created.json()["id"]
        outside = ready_source(engine, UUID(foreign), ["Foreign private evidence."])
        own = f"/workspaces/{workspace}"
        outside_base = f"/workspaces/{foreign}"
        assert other.get(own).status_code == 404
        assert other.get(f"{own}/sources/{source}/chunks").status_code == 404
        assert other.get(f"{outside_base}/conversations/{conversation}").status_code == 404
        assert other.patch(f"{own}/conversations/{conversation}", headers=HEADERS,
                           json={"title": "Foreign write"}).status_code == 404
        assert other.request("DELETE", f"{own}/conversations/{conversation}",
                             headers=HEADERS, json={}).status_code == 404
        assert other.request("DELETE", f"{outside_base}/sources/{source}",
                             headers=HEADERS, json={}).status_code == 404
        assert other.post(f"{outside_base}/sources/{source}/reindex", headers=HEADERS,
                          json={}).status_code == 404
        assert other.get(f"{outside_base}/sources/{source}/chunks").status_code == 404
        response = client.post(f"{own}/search", headers=HEADERS, json={
            "query": "cache validators", "source_ids": [str(source), str(outside)],
        })
        assert response.status_code == 200
        assert {item["chunk_id"] for item in response.json()["items"]} == {str(chunk_id)}
        assert send(chat, source_ids=[str(source), str(outside)]).status_code == 404
