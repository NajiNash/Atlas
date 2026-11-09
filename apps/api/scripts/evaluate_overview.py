"""Focused real-Qwen overview check with synthetic evidence or the public RFC 9110 PDF.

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
        for qualifier in ("usually", "generally"):
            if re.search(rf"\b{qualifier}\b", anchor):
                assert re.search(r"\b(?:usually|generally)\b", meaning), (
                    "A limiting qualifier was lost"
                )
        assert "practical implication:" in plain, "Missing practical importance"
        practical = plain.split("practical implication:", 1)[1]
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
    parser.add_argument("--rfc-pdf", type=Path, help="Unmodified public RFC Editor RFC 9110 PDF")
    args = parser.parse_args()
    document = args.rfc_pdf.read_bytes() if args.rfc_pdf else pdf_bytes(*PAGES)
    report = {
        "fixture": "public RFC 9110" if args.rfc_pdf else "synthetic HTTP guide", "passed": False,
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
            source = request("POST", base + "/sources/upload", files={
                "file": (name, document, "application/pdf"),
            })
            # The full RFC has hundreds of chunks; this bounds ingestion, not inference.
            deadline = time.monotonic() + (300 if args.rfc_pdf else 90)
            while time.monotonic() < deadline:
                source = request("GET", base + "/sources/" + source["id"])
                if (source.get("indexing") or {}).get("status") == "indexed":
                    break
                assert source["status"] != "failed", "PDF extraction failed"
                time.sleep(1)
            else:
                raise AssertionError("Evaluation source did not finish indexing")
            conversation = request("POST", base + "/conversations", json={})["id"]
            received = []
            started = time.monotonic()
            with client.stream("POST", base + "/chat/stream", headers=HEADERS, json={
                "conversation_id": conversation, "request_id": str(uuid4()),
                "question": QUESTION, "source_ids": [source["id"]],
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
            assert received[-1]["type"] == "done", received[-1].get("code")
            answer = received[-1]["text"]
            references = next(item for item in received if item["type"] == "citations")["citations"]
            check_depth(answer, references)
            validate_overview_anchors(answer, {item["label"]: item["text"] for item in references})
            assert all(item["source_id"] == source["id"] for item in references)
            assert len({item["chunk_id"] for item in references}) == 3
            if not args.rfc_pdf:
                assert {item["page_number"] for item in references} == {1, 2, 3}
            history = request("GET", base + "/conversations/" + conversation)
            assert history["turns"][0]["answer"] == answer
            report["passed"] = True
        finally:
            request("DELETE", base, json={"confirmation": "M05 overview evaluation"})
            output.write_text(json.dumps(report, indent=2))
    print(json.dumps({key: value for key, value in report.items() if key != "events"}))


if __name__ == "__main__":
    main()
