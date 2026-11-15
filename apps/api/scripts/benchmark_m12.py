"""Bounded, opt-in Atlas benchmark using the frozen M08 fixtures and scorer."""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import UUID, uuid4

import httpx

from scripts.evaluate_m08 import (
    DATASET,
    MODES,
    metadata,
    retrieval_result,
    safe_reason,
    validate,
    verify_behavior_target,
)
from scripts.m08_live import EvaluationError, Live, check_origin, verify_target
from scripts.m08_scoring import score_generation

GENERATION = ("focused-304", "broad-insights", "research-conflict")
RETRIEVAL = ("etag", "304", "weak-phrase", "lost-update-paraphrase")
BOUNDARIES = {
    "ingestion": "Successful upload response to first observed indexed status; one-second polling",
    "semantic": "Query embedding and authorized database vector ranking; in process",
    "hybrid": "Query embedding and authorized database fusion; in process",
    "reranked": "Direct authenticated search HTTP request through full API retrieval",
    "chat": "SSE POST to first nonblank delta and end of stream; through Next.js",
    "research": "Submission start to observed terminal state; through Next.js, one-second polling",
    "research_queue": "Persisted queued to planning timestamps",
}


class Benchmark(Live):
    def __init__(self, dataset, args):
        super().__init__(
            dataset, args.proxy, args.stack_id, args.rfc_html, args.origin, compose_proxy=True
        )
        check_origin(args.api_url)
        self.direct = httpx.Client(
            base_url=args.api_url,
            headers=self.client.headers,
            trust_env=False,
            timeout=20,
        )
        self.postgres_id = args.postgres_id
        self.redis_id = args.redis_id
        self.ingestion = {}

    def verify(self):
        super().verify()
        verify_target(self.direct, self.stack_id)
        verify_behavior_target(
            self.settings.database_url,
            self.settings.redis_url,
            postgres_id=self.postgres_id,
            redis_id=self.redis_id,
        )

    def request(self, method, path, **kwargs):
        result = super().request(method, path, **kwargs)
        if method == "POST" and path.endswith("/sources/upload"):
            size = len(kwargs["files"]["file"][1])
            self.ingestion[result["id"]] = {"started": perf_counter(), "file_bytes": size}
        elif method == "GET" and path.startswith(f"{self.base}/sources/"):
            row = self.ingestion.get(path.rsplit("/", 1)[-1])
            if row is not None and "seconds" not in row:
                status = (result.get("indexing") or {}).get("status")
                if status == "indexed":
                    row.update(
                        seconds=perf_counter() - row["started"],
                        chunks=result["chunk_count"],
                        passed=True,
                    )
                elif status == "failed" or result["status"] == "failed":
                    row.update(seconds=None, passed=False, reason="fixture_index_failed")
        return result

    def retrieve(self, case, mode):
        if mode != "reranked":
            return super().retrieve(case, mode)
        return self.search(case["query"], self.ids["rfc"])

    def search(self, query, source_id):
        cookie_header = "; ".join(f"{item.name}={item.value}" for item in self.client.cookies.jar)
        start = perf_counter()
        response = self.direct.post(
            self.base + "/search",
            headers={"Cookie": cookie_header},
            json={
                "query": query,
                "source_ids": [str(source_id)],
                "limit": 5,
            },
        )
        if not response.is_success:
            raise EvaluationError(f"http_{response.status_code}")
        return (
            self.evidence_ids([item["chunk_id"] for item in response.json()["items"]]),
            response.headers.get("x-atlas-rerank", "unknown"),
            perf_counter() - start,
        )

    def reopen(self, citations):
        if not citations:
            return False
        for citation in citations:
            fixture = self.live.get(citation["chunk_id"])
            if not fixture:
                return False
            path = f"{self.base}/sources/{citation['source_id']}/chunks"
            items = self.request("GET", path, params={"offset": fixture["ordinal"], "limit": 1})
            if not any(item["id"] == citation["chunk_id"] for item in items["items"]):
                return False
        return True

    def cancel(self, case):
        start = perf_counter()
        run = self.request(
            "POST",
            self.base + "/research-runs",
            json={
                "question": case["question"],
                "request_id": str(uuid4()),
                "source_ids": [str(self.ids[key]) for key in case["sources"]],
            },
        )
        path = f"{self.base}/research-runs/{run['id']}"
        before = self.request("GET", path)["status"]
        self.request("POST", path + "/cancel", json={})
        status = self.request("GET", path)["status"]
        return {
            "passed": status == "cancelled",
            "before": before,
            "status": status,
            "seconds": perf_counter() - start,
        }

    def contend(self, chat, research):
        first = self.request("POST", self.base + "/conversations", json={})
        second = self.request("POST", self.base + "/conversations", json={})
        path = self.base + "/chat/stream"
        body = {
            "question": chat["question"],
            "request_id": str(uuid4()),
            "source_ids": [str(self.ids[key]) for key in chat["sources"]],
            "conversation_id": first["id"],
        }
        with self.client.stream("POST", path, json=body) as stream:
            if not stream.is_success:
                raise EvaluationError(f"http_{stream.status_code}")
            canceled = self.cancel(research)
            with self.client.stream(
                "POST",
                path,
                json={
                    **body,
                    "request_id": str(uuid4()),
                    "conversation_id": second["id"],
                },
            ) as competing:
                busy = competing.status_code
            stream.read()
        return {
            **canceled,
            "busy_http_status": busy,
            "passed": canceled["passed"] and canceled["before"] == "queued" and busy == 429,
        }

    def close(self):
        try:
            super().close()
        finally:
            self.direct.close()


