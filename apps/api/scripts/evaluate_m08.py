"""Run the versioned Atlas M08 quality suite in deterministic or real mode."""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from math import ceil
from pathlib import Path
from statistics import mean
from time import perf_counter
from uuid import UUID

from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy import text as sql_text

from atlas_api.rag_context import is_overview
from scripts.m08_live import EvaluationError, Live
from scripts.m08_scoring import (
    SCORER_VERSION,
    digest,
    ranking,
    score_generation,
    validation_errors,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation/m08-v1.json"
CONTROL = ROOT / "evaluation/m08-control-v1.json"
MODES = ("semantic", "hybrid", "reranked")
CONTROL_TESTS = (
    "test_chat.py::test_focused_prompt_keeps_short_selected_source_when_first_chunk_is_long",
    "test_chat.py::test_three_insight_request_retains_three_distant_substantive_passages",
    "test_research_runs.py::test_balanced_report_duplicate_search_private_history_and_redaction",
    "test_hybrid_retrieval.py::test_reranking_preserves_text_and_has_observable_safe_fallback",
)


def metadata(mode: str, commit: str | None = None, dirty: str | None = None) -> dict:
    def git(*args):
        if not any((parent / ".git").exists() for parent in ROOT.parents):
            return None
        result = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else None

    status = git("status", "--porcelain")
    return {
        "mode": mode,
        "commit": commit or git("rev-parse", "HEAD") or "unknown",
        "dirty": dirty == "yes"
        if dirty is not None
        else (bool(status) if status is not None else "unknown"),
        "platform": platform.platform(),
        "cpu": platform.processor() or "unknown",
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "scorer_sha256": hashlib.sha256(
            Path(__file__).with_name("m08_scoring.py").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest(),
        "dataset_version": 1,
        "scorer_version": SCORER_VERSION,
        "dataset_sha256": digest(json.loads(DATASET.read_text(encoding="utf-8"))),
        "control_sha256": digest(json.loads(CONTROL.read_text(encoding="utf-8"))),
    }


def validate(dataset: dict) -> None:
    errors = validation_errors(dataset)
    for name, expected in dataset["legacy"].items():
        data = (ROOT / "evaluation" / name).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected:
            errors.append(f"legacy_hash:{name}")
    if errors:
        raise EvaluationError(",".join(errors))


def retrieval_result(
    case: dict, mode: str, found: list[str], status: str, seconds: float | None
) -> dict:
    result = ranking(found, case["relevant"])
    reasons = []
    if "unknown" in found:
        reasons.append("unmapped_evidence")
    if mode == "reranked" and status != "applied":
        reasons.append("reranker_not_applied")
    if case["relevant"] and result["metrics"]["recall@5"] < case["minimum_recall"]:
        reasons.append("minimum_recall@5")
    return {
        "case": case["id"],
        "stage": mode,
        "rerank_status": status,
        "retrieval_seconds": seconds,
        "passed": not reasons,
        "reasons": reasons,
        **result,
    }


def aggregate(rows: list[dict]) -> dict:
    summary = {}
    for mode in (*MODES, "control"):
        samples = [
            row
            for row in rows
            if row.get("stage") == mode
            and (mode != "reranked" or row.get("rerank_status") == "applied")
        ]
        labeled = [row for row in samples if row.get("expected")]
        if samples:
            summary[mode] = {
                "samples": len(samples),
                "labeled": len(labeled),
                "no_evidence": len(samples) - len(labeled),
                "metrics": {
                    key: mean(row["metrics"][key] for row in labeled)
                    for key in labeled[0]["metrics"]
                }
                if labeled
                else {},
            }
    for field in (
        "fact_coverage",
        "evidence_support",
        "citations_valid",
        "expected_abstention",
        "structure",
    ):
        scores = [row[field] for row in rows if row.get(field) is not None]
        summary[field] = {"n": len(scores), "mean": mean(scores) if scores else None}
    for stage in (*MODES, "chat", "research"):
        for field in ("retrieval_seconds", "seconds", "first_output_seconds"):
            timings = sorted(
                row[field] for row in rows if row["stage"] == stage and row.get(field) is not None
            )
            if timings:
                summary.setdefault(stage, {})[field] = {
                    "n": len(timings),
                    "p50": timings[ceil(0.50 * len(timings)) - 1],
                    "p95": timings[ceil(0.95 * len(timings)) - 1],
                }
    return summary


def control_observation(case: dict, fixture: list, dataset: dict) -> tuple[dict, dict]:
    citations, live, claims, answer = [], {}, [], []
    sources = {
        "rfc:282": "A recipient MUST use the weak comparison function for If-None-Match.",
        "rfc:284": "A matching tag makes the condition false. GET or HEAD yields 304.",
        **{f"{name}:0": entry["pages"][0] for name, entry in dataset["sources"].items()},
    }
    for index, (text, labels) in enumerate(fixture):
        labels = [labels] if isinstance(labels, str) else (labels or [])
        for key in labels:
            if key in live:
                continue
            name, ordinal = key.split(":")
            excerpt = sources[key]
            passage = {
                "chunk_id": str(UUID(int=len(live) + 1)),
                "source_id": str(UUID(int=10 + len(live))),
                "ordinal": int(ordinal),
                "page_number": None,
                "text": excerpt,
                "kind": "url",
                "title": name,
                "start_offset": 0,
                "end_offset": len(excerpt),
                "url": None,
                "similarity": 0,
            }
            live[key] = {**passage, "evidence_id": key}
            citations.append({**passage, "label": f"S{len(live)}"})
        if case["path"] == "research":
            claims.append(
                {
                    "kind": "disagreement" if index == 0 else "finding",
                    "text": text,
                    "evidence_ids": [
                        ref["label"]
                        for ref in citations
                        if any(live[key]["chunk_id"] == ref["chunk_id"] for key in labels)
                    ],
                }
            )
        else:
            answer.append(text)
    return {
        "status": "completed" if claims else "complete",
        "outcome": "insufficient_evidence" if case.get("abstain") else "grounded",
        "strategy": case.get("strategy"),
        "trace": True,
        "context_sources": case["sources"],
        "answer": " ".join(answer),
        "claims": claims,
        "citations": citations,
        "plan": ["closing times", "patrol"],
        "steps": [
            {"tool": "search_workspace_sources", "rerank_status": "applied", "passages": citations}
            for _ in range(2)
        ],
    }, {entry["chunk_id"]: entry for entry in live.values()}


def verify_behavior_target(
    database_url: str, redis_url: str, *, postgres_id: str | None = None,
    redis_id: str | None = None,
) -> None:
    if postgres_id is None:
        postgres_id = os.environ.get("ATLAS_M08_POSTGRES_ID", "")
    if redis_id is None:
        redis_id = os.environ.get("ATLAS_M08_REDIS_ID", "")
    if not re.fullmatch(r"[0-9]{1,20}", postgres_id) or not re.fullmatch(r"[a-f0-9]{40}", redis_id):
        raise EvaluationError("disposable_behavior_identity_required")
    try:
        engine = create_engine(database_url, connect_args={"connect_timeout": 3})
        try:
            with engine.connect() as connection:
                actual = connection.scalar(
                    sql_text("SELECT system_identifier::text FROM pg_catalog.pg_control_system()")
                )
        finally:
            engine.dispose()
    except Exception:
        raise EvaluationError("disposable_behavior_postgres_unverified") from None
    if actual != postgres_id:
        raise EvaluationError("disposable_behavior_postgres_mismatch")
    try:
        with Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3) as client:
            actual = client.info("server").get("run_id")
    except Exception:
        raise EvaluationError("disposable_behavior_redis_unverified") from None
    if actual != redis_id:
        raise EvaluationError("disposable_behavior_redis_mismatch")


def deterministic(dataset: dict, selected: set[str], behavior: bool) -> list[dict]:
    rows = [
        retrieval_result(case, "control", case["control"], "fixture", None)
        for case in dataset["retrieval"]
        if case["id"] in selected
    ]
    controls = json.loads(CONTROL.read_text(encoding="utf-8"))
    for case in dataset["generation"]:
        if case["id"] not in selected:
            continue
        if case["id"] in controls:
            observed, live = control_observation(case, controls[case["id"]], dataset)
            rows.append(
                {
                    "case": case["id"],
                    "stage": "controlled_output",
                    **score_generation(case, observed, live),
                }
            )
        if "strategy" not in case:
            continue
        strategy = (
            "overview"
            if is_overview(case["question"], ["RFC 9110: HTTP Semantics"])
            else ("hybrid")
        )
        passed = strategy == case["strategy"]
        rows.append(
            {
                "case": case["id"],
                "stage": "routing",
                "strategy": strategy,
                "expected_strategy": case["strategy"],
                "passed": passed,
                "reasons": [] if passed else ["retrieval_strategy"],
            }
        )
    if behavior:
        database_url = os.environ.get("ATLAS_TEST_DATABASE_URL")
        redis_url = os.environ.get("ATLAS_TEST_REDIS_URL")
        if not database_url or not redis_url:
            raise EvaluationError("behavior_requires_disposable_postgresql_and_redis")
        verify_behavior_target(database_url, redis_url)
        # Match ordinary CI even when the CLI is launched inside a real-model stack.
        env = {
            **os.environ,
            "ATLAS_TEST_DATABASE_URL": database_url,
            "ATLAS_TEST_REDIS_URL": redis_url,
            "ATLAS_DATABASE_URL": database_url,
            "ATLAS_REDIS_URL": redis_url,
            "ATLAS_EMBEDDING_URL": "",
            "ATLAS_RERANK_URL": "",
        }
        for test in CONTROL_TESTS:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/" + test],
                cwd=ROOT,
                env=env,
                capture_output=True,
                check=False,
            )
            passed = (
                result.returncode == 0
                and b" passed" in result.stdout
                and (b" skipped" not in result.stdout)
            )
            rows.append(
                {
                    "case": test,
                    "stage": "controlled_atlas",
                    "passed": passed,
                    "reasons": [] if passed else ["controlled_test_failed_or_skipped"],
                }
            )
    return rows


