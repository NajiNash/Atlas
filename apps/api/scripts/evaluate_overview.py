"""Focused real-Qwen overview check with synthetic evidence or the public RFC 9110 PDF/HTML.

Never supply private documents: this evaluation retains answers and cited excerpts
for manual claim/evidence review. Production request logging remains unchanged.
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from pdf_fixture import pdf_bytes  # noqa: E402

from atlas_api.rag_context import validate_overview_anchors  # noqa: E402
from scripts.evaluate_rag import HEADERS, PAGES, overstates_method_safety  # noqa: E402

QUESTION = (
    "Give three useful or surprising insights from this document. For each insight, "
    "explain what it means and why it matters in practice, with supporting citations."
)

HTML_URL = "https://www.rfc-editor.org/rfc/rfc9110.html"
HTML_QUESTION = (
    "Identify three genuinely useful or surprising insights from RFC 9110. For each, "
    "explain what it means, why it matters in real applications, and cite the supporting "
    "passage. Avoid merely listing definitions."
)


def check_depth(answer: str, references: list[dict]) -> None:
    assert re.findall(r"(?m)^\s*([123])[.)]\s+", answer) == ["1", "2", "3"]
    sections = re.split(r"(?m)^\s*[123][.)]\s+", answer)[1:]
    assert len(sections) == 3, "Expected three distinct numbered insights"
    assert len({re.sub(r"\[S[0-9]+\]", "", section).strip() for section in sections}) == 3
    allowed = {item["label"] for item in references}
    for section in sections:
        plain = re.sub(r"\s+", " ", section).lower()
        assert "evidence:" in plain, "Missing supporting source quotation"
        assert len(re.findall(r"\b[\w'-]+\b", section)) >= 40, "An insight is only a brief fact"
        assert "meaning:" in plain, "Missing plain-language meaning"
        anchor, explanation = plain.split("meaning:", 1)
        meaning = explanation.split("practical implication:", 1)[0]
        quote = re.search(r'evidence: "(.+)" \[s[0-9]+\]', anchor)
        if quote:
            prose = re.sub(r"\[s[0-9]+\]", "", meaning).strip().rstrip(" .")
            prose = re.sub(
                r"^(?:this means|this recommendation|this requirement|"
                r"this permission|this distinction)\s+",
                "", prose
            )
            assert prose != quote[1].strip().rstrip(" ."), "Meaning merely repeats the quotation"
        literal = re.search(r'Evidence: "(.+)" \[S[0-9]+\]', section)
        if literal:
            if "MUST" not in literal[1]:
                if "SHOULD" in literal[1]:
                    assert not re.search(r"\b(?:must|required)\b", meaning), (
                        "A recommendation became a requirement"
                    )
                if "MAY" in literal[1]:
                    assert not re.search(r"\b(?:must|required)\b", meaning), (
                        "A permission became a requirement"
                    )
        for qualifier in ("usually", "generally"):
            if re.search(rf"\b{qualifier}\b", anchor):
                assert re.search(r"\b(?:usually|generally)\b", meaning), (
                    "A limiting qualifier was lost"
                )
        assert "practical implication:" in plain, "Missing practical importance"
        practical = plain.split("practical implication:", 1)[1]
        assert len(re.findall(r"\b[\w'-]+\b", meaning)) >= 12, "Meaning is too superficial"
        assert len(re.findall(r"\b[\w'-]+\b", practical)) >= 15, "Importance is too superficial"
        assert re.search(r"\b(can|could|may|might)\b", practical), (
            "Practical implications must remain qualified interpretations"
        )
        labels = set(re.findall(r"\[(S[0-9]+)\]", section))
        assert labels and labels <= allowed, "Insight lacks valid supporting evidence"
    assert not overstates_method_safety(answer), "A technical qualifier was lost"
    assert not re.search(
        r"without worrying about (?:accidentally )?(?:modifying|changing)", answer, re.I,
    ), "Requested semantics were turned into an accidental-change guarantee"
    assert not re.search(
        r"safety (?:refers to|is|means) (?:the )?(?:lack|absence) of side effects",
        re.sub(r"\s+", " ", answer), re.I,
    ), "Safety was incorrectly redefined as absence of side effects"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source_options = parser.add_mutually_exclusive_group()
    source_options.add_argument("--rfc-pdf", type=Path, help="Public RFC Editor RFC 9110 PDF")
    source_options.add_argument(
        "--rfc-html", action="store_true", help="Ingest the real RFC webpage"
    )
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    document = args.rfc_pdf.read_bytes() if args.rfc_pdf else pdf_bytes(*PAGES)
    report = {
        "fixture": "public RFC 9110 HTML" if args.rfc_html else (
            "public RFC 9110 PDF" if args.rfc_pdf else "synthetic HTTP guide"
        ), "passed": False, "runs": [],
    }
    output = Path("/tmp/atlas-m05-overview-evaluation.json")
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=190, trust_env=False) as client:
        def request(method, path, **kwargs):
            response = client.request(method, path, headers=HEADERS, **kwargs)
            assert response.status_code < 400, f"{method} failed: {response.status_code}"
            return response.json() if response.content else None

        request("POST", "/auth/register", json={
            "email": f"overview-{uuid4().hex}@example.com", "password": uuid4().hex,
        })
        workspace = request("POST", "/workspaces", json={"name": "M05 overview evaluation"})
        base = f"/workspaces/{workspace['id']}"
        try:
            model = request("GET", base + "/chat/config")
            assert model["provider"] == "ollama" and model["available"], "Real local model required"
            report["model"] = model
            name = "RFC 9110.pdf" if args.rfc_pdf else "HTTP guide.pdf"
            if args.rfc_html:
                source = request("POST", base + "/sources/url", json={"url": HTML_URL})
            else:
                source = request("POST", base + "/sources/upload", files={
                    "file": (name, document, "application/pdf"),
                })
            # The full RFC has hundreds of chunks; this bounds ingestion, not inference.
            deadline = time.monotonic() + (300 if args.rfc_pdf or args.rfc_html else 90)
            while time.monotonic() < deadline:
                source = request("GET", base + "/sources/" + source["id"])
                if (source.get("indexing") or {}).get("status") == "indexed":
                    break
                assert source["status"] != "failed", "Source extraction failed"
                time.sleep(1)
            else:
                raise AssertionError("Evaluation source did not finish indexing")
            report["source"] = {key: source.get(key) for key in (
                "kind", "chunk_count", "original_url", "final_url", "checksum"
            )}
            for _ in range(args.repeats):
                conversation = request("POST", base + "/conversations", json={})["id"]
                received = []
                started = time.monotonic()
                with client.stream("POST", base + "/chat/stream", headers=HEADERS, json={
                    "conversation_id": conversation, "request_id": str(uuid4()),
                    "question": HTML_QUESTION if args.rfc_html else QUESTION,
                    "source_ids": [source["id"]],
                }) as response:
                    assert response.status_code == 200
                    for line in response.iter_lines():
                        if line.startswith("data: "):
                            event = json.loads(line[6:])
                            assert event["sequence"] == len(received) + 1
                            received.append(event)
                report["seconds"] = round(time.monotonic() - started, 2)
                report["events"] = received
                output.write_text(json.dumps(report, indent=2))
                history = request("GET", base + "/conversations/" + conversation)
                turn = history["turns"][-1]
                run = {"seconds": report["seconds"], "events": received,
                       "persisted_status": turn["status"], "persisted_outcome": turn["outcome"]}
                report["runs"].append(run)
                if received[-1]["type"] == "error":
                    assert turn["status"] == "failed" and turn["answer"] is None
                    assert not turn["citations"], "Failed generation published citations"
                assert received[-1]["type"] == "done", received[-1].get("code")
                assert turn["status"] == "complete"
                answer = received[-1]["text"]
                references = next(
                    item for item in received if item["type"] == "citations"
                )["citations"]
                check_depth(answer, references)
                validate_overview_anchors(
                    answer, {item["label"]: item["text"] for item in references}
                )
                assert all(item["source_id"] == source["id"] for item in references)
                assert len({item["chunk_id"] for item in references}) == 3
                if not args.rfc_pdf and not args.rfc_html:
                    assert {item["page_number"] for item in references} == {1, 2, 3}
                assert turn["answer"] == answer
                assert {item["chunk_id"] for item in turn["citations"]} == {
                    item["chunk_id"] for item in references
                }
                if args.rfc_html:
                    assert all(
                        item["kind"] == "url" and item["url"] == HTML_URL for item in references
                    )
                run["passed"] = True
            report["passed"] = True
        finally:
            request("DELETE", base, json={"confirmation": "M05 overview evaluation"})
            output.write_text(json.dumps(report, indent=2))
    summary = {key: value for key, value in report.items() if key not in {"events", "runs"}}
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
