"""Real-service retrieval benchmark; public/synthetic corpus, isolated disposable DB only."""

import argparse
import hashlib
import json
from dataclasses import asdict
from math import log2
from pathlib import Path
from statistics import mean, median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import NAMESPACE_URL, uuid4, uuid5

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from atlas_api.config import get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_models import ChunkEmbedding, EmbeddingProfile, SourceIndex
from atlas_api.embedding_profile import ACTIVE_PROFILE, BATCH_SIZE
from atlas_api.embedding_provider import HttpEmbeddingProvider
from atlas_api.hybrid_retrieval import candidates, lexical_passages, rerank
from atlas_api.models import Membership, User, Workspace
from atlas_api.rerank_provider import HttpReranker
from atlas_api.retrieval import rank_passages
from atlas_api.source_models import Source, SourceChunk


def metrics(ranked: list[str], relevant: list[str], k: int = 5) -> dict[str, float]:
    target = set(relevant)
    return {
        "recall_at_5": len(set(ranked[:k]) & target) / len(target),
        "mrr": next((1 / rank for rank, key in enumerate(ranked, 1) if key in target), 0),
        "ndcg_at_5": sum(
            1 / log2(rank + 1) for rank, key in enumerate(ranked[:k], 1) if key in target
        )
        / sum(1 / log2(rank + 1) for rank in range(1, min(k, len(target)) + 1)),
    }


