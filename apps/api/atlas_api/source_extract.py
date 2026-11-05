"""Extraction from bounded PDF streams and readable HTML."""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup
from pypdf import PdfReader, apply_configuration

from atlas_api.config import Settings
from atlas_api.ingestion_errors import IngestionError
from atlas_api.source_text import Segment, clean_text

# Parser warnings can contain document text. Only the worker's safe codes are logged.
logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)


@dataclass(frozen=True)
class Extracted:
    segments: list[Segment]
    content_type: str
    title: str | None = None
    final_url: str | None = None
    checksum: str | None = None
    page_count: int | None = None


def extract_pdf(path: Path, settings: Settings) -> Extracted:
    # pypdf limits individual decoded streams. Bound the assembled page stream too.
    stream_cap = 8 * 1024 * 1024
    try:
        with (
            apply_configuration(
                zlib_maximum_output_length=stream_cap,
                lzw_maximum_output_length=stream_cap,
                run_length_maximum_output_length=stream_cap,
                array_based_stream_maximum_output_length=stream_cap,
                brotli_maximum_output_length=stream_cap,
                stream_decoding_work_maximum_length=2 * stream_cap,
                stream_parsing_work_maximum_count=250_000,
                page_tree_maximum_entries=3000,
                xform_maximum_invocations_per_extraction=500,
                jbig2dec_binary=None,
            ),
            path.open("rb") as document,
        ):
            reader = PdfReader(document, strict=True, xref_stream_maximum_entries=150_000)
            if reader.is_encrypted:
                raise IngestionError("encrypted_pdf", "Encrypted PDFs are unsupported.")
            declared = reader.root_object["/Pages"].get("/Count", 0)
            if declared > settings.pdf_max_pages:
                raise IngestionError("page_limit", "The PDF exceeds the page limit.")
            page_count = len(reader.pages)
            if page_count > settings.pdf_max_pages:
                raise IngestionError("page_limit", "The PDF exceeds the page limit.")
            segments = []
            total = 0
            for page_number, page in enumerate(reader.pages, 1):
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > stream_cap:
                    raise IngestionError("page_complexity", "A PDF page exceeds processing limits.")
                value = clean_text(page.extract_text())
                total += len(value)
                if total > settings.extracted_max_chars:
                    raise IngestionError(
                        "text_limit", "Extracted text exceeds the character limit."
                    )
                segments.append(Segment(value, page_number))
    except IngestionError:
        raise
    except FileNotFoundError as exc:
        raise IngestionError("original_missing", "The PDF original is unavailable.") from exc
    except Exception as exc:
        raise IngestionError(
            "pdf_unreadable", "The PDF is corrupt or too complex to read."
        ) from exc
    if not any(segment.text for segment in segments):
        raise IngestionError("no_text", "No selectable text was found. Scanned PDFs require OCR.")
    return Extracted(segments, "application/pdf", page_count=page_count)


def extract_html(body: bytes, url: str, content_type: str, settings: Settings) -> Extracted:
    if body.count(b"<") > 40_000:
        raise IngestionError("html_complexity", "The webpage contains too much markup.")
    try:
        soup = BeautifulSoup(body, "html.parser")
        title = clean_text(soup.title.get_text(" "))[:240] if soup.title else None
        # Unwrap inline markup and preserve paragraphs/headings as plain text.
        for tag in reversed(
            soup.select(
                "script, style, nav, footer, aside, form, noscript, template, svg, [hidden]"
            )
        ):
            tag.decompose()
        main = soup.find("main") or soup.find("article") or soup.body or soup
        for block in main.find_all(
            ["p", "div", "li", "h1", "h2", "h3", "h4", "pre", "br", "section"]
        ):
            block.insert_after("\n\n")
        value = clean_text(main.get_text())
    except Exception as exc:
        raise IngestionError("html_unreadable", "The page could not be read as HTML.") from exc
    if not value:
        raise IngestionError("no_text", "The page contains no readable static text.")
    if len(value) > settings.extracted_max_chars:
        raise IngestionError("text_limit", "Extracted text exceeds the character limit.")
    return Extracted(
        [Segment(value)],
        content_type,
        title=title,
        final_url=url,
        checksum=hashlib.sha256(body).hexdigest(),
    )
