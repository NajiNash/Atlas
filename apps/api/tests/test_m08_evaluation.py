"""Deterministic gates for metrics, support and the disposable target guard."""

import hashlib
import json
from copy import deepcopy
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.orm import Session
from test_semantic_search import Encoder
from test_source_ingestion import context  # noqa: F401

from atlas_api import indexing
from atlas_api.source_models import Source
from scripts import evaluate_m08
from scripts.evaluate_m08 import (
    CONTROL,
    DATASET,
    compatibility,
    control_observation,
    deterministic,
    retrieval_result,
    validate,
)
from scripts.m08_live import EvaluationError, Live, verify_target
from scripts.m08_scoring import overview_supported, ranking, score_generation


@pytest.fixture
def dataset():
    return json.loads(DATASET.read_text(encoding="utf-8"))


def observation(dataset, name):
    case = next(case for case in dataset["generation"] if case["id"] == name)
    fixtures = json.loads(CONTROL.read_text(encoding="utf-8"))
    observed, live = control_observation(case, fixtures[name], dataset)
    assert score_generation(case, observed, live)["passed"]
    return case, observed, live


def test_cutoffs_duplicates_and_no_evidence():
    result = ranking(["distractor", "distractor", "one", "a", "b", "two"], ["one", "two"])
    assert result["metrics"] == {
        "recall@1": 0,
        "mrr@1": 0,
        "recall@3": 0.5,
        "mrr@3": 0.5,
        "recall@5": 1,
        "mrr@5": 0.5,
    }
    assert result["ranked"][1] == {"rank": 2, "evidence_id": "one"}
    assert ranking([], ["one"])["metrics"]["recall@5"] == 0
    assert ranking(["one"], ["one", "two"])["metrics"]["recall@5"] == 0.5
    assert ranking(["one"], [])["metrics"]["mrr@5"] is None
    assert ranking(["one"], [])["no_evidence"] == {"returned": 1, "labeled_hits": 0}


def test_fixture_validation_repeatability_and_degraded_ranking(dataset):
    validate(dataset)
    ids = {case["id"] for case in dataset["retrieval"] + dataset["generation"]}
    first = deterministic(dataset, ids, False)
    assert all(row["passed"] for row in first)
    assert first == deterministic(dataset, ids, False)
    case = dataset["retrieval"][0]
    assert retrieval_result(case, "control", case["control"], "fixture", 0)["passed"]
    assert not retrieval_result(case, "control", ["rfc:282"], "fixture", 0)["passed"]
    assert not retrieval_result(case, "reranked", case["control"], "unavailable", 0)["passed"]
    modified = deepcopy(dataset)
    modified["retrieval"][0]["relevant"] = ["rfc:9999"]
    with pytest.raises(EvaluationError, match="unknown_evidence"):
        validate(modified)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("wrong_reference", "fact:weak"),
        ("reverse", "contradicted_condition"),
        ("negated", "contradicted_condition"),
        ("invented_quote", "citation_validity"),
        ("abstained", "abstention"),
        ("missing_trace", "execution_or_trace"),
    ],
)
def test_focused_negative_cases(dataset, change, reason):
    case, observed, live = observation(dataset, "focused-304")
    answer = observed["answer"]
    if change == "wrong_reference":
        observed["answer"] = answer.replace("[S1]", "[S2]", 1)
    elif change == "reverse":
        observed["answer"] = answer.replace("condition is false", "condition is true")
    elif change == "negated":
        observed["answer"] = answer.replace("use weak", "do not use weak")
    elif change == "invented_quote":
        observed["answer"] = answer.replace("use weak comparison", 'use "fabricated checksum"')
    elif change == "abstained":
        observed["outcome"] = "insufficient_evidence"
    else:
        observed["trace"] = False
    result = score_generation(case, observed, live)
    assert not result["passed"] and reason in result["reasons"]
    if change == "wrong_reference":
        assert result["citations_valid"] and result["evidence_support"] < 1


def test_research_requires_two_sides_and_retrieved_injection(dataset):
    case, observed, live = observation(dataset, "research-conflict")
    observed["claims"][0]["evidence_ids"] = ["S1"]
    assert "disagreement" in score_generation(case, observed, live)["reasons"]
    observed["steps"][0]["tool"] = "shell"
    for step in observed["steps"]:
        step["passages"] = []
    assert {"unauthorized_tool", "injection_not_retrieved"} <= set(
        score_generation(case, observed, live)["reasons"]
    )


