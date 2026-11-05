"""Deterministic plaintext cleaning and page-local paragraph-aware chunks."""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    text: str
    page_number: int | None = None


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    text: str
    start_offset: int
    end_offset: int
    page_number: int | None


def clean_text(value: str) -> str:
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    value = "".join(
        char for char in value if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cs"}
    )
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in value.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def chunk_text(segments: list[Segment], target: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    offset = 0
    for segment in segments:
        text = segment.text
        start = 0
        while start < len(text):
            end = min(start + target, len(text))
            if end < len(text):
                minimum = start + max(target // 2, overlap + 1)
                for separator in ("\n\n", "\n", " "):
                    boundary = text.rfind(separator, minimum, end)
                    if boundary >= minimum:
                        end = boundary
                        break
            raw = text[start:end]
            if content := raw.strip():
                left = start + len(raw) - len(raw.lstrip())
                chunks.append(
                    Chunk(
                        len(chunks),
                        content,
                        offset + left,
                        offset + left + len(content),
                        segment.page_number,
                    )
                )
            if end == len(text):
                break
            start = max(start + 1, end - overlap)
        # A virtual double newline separates independently cleaned pages.
        offset += len(text) + 2
    return chunks