def attempt(rows, case, stage, measure):
    try:
        outcome = measure()
    except Exception as error:
        outcome = {"passed": False, "seconds": None, "reasons": [safe_reason(error)]}
    rows.append({"case": case, "stage": stage, **outcome})


def summarize(rows):
    result = {}

    def summary_key(row):
        return row["stage"] + (f":{row['model_state']}" if "model_state" in row else "")

    for stage in dict.fromkeys(summary_key(row) for row in rows):
        group = [row for row in rows if summary_key(row) == stage]
        durations = [row.get("seconds", row.get("retrieval_seconds")) for row in group]
        values = [
            value
            for value, row in zip(durations, group, strict=True)
            if value is not None and row["passed"] is True
        ]
        result[stage] = {
            "samples": len(group),
            "passed": sum(row["passed"] is True for row in group),
            "failed": sum(row["passed"] is False for row in group),
            "unavailable": sum(row["passed"] is None for row in group),
            "timed_successes": len(values),
            "median_seconds": median(values) if values else None,
            "range_seconds": [min(values), max(values)] if values else None,
        }
    return result


def generate(live, case):
    observed = live.generate(case)
    quality = score_generation(case, observed, live.live)
    reopened = live.reopen(observed.get("citations", []))
    result = {
        "passed": quality["passed"] and reopened,
        "reasons": quality["reasons"] + ([] if reopened else ["citation_reopen_failed"]),
        "citations_valid": quality.get("citations_valid"),
        "citations_reopened": reopened,
        "status": observed["status"],
        "outcome": observed.get("outcome"),
    }
    if case["path"] == "chat":
        result.update(
            seconds=observed["stream_seconds"],
            first_delta_seconds=observed["stream_first_output_seconds"],
            terminal=observed["stream_terminal"],
            strategy=observed["strategy"],
            model_state="first_request" if case["id"] == "focused-304" else "resident",
        )
    else:
        stages = {
            stage["status"]: datetime.fromisoformat(stage["at"]) for stage in observed["stages"]
        }
        queue = stages.get("planning", stages["queued"]) - stages["queued"]
        result.update(
            seconds=observed["seconds"],
            queue_seconds=queue.total_seconds() if "planning" in stages else None,
        )
    return result


