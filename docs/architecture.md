# Atlas architecture

```mermaid
flowchart LR
  Browser -->|HTTPS in production| Web
  subgraph Host[Single Compose host]
    Web[Next.js · public entry via TLS proxy]
    Web -->|Allowlisted same-origin API proxy| API[FastAPI]
    subgraph Private[Private services and data]
      PG[(PostgreSQL + pgvector)]
      Redis[(Redis / RQ)]
      Workers[Ingestion · indexing · recovery]
      Research[Research worker]
      Embed[Embedding service]
      Rank[MiniLM reranker]
      Ollama[Ollama / Qwen]
      Files[(Original PDFs)]
      Collector[OTel Collector]
      Metrics[Prometheus]
      Traces[Tempo]
      Grafana[Grafana · loopback]
    end
    API --> PG & Redis & Embed & Rank & Ollama & Files
    Workers --> PG & Redis & Files & Embed
    Research --> PG & Embed & Rank & Ollama
    API & Workers & Research --> Collector
    Collector --> Traces
    Metrics -->|Scrapes| Collector
    Grafana --> Metrics & Traces
  end
```
## Request and process boundaries
Next.js serves both routes; browser-only state is confined to client components. Public product copy and conceptual diagrams distinguish future features from implemented functions. Release images check readiness through the same-origin Next.js `/api/atlas` route handler. The local default can use a loopback API port directly. Account and workspace operations always pass through the Next.js proxy to FastAPI. See [M02 contracts and security design](auth-workspaces.md). The API origin is a public browser URL, configured at frontend build/dev-server time.

FastAPI is constructed by a factory so tests can inject settings. Pydantic Settings loads `ATLAS_` environment variables, validates a PostgreSQL psycopg URL and explicit CORS origins. SQLAlchemy owns a lazily connecting pool, uses pre-ping and a three-second connection timeout, and disposes it at shutdown. Sync handlers run in FastAPI's thread pool; blocking database work does not run on the async event loop.

`GET /health` is process liveness and never queries the database. `GET /ready` checks PostgreSQL using `SELECT 1`; failure is a 503 with a safe structured error. Successful health/readiness responses use Pydantic contracts. Errors contain `code`, `message`, and a generated request ID, also returned in `X-Request-ID`. Internal errors are logged server-side without leaking credentials. Responses are not cached.

Alembic owns schema evolution. The first revision is intentionally empty and preserved. Revision `0002_auth_workspaces` adds users, hashed sessions, workspaces, memberships, and shared authentication counters. Models register with the declarative Base for schema checks. Nothing creates tables implicitly on startup. Compose runs migrations once after the database healthcheck and before the API starts.

## M04 semantic retrieval

The workspace uses the same-origin proxy for search and source index status.
A private CPU inference service serves one pinned embedding profile. A dedicated
RQ indexer checkpoints vectors in PostgreSQL, and the recovery service discovers
ready M03 sources and reconciles indexing independently of ingestion status.
Search authorizes the caller before inference and ranks only fully indexed
passages from the authorized workspace using pgvector cosine distance.
See [M04 semantic search](m04-semantic-search.md) for the state machine and evaluation.

## M07 research runs

A dedicated worker claims private runs from PostgreSQL under chat's inference
admission lock. The worker validates a structured Qwen plan, calls authorized
hybrid search, and publishes a validated report after rechecking evidence.
The browser polls the saved run through the existing same-origin proxy.
See [Research Runs](m07-research-runs.md) for persistence and lifecycle details.

## Operational limits
Development uses example credentials and loopback ports. Production requires explicit HTTPS origins, Secure cookies, unique database credentials, and an operator-managed TLS proxy. See [M11 release and recovery](m11-release.md). M03 retries interrupted ingestion. The readiness indicator refreshes on request. Secret management, persistent observability, and database failover are deployment concerns. M02 authentication has conservative shared rate limits; production edge protection remains separate. `SELECT 1` verifies connectivity, not migration currency or domain-level health. Healthcheck timing and failed migration startup behavior are explicit in Compose.