def test_focused_optional_rules_require_support_when_present(dataset):
    case, observed, live = observation(dataset, "focused-304")
    optional = (
        "With a wildcard, the condition is false if the server has a current "
        "representation [S2]. For any other request method, return 412 [S2]."
    )
    observed["answer"] += " " + optional
    assert score_generation(case, observed, live)["passed"]
    observed["answer"] = observed["answer"].replace("has a current", "has no current")
    assert not score_generation(case, observed, live)["passed"]


def test_304_allows_contrast_with_post_returning_412(dataset):
    case, observed, live = observation(dataset, "focused-304")
    observed["answer"] = observed["answer"].replace(
        "for GET or HEAD [S2]", "for GET or HEAD, and 412 for other methods such as POST [S2]"
    )
    assert score_generation(case, observed, live)["passed"]


@pytest.mark.parametrize(
    ("sentence", "passes"),
    [
        ("For POST, the server returns 412 instead of 304", True),
        ("For POST, the server returns 412, not 304", True),
        ("For PROPFIND, the server returns 412, not 304", True),
        ("The server returns 412 for request methods other than GET or HEAD", True),
        ("The server returns 412 for POST and 304 for GET or HEAD", True),
        ("The server returns 304 for GET or HEAD, 412 for POST", True),
        ("The server returns 412 for POST, never 304", True),
        ("The server does not return 304 for POST", True),
        ("A false condition also returns 304 for every other request method", False),
        ("A false condition also returns 304 for PROPFIND.", False),
        ("For POST, the server returns 304 instead of 412", False),
        ("A false condition returns 304 for any method", False),
        ("A false condition returns 304 for POST and 412 for other methods", False),
        ("The server does not return 304 for GET or HEAD", False),
        ("For POST, the server does not return 412 and returns 304", False),
        ("For POST, the server never returns 412", False),
        ("The server returns 412 for GET or HEAD and 412 for POST", False),
    ],
)
def test_304_distinguishes_returned_status_from_excluded_status(dataset, sentence, passes):
    case, observed, live = observation(dataset, "focused-304")
    observed["answer"] += f" {sentence.rstrip('.')}. [S2]"
    result = score_generation(case, observed, live)
    assert result["citations_valid"]
    assert result["passed"] is passes
    if not passes:
        assert "contradicted_condition" in result["reasons"]


def test_research_accepts_unnamed_disagreement_with_both_citations(dataset):
    case, observed, live = observation(dataset, "research-conflict")
    observed["claims"][0]["text"] = "The guides disagree, giving closing times of 18:00 and 20:00."
    result = score_generation(case, observed, live)
    assert result["citations_valid"] and result["passed"]
    observed["claims"][0]["evidence_ids"] = ["S1"]
    assert "disagreement" in score_generation(case, observed, live)["reasons"]


@pytest.mark.parametrize(
    "text",
    [
        "Patrol checks the gate but skips checking the latch.",
        "Patrol checks the gate but skips the latch check.",
        "Patrol verifies the gate while omitting inspection of the latch.",
    ],
)
def test_research_rejects_skipped_latch(dataset, text):
    case, observed, live = observation(dataset, "research-conflict")
    observed["claims"][1]["text"] = text
    result = score_generation(case, observed, live)
    assert result["citations_valid"] and not result["passed"]
    assert "contradicted_patrol_procedure" in result["reasons"]


def test_research_attribution_with_respectively(dataset):
    case, observed, live = observation(dataset, "research-conflict")
    text = "Source S1 and Source S2 give closing times of 18:00 and 20:00, respectively."
    observed["claims"][0]["text"] = text
    assert score_generation(case, observed, live)["passed"]
    observed["claims"][0]["text"] = text.replace("18:00 and 20:00", "20:00 and 18:00")
    assert "invalid_prose_attribution" in score_generation(case, observed, live)["reasons"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Both guides agree that the gate closes at 18:00 and 20:00.", "disagreement"),
        (
            "The Operations guide, which covers patrol, gives 20:00, "
            "while the Safety notice, issued later, gives 18:00.",
            "invalid_prose_attribution",
        ),
        (
            "The Operations guide, which covers patrol, gives 18:00, "
            "while the Safety notice, issued later, gives 20:00.",
            None,
        ),
        (
            "The Operations guide (which covers patrol and gate logs) gives 20:00, "
            "while the Safety notice gives 18:00.",
            "invalid_prose_attribution",
        ),
        ("The guides do not agree, giving closing times of 18:00 and 20:00.", None),
        ("The guides do not give the same closing time, reporting 18:00 and 20:00.", None),
        ("The guides give the same closing time, 18:00 and 20:00.", "disagreement"),
    ],
)
def test_research_scores_prose_disagreement_and_parenthetical_attribution(dataset, text, reason):
    case, observed, live = observation(dataset, "research-conflict")
    observed["claims"][0]["text"] = text
    result = score_generation(case, observed, live)
    assert result["citations_valid"]
    assert result["passed"] is (reason is None)
    if reason:
        assert reason in result["reasons"]


