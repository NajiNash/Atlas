"""Full real HTML ingestion and all four retrieval modes, with frozen relevance labels."""

import argparse
import json
from pathlib import Path
from statistics import mean
from time import monotonic, perf_counter, sleep
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas_api.config import get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_provider import HttpEmbeddingProvider
from atlas_api.hybrid_retrieval import candidates, lexical_passages, rerank
from atlas_api.rerank_provider import HttpReranker
from atlas_api.retrieval import rank_passages
from atlas_api.source_models import SourceChunk
from scripts.evaluate_retrieval import check_quality, metrics

HEADERS = {"Origin": "http://localhost:3000", "X-Atlas-CSRF": "1"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(
        (Path(__file__).parents[1] / "evaluation/rfc9110-queries-v1.json").read_text()
    )
    settings = get_settings()
    engine = make_engine(settings)
    encoder = HttpEmbeddingProvider(settings.embedding_url)
    reranker = HttpReranker(settings.rerank_url)
    report = {"source": data["source_url"], "passed": False, "runs": []}
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=15, trust_env=False) as client:

        def request(method, path, **kwargs):
            response = client.request(method, path, headers=HEADERS, **kwargs)
            assert response.status_code < 400, f"{method} failed: {response.status_code}"
            return response.json() if response.content else None

        request(
            "POST",
            "/auth/register",
            json={
                "email": f"m06-rfc-{uuid4().hex}@example.com",
                "password": uuid4().hex,
            },
        )
        workspace = request("POST", "/workspaces", json={"name": "Isolated M06 RFC evaluation"})
        base = f"/workspaces/{workspace['id']}"
        try:
            source = request("POST", base + "/sources/url", json={"url": data["source_url"]})
            deadline = monotonic() + 300
            while monotonic() < deadline:
                source = request("GET", base + "/sources/" + source["id"])
                if (source.get("indexing") or {}).get("status") == "indexed":
                    break
                assert source["status"] != "failed", "Real RFC extraction failed"
                sleep(1)
            else:
                raise AssertionError("Real RFC index did not become ready")
            assert source["checksum"] == data["source_checksum"], "Source changed; review labels"
            assert source["chunk_count"] == 491
            report["checksum"] = source["checksum"]
            user_id, workspace_id = UUID(workspace["owner_id"]), UUID(workspace["id"])
            with Session(engine) as db:
                ordinals = dict(
                    db.execute(
                        select(SourceChunk.id, SourceChunk.ordinal).where(
                            SourceChunk.source_id == UUID(source["id"])
                        )
                    ).all()
                )
            for query in data["queries"]:
                started = perf_counter()
                vector = encoder.encode_query(query["text"])
                embedding_seconds = perf_counter() - started
                for mode in ["semantic", "lexical", "hybrid", "reranked"]:
                    started = perf_counter()
                    with Session(engine) as db:
                        if mode == "semantic":
                            items = rank_passages(db, user_id, workspace_id, vector, 20).items
                        elif mode == "lexical":
                            items = lexical_passages(
                                db, user_id, workspace_id, query["text"], vector
                            )
                        else:
                            found = candidates(db, user_id, workspace_id, query["text"], vector)
                            items = found.items
                    if mode == "reranked":
                        found = rerank(query["text"], found, reranker)
                        assert found.rerank_status == "applied"
                        items = found.items
                    assert all(item.source_id == UUID(source["id"]) for item in items)
                    ranked = [ordinals[item.chunk_id] for item in items[:20]]
                    run = {
                        "query": query["text"],
                        "mode": mode,
                        "ranked": ranked,
                        "seconds": round(perf_counter() - started + embedding_seconds, 4),
                    }
                    if query["relevant"]:
                        run.update(metrics(ranked, query["relevant"]))
                    report["runs"].append(run)
            report["summary"] = {}
            for mode in ["semantic", "lexical", "hybrid", "reranked"]:
                runs = [run for run in report["runs"] if run["mode"] == mode and "mrr" in run]
                report["summary"][mode] = {
                    key: mean(run[key] for run in runs)
                    for key in ["recall_at_5", "mrr", "ndcg_at_5", "seconds"]
                }
            check_quality(report)
            report["passed"] = True
        finally:
            request("DELETE", base, json={"confirmation": "Isolated M06 RFC evaluation"})
            report["workspace_cleanup"] = True
            args.output.write_text(json.dumps(report, indent=2))
            engine.dispose()
    print(json.dumps({key: value for key, value in report.items() if key != "runs"}))


if __name__ == "__main__":
    main()
