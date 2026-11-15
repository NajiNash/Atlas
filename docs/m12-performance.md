# Atlas M12 performance baseline

The benchmark is opt-in. It reuses the [M08 fixture and scorer](m08-rag-evaluation.md),
including the checksum-verified RFC HTML and the conflicting-source PDFs.
It uses a new Compose project, database, Redis and source volume per run.
Before account creation it checks the browser-facing proxy against the stack
UUID, verifies the direct API through the same marker, and independently checks
PostgreSQL's cluster and system identities and Redis's run ID.

## Reproduce

Install Git, PowerShell 7 and Docker Desktop with Linux containers. The command
requires free loopback ports 18142 and 13142, network access for the public RFC
and first-time model downloads, and room for the images and model weights.
The supported Ollama tag is `qwen3.5:4b-q4_K_M`. Atlas checks its digest before
generation. Allocate enough Docker memory for Ollama (6 GiB container limit),
embedding (2 GiB), MiniLM (768 MiB), PostgreSQL, and the workers.

```powershell
pwsh -File infra/benchmark/run.ps1
```

Use `-ApiPort` and `-WebPort` for alternate free ports, and `-OllamaCpus`
to set the CPU budget. Keep these values constant across comparisons.
The script writes a main JSON report, fallback and recovery reports, a count
of fallback log events, and service status under `.tmp/atlas-m12-*/`.
It returns a failure if an observed gate fails or a required capability is
unavailable. The RFC fixture is seeded from frozen HTML through normal
publication and indexing. Its ingestion latency is reported as unavailable
since this skips browser upload or live URL fetch.

For deterministic checks from the repository root with Python 3.13:

```powershell
Push-Location apps/api
try {
    python -m pip install -r requirements.lock
    python -m pip install --no-deps -e .
    python -m pytest -q tests/test_benchmark_m12.py
    python -m scripts.evaluate_m08 deterministic --output ../../.tmp/m08-control.json
} finally { Pop-Location }
```

