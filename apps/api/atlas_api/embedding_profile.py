"""Versioned contract shared by the API, index worker, and inference service."""

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Profile:
    model: str = "BAAI/bge-small-en-v1.5"
    revision: str = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    dimensions: int = 384
    normalized: bool = True
    query_instruction: str = "Represent this sentence for searching relevant passages: "
    max_tokens: int = 512
    document_encoding: str = "split-by-token-budget-normalized-mean-v1"

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()


ACTIVE_PROFILE = Profile()
BATCH_SIZE = 8
MAX_CHUNK_CHARS = 4000
MAX_QUERY_CHARS = 500
MAX_ATTEMPTS = 5
JOB_SECONDS = 90


class QueryTooLong(Exception):
    pass


def validate_query_text(value: str) -> str:
    if '\x00' in value or any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError('Use valid Unicode text without null characters')
    return value
