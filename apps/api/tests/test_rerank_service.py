"""Service control-path tests use a CPU-model double; real weights are evaluated separately."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from atlas_api.rerank_profile import MAX_CANDIDATES, MODEL, REVISION
from atlas_api.rerank_provider import HttpReranker, RerankUnavailable, ThreadReranker
from inference import rerank_service


class ModelDouble:
    def score(self, query, texts):
        return [float(len(text)) for text in texts]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(rerank_service, "LocalReranker", ModelDouble)
    with TestClient(rerank_service.app) as client:
        yield client


def payload(texts=None):
    return {"revision": REVISION, "query": "A bounded question", "texts": texts or ["A passage."]}


def test_pinned_model_contract_bounds_and_batch_order(client):
    assert client.get("/ready").json() == {"model": MODEL, "revision": REVISION}
    texts = [f"Passage {'x' * i}." for i in range(MAX_CANDIDATES)]
    assert client.post("/rank", json=payload(texts)).json()["scores"] == list(
        map(float, map(len, texts))
    )
    assert client.post("/rank", json=payload(texts + ["overflow"])).status_code == 422
    assert client.post("/rank", json=dict(payload(), revision="different")).status_code == 409
    for bad in ({"texts": []}, {"texts": ["x" * 4001]}, {"query": "x" * 501}, {"extra": "no"}):
        assert client.post("/rank", json={**payload(), **bad}).status_code == 422


def test_busy_service_does_not_queue_and_health_stays_responsive(client):
    entered, release = Event(), Event()

    class SlowModel:
        def score(self, query, texts):
            entered.set()
            assert release.wait(3)
            return [1.0] * len(texts)

    client.app.state.model = SlowModel()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/rank", json=payload())
        try:
            assert entered.wait(2)
            assert client.get("/ready").status_code == 200
            assert client.post("/rank", json=payload()).status_code == 503
        finally:
            release.set()
        assert pending.result().status_code == 200
    assert client.post("/rank", json=payload()).status_code == 200


def test_deadline_stops_future_batches_and_failure_releases_capacity(client, monkeypatch):
    monkeypatch.setattr(rerank_service, "TIMEOUT_SECONDS", 0.55)

    class SlowBatch:
        def score(self, query, texts):
            sleep(0.07)
            return [1.0] * len(texts)

    client.app.state.model = SlowBatch()
    assert client.post("/rank", json=payload(["a"] * 12)).status_code == 503
    client.app.state.model = ModelDouble()
    assert client.post("/rank", json=payload()).status_code == 200


def test_disconnected_request_runs_no_new_model_batches(client, monkeypatch):
    async def disconnected(_request):
        return True

    monkeypatch.setattr(rerank_service.Request, "is_disconnected", disconnected)
    assert client.post("/rank", json=payload()).status_code == 499


@pytest.mark.parametrize("scores", [[1.0, 2.0], [float("nan")], [True], ["not a score"]])
def test_http_client_rejects_malformed_model_output(monkeypatch, scores):
    def response(*args, **kwargs):
        # JSON encoding itself rejects NaN; use a response-like object instead.
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"model": MODEL, "revision": REVISION, "scores": scores}

        return Response()

    monkeypatch.setattr(httpx, "post", response)
    with pytest.raises(RerankUnavailable):
        HttpReranker("http://reranker:8002").score("Question", ["A passage."])


def test_http_client_timeout_and_empty_input(monkeypatch):
    assert HttpReranker("").score("Question", []) == []
    with pytest.raises(RerankUnavailable, match="not_configured"):
        HttpReranker("").score("Question", ["A passage."])

    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("private text must not escape")

    monkeypatch.setattr(httpx, "post", timeout)
    with pytest.raises(RerankUnavailable, match="timeout"):
        HttpReranker("http://reranker:8002").score("Question", ["A passage."])


def test_request_cancellation_closes_upstream_reranking_without_waiting_for_timeout():
    closed = []

    class PendingProvider:
        async def ascore(self, query, texts):
            try:
                await anyio.sleep(5)
            finally:
                closed.append(True)

    async def cancel():
        with anyio.move_on_after(0.05) as scope:
            await anyio.to_thread.run_sync(
                ThreadReranker(PendingProvider()).score, "Question", ["A passage."]
            )
        assert scope.cancel_called

    asyncio.run(cancel())
    assert closed == [True]
