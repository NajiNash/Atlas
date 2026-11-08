# M05 grounded research conversations

Atlas answers workspace questions from selected source excerpts. Each completed
answer stores a map from its inline references to real chunk IDs. Users can
inspect the source library at the cited passage. Conversations are private to
their creator.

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
A later comparison with the original model's separate reasoning channel exceeded
the 150-second deadline. The instruction-only variant keeps the same parameter
and quantization class while matching the direct-answer interface. Manual answer
review exposed a lost qualifier about requested effects; that finding added the
bounded evidence-editing pass and a failing regression gate before acceptance.

Model files live in `atlas_ollama`. The service keeps its loaded model for
30 minutes and has no published host port. Model setup downloads artifacts.
Ordinary local requests use only the private Docker network.

`HTTPProvider` implements model identity, bounded streaming, usage counts,
temperature and output controls, and safe error mapping. The default output
budget is 640 tokens with a 150-second request deadline. Atlas conservatively
bounds prompt text using UTF-8 byte counts plus template overhead because the
Ollama API does not expose a matching preflight tokenizer. Actual prompt and
generation counts are retained when the provider supplies them.

Measured instruction-model memory was about 4.07 GiB (4.5 GiB container limit),
with four CPU threads. The embedding service used roughly 453 MiB in that sample.
The first successful cold answer took 52 seconds before evidence editing was added.
A 30-second HTTP read limit had expired after a 24-second load and before prompt
processing finished; it now follows the existing total deadline. Final two-pass
measurements are reported below, rather than treating those initial numbers as
end-to-end latency.

The API checks the cached Ollama model digest before generation and refuses an
unexpected artifact. The local runtime is optional. Other Atlas features can
run while Ollama is stopped.

For hosted inference, explicitly configure `ATLAS_LLM_PROVIDER=hosted`,
`ATLAS_LLM_URL` as an HTTPS OpenAI-compatible base URL,
`ATLAS_LLM_MODEL`, and `ATLAS_LLM_API_KEY` on the server. The research desk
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
grammar, removes substantially overlapping word bigrams, and gives each source
a first passage before selecting additional passages. It selects at most six
excerpts within a byte budget. Original M03 chunks remain intact. A small
lexical tie-break supplements semantic distance for explicit terminology.

Overview questions sample across chunk positions from up to eight sources.
Their answers are labeled as based on sampled excerpts. This prevents vague
requests for interesting information from relying only on semantic similarity
to the vague question. This bounded overview can omit material in a large
workspace.

Follow-ups combine a bounded previous user question with pronoun-based
contextual questions. The prompt contains up to three short, authorized
completed exchanges. Fresh evidence governs source claims. Deleted-evidence
answers are excluded from history used for generation.

## Prompt and references

`atlas-grounded-v2` places server instructions in a system message. Evidence,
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
pass with the same configured provider. It removes unsupported implications and
preserves source qualifiers. Both passes share the 150-second deadline and
single generation lease; there is no repair loop. The editor's reference set is
validated again before publication. Its canonical answer may differ from the
provisional draft. Usage records distinguish draft and review counts. A 1,024-token
headroom reserve covers editing input, with a fresh conservative budget check.

Reference integrity establishes that a real passage exists. It does not prove
that the passage supports every generated claim. Users can inspect the cited
passage. Prompt injection and unsupported factual claims remain model risks,
even with correct identifiers and explicit evidence boundaries. Self-editing is
not an independent fact checker and does not establish general factual reliability.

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