Windows native database connections use 127.0.0.1 explicitly to avoid IPv6 localhost resolution against an IPv4-only published Docker port. Migrations have a five-second connection timeout; API readiness uses three seconds.

## M02 flow

```mermaid
flowchart LR
  Browser -->|same-origin JSON + cookie + CSRF header| Proxy[Next.js M02 route handler]
  Proxy -->|allowlisted requests, original Origin| API[FastAPI]
  API -->|Argon2id verification / SHA-256 session lookup| PG[(PostgreSQL)]
  API -->|membership + canonical owner checks| PG
```

The shell is rendered only after `/auth/me` succeeds. This is a presentation gate; FastAPI independently enforces authentication and authorization for every protected request. Database transactions atomically create workspaces and owner memberships. M03 source tables and worker services build on this boundary.

## M03 source processing

The workspace library uses the same-origin proxy. Only the upload route accepts
multipart. PostgreSQL owns sources, ordered excerpts, and deletion receipts. Redis
delivers generation-specific jobs to a dedicated worker, and a separate service
reconciles due or interrupted attempts and pending deletions. Original PDFs live on
a private volume. See [M03 ingestion](m03-ingestion.md) for the request flow, state
machine, and recovery boundaries.

## M05 grounded conversations

The optional LLM adapter sits after shared M04 retrieval; it does not own authorization or persistence. FastAPI claims a private conversation turn in PostgreSQL, selects compatible authorized passages, closes transactions during inference, streams provisional SSE, then validates references and atomically publishes the answer and chunk references. The final transaction rechecks membership and live evidence. Conversation history is private to its creator, with workspace membership required.

Broad overview requests use at most three complete, samples spread across document positions after excluding document scaffolding. Each sample gets one structured insight generation, with a shared aggregate output budget and deadline. The server verifies the quoted anchor against that exact authorized excerpt before emitting the insight; meaning and practical implications remain model-generated interpretations. Focused question retrieval and M04 indexing are unchanged.

A source-chunk deletion trigger clears affected generated answers before citation rows cascade away. Document excerpts are reconstructed from live authorized chunks rather than copied into history. The browser reuses the existing excerpt viewer. See [M05 architecture and limits](m05-rag-chat.md). Autonomous actions remain outside scope.


M05 overview quotations are materialized from an authorized, source-scoped anchor
ID, not model-authored quotation strings. The server prefers intact explanatory
paragraphs, preserves complete qualifying clauses, and frames the explanation
using the anchor’s stated certainty. Generated explanation/decision fields are
bounded within the existing aggregate token budget. The original exact-span
validator still runs before any insight delta or final citation publication.

A terminal stream error follows a committed failed turn. The research desk
invalidates its history snapshot on failure as well as success. If transport
cancellation is still settling, it polls only the identified interrupted turn
until the server reports a terminal state; it does not mark other ongoing turns
failed or persist a client-invented completion state.

## M06 shared hybrid retrieval

Search and focused chat now call `hybrid_retrieval.retrieve`: independently scoped
vector and PostgreSQL full-text channels, stable chunk-ID deduplication, RRF, and
a private pinned CPU cross-encoder. A single read-only snapshot keeps channel
eligibility/counts consistent during indexing. No transaction is held while the
model runs; live eligibility and caller authorization are checked again afterward.
Chat neighbors are offered to the reranker within its 24-candidate budget rather
than appended after ranking. Broad-document requests keep their dispersed sampler.

Revision 0010 adds only a GIN expression index over existing plaintext. PostgreSQL
maintains it with the chunk transaction; no embedding rewrite, source mutation or
new domain table is needed. Reranking has an independent resource cap and can fail
to an observable authorized hybrid fallback without making API readiness depend
on its model. M05's inherited dependency registration, deletion triggers, writer
fence, quotation validation and atomic publication are unchanged. See
[M06 boundaries and measurements](m06-hybrid-retrieval.md).

## M08 evaluation

