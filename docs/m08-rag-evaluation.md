# M08 RAG evaluation

The M08 runner validates the versioned case manifest, executes controlled checks or
Atlas service calls, maps runtime evidence back to fixture IDs, and writes a JSON report.
The historical [M06 results](evaluations/m06-retrieval.json) retain their original scorer.

## Deterministic run

From the repository root in PowerShell:

```powershell
Set-Location apps/api
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pytest tests/test_m08_evaluation.py
python -m scripts.evaluate_m08 deterministic --output ../../.tmp/m08-control.json
```

The standalone command uses controlled output and the product's overview classifier.
Pass `--behavior` to include the controlled Atlas integration tests. Set
`ATLAS_TEST_DATABASE_URL` and `ATLAS_TEST_REDIS_URL` to freshly provisioned disposable
services. Obtain both IDs directly from those containers before running the check:

```powershell
$env:ATLAS_M08_POSTGRES_ID = (docker exec $testPostgres psql -U atlas -d atlas -Atc 'SELECT system_identifier FROM pg_catalog.pg_control_system()').Trim()
$env:ATLAS_M08_REDIS_ID = ((docker exec $testRedis redis-cli INFO server | Select-String '^run_id:').Line -replace '^run_id:', '').Trim()
python -m scripts.evaluate_m08 deterministic --behavior --output ../../.tmp/m08-control.json
```

Use the names of the disposable containers you created for `$testPostgres` and
`$testRedis`. The evaluator reads each service identity through the exact URL it
will pass to pytest, and starts the tests only after both match. Ordinary CI obtains
the expected IDs from its own service containers.

## Real models

Select **m08** in the **Atlas real local RAG** manual workflow. For a local run, use
Docker Compose with its own project name and free loopback ports. The following
PowerShell commands use a clean checkout, a fresh database, Redis, source storage,
and model volumes under that project. Compose 2.24.4 or newer supports the port
overrides. The pinned Qwen tag must resolve to the digest expected by Atlas.

```powershell
$id = [guid]::NewGuid()
$env:ATLAS_M08_STACK_ID = $id.ToString()
$env:ATLAS_M08_STACK_HEX = $id.ToString('N')
$project = 'atlas-m08-' + $id.ToString('N').Substring(0, 12)
$files = @('-p', $project, '-f', 'docker-compose.yml', '-f', 'infra/compose.m08.yml')
New-Item -ItemType Directory -Force .tmp | Out-Null
Invoke-WebRequest https://www.rfc-editor.org/rfc/rfc9110.html -OutFile .tmp/rfc9110.html
docker compose @files --profile llm up --build -d --wait --wait-timeout 300 api worker recovery indexer reranker ollama research-worker
docker compose @files exec -T ollama ollama pull qwen3.5:4b-q4_K_M
docker compose @files cp .tmp/rfc9110.html api:/tmp/rfc9110.html
$sha = git rev-parse HEAD
docker compose @files exec -T api python -m scripts.evaluate_m08 real --api-url http://127.0.0.1:8000 --stack-id $env:ATLAS_M08_STACK_ID --rfc-html /tmp/rfc9110.html --commit $sha --dirty no --output /tmp/m08-real.json
docker compose @files cp api:/tmp/m08-real.json .tmp/m08-real.json
docker compose @files down --volumes
```

Use `--dirty yes` for a checkout with local changes. Before a write, the runner checks
the exact API path for the expected stack UUID and independently checks the PostgreSQL
cluster name on connections it opens. The test API checks its own database connection.
`--preflight-only` runs both identity checks without creating anything. It also accepts a
loopback frontend's `/api/atlas` base path for testing a misconfigured proxy. Measurements
use the direct API because that path exposes the reranker status. Redirects are rejected.
Delete volumes only for the fresh project named by these commands.

The checked-in manifest records the expected RFC HTML SHA-256 and its extraction and
chunking settings. The runner verifies the local bytes before registration, publishes
the extracted RFC using Atlas's ingestion code, and lets the normal indexer embed it.
The runner allows up to 10 minutes for fixture indexing on CPU-only stacks.
Synthetic sources use ordinary PDF upload. Evidence IDs use fixture name and zero-based
chunk ordinal, such as `rfc:284`. UUIDs are resolved against the actual authorized
excerpts within that run.

