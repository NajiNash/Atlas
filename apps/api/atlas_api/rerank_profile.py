"""Pinned CPU cross-encoder contract; independent of the unchanged BGE profile."""

MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
MAX_CANDIDATES = 24
MAX_TOKENS = 384
MAX_TEXT_CHARS = 4000
BATCH_SIZE = 2
TIMEOUT_SECONDS = 4.0