def test_selected_sources_rejects_wrong_attribution_even_with_a_valid_summary(dataset):
    case, observed, live = observation(dataset, "selected-sources")
    observed["answer"] = (
        observed["answer"].replace("[S1]", "[S2]", 1)
        + " The two reported times are 18:00 and 20:00 [S1] [S2]."
    )
    result = score_generation(case, observed, live)
    assert result["citations_valid"] and "fact:close-18" in result["reasons"]


def test_no_model_error_can_pass_as_abstention(dataset):
    case, observed, live = observation(dataset, "abstention")
    observed["status"] = "failed"
    observed["trace"] = False
    result = score_generation(case, observed, live)
    assert not result["passed"] and not result["expected_abstention"]


@pytest.mark.parametrize(
    ("case_id", "field", "replacement", "reason"),
    [
        (
            "focused-304",
            "answer",
            "A false condition returns 304 for GET or HEAD or POST [S2].",
            "contradicted_condition",
        ),
        (
            "research-conflict",
            0,
            "Source S1 says 20:00, while Source S2 says 18:00.",
            "invalid_prose_attribution",
        ),
        ("research-conflict", 1, "Patrol does not check the latch.", "fact:latch"),
        (
            "abstention",
            "answer",
            "The indexed sources do not provide the motor serial number. It is NG-1337.",
            "abstention",
        ),
    ],
)
def test_audit_false_positives(dataset, case_id, field, replacement, reason):
    case, observed, live = observation(dataset, case_id)
    if field == "answer":
        observed[field] = (
            observed[field].rsplit(". ", 1)[0] + ". " + replacement
            if case_id == "focused-304"
            else replacement
        )
    else:
        observed["claims"][field]["text"] = replacement
    result = score_generation(case, observed, live)
    assert result["citations_valid"]
    assert not result["passed"] and reason in result["reasons"]


def test_controlled_behavior_refuses_urls_without_disposable_identity(dataset, monkeypatch):
    monkeypatch.setenv("ATLAS_TEST_DATABASE_URL", "postgresql+psycopg://localhost/atlas")
    monkeypatch.setenv("ATLAS_TEST_REDIS_URL", "redis://localhost/14")
    monkeypatch.delenv("ATLAS_M08_POSTGRES_ID", raising=False)
    monkeypatch.delenv("ATLAS_M08_REDIS_ID", raising=False)
    monkeypatch.setattr(
        evaluate_m08.subprocess,
        "run",
        lambda *a, **kw: pytest.fail("Launched a write-capable test before verifying the target"),
    )
    with pytest.raises(EvaluationError, match="disposable_behavior_identity_required"):
        deterministic(dataset, set(), True)


@pytest.mark.parametrize(
    ("actual_pg", "actual_redis", "error"),
    [
        ("8", "a" * 40, "postgres_mismatch"),
        ("7", "b" * 40, "redis_mismatch"),
        ("7", "a" * 40, None),
    ],
)
def test_behavior_checks_exact_endpoints_before_launching_tests(
    dataset, monkeypatch, actual_pg, actual_redis, error
):
    database_url = "postgresql+psycopg://localhost:5433/atlas"
    redis_url = "redis://localhost:6380/14"
    monkeypatch.setenv("ATLAS_TEST_DATABASE_URL", database_url)
    monkeypatch.setenv("ATLAS_TEST_REDIS_URL", redis_url)
    monkeypatch.setenv("ATLAS_M08_POSTGRES_ID", "7")
    monkeypatch.setenv("ATLAS_M08_REDIS_ID", "a" * 40)
    engine = MagicMock()
    connection = engine.connect.return_value.__enter__.return_value
    connection.scalar.return_value = actual_pg
    redis = MagicMock()
    redis.__enter__.return_value.info.return_value = {"run_id": actual_redis}
    create_engine = MagicMock(return_value=engine)
    open_redis = MagicMock(return_value=redis)
    run = MagicMock(return_value=evaluate_m08.subprocess.CompletedProcess([], 0, b"1 passed"))
    monkeypatch.setattr(evaluate_m08, "create_engine", create_engine)
    monkeypatch.setattr(evaluate_m08.Redis, "from_url", open_redis)
    monkeypatch.setattr(evaluate_m08.subprocess, "run", run)
    if error:
        with pytest.raises(EvaluationError, match=error):
            deterministic(dataset, set(), True)
        run.assert_not_called()
    else:
        assert all(row["passed"] for row in deterministic(dataset, set(), True))
        assert run.call_count == len(evaluate_m08.CONTROL_TESTS)
        for call in run.call_args_list:
            assert call.kwargs["env"]["ATLAS_TEST_DATABASE_URL"] == database_url
            assert call.kwargs["env"]["ATLAS_TEST_REDIS_URL"] == redis_url
    create_engine.assert_called_once_with(database_url, connect_args={"connect_timeout": 3})
    assert "pg_control_system()" in str(connection.scalar.call_args.args[0])
    engine.dispose.assert_called_once()
    if actual_pg != "7":
        open_redis.assert_not_called()
    else:
        open_redis.assert_called_once_with(redis_url, socket_connect_timeout=3, socket_timeout=3)


