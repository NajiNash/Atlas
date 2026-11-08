# M05 grounded research conversations

Atlas answers workspace questions from selected source excerpts. Each completed
answer stores a map from its inline references to real chunk IDs. Users can
inspect the source library at the cited passage. Conversations are private to
their creator.

## Acceptance status — incomplete

M05 is **not accepted and not ready to merge**. The implementation and deterministic
contract coverage are present, but the final local-model quality harness remains
red. Green normal CI does not override this gate.

The latest cold-start attempt used the pinned Qwen3 instruction model and
`atlas-grounded-v3`, including provider-enforced JSON Schema, server-rendered
citations and the evidence auditor:

| Real case | Expected evidence | Result | Stream duration |
| --- | --- | --- | --- |
| Cache validation | ETag / 304, PDF page 1 | Passed | 58.40 s, cold |
| Safe versus idempotent | Requested/intended effects, page 2 | Passed | 28.00 s |
| Content negotiation | Accept / Accept-Language / Vary, page 3 | Passed | 41.11 s |
| Interesting overview | Substantive sampled pages 1–3, preserve qualifiers | **Failed** | 58.09 s |

The overview cited a real authorized passage but said safe methods “do not modify
server state.” The source only says they do not **request** a state change and
explicitly permits logging. Reference validity cannot establish entailment.
See [RFC 9110 §9.2.1](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.1)
for the distinction represented by this synthetic regression.

Prompt refinements, source-aware sampling and a structured evidence audit have
not reliably removed this overstatement. The harness fails rather than accepting
the answer, disabling the case or weakening its expectation. This is a model
faithfulness blocker.
The latest full attempt stops before its later follow-up, contradiction,
injection and deletion gates; those cannot be claimed as final acceptance passes.
Earlier pipeline versions exercised a complete real ingestion → answer → follow-up
→ reload → source-deletion workflow, but that does not establish acceptance of
the final stricter pipeline.

A separate final-schema synthetic comparison probe preserved both 08:00 and 09:00
with their source labels. This is a targeted probe, not a replacement for a passing
full real-model workflow. The smaller Granite compatibility probe did not meet the
required audit contract and was not selected. No paid provider was used.

Remaining work is to make the local generation/grounding strategy reliably pass
this unchanged quality gate, then rerun the complete real-model harness. Do not
mark M05 complete based only on the deterministic CI double.

## Architecture

```mermaid
flowchart LR
  Browser[Research desk] -->|cookie, Origin, CSRF| Proxy[Next.js streaming proxy]
  Proxy --> API[FastAPI]
  API --> Auth[Session and workspace membership]
  Auth --> PG[(PostgreSQL)]
  API --> Retrieval[Shared M04 exact retrieval]
  Retrieval --> Embedding[Private BGE inference]
  Retrieval --> PG
  API --> Context[Diverse bounded evidence and prompt]
  Context --> Provider[LLM provider adapter]
  Provider --> Ollama[Optional private Ollama]
  Provider --> Hosted[Explicit hosted configuration]
  API --> Citations[Reference validation and atomic publication]
  Citations --> PG
```

```mermaid
sequenceDiagram
  participant U as Browser
  participant A as API
  participant D as PostgreSQL
  participant M as Local model
  U->>A: Question, conversation, request ID, source selection
  A->>D: Authenticate, authorize, claim turn and lease
  A->>D: Select authorized active-profile passages
  A->>M: Versioned prompt with untrusted evidence
  M-->>A: Incremental text
  A-->>U: Provisional text deltas
  A->>M: One bounded evidence-editing pass
  M-->>A: Canonical edited answer
  A->>D: Recheck access and evidence, publish answer and references
  A-->>U: Citation map and canonical completion
```

## Model choice and configuration

The default is the official `qwen3:4b-instruct` artifact, corresponding to
Qwen3-4B-Instruct-2507, quantized Q4_K_M. Its expected manifest digest is
`sha256:0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`.
Ollama 0.40.15 is pinned by image digest in Compose.
The model uses the Apache 2.0 license and advertises a 262,144-token context.
Atlas configures 8,192 tokens, one concurrent generation, four CPU threads,
and a 4.5 GiB container limit.
[Model card](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)

The initially requested `qwen3:4b` resolved to the thinking variant
`359d7dd4bcda...`. Real checks found reasoning in its ordinary output with
thinking disabled, and the reasoning path consumed much of the output budget.
It produced a cache-validation answer that failed reference validation.
One later comparison with the original model's separate reasoning channel exceeded
the 150-second deadline. The instruction-only variant keeps the same parameter
and quantization class while matching the direct-answer interface. Manual answer
review exposed a lost qualifier about requested effects; that finding added the
bounded evidence-editing pass and a failing regression gate before acceptance.
A smaller Granite 3.3 2B compatibility probe failed the required citation format;
it was not selected.

