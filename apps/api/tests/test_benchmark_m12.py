"""Safety and report contracts for the opt-in M12 benchmark."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from scripts.benchmark_m12 import Benchmark, attempt, summarize
from scripts.m08_live import EvaluationError


def test_alternate_frontend_pointing_to_wrong_api_stops_before_writes(monkeypatch):
    stack_id = uuid4()
    args = SimpleNamespace(
        proxy="http://localhost:13142/api/atlas",
        api_url="http://localhost:18142",
        stack_id=stack_id,
        rfc_html=Path("unused"),
        origin="http://localhost:13142",
        postgres_id="123",
        redis_id="a" * 40,
    )
    benchmark = Benchmark({}, args)
    benchmark.client.close()
    requests = []

    def respond(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(200, json={"stack_id": str(uuid4())})

    benchmark.client = httpx.Client(base_url=args.proxy, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(benchmark.engine, "connect", lambda: pytest.fail("Reached database"))
    try:
        with pytest.raises(EvaluationError, match="disposable_api_identity_mismatch"):
            benchmark.setup({"rfc"})
        assert requests == [("GET", "/api/atlas/test/research-stack")]
    finally:
        benchmark.close()


def test_report_counts_timeout_unavailable_and_single_sample():
    rows = [{"stage": "chat", "passed": None, "seconds": None}]

    def timeout():
        raise httpx.ReadTimeout("must not reach the report")

    attempt(rows, "timeout", "chat", timeout)
    attempt(rows, "valid", "chat", lambda: {"passed": True, "seconds": 2.0})
    assert rows[1]["reasons"] == ["ReadTimeout"]
    assert summarize(rows) == {
        "chat": {
            "samples": 3,
            "passed": 1,
            "failed": 1,
            "unavailable": 1,
            "timed_successes": 1,
            "median_seconds": 2.0,
            "range_seconds": [2.0, 2.0],
        }
    }
    assert summarize(rows[:2])["chat"]["median_seconds"] is None
