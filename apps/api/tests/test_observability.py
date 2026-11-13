"""Check Atlas telemetry at the ASGI, retrieval, and export boundaries."""

import io
import json
import logging
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import event
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse
from test_auth_workspaces import HEADERS
from test_chat import chat, events, send  # noqa: F401, F811
from test_research_runs import Provider, research, start, work  # noqa: F401, F811
from test_semantic_search import query, search_stack  # noqa: F401
from test_source_ingestion import context  # noqa: F401

from atlas_api import telemetry
from atlas_api.hybrid_retrieval import rerank
from atlas_api.main import create_app
from atlas_api.models import now
from atlas_api.rerank_provider import RerankUnavailable
from atlas_api.research_models import ResearchLease, ResearchRun
from atlas_api.research_store import claim_next, finish, release
from atlas_api.retrieval import Passage, SearchResults


@pytest.fixture
def signals(monkeypatch):
    reader = InMemoryMetricReader()
    meters = MeterProvider(metric_readers=[reader])
    exporter = InMemorySpanExporter()
    traces = TracerProvider()
    traces.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_meter", meters.get_meter("test"))
    monkeypatch.setattr(telemetry, "_tracer", traces.get_tracer("test"))
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(telemetry.JsonFormatter())
    logger = logging.getLogger("atlas.telemetry")
    logger.addHandler(handler)
    try:
        yield reader, exporter, stream
    finally:
        logger.removeHandler(handler)
        meters.shutdown()
        traces.shutdown()


def points(reader, metric_name):
    return [
        point
        for resource in reader.get_metrics_data().resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == metric_name
        for point in metric.data.data_points
    ]


def test_http_correlation_templates_and_privacy(signals):
    reader, exporter, stream = signals
    app = create_app()

    @app.get("/test/items/{item_id}")
    def item(item_id: str):
        if item_id == "explode":
            logging.getLogger("atlas.telemetry").error("private exception diagnostic")
            raise RuntimeError("private exception sentinel")
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get("/test/items/private-path-sentinel?key=private-query-sentinel",
                              headers={"Authorization": "private-authorization-sentinel",
                                       "X-Request-ID": "private-inbound-id"})
        failure = client.get("/test/items/explode")
        missing = client.get("/private-unmatched-sentinel")
    assert response.status_code == 200
    assert failure.status_code == 500
    assert failure.json()["error"]["request_id"] == failure.headers["X-Request-ID"]
    assert missing.status_code == 404
    assert {p.attributes["route"] for p in points(reader, "atlas_http_requests")} == {
        "/test/items/{item_id}", "unmatched",
    }
    logs = [json.loads(line) for line in stream.getvalue().splitlines()]
    for result in (response, failure, missing):
        request_id = result.headers["X-Request-ID"]
        log = next(row for row in logs if row.get("request_id") == request_id)
        span = next(s for s in exporter.get_finished_spans()
                    if s.attributes["atlas.request_id"] == request_id)
        assert log["trace_id"] == f"{span.context.trace_id:032x}"
    exported = stream.getvalue() + str(reader.get_metrics_data()) + "".join(
        span.to_json() for span in exporter.get_finished_spans()
    )
    assert "private" not in exported


def test_rerank_failure_preserves_candidate_results(signals):
    reader, exporter, stream = signals

    class Broken:
        def score(self, query, texts):
            raise RerankUnavailable("timeout")

    item = Passage(
        chunk_id=uuid4(), source_id=uuid4(), title="private-source-sentinel",
        ordinal=0, kind="url", url=None, page_number=None, text="private-passage-sentinel",
        similarity=0.9,
        start_offset=0, end_offset=1,
    )
    original = SearchResults(items=[item], indexed_sources=1, incomplete_sources=0)
    result = rerank("private-prompt-sentinel", original, Broken())
    assert result.items == original.items
    assert result.rerank_status == "timeout"
    assert [p.attributes for p in points(reader, "atlas_operations")] == [
        {"operation": "reranking", "outcome": "fallback"},
    ]
    exported = stream.getvalue() + str(reader.get_metrics_data()) + "".join(
        span.to_json() for span in exporter.get_finished_spans()
    )
    assert "private" not in exported


@pytest.mark.parametrize("outcome", ["success", "failure", "cancelled", "disconnected"])
def test_http_200_stream_has_one_terminal_outcome(signals, outcome):
    reader, _, _ = signals
    app = create_app()

    @app.get("/test/stream")
    def stream(request: Request):
        request.state.chat_turn_id = uuid4()

        async def body():
            yield "metadata"
            request.state.chat_outcome = outcome
            yield "terminal"

        return StreamingResponse(body())

    with TestClient(app) as client:
        response = client.get("/test/stream")
    assert response.status_code == 200
    terminal = points(reader, "atlas_chat_streams")
    assert [(p.attributes["outcome"], p.value) for p in terminal] == [(outcome, 1)]