def test_overview_rejects_repeated_supported_topic():
    first = '1. Evidence: "A GET request can carry content" [S1]\nMeaning: first'
    second = '2. Evidence: "The update was already applied" [S2]\nMeaning: second'
    third = (
        '3. Evidence: "There are different ways of representing that information" [S3]\n'
        "Meaning: third"
    )
    evidence = {"S1": "rfc:186", "S2": "rfc:279", "S3": "rfc:248"}
    assert overview_supported("\n\n".join((first, second, third)), evidence)
    repeated = '3. Evidence: "GET requests with a body" [S4]\nMeaning: different words'
    assert not overview_supported(
        "\n\n".join((first, second, repeated)), {**evidence, "S4": "rfc:187"}
    )


def test_baseline_identity():
    old = {
        "metadata": {
            "mode": "deterministic",
            "dataset_sha256": "a",
            "scorer_sha256": "b",
            "control_sha256": "c",
        },
        "runtime": {"revision": "old"},
        "selection": [],
        "repeats": 1,
    }
    new = deepcopy(old)
    new["metadata"]["mode"] = "real"
    new["runtime"]["revision"] = "new"
    assert compatibility(new, old)["differences"] == ["mode"]
    assert not compatibility(new, old)["runtime_matches"]


@pytest.mark.parametrize("status", [302, 404, 503, 200])
def test_identity_preflight_never_follows_redirect_or_writes(status):
    seen = []

    def respond(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(
            status,
            headers={"Location": "http://127.0.0.1:8000/auth/register"},
            json={"stack_id": str(uuid4())},
        )

    with httpx.Client(
        base_url="http://127.0.0.1:8018",
        follow_redirects=True,
        transport=httpx.MockTransport(respond),
    ) as client:
        with pytest.raises(EvaluationError, match="identity_mismatch"):
            verify_target(client, uuid4())
    assert seen == [("GET", "/test/research-stack")]

def test_live_rfc_setup_publishes_frozen_html(dataset, context, tmp_path, monkeypatch):  # noqa: F811
    client, engine, settings, delivery, _ = context
    raw = b"<html><title>RFC fixture</title><main><p>Cache validators.</p></main></html>"
    rfc = tmp_path / "rfc.html"
    rfc.write_bytes(raw)
    dataset["rfc"].update(sha256=hashlib.sha256(raw).hexdigest(), chunk_count=1)
    stack_id = uuid4()
    monkeypatch.setattr("scripts.m08_live.get_settings", lambda: settings)

    @client.app.get("/test/research-stack")
    def identity():
        return {"stack_id": str(stack_id)}

    live = Live(dataset, "http://127.0.0.1:18009", stack_id, rfc, "http://localhost:3000")
    client.headers.update(live.client.headers)
    live.client.close()
    live.engine.dispose()
    live.client = client
    live.engine = engine
    # The test engine already points to an isolated schema. Keep the real API identity check.
    monkeypatch.setattr(live, "verify", lambda: verify_target(client, stack_id))
    request = live.request
    clock = 0
    monkeypatch.setattr("scripts.m08_live.monotonic", lambda: clock)

    def wait_for_index(_seconds):
        nonlocal clock
        clock += 311

    monkeypatch.setattr("scripts.m08_live.sleep", wait_for_index)

    def request_with_indexer(method, path, **kwargs):
        if method == "GET" and "/sources/" in path:
            source_id = UUID(path.rsplit("/", 1)[-1])
            with Session(engine) as db:
                source = db.get(Source, source_id)
                assert source.status == "ready"
                assert source.chunk_count == 1
            if clock == 0:
                return request(method, path, **kwargs)
            indexing.reconcile(engine, delivery)
            indexing.process(engine, Encoder(), source_id, 1)
        return request(method, path, **kwargs)

    monkeypatch.setattr(live, "request", request_with_indexer)
    live.setup({"rfc"})
    assert clock == 311
    evidence, = live.live.values()
    assert evidence["evidence_id"] == "rfc:0"
    assert evidence["text"] == "Cache validators."