def safe_reason(exc: Exception) -> str:
    if isinstance(exc, EvaluationError):
        return str(exc)
    return type(exc).__name__


def real(args, dataset: dict, selected: set[str], report: dict) -> None:
    live = Live(dataset, args.api_url, args.stack_id, args.rfc_html, args.origin)
    try:
        if args.preflight_only:
            live.verify()
            report["cases"].append(
                {"case": "disposable-target", "stage": "preflight", "passed": True, "reasons": []}
            )
            return
        sources = {
            key
            for case in dataset["generation"]
            if case["id"] in selected
            for key in case["sources"]
        }
        if any(case["id"] in selected for case in dataset["retrieval"]):
            sources.add("rfc")
        report["runtime"] = live.setup(sources)
        for repeat in range(1, args.repeats + 1):
            for case in dataset["retrieval"]:
                if case["id"] not in selected:
                    continue
                for mode in MODES:
                    try:
                        result = retrieval_result(case, mode, *live.retrieve(case, mode))
                    except Exception as exc:
                        result = {
                            "case": case["id"],
                            "stage": mode,
                            "passed": False,
                            "reasons": [safe_reason(exc)],
                        }
                    report["cases"].append({**result, "repeat": repeat})
            for case in dataset["generation"]:
                if case["id"] not in selected:
                    continue
                try:
                    observed = live.generate(case)
                    result = score_generation(case, observed, live.live)
                    for key in (
                        "seconds",
                        "first_output_seconds",
                        "context_evidence",
                        "rerank_status",
                        "stream_terminal",
                        "stream_error",
                    ):
                        if key in observed:
                            result[key] = observed[key]
                    if case["path"] == "research":
                        steps = observed.get("steps", [])
                        result["plan_size"] = len(observed.get("plan", []))
                        result["searches"] = [
                            {
                                "tool": step["tool"],
                                "rerank_status": step["rerank_status"],
                                "evidence": live.evidence_ids(
                                    [p["chunk_id"] for p in step["passages"]]
                                ),
                            }
                            for step in steps
                        ]
                    # Every returned answer here is from public or synthetic inputs.
                    result["answer"] = observed.get("answer")
                    result["claims"] = [
                        {
                            "kind": claim["kind"],
                            "text": claim["text"],
                            "evidence_ids": claim["evidence_ids"],
                        }
                        for claim in observed.get("claims", [])
                    ]
                except Exception as exc:
                    result = {"passed": False, "reasons": [safe_reason(exc)]}
                report["cases"].append(
                    {"case": case["id"], "stage": case["path"], "repeat": repeat, **result}
                )
    finally:
        live.close()