def execute(args, dataset, report):
    live = Benchmark(dataset, args)
    rows = report["rows"]
    try:
        if args.fallback_expect:
            report["runtime"] = live.setup({"primary", "secondary"})
            evidence, status, seconds = live.search(
                "When does North Gate close?", live.ids["primary"]
            )
            expected = (
                status == "applied"
                if args.fallback_expect == "applied"
                else status
                in {
                    "timeout",
                    "unavailable",
                }
            )
            rows.append(
                {
                    "case": args.fallback_expect,
                    "stage": "degradation",
                    "seconds": seconds,
                    "rerank_status": status,
                    "evidence": evidence,
                    "passed": expected
                    and bool(evidence)
                    and all(item.startswith("primary:") for item in evidence),
                }
            )
            return
        report["runtime"] = live.setup({"rfc", "primary", "secondary"})
        report["runtime"]["warmup"] = (
            "Fresh inference processes expected; readiness warms embedding; no Qwen prewarm. "
            "First chat includes model load if cold; later generation shares the resident model."
        )
        report["runtime"]["ollama_cpus"] = args.ollama_cpus
        report["runtime"]["cpu_description"] = args.cpu_description
        rows.append(
            {
                "case": "rfc",
                "stage": "ingestion",
                "file_type": "html",
                "file_bytes": args.rfc_html.stat().st_size,
                "chunks": dataset["rfc"]["chunk_count"],
                "seconds": None,
                "passed": None,
                "reasons": ["frozen_rfc_published_without_upload_or_url_submission"],
            }
        )
        for case in dataset["retrieval"]:
            if case["id"] in RETRIEVAL:
                for mode in MODES:
                    attempt(
                        rows,
                        case["id"],
                        mode,
                        lambda case=case, mode=mode: retrieval_result(
                            case, mode, *live.retrieve(case, mode)
                        ),
                    )
        cases = {case["id"]: case for case in dataset["generation"]}
        if report["runtime"]["model_available"]:
            attempt(
                rows,
                "research-cancel",
                "cancellation",
                lambda: live.cancel(cases["research-conflict"]),
            )
            for name in GENERATION:
                case = cases[name]
                attempt(rows, name, case["path"], lambda case=case: generate(live, case))
            attempt(
                rows,
                "chat-versus-research",
                "contention",
                lambda: live.contend(cases["focused-304"], cases["research-conflict"]),
            )
            attempt(
                rows,
                "post-contention-research",
                "recovery",
                lambda: generate(live, cases["research-conflict"]),
            )
        else:
            for name in GENERATION:
                rows.append(
                    {
                        "case": name,
                        "stage": cases[name]["path"],
                        "passed": None,
                        "seconds": None,
                        "reasons": ["local_model_unavailable"],
                    }
                )
    finally:
        names = {str(value): key for key, value in live.ids.items()}
        for key, row in live.ingestion.items():
            rows.append(
                {
                    "case": names.get(key, "synthetic-pdf"),
                    "stage": "ingestion",
                    "file_type": "pdf",
                    "queue_seconds": None,
                    "queue_missing_reason": "not_exposed_in_source_status",
                    **{k: v for k, v in row.items() if k != "started"},
                    "passed": row.get("passed", False),
                    "seconds": row.get("seconds"),
                    "reasons": []
                    if row.get("passed")
                    else [row.get("reason", "index_not_observed")],
                }
            )
        try:
            live.close()
        except Exception as error:
            rows.append(
                {
                    "case": "workspace-cleanup",
                    "stage": "cleanup",
                    "passed": False,
                    "seconds": None,
                    "reasons": [safe_reason(error)],
                }
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--stack-id", type=UUID, required=True)
    parser.add_argument("--postgres-id", required=True)
    parser.add_argument("--redis-id", required=True)
    parser.add_argument("--rfc-html", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--dirty", choices=("yes", "no"), required=True)
    parser.add_argument("--ollama-cpus", type=float, required=True)
    parser.add_argument("--cpu-description", default="unreported")
    parser.add_argument("--fallback-expect", choices=("fallback", "applied"))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        parser.error("Provide a full Git SHA")
    if not args.proxy.rstrip("/").endswith("/api/atlas"):
        parser.error("Use the actual frontend /api/atlas proxy")
    report = {
        "version": 1,
        "metadata": metadata("real", args.commit, args.dirty),
        "boundaries": BOUNDARIES,
        "rows": [],
    }
    try:
        dataset = json.loads(DATASET.read_text(encoding="utf-8"))
        validate(dataset)
        execute(args, dataset, report)
    except Exception as error:
        report["error"] = safe_reason(error)
    report["summary"] = summarize(report["rows"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for stage, result in report["summary"].items():
        print(
            f"{stage}: {result['passed']}/{result['samples']} passed; "
            f"median {result['median_seconds']} s"
        )
    if "error" in report:
        print(f"Benchmark stopped: {report['error']}")
    return int(
        "error" in report
        or any(row["passed"] is not True and row["case"] != "rfc" for row in report["rows"])
    )


if __name__ == "__main__":
    raise SystemExit(main())
