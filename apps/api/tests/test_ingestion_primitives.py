from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from ipaddress import ip_address
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from pdf_fixture import image_only_pdf, pdf_bytes

from atlas_api.config import Settings
from atlas_api.ingestion_errors import IngestionError
from atlas_api.safe_fetch import Destination, Transfer, fetch_html, parse_url, transfer
from atlas_api.source_extract import extract_html, extract_pdf
from atlas_api.source_storage import original_path, store_pdf
from atlas_api.source_text import Segment, chunk_text, clean_text


def test_private_storage_and_pdf_page_provenance(tmp_path):
    key = uuid4()
    payload = pdf_bytes("Atlas field notes", "Second page provenance")
    digest = store_pdf(tmp_path, key, BytesIO(payload), 20000)
    path = original_path(tmp_path, key)
    assert path.read_bytes() == payload and len(digest) == 64
    result = extract_pdf(path, Settings(_env_file=None))
    assert result.page_count == 2
    chunks = chunk_text(result.segments, 1200, 150)
    assert [item.page_number for item in chunks] == [1, 2]
    assert [item.ordinal for item in chunks] == [0, 1]
    assert chunks[1].start_offset == len("Atlas field notes") + 2
    assert chunks[1].text == "Second page provenance"


@pytest.mark.parametrize(
    "payload,options,code",
    [
        (pdf_bytes("one", "two"), {"pdf_max_pages": 1}, "page_limit"),
        (pdf_bytes("secret", encrypted=True), {}, "encrypted_pdf"),
        (image_only_pdf(), {}, "no_text"),
        (b"%PDF-1.7\nnot a document", {}, "pdf_unreadable"),
        (pdf_bytes("a" * 101), {"extracted_max_chars": 100}, "text_limit"),
    ],
)
def test_pdf_failure_codes(tmp_path, payload, options, code):
    path = tmp_path / "fixture.pdf"
    path.write_bytes(payload)
    with pytest.raises(IngestionError) as exc:
        extract_pdf(path, Settings(_env_file=None, **options))
    assert exc.value.code == code


@pytest.mark.parametrize(
    "payload,code",
    [
        (b"", "invalid_pdf"),
        (b"<html>fake</html>", "invalid_pdf"),
        (b"%PDF-1.7" + b"x" * 1024, "upload_too_large"),
    ],
)
def test_rejected_storage_leaves_no_file(tmp_path, payload, code):
    with pytest.raises(IngestionError) as exc:
        store_pdf(tmp_path, uuid4(), BytesIO(payload), 1024)
    assert exc.value.code == code
    assert list(tmp_path.iterdir()) == []


def test_chunk_offsets_and_overlap_are_reproducible():
    text = clean_text("  Orientation\r\n\r\n" + "A long paragraph. " * 23 + "\x00")
    result = chunk_text([Segment(text, 1)], 100, 12)
    assert result == chunk_text([Segment(text, 1)], 100, 12)
    assert all(item.text == text[item.start_offset : item.end_offset] for item in result)
    assert all(0 < len(item.text) <= 100 for item in result)
    assert any(a.end_offset > b.start_offset for a, b in zip(result, result[1:], strict=False))


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:secret@example.org/",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://10.1.2.3/",
        "http://169.254.169.254/",
        "http://168.63.129.16/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://224.0.0.1/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "http://0177.0.0.1/",
        "http://0x7f000001/",
        "http://example.org:8080/",
        "http://example.org\\@bad.org",
    ],
)
def test_unsafe_urls_are_rejected(url):
    with pytest.raises(IngestionError):
        parse_url(url)


def test_redirects_are_revalidated_before_connect():
    calls = []

    def request(destination, addresses, maximum, deadline):
        calls.append((destination.host, addresses))
        return Transfer(302, {"location": "http://169.254.169.254/"}, b"")

    with pytest.raises(IngestionError, match="Only public"):
        fetch_html(
            "https://example.org",
            Settings(_env_file=None),
            resolve=lambda *_: [ip_address("93.184.216.34")],
            request=request,
        )
    assert calls == [("example.org", [ip_address("93.184.216.34")])]


def test_mixed_dns_answers_fail_before_transport():
    def unexpected(*_):
        pytest.fail("a private address reached the transport")

    with pytest.raises(IngestionError, match="Only public"):
        fetch_html(
            "https://example.org",
            Settings(_env_file=None),
            request=unexpected,
            resolve=lambda *_: [ip_address("93.184.216.34"), ip_address("192.168.1.1")],
        )


def test_html_metadata_and_plaintext():
    body = (
        b"<title>Field Notes</title><nav>Noise</nav>"
        b"<main><h1>Chapter</h1><p>A <b>real</b> paragraph.</p><script>secret()</script></main>"
    )
    result = extract_html(body, "https://example.org/final", "text/html", Settings(_env_file=None))
    assert result.title == "Field Notes"
    assert result.final_url == "https://example.org/final"
    assert result.segments[0].text == "Chapter\n\nA real paragraph."
    assert len(result.checksum) == 64


@pytest.fixture
def http_server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/slow":
                sleep(0.4)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            try:
                self.wfile.write(b"x" * 2048 if self.path == "/large" else b"<p>controlled</p>")
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield server.server_port
        server.shutdown()
        thread.join()


def test_transport_pins_dns_and_limits_body_and_deadline(http_server, monkeypatch):
    # Exercise the actual libcurl socket callback with a deliberately injected
    # local peer. Production fetch_html rejects that peer before this layer.
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    host = "unresolvable.example.org"

    def destination(path):
        return Destination(f"http://{host}:{http_server}{path}", host, http_server, None)

    peers = [ip_address("127.0.0.1")]
    alternate = Destination(f"http://127.0.0.1:{http_server}/", "127.0.0.1", http_server, peers[0])
    with pytest.raises(IngestionError) as exc:
        transfer(alternate, [ip_address("93.184.216.34")], 1024, monotonic() + 3)
    assert exc.value.code == "fetch_failed"
    response = transfer(destination("/"), peers, 1024, monotonic() + 3)
    assert response.body == b"<p>controlled</p>"
    with pytest.raises(IngestionError) as exc:
        transfer(destination("/large"), peers, 1024, monotonic() + 3)
    assert exc.value.code == "html_limit"
    with pytest.raises(IngestionError) as exc:
        transfer(destination("/slow"), peers, 1024, monotonic() + 0.1)
    assert exc.value.code == "fetch_timeout"