def compatibility(current: dict, baseline: dict) -> dict:
    fields = ("mode", "dataset_sha256", "scorer_sha256", "control_sha256")
    differences = [
        field
        for field in fields
        if current["metadata"][field] != baseline.get("metadata", {}).get(field)
    ]
    runtime_matches = current.get("runtime") == baseline.get("runtime")
    same_scope = current["selection"] == baseline.get("selection") and (
        current["repeats"] == baseline.get("repeats")
    )
    return {
        "compatible": not differences,
        "differences": differences,
        "runtime_matches": runtime_matches,
        "runtime_differences": sorted(
            field
            for field in (current.get("runtime", {}).keys() | baseline.get("runtime", {}).keys())
            if current.get("runtime", {}).get(field) != baseline.get("runtime", {}).get(field)
        ),
        "same_scope": same_scope,
        "baseline_commit": baseline.get("metadata", {}).get("commit", "unknown"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("deterministic", "real"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--behavior", action="store_true")
    parser.add_argument("--api-url")
    parser.add_argument("--origin", default="http://localhost:3000")
    parser.add_argument("--stack-id", type=UUID)
    parser.add_argument("--rfc-html", type=Path)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--commit", help="Verified Git SHA when .git is unavailable")
    parser.add_argument("--dirty", choices=("yes", "no"))
    parser.add_argument("--repeats", type=int, choices=range(1, 4), default=1)
    args = parser.parse_args()
    if args.commit and not re.fullmatch(r"[a-f0-9]{40}", args.commit):
        parser.error("--commit requires a full Git SHA")
    if args.mode == "real" and not (
        args.api_url and args.stack_id and (args.rfc_html or args.preflight_only)
    ):
        parser.error(
            "real mode requires --api-url, --stack-id and --rfc-html (unless preflight-only)"
        )
    if args.mode == "real" and not args.preflight_only and "/api/atlas" in args.api_url:
        parser.error("real measurements require the direct API to observe the reranker status")
    if args.mode == "deterministic" and args.preflight_only:
        parser.error("--preflight-only is real only")
    if (args.mode == "real" and args.behavior) or (
        args.mode == "deterministic" and args.repeats != 1
    ):
        parser.error("--behavior is deterministic only and --repeats is real only")
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    all_ids = {case["id"] for case in dataset["retrieval"] + dataset["generation"]}
    selected = set(args.case) if args.case else all_ids
    if not selected <= all_ids:
        parser.error("unknown --case ID")
    report = {
        "metadata": metadata(args.mode, args.commit, args.dirty),
        "selection": sorted(selected),
        "repeats": args.repeats,
        "cases": [],
        "errors": [],
    }
    started = perf_counter()
    try:
        validate(dataset)
        if args.mode == "real":
            real(args, dataset, selected, report)
        else:
            report["cases"] = deterministic(dataset, selected, args.behavior)
            report["controlled_behavior"] = "executed" if args.behavior else "not_requested"
        if args.baseline:
            report["baseline"] = compatibility(report, json.loads(args.baseline.read_text()))
            if not report["baseline"]["compatible"]:
                report["errors"].append("incompatible_baseline")
    except Exception as exc:
        report["errors"].append(safe_reason(exc))
    rows = report["cases"]
    report["summary"] = aggregate(rows)
    report["elapsed_seconds"] = perf_counter() - started
    report["passed"] = bool(rows) and not report["errors"] and all(row["passed"] for row in rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"M08 {args.mode} | {sum(row['passed'] for row in rows)}/{len(rows)} checks passed")
    for row in rows:
        if not row["passed"]:
            print(f"FAIL {row['case']} ({row['stage']}): {', '.join(row['reasons'])}")
    for error in report["errors"]:
        print(f"ERROR {error}")
    print(f"Report: {args.output}")
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