def check_quality(report: dict) -> None:
    baseline, reranked = report["summary"]["semantic"], report["summary"]["reranked"]
    assert reranked["mrr"] >= baseline["mrr"] + 0.01, "MRR improvement target not met"
    assert reranked["ndcg_at_5"] >= baseline["ndcg_at_5"], "Ranking quality regressed"
    rows = {(row["query"], row["mode"]): row for row in report["runs"]}
    for row in report["runs"]:
        if row["mode"] == "semantic" and "recall_at_5" in row:
            assert rows[row["query"], "reranked"]["recall_at_5"] >= row["recall_at_5"], (
                "Previously retrieved relevant passages dropped out of top five"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--embedding-url", default="http://embedding:8001")
    parser.add_argument("--rerank-url", default="http://reranker:8002")
    parser.add_argument(
        "--extract-pdf",
        action="store_true",
        help="Separate PDF round-trip comparison using the same frozen labels",
    )
    args = parser.parse_args()
    settings = get_settings()
    # Never run this corpus writer against the development database by accident.
    if "/atlas_m06_eval" not in settings.database_url:
        raise SystemExit("Use the isolated atlas_m06_eval database, not the working database")
    admin = make_engine(settings)
    corpus_path = Path(__file__).parents[1] / "evaluation/retrieval-v1.json"
    raw = corpus_path.read_bytes()
    corpus = json.loads(raw)
    encoder = HttpEmbeddingProvider(args.embedding_url)
    names = list(corpus["passages"])
    texts = [corpus["passages"][key]["text"] for key in names]
    if args.extract_pdf:
        from atlas_api.source_extract import extract_pdf
        from scripts.evaluate_rag import pdf_bytes

        with TemporaryDirectory(prefix="atlas-m06-extraction-") as directory:
            for index, key in enumerate(names):
                if corpus["passages"][key]["kind"] == "pdf":
                    path = Path(directory) / f"{index}.pdf"
                    path.write_bytes(pdf_bytes(texts[index]))
                    extracted = extract_pdf(path, settings)
                    texts[index] = "\n\n".join(segment.text for segment in extracted.segments)
    vectors = []
    for offset in range(0, len(texts), BATCH_SIZE):
        vectors.extend(encoder.encode_documents(texts[offset : offset + BATCH_SIZE]))
    user_id, workspace_id = uuid4(), uuid4()
    chunk_names = {}
    schema = "atlas_eval_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        settings.database_url,
        connect_args={
            "connect_timeout": 3,
            "options": f"-csearch_path={schema},public",
        },
    )
    try:
        config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
        config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
        config.attributes["version_table_schema"] = schema
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with Session(engine) as db, db.begin():
            if not db.get(EmbeddingProfile, ACTIVE_PROFILE.fingerprint):
                db.add(
                    EmbeddingProfile(
                        fingerprint=ACTIVE_PROFILE.fingerprint, **asdict(ACTIVE_PROFILE)
                    )
                )
                db.flush()
            db.add(User(id=user_id, email=f"m06-{user_id}@example.com", password_hash="evaluation"))
            db.flush()
            db.add(
                Workspace(id=workspace_id, owner_id=user_id, name="Isolated retrieval evaluation")
            )
            db.flush()
            db.add(Membership(workspace_id=workspace_id, user_id=user_id, role="owner"))
            for name, source_text, vector in zip(names, texts, vectors, strict=True):
                item = corpus["passages"][name]
                source_id = uuid5(NAMESPACE_URL, "atlas-eval/v1/source/" + name)
                chunk_id = uuid5(NAMESPACE_URL, "atlas-eval/v1/chunk/" + name)
                source = Source(
                    id=source_id,
                    workspace_id=workspace_id,
                    kind=item["kind"],
                    title=item["title"],
                    status="ready",
                    chunk_count=1,
                    original_url=(
                        "https://www.rfc-editor.org/rfc/rfc9110.html"
                        if name.startswith("rfc-")
                        else "https://example.org/eval/" + name
                    )
                    if item["kind"] == "url"
                    else None,
                    original_filename="evaluation.pdf" if item["kind"] == "pdf" else None,
                    storage_key=uuid4() if item["kind"] == "pdf" else None,
                )
                db.add(source)
                db.flush()
                db.add(
                    SourceChunk(
                        id=chunk_id,
                        source_id=source_id,
                        ordinal=item.get("ordinal", 0),
                        text=source_text,
                        start_offset=0,
                        end_offset=len(source_text),
                        page_number=1 if item["kind"] == "pdf" else None,
                    )
                )
                db.flush()
                db.add(
                    SourceIndex(
                        source_id=source_id,
                        profile_id=ACTIVE_PROFILE.fingerprint,
                        status="indexed",
                        indexed_chunks=1,
                    )
                )
                db.add(
                    ChunkEmbedding(
                        chunk_id=chunk_id, profile_id=ACTIVE_PROFILE.fingerprint, vector=vector
                    )
                )
                chunk_names[chunk_id] = name
        report = {
            "corpus_sha256": hashlib.sha256(raw).hexdigest(),
            "extraction_roundtrip": args.extract_pdf,
            "encoded_text_sha256": hashlib.sha256(json.dumps(texts).encode()).hexdigest(),
            "passages": len(names),
            "queries": len(corpus["queries"]),
            "embedding": asdict(ACTIVE_PROFILE),
            "runs": [],
        }
        for query in corpus["queries"]:
            started = perf_counter()
            vector = encoder.encode_query(query["text"])
            embedding_seconds = perf_counter() - started
            modes = ["semantic"] if args.baseline else ["semantic", "lexical", "hybrid", "reranked"]
            for mode in modes:
                started = perf_counter()
                with Session(engine) as db:
                    if mode == "semantic":
                        items = rank_passages(db, user_id, workspace_id, vector, 20).items
                    elif mode == "lexical":
                        items = lexical_passages(db, user_id, workspace_id, query["text"], vector)
                    else:
                        result = candidates(db, user_id, workspace_id, query["text"], vector)
                        items = result.items
                if mode == "reranked":
                    result = rerank(query["text"], result, HttpReranker(args.rerank_url))
                    assert result.rerank_status == "applied", result.rerank_status
                    items = result.items
                ranked = [chunk_names[item.chunk_id] for item in items[:20]]
                run = {
                    "query": query["text"],
                    "category": query["category"],
                    "mode": mode,
                    "ranked": ranked,
                    "seconds": round(perf_counter() - started + embedding_seconds, 4),
                }
                if query["relevant"]:
                    run.update(metrics(ranked, query["relevant"]))
                report["runs"].append(run)
        report["summary"] = {}
        for mode in modes:
            supported = [run for run in report["runs"] if run["mode"] == mode and "mrr" in run]
            report["summary"][mode] = {
                key: mean(run[key] for run in supported)
                for key in ("recall_at_5", "mrr", "ndcg_at_5")
            }
            report["summary"][mode]["mean_seconds"] = mean(
                run["seconds"] for run in report["runs"] if run["mode"] == mode
            )
            times = [run["seconds"] for run in report["runs"] if run["mode"] == mode]
            report["summary"][mode]["p50_seconds"] = median(times)
            report["summary"][mode]["p95_seconds"] = quantiles(times, n=20, method="inclusive")[-1]
        args.output.write_text(json.dumps(report, indent=2))
        if not args.baseline:
            check_quality(report)
        print(
            json.dumps(
                {key: value for key, value in report.items() if key not in ("runs", "embedding")}
            )
        )
    finally:
        engine.dispose()
        # Only this invocation's generated schema is removed. Stable fixture IDs
        # never collide with durable cleanup receipts from another benchmark run.
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


if __name__ == "__main__":
    main()