Model files live in `atlas_ollama`. The service keeps its loaded model for
30 minutes and has no published host port. Model setup downloads artifacts.
Ordinary local requests use only the private Docker network.

`HTTPProvider` implements model identity, bounded streaming, usage counts,
temperature and output controls, and safe error mapping. The default output
budget is 640 tokens per pass with a 150-second total request deadline. Local
draft sampling uses temperature 0.1, seed 17 and a mild 1.1 repetition penalty.
The schema-constrained auditor uses temperature 0 and repetition penalty 1.0 to
preserve literal values. Both passes remain under the same total deadline. Atlas conservatively
bounds prompt text using UTF-8 byte counts plus template overhead because the
Ollama API does not expose a matching preflight tokenizer. Actual prompt and
generation counts are retained when the provider supplies them.

Measured instruction-model memory was about 4.07 GiB (4.5 GiB container limit),
with four CPU threads. The embedding service used roughly 453 MiB in that sample.
The first successful cold answer took 52 seconds before evidence editing was added.
The final two-pass cold cache case completed in 58.4 seconds.
A 30-second HTTP read limit had expired after a 24-second load and before prompt
processing finished; it now follows the existing total deadline. Final two-pass measurements and the failed acceptance gate are reported above.

The API checks the cached Ollama model digest before generation and refuses an
unexpected artifact. The local runtime is optional. Other Atlas features can
run while Ollama is stopped.

For hosted inference, explicitly configure `ATLAS_LLM_PROVIDER=hosted`,
`ATLAS_LLM_URL` as an HTTPS OpenAI-compatible base URL,
`ATLAS_LLM_MODEL`, and `ATLAS_LLM_API_KEY` on the server. The endpoint/model
must support streamed chat completions and strict JSON Schema response formats.
This adapter has mocked transport coverage; no live hosted-provider run is claimed. The research desk
labels hosted inference and explains that selected excerpts and recent context
will leave the local stack. Credentials stay in server configuration. Provider
failure produces a safe error. Atlas has no automatic external fallback.

## Retrieval and context

M04's `rank_passages` is shared by semantic search and RAG. Membership,
workspace, optional selected source IDs, extraction status, complete indexing,
and active profile are SQL predicates on the ranked candidate set. RAG requests
15 candidates and may add one neighboring chunk on either side of the top four
matches. Explicit comparisons retrieve candidates for each selected source.

Context selection suppresses reference lists, acknowledgements and repetitive
grammar, removes substantially overlapping word bigrams within a source, and gives each source
a first passage before selecting additional passages. Similar passages from
different sources are retained because a small difference may express a contradiction. It selects at most six
excerpts within a byte budget. Original M03 chunks remain intact. A small
lexical tie-break supplements semantic distance for explicit terminology.

Overview questions sample across chunk positions from up to eight sources.
Their answers are labeled as based on sampled excerpts. This prevents vague
requests for interesting information from relying only on semantic similarity
to the vague question. Overview selection does not apply a lexical tie-break
for generic question words such as “are”. This bounded overview can omit material in a large
workspace.

Follow-ups combine a bounded previous user question with pronoun-based
contextual questions. The prompt contains up to three short, authorized
completed exchanges. Fresh evidence governs source claims. Deleted-evidence
answers are excluded from history used for generation.

## Prompt and references

`atlas-grounded-v3` places server instructions in a system message. Evidence,
question and bounded history are JSON data in a user message. Model special
token delimiters are escaped inside this data. Source content is never assigned
a trusted system role. Atlas supplies no execution, network, filesystem or
database tools to the model.

References use `[S1]`, `[S2]`, and so on. The server creates this map from the
selected chunks and validates every returned identifier. A factual paragraph
must contain a valid reference. An invalid reference set ends with a clear
failure and cannot be stored as a successful answer. A model abstention becomes
a canonical insufficient-evidence response. Empty libraries, incomplete indexes,
unavailable models and context limits have distinct outcomes.