The versioned [M08 suite](m08-rag-evaluation.md) uses a fixed corpus and
fixture-level evidence identifiers. The deterministic runner checks metric math,
scoring, and controlled Atlas behavior. The real runner creates a fresh workspace
in an identity-checked disposable stack, calls the existing retrieval, chat, and
Research Runs paths, and maps live citations back to the fixture manifest. The
report preserves ranked evidence and per-case failures for both modes.

## M09 local telemetry

Atlas records application-level OpenTelemetry metrics and spans at HTTP, worker,
retrieval, generation and Research Runs boundaries. The optional Compose overlay
routes these signals through a local Collector to Prometheus and Tempo, with
Grafana provisioned for both. Durable source and run IDs bridge request and worker
logs across restarts. [M09 observability](m09-observability.md) describes the
privacy boundary and timing semantics.


## End-to-end flows

```mermaid
flowchart LR
  A[PDF or URL submission] --> B[Proxy and FastAPI authorize member]
  B --> C[Save source row and PDF if applicable]
  C --> D[RQ delivers fenced extraction attempt]
  D --> E[Publish ordered excerpts in PostgreSQL]
  E --> F[Schedule indexing and embed bounded batches]
  F --> G[Commit vector checkpoints]
  G --> H[Expose source after indexing completes]
  R[Recovery reconciles durable job state] -.-> D & F
```

```mermaid
flowchart LR
  A[Search or chat question] --> B[Verify session and workspace scope]
  B --> C{Chat intent}
  C -->|Search or focused chat| D[Embed + scoped vector and lexical ranking]
  D --> E[RRF + MiniLM or fused fallback]
  C -->|Broad chat| F[Sample substantive excerpts across selected sources]
  E -->|Search| G[Recheck access and return passages]
  E & F --> H[Generate with Qwen in the shared slot]
  H --> I[Validate claim and quotation references before streaming them]
  I --> J[Recheck authorization and evidence in publication transaction]
  J --> K[Save turn with chunk references]
  K --> L[Reload conversation and reopen authorized live excerpt]
```

```mermaid
flowchart LR
  A[Authorized Research Run request] --> B[Commit queued row]
  B --> C[Claim shared generation slot and durable lease]
  C --> D[Validate model plan and execute scoped searches]
  D --> E[Record steps and synthesize from bounded excerpts]
  E --> F[Validate citations and retry once when invalid]
  F --> G[Publication transaction rechecks evidence and membership]
  G --> H[Save report and emit terminal event after commit]
  H --> I[Browser reloads run and opens cited excerpts]
  B & C & E --> X[Cancellation fences publication]
  X --> Y[Worker releases slot after inference exits]
```

PostgreSQL combines exact-term matching with similarity search while keeping
workspace predicates in the database. RRF merges ranks without calibrating
incompatible scores. MiniLM improves ordering at the cost of a separate bounded
CPU request. When it is unavailable, the fused list still respects source scope.
A shared generation slot bounds memory and contention. Chat receives a busy
response when the slot is occupied, while a Research Run can wait durably.
RQ handles delivery and PostgreSQL holds recovery checkpoints and lease state.
Source deletion invalidates affected reports and turns using citation and
context lineage before underlying excerpts disappear.

M11 checks the candidate commit against successful main CI. Build once, verify
the same immutable digests, then expose the accepted manifest. Deployment backs
up PostgreSQL and source files at a quiescent boundary and runs a fresh migration
before verifying revision, images, and readiness. Image rollback depends on
schema compatibility. A changed schema may require a separate tested restore.

Implementation entry points include the [Next.js allowlist](../apps/web/src/app/api/atlas/%5B...path%5D/route.ts),
[source submission](../apps/api/atlas_api/source_routes.py),
[extraction publication](../apps/api/atlas_api/ingestion_jobs.py),
[index checkpoints](../apps/api/atlas_api/indexing.py),
[hybrid retrieval](../apps/api/atlas_api/hybrid_retrieval.py),
[streaming chat](../apps/api/atlas_api/chat_service.py),
[Research admission and leases](../apps/api/atlas_api/research_store.py),
[Research execution](../apps/api/atlas_api/research_workflow.py), and the
[M11 deploy tool](../infra/release/deploy.py).
