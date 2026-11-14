# M07 Research Runs

Research Runs are private to their creator within an accessible workspace. Use the
workspace panel to enter a question and optionally select up to eight indexed
sources. An empty selection searches the workspace's currently indexed sources.
Each completed run has a persistent URL, a plan, search steps, and a cited report.

A dedicated worker uses the existing API image and a PostgreSQL claim. PostgreSQL
holds the pending work and the published result, so closing a browser or losing
a Redis delivery cannot orphan a run. The worker checks for work every second.
It shares chat's PostgreSQL admission lock and permits one active generation
across chat and research. A waiting run stays queued while chat is active.
An interrupted worker's claim expires at the deadline. Start a new run to retry.
Cancellation fences publication immediately. An independent lease keeps the
slot reserved during workspace deletion until the worker stops or the lease
expires. The lease expires 15 seconds after the run deadline.

The adapter sends a JSON Schema through Ollama's existing structured-output
interface. The plan has typed search envelopes and the server validates the
whole plan before dispatch. The only callable tool accepts a query string.
Atlas supplies the authenticated workspace and user, checks index eligibility,
limits results, and never passes capabilities from text to a tool. Searches
reuse M06 hybrid retrieval and its reranker fallback. Duplicate normalized
queries are recorded and skipped without making another tool call.

| Limit | Default |
| --- | --- |
| Subquestions | 3 |
| Search envelopes | 4, including at most one optional extra search |
| Results per search | 5 |
| Synthesis excerpt text | 3,900 serialized bytes within the provider context |
| Synthesis output | 640 tokens, capped by the provider's output limit |
| Whole run, including queue time | 420 seconds |
| Pending and active runs | 8 total, one per creator and workspace |

These settings use the corresponding `ATLAS_RESEARCH_*` variables in Compose.
Planning and synthesis each have one model call. Evidence allocation reserves
one slot per represented source before adding more passages from the searches.
The report distinguishes findings, disagreements, inferences, and gaps. The
server checks references and quotations against the exact synthesis excerpts.
Reviewers should still inspect whether the cited text supports a claim.

Revision `0011_research_runs` adds the run and evidence tables and a chunk-change
trigger. The trigger clears reports and search evidence if an observed chunk
is deleted or materially changed, including chunks that were not cited.
The publish transaction checks current membership and evidence before saving.
Revision `0012_research_leases` moves admission leases into a separate table
and carries forward unexpired leases.
Downgrading to `0010_lexical_retrieval` removes M07 run data. Existing chat and
source tables are retained. Rehearse both directions on disposable PostgreSQL
before using an existing installation, with a verified backup retained.

## Run and verify

On a disposable Atlas stack, apply Alembic head, start the usual ingestion and
indexing processes, and start `research-worker` with the pinned local Ollama
model. Normal Compose starts the worker as part of the stack when launched
with `docker compose --profile llm up --build -d --wait`.

1. Upload two text PDFs with conflicting weekday gate closing times and a common
   patrol procedure. Wait until both are indexed, select both, and ask Atlas to
   compare closing times and how the patrol verifies closure.
2. Verify at least two planned questions and searches, and check the report cites
   both claims. Reload during and after the run, reopen citations with the keyboard,
   and confirm focus returns when closing the source viewer.
3. Start another run and cancel it. The run should retain its cancelled state
   after reload. In a throwaway workspace, delete one cited source after
   publication and confirm the dependent report and search evidence are cleared.

The real Chromium case uploads synthetic PDFs, including a malicious instruction
in an indexed source, and uses local Qwen. Point it at an already running
disposable frontend by setting `ATLAS_E2E_BASE_URL` to an HTTP loopback origin
on an explicit port other than 3000. Generate a fresh ID with
`[guid]::NewGuid()` in PowerShell. Start disposable PostgreSQL with
`postgres -c cluster_name=atlas-m07-<ID without hyphens>`. Give the disposable API
the same ID, including hyphens, in `ATLAS_RESEARCH_E2E_STACK_ID`. Start that API
from `apps/api` with
`uvicorn research_acceptance_api:app --app-dir tests --host 0.0.0.0 --port 8000`,
and point the disposable frontend's `ATLAS_API_INTERNAL_URL` at it. Run the worker
against the same disposable database.

Before registration, the test checks the cluster identity through the actual
frontend proxy. The acceptance API also checks the database identity on each new
connection. The test account is removed when the disposable database is discarded.

```powershell
$env:ATLAS_E2E_BASE_URL = 'http://localhost:3017'
$env:ATLAS_RESEARCH_E2E_STACK_ID = '<same disposable stack UUID>'
$env:ATLAS_REAL_RESEARCH_E2E = '1'
npm run test:e2e -- --workers=1 research-runs.spec.ts
```

Planning and synthesis each respect the configured model timeout as a wall-clock
limit. The run deadline continues to cover queue wait and execution. A timed-out
model stream closes before the worker releases the shared inference lease.
