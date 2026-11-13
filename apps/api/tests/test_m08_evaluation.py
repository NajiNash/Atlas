"""Deterministic gates for metrics, support and the disposable target guard."""

import json
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from scripts.evaluate_m08 import (
    CONTROL,
    DATASET,
    compatibility,
    control_observation,
    deterministic,
    retrieval_result,
    validate,
)
from scripts.m08_live import EvaluationError, verify_target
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
