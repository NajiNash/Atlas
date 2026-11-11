"""Pinned CPU cross-encoder contract; independent of the unchanged BGE profile."""

from typing import TypeGuard

MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
MAX_CANDIDATES = 24
MAX_TOKENS = 384
MAX_TEXT_CHARS = 4000
BATCH_SIZE = 2
TIMEOUT_SECONDS = 4.0
# The pinned model emits float32 logits. Compare before converting untrusted integers.
MAX_SCORE = 3.4028234663852886e38


def valid_scores(scores: object, count: int) -> TypeGuard[list[float | int]]:
    return isinstance(scores, list) and len(scores) == count and all(
        type(score) in (float, int) and -MAX_SCORE <= score <= MAX_SCORE
        for score in scores
    )