def test_actual_chat_reports_success_and_post_200_failure(signals, chat):  # noqa: F811
    reader, exporter, stream = signals
    assert events(send(chat, question="How does cache validation work?"))[-1]["type"] == "done"
    chat[2].error = "interrupted"
    assert events(send(chat, question="How does cache validation work?"))[-1]["type"] == "error"
    assert {p.attributes["outcome"]: p.value for p in points(reader, "atlas_chat_streams")} == {
        "success": 1, "failure": 1,
    }
    assert sum(p.count for p in points(reader, "atlas_chat_first_output")) >= 1
    exported = stream.getvalue() + "".join(span.to_json() for span in exporter.get_finished_spans())
    assert "How does cache validation work?" not in exported


def test_actual_research_terminal_outcomes_and_stages(signals, research):  # noqa: F811
    reader, _, _ = signals
    client, engine, base, selected, _ = research
    provider = Provider()
    completed = start(client, base, selected)
    assert claim_next(engine, provider.identity()) == completed
    work(client, engine, completed, provider)
    assert client.get(f"{base}/{completed}").json()["status"] == "completed"
    cancelled = start(client, base, selected)
    assert claim_next(engine, provider.identity()) == cancelled
    response = client.post(f"{base}/{cancelled}/cancel", headers=HEADERS, json={})
    assert response.json()["status"] == "cancelled"
    with Session(engine) as db:
        assert db.get(ResearchLease, cancelled) is not None
    work(client, engine, cancelled, provider)
    with Session(engine) as db:
        assert db.get(ResearchLease, cancelled) is None
    assert {p.attributes["outcome"]: p.value for p in points(reader, "atlas_research_runs")} == {
        "completed": 1, "cancelled": 1,
    }
    assert {p.attributes["job_kind"]: p.count for p in points(reader, "atlas_queue_wait")}[
        "research"
    ] == 2
    stages = {p.attributes["operation"] for p in points(reader, "atlas_operation_duration")}
    assert {"research_planning", "research_retrieving", "research_synthesizing"} <= stages

@pytest.mark.parametrize("path", ["search", "chat"])
def test_one_query_embedding_emits_one_span_counter_and_duration(
    signals, chat, monkeypatch, path,  # noqa: F811
):
    reader, exporter, _ = signals
    client, _, _, workspace, _, _ = chat
    provider = client.app.state.embedding_provider
    encode = provider.encode_query
    calls = []

    def record_call(question):
        calls.append(question)
        return encode(question)

    monkeypatch.setattr(provider, "encode_query", record_call)
    if path == "search":
        assert query(client, workspace).status_code == 200
    else:
        assert events(send(chat))[-1]["type"] == "done"

    assert len(calls) == 1
    assert sum(span.name == "query_embedding" for span in exporter.get_finished_spans()) == 1
    counters = [p.value for p in points(reader, "atlas_operations")
                if p.attributes["operation"] == "query_embedding"]
    durations = [p.count for p in points(reader, "atlas_operation_duration")
                 if p.attributes["operation"] == "query_embedding"]
    assert counters == [1]
    assert durations == [1]

@pytest.mark.parametrize(
    "path, initial, terminal",
    [
        ("finish", "planning", "completed"),
        ("cancel", "planning", "cancelled"),
        ("release", "planning", "failed"),
        ("expire", "queued", "expired"),
    ],
)
def test_research_terminal_event_requires_commit(signals, research, path, initial, terminal):  # noqa: F811
    reader, _, stream = signals
    client, engine, base, selected, _ = research
    identity = Provider().identity()
    run_id = start(client, base, selected)
    if path == "expire":
        with Session(engine) as db, db.begin():
            db.get(ResearchRun, run_id).deadline = now() - timedelta(seconds=1)
    else:
        assert claim_next(engine, identity) == run_id
    with Session(engine) as db:
        workspace_id = db.get(ResearchRun, run_id).workspace_id

    def apply_transition():
        if path == "finish":
            finish(engine, run_id, workspace_id, [], {"fixture": "report"}, insufficient=False)
        elif path == "release":
            assert release(engine, run_id, "worker_error") == terminal
        elif path == "expire":
            assert claim_next(engine, identity) is None
        else:
            return client.post(f"{base}/{run_id}/cancel", headers=HEADERS, json={})

    def fail_commit(db):
        db.flush()
        raise RuntimeError("forced commit failure")

    event.listen(Session, "before_commit", fail_commit)
    try:
        if path == "cancel":
            assert apply_transition().status_code == 500
        else:
            with pytest.raises(RuntimeError, match="forced commit failure"):
                apply_transition()
    finally:
        event.remove(Session, "before_commit", fail_commit)

    assert points(reader, "atlas_research_runs") == []
    assert "research.terminal" not in stream.getvalue()
    with Session(engine) as db:
        run = db.get(ResearchRun, run_id)
        assert run.status == initial
        assert run.report is None

    response = apply_transition()
    if path == "cancel":
        assert response.status_code == 200
    counters = points(reader, "atlas_research_runs")
    assert [(p.attributes["outcome"], p.value) for p in counters] == [(terminal, 1)]
    logs = [json.loads(line) for line in stream.getvalue().splitlines()]
    terminals = [log for log in logs if log["event"] == "research.terminal"]
    assert [(log["operation_id"], log["outcome"]) for log in terminals] == [
        (str(run_id), terminal),
    ]
    with Session(engine) as db:
        run = db.get(ResearchRun, run_id)
        assert run.status == ("failed" if path == "expire" else terminal)
        if path == "finish":
            assert run.report == {"fixture": "report"}
