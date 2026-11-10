import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from atlas_api.chat_contracts import ChatInput
from atlas_api.search_routes import SearchInput
from scripts.evaluate_retrieval import metrics


@pytest.mark.parametrize("query", ["\x00", "\ud800"])
def test_invalid_database_unicode_is_rejected_before_retrieval_or_chat_claim(query):
    with pytest.raises(ValidationError):
        SearchInput(query=query)
    with pytest.raises(ValidationError):
        ChatInput(question=query, conversation_id=uuid4(), request_id=uuid4())


def test_binary_relevance_metrics_credit_all_relevant_passages_and_penalize_rank():
    measured = metrics(["noise", "a", "unrelated", "b"], ["a", "b"])
    assert measured["recall_at_5"] == 1
    assert measured["mrr"] == 0.5
    assert measured["ndcg_at_5"] == pytest.approx(0.6509209298)
    missed = metrics(["noise"], ["a", "b"])
    assert missed == {"recall_at_5": 0, "mrr": 0, "ndcg_at_5": 0}


def test_frozen_m05_baseline_corpus_and_relevance_labels_have_not_changed():
    path = Path(__file__).parents[1] / "evaluation/retrieval-v1.json"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "68c53695a0225a16ca81d1f3902d0067b564bd01f70759e56df613ebfb240219"
    )
    corpus = json.loads(raw)
    assert len(corpus["passages"]) == 37 and len(corpus["queries"]) == 36
    assert sum(not query["relevant"] for query in corpus["queries"]) == 3
    for query in corpus["queries"]:
        assert set(query["relevant"]) <= corpus["passages"].keys()
