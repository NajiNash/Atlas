"""Evaluate the pinned CPU model and check its tokenizer and vector contract."""

import json
from pathlib import Path
from statistics import mean
from time import perf_counter

import numpy as np

from atlas_api.embedding_profile import BATCH_SIZE, QueryTooLong
from inference.service import LocalEncoder


def main() -> None:
    started = perf_counter()
    encoder = LocalEncoder()
    data = json.loads(Path(__file__).with_name("evaluation.json").read_text(encoding="utf-8"))
    names, texts = zip(*data["passages"].items(), strict=True)
    overlong = "habitat " * 600
    segments = encoder.segments(overlong)
    assert encoder.token_count(overlong) > encoder.profile.max_tokens
    assert len(segments) > 1 and "".join(segments) == overlong
    assert all(encoder.token_count(segment) <= encoder.profile.max_tokens for segment in segments)
    try:
        encoder.encode_query(overlong)
    except QueryTooLong:
        pass
    else:
        raise AssertionError("Oversized queries must not be silently truncated")

    vectors = np.array([
        vector
        for offset in range(0, len(texts), BATCH_SIZE)
        for vector in encoder.encode_documents(list(texts[offset:offset + BATCH_SIZE]))
    ])
    long_vector = encoder.encode_documents([overlong])[0]
    assert len(long_vector) == vectors.shape[1] == encoder.profile.dimensions
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=0.002)
    assert np.isclose(np.linalg.norm(long_vector), 1, atol=0.002)

    recall, reciprocal_ranks, top_one = [], [], []
    unmatched = []
    for query in data["queries"]:
        query_vector = encoder.encode_query(query["text"])
        assert np.isclose(np.linalg.norm(query_vector), 1, atol=0.002)
        scores = vectors @ query_vector
        ranked = sorted(range(len(names)), key=lambda index: (-scores[index], names[index]))
        relevant = set(query["relevant"])
        if not relevant:
            unmatched.append(round(float(scores[ranked[0]]), 4))
            continue
        ranked_ids = [names[index] for index in ranked]
        recall.append(len(relevant.intersection(ranked_ids[:5])) / len(relevant))
        reciprocal_ranks.append(1 / next(
            position for position, name in enumerate(ranked_ids, 1) if name in relevant
        ))
        top_one.append(ranked_ids[0] in relevant)
    print(json.dumps({
        "revision": encoder.profile.revision,
        "profile": encoder.profile.fingerprint,
        "passages": len(names),
        "labeled_queries": len(recall),
        "irrelevant_queries": len(unmatched),
        "recall_at_5": mean(recall),
        "mrr": mean(reciprocal_ranks),
        "top_1_accuracy": mean(top_one),
        "irrelevant_top_scores": unmatched,
        "seconds": round(perf_counter() - started, 2),
    }, indent=2))


if __name__ == "__main__":
    main()
