"""Service control-path tests use a CPU-model double; real weights are evaluated separately."""

import asyncio
import gc
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep
from types import SimpleNamespace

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


def test_disconnect_after_final_batch_cannot_return_a_success(client, monkeypatch):
    disconnected = False

    class InterruptedModel:
        def score(self, query, texts):
            nonlocal disconnected
            disconnected = True
            return [1.0] * len(texts)

    async def is_disconnected(_request):
        return disconnected

    client.app.state.model = InterruptedModel()
    monkeypatch.setattr(rerank_service.Request, "is_disconnected", is_disconnected)
    assert client.post("/rank", json=payload()).status_code == 499


@pytest.mark.parametrize("cancels", [1, 2, 3])
def test_cancelled_asgi_task_keeps_slot_until_its_cpu_batch_finishes(cancels):
    entered, release = Event(), Event()
    calls = []

    class RunningModel:
        def score(self, query, texts):
            calls.append(texts)
            entered.set()
            assert release.wait(3)
            return [1.0] * len(texts)

    class RequestDouble:
        async def is_disconnected(self):
            return False

    async def check():
        state = SimpleNamespace(slot=asyncio.Lock(), model=RunningModel())
        request = RequestDouble()
        request.app = SimpleNamespace(state=state)
        body = rerank_service.RankInput(**payload(["a", "b", "c"]))
        task = asyncio.create_task(rerank_service.rank(body, request))
        try:
            assert await anyio.to_thread.run_sync(entered.wait, 2)
            for _ in range(cancels):
                task.cancel()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert state.slot.locked()
                with pytest.raises(rerank_service.HTTPException, match="busy"):
                    await rerank_service.rank(body, request)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not state.slot.locked() and calls == [["a", "b"]]

    asyncio.run(check())


PRIVATE_MARKER = "PRIVATE_RERANK_INPUT_DO_NOT_LOG"


@pytest.mark.parametrize("error", [RuntimeError, LookupError, asyncio.CancelledError])
def test_batch_failure_is_sanitized_on_http_path(client, caplog, error):
    class BrokenModel:
        def score(self, query, texts):
            raise error(PRIVATE_MARKER)

    client.app.state.model = BrokenModel()
    response = client.post("/rank", json=payload())
    assert response.status_code == 503
    assert response.json() == {"detail": "Reranking is unavailable"}
    assert PRIVATE_MARKER not in response.text and PRIVATE_MARKER not in caplog.text
    category = "unexpected_model_error" if error is LookupError else "model_error"
    assert f"reranker_batch_failed category={category} size=1" in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    client.app.state.model = ModelDouble()
    assert client.post("/rank", json=payload()).status_code == 200


@pytest.mark.parametrize("cancels", [0, 1, 3])
def test_abandoned_failing_batch_reports_safely_and_releases_slot(cancels, caplog):
    entered, release = Event(), Event()
    calls = []

    class FailingModel:
        def score(self, query, texts):
            calls.append(texts)
            entered.set()
            assert release.wait(3)
            raise LookupError(PRIVATE_MARKER)

    class RequestDouble:
        disconnected = False

        async def is_disconnected(self):
            return self.disconnected

    async def check():
        loop = asyncio.get_running_loop()
        warnings = []
        loop.set_exception_handler(lambda _, context: warnings.append(
            (context["message"], str(context.get("exception", "")))
        ))
        state = SimpleNamespace(slot=asyncio.Lock(), model=FailingModel())
        request = RequestDouble()
        request.app = SimpleNamespace(state=state)
        body = rerank_service.RankInput(**payload(["a", "b", "c"]))

        async def serve():
            try:
                return await rerank_service.rank(body, request)
            except rerank_service.HTTPException as exc:
                assert PRIVATE_MARKER not in exc.detail
                assert exc.status_code == 499

        completed = asyncio.Event()
        task = asyncio.create_task(serve())
        task.add_done_callback(lambda _: completed.set())
        try:
            assert await anyio.to_thread.run_sync(entered.wait, 2)
            request.disconnected = True
            for _ in range(cancels):
                task.cancel()
                await asyncio.sleep(0)
            assert state.slot.locked()
            with pytest.raises(rerank_service.HTTPException, match="busy"):
                await rerank_service.rank(body, request)
        finally:
            release.set()
        await asyncio.wait_for(completed.wait(), 2)
        assert not state.slot.locked() and calls == [["a", "b"]]
        assert task.cancelled() == bool(cancels)
        # Exercise the loop's unhandled-task hook as an ASGI server would see it.
        del task
        gc.collect()
        await asyncio.sleep(0)
        assert all(PRIVATE_MARKER not in message + detail for message, detail in warnings)
        assert not warnings
        request.disconnected = False
        state.model = ModelDouble()
        assert (await rerank_service.rank(body, request))["scores"] == [1.0] * 3

    asyncio.run(check())
    assert PRIVATE_MARKER not in caplog.text
    assert "reranker_batch_failed category=unexpected_model_error size=2" in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize(
    "scores",
    [[1.0, 2.0], [float("nan")], [float("inf")], [True], ["not a score"],
     [10**400], [1e200], {"0": 1.0}, None],
)
def test_http_client_rejects_malformed_model_output(monkeypatch, scores):
    raw = json.dumps({"model": MODEL, "revision": REVISION, "scores": scores}).encode()
    mock_transport(monkeypatch, lambda _: httpx.Response(200, stream=httpx.ByteStream(raw)))
    with pytest.raises(RerankUnavailable, match="invalid_response"):
        HttpReranker("http://reranker:8002").score("Question", ["A passage."])


