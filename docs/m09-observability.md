# M09 Observability

Atlas exports allowlisted OpenTelemetry signals to a local Collector. Prometheus
scrapes the Collector's metrics endpoint. The Collector forwards spans to Tempo.
Grafana reads both stores. Application JSON logs stay in Docker and can be matched
to a span using its trace ID.

## Start and stop

From the repository root with Docker Compose v2:

```powershell
$obs = @('-f', 'docker-compose.yml', '-f', 'infra/compose.observability.yml', '--profile', 'observability')
docker compose @obs up -d collector prometheus tempo grafana
docker compose @obs up --build -d api worker indexer recovery research-worker web
```

Open [Atlas observability](http://127.0.0.1:3001/d/atlas-observability/atlas-observability).
The dashboard defaults to the past 30 minutes, with five-minute rate and percentile
windows. Empty panels mean no matching samples. The collector scrape panel shows
whether Prometheus can reach the Collector. Generate traffic and allow two scrapes
before interpreting rates. Use Grafana Explore with **Atlas Metrics** for raw counters
and **Atlas Traces** for TraceQL and trace lookup.

Start Ollama using the existing `llm` profile if you want local generation. The
observability services have no Atlas service dependencies and can be stopped and
restarted independently:

```powershell
docker compose @obs stop collector prometheus tempo grafana
docker compose @obs up -d collector prometheus tempo grafana
```

Ordinary `docker compose up` leaves export off. Recreating Atlas services with only
the base file removes their exporter setting. Starting the overlay opts those
services in through `ATLAS_TELEMETRY_ENDPOINT`. Only Grafana publishes a telemetry
port, on loopback (override with `ATLAS_GRAFANA_PORT`). Grafana uses local anonymous
Viewer access. Keep this stack local.

Allow approximately 1.3 GiB additional container memory. Prometheus retains up to
24 hours or 512 MB, whichever limit it reaches first, plus its write-ahead log.
Tempo retains blocks for 24 hours and its disk use scales with trace volume.
Both stores use project-scoped volumes. Structured log retention follows Docker
configuration. No log storage service is required.

## Debug a slow search

1. In **Retrieval stage p95**, look for a jump in **reranking**. Compare with
   **Reranking outcomes** over the same interval. For example, a private reranker
   timeout raises the fallback rate while search still returns its fused candidates.
2. Run `docker compose @obs logs --since 5m api | Select-String '"event": "reranking"'`.
   The fallback event has a bounded category such as `timeout`, an API request ID
   and the reranking span's trace ID.
3. Paste the trace ID into Grafana Explore with **Atlas Traces**. Compare the
   reranking, query embedding and candidate search spans. The HTTP span records
   the route template and response status class. The same request ID appears in
   `X-Request-ID` on the response. A reranking timeout can therefore explain
   degraded results even when the search response was 200.

For ingestion and indexing, match the source UUID and generation across API and
worker events. Indexing can advance generation for another successful batch.
A retry event and the next claim's attempt identify a retry. A duplicate or stale
delivery can appear as unclaimed without an execution sample. For Research Runs,
match the durable run UUID across admission, claim, worker trace, and terminal
transition. Trace context starts afresh in workers and after retries or restarts.
Proxy-generated errors have their own request ID in the response and web log.
The browser boundary forwards neither trace context nor baggage. Upstream API
response IDs pass through the proxy as before.

## Measurement and privacy

- HTTP duration covers request receipt to response start. Chat first output is
  generator start to the first nonblank delta. Terminal stream timing starts at
  HTTP response start and ends when the ASGI response exits. A stream without a
  delta has no first-output sample. An HTTP 200 can have a failed stream outcome.
- Ingestion and indexing queue wait begin at the durable eligibility timestamp
  and exclude scheduled retry backoff. Research wait starts at creation and is
  measured on claim. Runs cancelled or expired while queued lack a claim sample.
- Durations use monotonic elapsed seconds except for cross-process queue waits,
  which use the existing database timestamps. Histogram boundaries in seconds
  are 0.005, 0.025, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300 and 600.
- Model timing covers a streamed provider call, including reading its output.
  Token counters use only provider-reported input and output totals on completed
  calls. Missing counts, local estimates and unreported partial usage are omitted.
- Local traces sample all operations. The SDK batches up to 512 pending spans
  per process and exports in the background. OTLP export has a one-second retry
  budget and the process shutdown wait is capped at 2.5 seconds. RQ forked jobs
  perform a bounded flush after execution. They send delta metrics accumulated by
  the Collector. Those counters reset on Collector restart and idle series expire
  after 15 minutes. Telemetry is best effort and drops can occur during outages.
- Route labels come from matched router templates, with `unmatched` for requests
  lacking a route match. Metric labels use fixed names and bounded outcomes.
  Operation, request, and trace IDs are correlation fields only. Atlas registers
  its own SDK providers without activating framework or HTTP client auto-capture.
  The JSON log formatter discards raw library messages, arguments, and tracebacks.
  Prompts, content, URLs, headers, cookies, and body fields are excluded.

## Validate with isolated resources

Use the fresh project, unique cluster identity, and loopback port overrides in
[the M08 guide](m08-rag-evaluation.md#real-models). Add
`-f infra/compose.observability.yml --profile observability` to the same command
line and set a free `ATLAS_GRAFANA_PORT`. Verify the test API and database identities
before any writes. For host-side tests verify PostgreSQL and Redis through the
actual test URLs against identities read directly from the disposable containers.

```powershell
Set-Location apps/api
python -m pytest
ruff check .
python -m scripts.evaluate_m08 deterministic --output ../../.tmp/m09-m08-standalone.json
```

Browser checks use the existing Playwright suite. Point `ATLAS_E2E_BASE_URL` at the
isolated web service. For the chat contract regressions use the existing
`infra/compose.chat-test.yml` override and set `ATLAS_CHAT_E2E=1`. For live Research
Runs use the M08 identity route and the existing `ATLAS_REAL_RESEARCH_E2E` gate.
