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

For CPU-only Docker in Bash, use PowerShell 7 via `pwsh -File`, or follow the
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