def mock_transport(monkeypatch, handler):
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))


@pytest.mark.parametrize("body", [b"malformed", b"[" * 1500, b" " * 4097])
def test_http_client_rejects_invalid_or_oversized_body(monkeypatch, body):
    mock_transport(monkeypatch, lambda _: httpx.Response(200, stream=httpx.ByteStream(body)))
    with pytest.raises(RerankUnavailable, match="invalid_response"):
        HttpReranker("http://reranker:8002").score("Question", ["A passage."])


@pytest.mark.parametrize("sync", [False, True])
@pytest.mark.parametrize("slow_headers", [False, True])
def test_total_deadline_stops_trickling_http_responses(monkeypatch, sync, slow_headers):
    monkeypatch.setattr("atlas_api.rerank_provider.TIMEOUT_SECONDS", 0.25)
    body = json.dumps({"model": MODEL, "revision": REVISION, "scores": [1.0]}).encode()
    headers = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n".encode()

    async def check():
        closed = asyncio.Event()

        async def trickle(reader, writer):
            try:
                request = await reader.readuntil(b"\r\n\r\n")
                length = next(line.split(b":")[1] for line in request.lower().splitlines()
                              if line.startswith(b"content-length:"))
                await reader.readexactly(int(length))
                writer.write(headers)
                if slow_headers:
                    for _ in range(9):
                        await asyncio.sleep(0.06)
                        writer.write(b"X-Test: trickle\r\n")
                        await writer.drain()
                    writer.write(b"\r\n" + body)
                else:
                    writer.write(b"\r\n")
                    for offset in range(0, len(body), 12):
                        await asyncio.sleep(0.06)
                        writer.write(body[offset : offset + 12])
                        await writer.drain()
                await writer.drain()
            except (ConnectionError, asyncio.IncompleteReadError):
                pass
            finally:
                writer.close()
                closed.set()

        server = await asyncio.start_server(trickle, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            provider = HttpReranker(f"http://127.0.0.1:{port}")
            try:
                with pytest.raises(RerankUnavailable, match="timeout"):
                    if sync:
                        await anyio.to_thread.run_sync(provider.score, "Question", ["Passage."])
                    else:
                        await provider.ascore("Question", ["Passage."])
            finally:
                await asyncio.wait_for(closed.wait(), 2)

    asyncio.run(check())


def test_http_client_timeout_and_empty_input(monkeypatch):
    assert HttpReranker("").score("Question", []) == []
    with pytest.raises(RerankUnavailable, match="not_configured"):
        HttpReranker("").score("Question", ["A passage."])

    def timeout(_request):
        raise httpx.ReadTimeout("private text must not escape")

    mock_transport(monkeypatch, timeout)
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