On Windows, Bash can invoke the PowerShell 7 wrapper via `pwsh -File`. On Linux, follow the
[M08 Compose commands](m08-rag-evaluation.md#real-models) with shell-specific
environment export and line continuation. The M12 wrapper restores its input
environment when it exits. It removes only its project containers and networks
by default and retains volumes. If you used `-KeepStack`, remove its containers
and network using the exact project name printed by the wrapper:

```powershell
$project = 'atlas-m12-REPLACE-WITH-PRINTED-ID'
$containers = @(docker ps -aq --filter "label=com.docker.compose.project=$project")
if ($containers.Count) { docker rm -f @containers }
$networks = @(docker network ls -q --filter "label=com.docker.compose.project=$project")
if ($networks.Count) { docker network rm @networks }
```

## Timing and interpretation

PDF ingestion runs from upload acceptance to the first indexed response. The
polling interval is one second. Source status does not expose per-source queue
samples. M09 exports queue wait independently as `atlas_queue_wait`.
Semantic and hybrid durations cover the direct M08 embedding and database code.
Reranked retrieval includes direct authenticated API HTTP overhead and MiniLM.
These boundaries prevent a strict subtraction of the hybrid time from the API
time to estimate MiniLM cost.

Chat first-delta and total timings start at the stream POST and exclude
conversation creation and the subsequent history/citation reads. Research
elapsed time runs from submission to observed terminal status. Queue time uses
persisted queued and planning timestamps. Neither client measurement assigns the
unobserved remainder to Ollama. Use the M09 model and retrieval spans when a
component breakdown matters. Treat the first request and subsequent requests
separately. No p95 is calculated for this small suite. The report keeps failures
and missing values alongside successful samples.

## Debug slow or degraded search

A search can return 200 with authorized fused results when MiniLM is down.
Stop only the disposable reranker during the fallback rehearsal and see the
`reranking` outcome change to `fallback` in the API logs. Restart it and
check the response header returns to `applied`. With the
[observability overlay](m09-observability.md), correlate the HTTP request ID
to the reranking trace and compare its span with `query_embedding` and
`candidate_search_fusion`. The fallback is implemented by
`atlas_api/hybrid_retrieval.py` in `rerank()`. It retains RRF ordering
and the same scope. See the [demo walkthrough](m12-demo.md).

## Initial live rehearsal

The [compact baseline](evaluations/m12-initial-baseline.json) records a local
run based on `dc324ac` with the M12 harness in the working tree, on a Core
i5-13420H running Docker Linux with 12 logical CPUs and 7.58 GiB assigned to
its VM. Qwen 3.5 4B Q4_K_M ran with four CPUs and the pinned digest. The BGE
embedding and MiniLM services were CPU-limited separately by Compose. No
Qwen-specific warm-up was issued.

| Measurement | Observed |
| --- | --- |
| Fresh PDF upload acceptance to indexed | 5.46 and 7.51 s for 4,622 and 744 bytes, one chunk each |
| Semantic retrieval | 4/4 quality checks, 61 ms median |
| Hybrid retrieval | 4/4 quality checks, 70 ms median |
| Full reranked API search | 4/4 quality checks, 1.86 s median |
| Focused 304 chat, first local generation | 91.15 s first delta, 104.99 s stream |
| Broad three-insight chat, later request | 40.17 s first delta, 127.71 s stream |
| Research cancellation | Accepted and verified cancelled in 0.14 s |
| Research report | Polling observed HTTP 503, while the worker recorded model unavailable |

The two exact RFC answers passed M08 scoring. Both citation sets resolved
through fresh reads of history and live excerpts. The four retrieval cases
use M08 relevance labels. No ungraded timing query is included. These
single-run generation observations should be read independently.

Generation is the largest user-visible delay observed here. The 60–70 ms
median embedding-plus-database paths and the roughly two-second reranked
endpoint were much shorter than the chat streams. The broad pipeline makes
separate structured calls for subtasks. The measured gap includes model
runtime, API work, and provider/network overhead. It does not establish a
per-stage breakdown by itself. Ollama's request log accounted for about
101 seconds across two focused calls and 127.5 seconds across three broad
calls in that first run. This includes provider-side queueing, prompt
processing, and decoding. It identifies the model service as the dominant
source of elapsed chat time under those conditions. The Research failure
occurred as concurrent disposable
services and local checks increased load. No matched experiment establishes
the cause, so the failure is retained in the baseline. There is no
before/after performance claim and no change to safety limits or timeouts.

## Documented entry point rehearsal

The PowerShell entry point ran on the same hardware with a second fresh data
project and the previously downloaded pinned model weights. Each required
case passed. The compact JSON contains the per-query outcomes, timing
boundaries, and both observations. This was a reproduction under different
background load, so the durations do not establish a speedup.

| Measurement | Observed |
| --- | --- |
| Fresh PDF ingestion | 8.34 and 9.39 s, one indexed chunk each |
| Semantic, hybrid, reranked search | 4/4 each, medians 113 ms, 71 ms, and 2.00 s |
| Focused chat | 94.41 s first delta, 107.91 s stream |
| Broad chat | 35.79 s first delta, 103.79 s stream |
| Cited Research Run | 98.39 s elapsed, 0.93 s queued |
| Inference contention | Research queued and cancelled, second chat received HTTP 429 |
| Slot recovery | Next Research Run completed in 69.01 s and reopened its citations |
| MiniLM outage | Scoped hybrid results in 666 ms with timeout fallback and one fallback event |
| MiniLM restart | Reranking applied in 333 ms for the synthetic query |

The degradation probe uses a small selected-source corpus. Its durations
are not directly comparable to the RFC retrieval rows. The RFC was
checksum-verified and indexed into 491 chunks. The benchmark records an
unavailable RFC submission duration because it publishes frozen bytes.

### Run the live browser checks serially

After the benchmark exits with `-KeepStack`, use its printed project and web
port. The test explicitly checks the API marker before it creates an account.
Do not launch this concurrently with the benchmark because the model slot is shared.

```powershell
$project = 'atlas-m12-REPLACE-WITH-PRINTED-ID'
$env:ATLAS_E2E_BASE_URL = 'http://localhost:13142'
$env:ATLAS_RESEARCH_E2E_STACK_ID = (docker exec "$project-api-1" printenv ATLAS_RESEARCH_E2E_STACK_ID).Trim()
$env:ATLAS_M08_STACK_ID = $env:ATLAS_RESEARCH_E2E_STACK_ID
$env:ATLAS_M08_STACK_HEX = $env:ATLAS_M08_STACK_ID.Replace('-', '')
# Match the RFC benchmark's 1200-character chunks for browser URL ingestion.
$env:ATLAS_M08_WORKER_CHUNK_CHARS = '1200'
docker compose -p $project -f docker-compose.yml -f infra/compose.m08.yml up -d --no-deps worker
$env:ATLAS_M12_RFC_E2E = '1'
$env:ATLAS_REAL_RESEARCH_E2E = '1'
Push-Location apps/web
try {
    node ../../node_modules/@playwright/test/cli.js test --project=desktop --workers=1 real-html-overview.spec.ts research-runs.spec.ts
} finally { Pop-Location }
```

Install project dependencies with `npm ci` and Chromium with
`npx playwright install chromium` before the browser run.