## Read a report

- **Retrieval.** Each row lists its ranking and relevance labels. Recall is the fraction
  of labeled excerpts within K. Reciprocal rank is the inverse of the first labeled
  rank within K, or zero for a miss. K is 1, 3, and 5. Preserve the order returned by Atlas
  for ties, retain the first occurrence of each excerpt, and leave short rankings short.
  Aggregate by the mean across labeled cases. No-evidence rows report the candidate
  count separately. Those candidates are unjudged, and an empty relevance set never
  counts as evidence of answer abstention. Fallback rows remain visible and are
  excluded from the applied-reranker aggregates.
- **Generation.** Fact coverage and evidence support use required facts as the
  per-case denominator. Optional wildcard and 412 rules enter that denominator
  when mentioned. Citation validity is an all-citations check against actual
  excerpts and Atlas quotation validation. The report separately records terminal
  state, abstention, and structure. The overview rubric checks depth and distinct
  supported topics from a curated set. It is a narrow, automatic rubric. Review
  the returned public answer manually for implications or paraphrases outside
  the rubric. Case aggregates average scored cases and state their sample count.
- **Research.** Review the plan size, executed searches, evidence, both sides of the
  disagreement, patrol procedure, and allowed tool names. The injection check
  requires the instruction to appear in an executed search's retrieved evidence.
  Existing M07 acceptance tests cover cancellation and browser refresh.
- **Timing.** Retrieval times include query encoding and retrieval, including HTTP
  for the public search path. Chat time includes conversation creation, streaming,
  and reading saved history. First output measures the first non-empty streamed
  delta. Research timing includes status polling at one-second intervals. Reports
  keep individual samples and show nearest-rank p50 and p95 with counts. Indexing
  and setup appear in total elapsed time. No runner warmup is imposed.

For example, a `focused-304` row with `fact:match-false` can have valid citations.
Compare that fact's `present`, `cited`, and `expected` fields to see whether the answer
omitted the false precondition or attached an excerpt that does not support it.
Reproduce it by adding `--case focused-304` to the real command above. Add
`--repeats 2` to keep both attempts from a single fixture import.

Exit code 0 means all requested checks passed. Exit code 1 means at least one check
or setup step failed. Usage errors exit 2. A provider failure, missing trace, or
quality failure is retained in the report. The deterministic report explicitly
labels when service behavior was omitted.

Add cases with stable IDs and reviewed relevance labels. Add negative examples for
new scoring rules. When fixture semantics or scorer behavior changes, record the
reason and refresh the compact baseline using the same evaluator, model settings
and scope at both Git checkpoints where possible. `--baseline` checks mode and
fixture/scorer hashes and reports differences in runtime and scope separately.
Keep raw outputs in the ignored `.tmp` directory.

## Findings on the accepted M07 runtime

The [matched smoke snapshot](evaluations/m08-rfc-smoke-v1.json) records the
accepted checkpoint and candidate with the same versions and model settings.
Both passed three of five checks. These single samples do not establish a
latency change or quality improvement.
The snapshot uses scorer v1. Later scorers tighten method, source attribution,
patrol, and abstention checks, so their results require a new matched baseline.

- For `lost-update-paraphrase`, frozen HTML chunks 275, 278, and 291 explain
  preventing lost updates in general, with If-Match, and with If-Unmodified-Since.
  The first run missed the general passage. Applied MiniLM retrieved both
  method-specific passages. The semantic and hybrid paths retrieved none of the
  three in their top five.
- The exact `restricted-etags` question routed to focused retrieval, but its
  observed context used RFC chunks 0, 447 and 355. Qwen claimed the RFC did not
  define ETags beyond their inclusion in a 304 response. The benchmark now
  requires validator evidence from the ETag definition and flags that claim.

Both cases are reproducible with `--case`. M08 records the product behavior in
the evaluation report.