After validating the draft's reference identifiers, Atlas performs one evidence-editing
pass with the same configured provider. It first identifies potentially unsupported
claims, then supplies corrected statements with required source-label arrays in
a strict internal JSON contract. The provider receives a JSON Schema whose label
enum is restricted to the current map. The backend independently validates every
label and renders each statement’s inline citations from that map. The
editor receives evidence and draft, without the original question or conversation
history, so it checks claims instead of re-answering a subjective overview request.
Audit strings never reach the browser or history; only a count is retained with usage. Both passes share the 150-second deadline and
single generation lease; there is no repair loop. The editor's reference set is
validated again before publication. Its canonical answer may differ from the
provisional draft. Usage records distinguish draft and review counts. A 1,024-token
headroom reserve covers editing input, with a fresh conservative budget check.

Reference integrity establishes that a real passage exists. It does not prove
that the passage supports every generated claim. Users can inspect the cited
passage. Prompt injection and unsupported factual claims remain model risks,
even with correct identifiers and explicit evidence boundaries. Self-editing is
not an independent fact checker and does not establish general factual reliability.
It can conservatively omit supported details as well as miss unsupported ones.

## Persistence and retention

```mermaid
erDiagram
  USERS ||--o{ CONVERSATIONS : owns
  WORKSPACES ||--o{ CONVERSATIONS : contains
  CONVERSATIONS ||--o{ CHAT_TURNS : stores
  CHAT_TURNS ||--o{ CHAT_CITATIONS : references
  SOURCE_CHUNKS ||--o{ CHAT_CITATIONS : supports
```

Each turn stores the user question, assistant answer, status, model/provider,
prompt version, bounded retrieval metadata and usage. Request IDs are unique
per conversation. A partial unique index prevents simultaneous live turns in
one conversation. PostgreSQL also limits global live generations and stores
expiry leases. Expired turns appear as interrupted and are repaired when new
work is claimed. No new Redis queue is used.

Conversations have a canonical user owner and workspace membership is required
for every read, rename, delete and generation. Another member cannot access a
creator's private conversations. Each conversation supports up to 100 turns,
with up to 50 conversations per user/workspace. Chat requests share a database
throttle of 30 attempts per user per 15 minutes.

Citation rows store chunk references and excerpt lengths rather than copied
document text. A database trigger clears affected assistant answers before
any supplied context chunks are deleted, including chunks omitted from the final
reference list. A GIN index supports context provenance lookup. The cascade guard
allows workspace deletion without updating orphaned turns. Questions remain
until conversation deletion. Conversation deletion removes its turns and
references. Membership revocation prevents all further conversation access.
The final publisher rechecks live membership, conversation, generation lease,
source existence and indexing compatibility under locks.

## Streaming and cancellation

The authenticated `POST /workspaces/{workspace_id}/chat/stream` endpoint emits
SSE JSON events with version 1 and a monotonic sequence number. Events are
`metadata`, `status`, `delta`, `citations`, `done` and `error`.
Text is provisional until the server validates references and commits.
`done.text` is the canonical final response, including normalized abstentions.

The browser parser handles fragmented UTF-8 and SSE frames, enforces sequence
and size bounds, and rejects incomplete streams. Model text is rendered as
plain React text. Only server-backed citation identifiers become buttons.
The source library supplies the existing excerpt viewer.

AbortController cancellation closes the upstream response and marks the turn
cancelled. Midstream errors and timeouts cannot produce complete answers.
Transactions close while waiting for model tokens. A disconnect after a valid
final database commit can leave a completed answer available in history even
if the browser did not receive the completion event.

The proxy retains the narrow route allowlist, cookies and CSRF/Origin headers.
It uses a separate 185-second budget for chat streams. Other API request budgets
retain their existing values.

## Database preservation

The pre-M05 logical backup was restored into an isolated PostgreSQL instance.
`0005_rag_chat` adds the schema; `0006_chat_cascade_redaction` and
`0007_chat_context_redaction` harden deletion retention.
M05 upgrade, downgrade to M04, re-upgrade and Alembic schema checks passed there.
The retained backup is `.tmp/atlas-pre-m05-20261108-002436.dump`, SHA-256
`e4b2d1db9c3f160814ff5d5b3e2e4a258b9b113ae2bbafe9e6c50445c68120d8`.
The working migration preserved row digests for all existing M04 domain tables,
including 105 users, 129 sessions, 41 workspaces, 18 sources, 509 chunks and
509 embeddings. Existing PostgreSQL, Redis, source-storage and model-cache
volumes were retained.

## Run locally

From the repository root in PowerShell, after the documented backup/restore
verification when upgrading an existing database:

```powershell
docker compose --profile llm up --build -d --wait
docker compose exec -T ollama ollama pull qwen3:4b-instruct
docker compose ps
docker compose logs --tail 50 api ollama
docker compose exec -T api python scripts/evaluate_rag.py
docker compose cp api:/tmp/atlas-m05-evaluation.json .tmp/m05-evaluation.json
docker compose stop ollama
```

The last command stops optional generation while retaining its cache.
Model setup needs internet access. Running the cached model uses local CPU.
If chat reports model setup is required, compare `ollama list` with the pinned
digest. If generation is busy, wait for the current inquiry or stop it. Review
source extraction/indexing status before retrying evidence-dependent questions.

Provider structure follows [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs).
The schema enforces shape and allowed labels; it does not prove factual support.

## Validation paths

The normal quality workflow uses an explicitly labeled deterministic provider
from `tests/chat_fixture_api.py` for browser contract coverage. Production
settings cannot select this fixture. M04's actual embedding service remains
part of those browser tests. Chat browser tests run serially to match the
single-generation contract.

`Atlas real local RAG` is a separate manual GitHub workflow with cached model
artifacts. It runs the same `scripts/evaluate_rag.py` acceptance workflow as
local validation. That harness uploads a generated PDF, waits for real indexing,
streams actual local-model answers, checks expected source pages and concepts,
tests a contextual follow-up and history reload, and verifies redaction after
source deletion and workspace cleanup. It raises on failed contract or evidence
expectations, including a specific check against losing the requested-effects
qualifier in the HTTP safety explanation.

The synthetic HTTP field guide covers cache validation, safe and idempotent
methods, content negotiation, substantive overviews and irrelevant questions.
Its reference-page and concept checks are narrow regression gates. They are
separate from general factual reliability and require review of the actual
answers when changing models or prompts.

Future agents can call the authorized retrieval and conversation boundaries
with explicit capabilities. Autonomous tool execution is outside this milestone.


## Reproduce the browser contract checks in PowerShell

Use the explicit test overlay, not the normal local-model stack. This fixture is
visibly labeled in the research desk and uses actual PDF extraction, PostgreSQL,
Redis/RQ and BGE indexing. Run from the repository root:

```powershell
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
$serverDir = 'apps/web/.next/standalone/apps/web'
Copy-Item apps/web/.next/static "$serverDir/.next/" -Recurse -Force
if (Test-Path apps/web/public) { Copy-Item apps/web/public $serverDir -Recurse -Force }
docker compose stop web
$env:COMPOSE_FILE = 'docker-compose.yml;infra/compose.ingestion-test.yml;infra/compose.chat-test.yml'
docker compose up --build -d --wait api worker recovery indexer
$env:CI = '1'
$env:ATLAS_INTEGRATION = '1'
$env:ATLAS_INGESTION_E2E = '1'
$env:ATLAS_SEMANTIC_E2E = '1'
$env:ATLAS_CHAT_E2E = '1'
npm run test:e2e
node --experimental-strip-types apps/web/e2e/check-search-restart.mjs
Remove-Item Env:COMPOSE_FILE, Env:CI, Env:ATLAS_INTEGRATION, Env:ATLAS_INGESTION_E2E, Env:ATLAS_SEMANTIC_E2E, Env:ATLAS_CHAT_E2E
docker compose --profile llm up --build -d --wait
```

The final command restores the normal API, worker and web runtime. Do not leave
the test overlay selected for ordinary use. The real-model harness checks the
reported provider and refuses fixture or hosted inference.

For backend integration checks, point `ATLAS_TEST_DATABASE_URL` at a disposable
PostgreSQL instance restored from the verified backup and
`ATLAS_TEST_REDIS_URL` at a dedicated Redis test database (the suite uses 14).
Run `python -m pytest` and `ruff check .` from `apps/api`. Each database test
creates and removes only its own uniquely named schema. Never substitute SQLite
or run downgrade commands against the working database.

## Principal modules

- `atlas_api/llm_provider.py`: private transport, artifact identity, limits and usage.
- `atlas_api/retrieval.py`: shared exact M04 SQL and authorization predicates.
- `atlas_api/rag_context.py`: source-aware selection, untrusted prompts and audit contract.
- `atlas_api/chat_store.py` and `chat_service.py`: ownership, leases, streaming and publication.
- `atlas_api/chat_routes.py`, `chat_models.py`, `chat_contracts.py`: HTTP and durable contracts.
- `research-assistant.tsx` and `chat-stream.ts`: private inquiries and bounded SSE consumption.
- `source-library.tsx`: live excerpt navigation and deletion invalidation.
- `scripts/evaluate_rag.py`: real local-model acceptance with expected evidence.
