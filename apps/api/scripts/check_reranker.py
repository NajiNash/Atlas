"""Real-model resource-bound probe using synthetic text only, no database writes."""

import json
from math import isfinite
from time import perf_counter

from atlas_api.config import get_settings
from atlas_api.embedding_profile import MAX_QUERY_CHARS
from atlas_api.rerank_profile import MAX_CANDIDATES, MAX_TEXT_CHARS, MODEL, REVISION
from atlas_api.rerank_provider import HttpReranker


def main() -> None:
    query = ("conditional validators " * 30)[:MAX_QUERY_CHARS]
    passage = ("Cache validators identify representation versions and support reuse. " * 80)[
        :MAX_TEXT_CHARS
    ]
    started = perf_counter()
    scores = HttpReranker(get_settings().rerank_url).score(query, [passage] * MAX_CANDIDATES)
    assert len(scores) == MAX_CANDIDATES and all(isfinite(score) for score in scores)
    print(
        json.dumps(
            {
                "model": MODEL,
                "revision": REVISION,
                "candidates": len(scores),
                "query_chars": len(query),
                "passage_chars": len(passage),
                "seconds": round(perf_counter() - started, 3),
            }
        )
    )


if __name__ == "__main__":
    main()
