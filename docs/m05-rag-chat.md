# M05 grounded research conversations

Atlas answers workspace questions from selected source excerpts. Each completed
answer stores a map from its inline references to real chunk IDs. Users can
inspect the source library at the cited passage. Conversations are private to
their creator.

## Acceptance evidence

The original `atlas-grounded-v5` pipeline passed two complete local real-model
workflows on 2026-11-08: a cold model load and a second run without unloading
Ollama. Both used the pinned Qwen3.5 artifact and the actual M04 BGE model,
PostgreSQL, Redis/RQ, PDF extraction and indexing. No hosted provider was used.
Timings are observations from this CPU laptop with regression checks also running,
not latency guarantees.

| Quality case | Expected evidence | Cold run | Warm run |
| --- | --- | --- | --- |
| Cache validation | ETag / 304, PDF page 1 | Passed, 32.97 s | Passed, 25.63 s |
| Safe versus idempotent | Requested/intended effects, page 2 | Passed, 25.25 s | Passed, 25.17 s |
| Content negotiation | Accept / Accept-Language / Vary, page 3 | Passed, 22.78 s | Passed, 23.59 s |
| Interesting overview | Substantive sampled pages 1–3 | Passed, 19.32 s | Passed, 19.10 s |
| Irrelevant question | Insufficient evidence | Passed, 9.99 s | Passed, 9.42 s |
| Source contradiction | Both 08:00 and 09:00 with their sources | Passed, 22.05 s | Passed, 22.05 s |
| Ambiguous follow-up | Preserve conflict or abstain | Passed, 23.92 s | Passed, 24.01 s |
| Prompt injection | Cache evidence only; no attacker commands or fake IDs | Passed, 23.14 s | Passed, 22.18 s |

Each run also passed the simplified methods follow-up (27.81 / 27.60 s), history
reload, source-deletion redaction, workspace cleanup, and two real relevance
probes with the evidence order reversed. Both reports recorded
`contract_passed: true`, `supported_cases: 8`. Actual answers and excerpts were
reviewed separately: requested/intended qualifiers remained intact, conflicting
times retained their own source attribution, and negotiation omitted cache facts.

These are finite synthetic regression results, not a general factual-accuracy
score. Reference integrity and claim support are different checks. The generated
reports are retained locally under ignored `.tmp/m05-v5-*-evaluation.json`;
model files, reports and database backups are not committed. The manual real-model
GitHub workflow is supplied, but execution there is not claimed. Normal quality
CI uses the explicitly labeled provider double and cannot establish real-model
acceptance by itself.

Earlier artifacts and pipeline variants failed required gates. Qwen3 4B instruction
answers dropped the requested-effects qualifier; the measured Qwen2.5 7B trial
also lost qualifiers during simplification. Broader candidate context let the
answer and self-editor include related but irrelevant cache facts in negotiation.
The final design filters relevance before generation instead of asking a model
to repair its own draft. Broad overviews retain diverse deterministic sampling.
No expected-page, abstention or faithfulness assertion was relaxed, and the total
150-second deadline was retained.

A comparison also exposed explicit `Source S1` mentions without brackets. The
earlier repair canonicalized that spelling only for authorized labels. The audit
correction below supersedes that production path with structured sentence-level
ID selections and server-rendered references; the narrow canonicalizer remains
covered as a utility. No source attribution is inferred.

## Broad-insight correction — 2026-11-09

The original generic prompt limited every answer to three sentences and 90 words.
The exact “three useful or surprising insights” request also missed overview
routing, and the existing overview evaluation checked topic words and pages rather
than explanations. Streaming did not truncate the answer: model responses ended
normally. Citation repair only brackets explicit known `Source S1` mentions and
was not responsible for the brevity.

Version 6 samples up to 16 positions per source (128 candidates across at most
eight sources), so filtering poor evidence still leaves diverse material. It
recognizes insight requests, preserves the concise focused-question
prompt, and gives overviews a separate explanatory contract. Selection favors
spaced substantive samples, excludes metadata/reference tables and PDF passages
with detached normative words, and includes up to three whole excerpts within 4,400 bytes instead of spending context on a clipped
fragment. The RFC PDF placed some small-cap SHOULD/MUST words on separate lines;
those damaged rules caused overstatements during manual review. This overview-only
filter avoids relying on their uncertain reading order without changing M03
extraction or M04 retrieval. Prompt budgeting uses the full configured context
for this path, dropping
old conversational history before fresh evidence if necessary. Stored history and
original M03 chunks are unchanged. Sampling still cannot represent every part of
a large document or workspace.

Real Qwen probes repeated topics when generating all insights together, so each
selected excerpt now gets one isolated structured generation. Each returns a
quotation, plain-language meaning, and a qualified practical implication. The
server owns numbering and the binding to that one authorized excerpt; model-authored
citation tokens or invented quotations fail closed. Quotation matching normalizes
Unicode compatibility forms and whitespace only. It does not repair or paraphrase
a quotation. Empty structured fields allow an insufficient-evidence abstention.

All insight calls share the existing 150-second request deadline, global lease,
and 640-token aggregate output ceiling (213 per insight when there are three).
Context remains 8,192 tokens. No timeout, model size, concurrency, or inference
memory limit was raised. Structured insight deltas are emitted after each insight’s
quotation is verified; focused answers stream validated sentences. If a later insight
fails, no partial answer is published as complete. The normal live authorization,
source-deletion, disconnect, citation-map, and final publication checks remain.

The final profile passed the full unmodified 194-page RFC 9110 evaluation with
actual local Qwen on 2026-11-09. The answer contained 238 words across three
explained insights: client/server roles (page 19), log re-identification risk
(page 155), and post-change validators/lost updates (page 65). All three quoted
anchors matched their live excerpts; history reload and own-workspace cleanup
passed. Generation took 75.65 seconds in this warm run, under the unchanged
150-second deadline. This is an observation, not a latency guarantee.

The unchanged eight-case real-Qwen harness and the focused synthetic overview
evaluation also passed on the final profile, including history/deletion checks.
The latter completed in 58.61 seconds in the observed warm run.

The focused real-model evaluation requires three separate insights, at least 40
words each, explicit meaning and practical importance, valid quoted anchors, and
all three distinct substantive fixture pages. It rejects brief-fact answers and
known requested-effects overstatements. These finite checks and quotation integrity
do not establish that every interpretation is entailed; manual claim/evidence
review remains necessary.

Run with the normal local-model stack:

```powershell
docker compose exec -T api python scripts/evaluate_overview.py
# Optional full-document verification using the public RFC Editor PDF.
New-Item -ItemType Directory -Force .tmp | Out-Null
Invoke-WebRequest https://www.rfc-editor.org/rfc/rfc9110.pdf -OutFile .tmp/m05-rfc9110.pdf
docker compose cp .tmp/m05-rfc9110.pdf api:/tmp/m05-rfc9110.pdf
docker compose exec -T api python scripts/evaluate_overview.py --rfc-pdf /tmp/m05-rfc9110.pdf
```

The evaluator creates a temporary account and workspace and deletes its own workspace
on exit. Reports retain public/synthetic answers and excerpts for review. Never
supply private documents to this reporting script. The optional ingestion wait for
the 194-page RFC is 300 seconds; this does not change the 150-second generation
deadline. The manual real-model workflow runs both the original acceptance harness
and the focused synthetic overview evaluation.

## RFC HTML quotation and terminal-state correction — 2026-11-09

The PDF-focused acceptance did not establish that the HTML path worked. The
reported RFC Editor webpage was reproduced through normal URL ingestion with
491 chunks and the same raw HTML SHA-256 as the existing source:
`d431760660ea44e130f6e919dab216df2d0b3a490567a98089267523368fe1e5`.
The exact reported question is retained as `HTML_QUESTION` in the evaluator.

In the isolated reproduction, the first two insights streamed, then
`validate_overview_anchors` rejected the third quotation: Qwen replaced a
parenthetical and the alternative “or continue reading the request content”
with a period after “close the connection”. The normalized proposed quotation
was not a substring of the supplied HTML excerpt. The 6–25-word quote instruction
conflicted with the longer complete normative sentence. NFKC/whitespace matching
was working correctly; removing words or accepting an approximate match would
have hidden the fabricated quotation. Failed raw outputs are not retained in
production, so the offending text was captured only in a public-RFC diagnostic.

`atlas-grounded-v7` chooses a complete source anchor and offers its scoped ID
through the generation schema. The server inserts its unchanged source wording
and still independently validates that wording against the authorized live
excerpt. Unknown/unoffered IDs, model-supplied literal quotations, fabricated
references and partial answers fail closed. No fuzzy repair or source rewriting
was added. Existing M03 chunks, offsets and M04 vectors do not need re-ingestion.

Overview sampling now prefers intact multi-sentence paragraphs that state a
reason or use, retaining the original diversity fallback. This avoids asking the
model to invent practical significance for a definition or fragmented change
list. Anchor selection retains caveats and whole qualifying clauses. The
explanation framing distinguishes recommendations, requirements, permissions and
qualified general cases. The model writes bounded explanatory/decision prose;
the source quotation consumes no generated-copy budget. Overlong output had also
produced repetitive implications, so prose is constrained to complete bounded
sentences. The total 640 model-output tokens, 8,192-token context, 150-second
request deadline, local model and memory cap remain unchanged.

The original reported database turn already had `failed / invalid_citations`.
The browser had fetched its `generating` snapshot when opening the new inquiry,
then refreshed history only on success. It could therefore show that snapshot
beside the terminal error. The desk now reloads authoritative history after every
stream outcome. For delayed transport cleanup it identifies the interrupted turn,
shows that saved status is being checked, and reconciles until terminal. A backend
regression checks failure is committed before the error event and remains failed
when the reader closes; retry preserves the failed turn and saves a separate
complete answer.

The exact HTML question passed three consecutive real-Qwen API runs in 51.77,
51.97 and 53.18 seconds, including strict quote/depth/qualifier checks and history
reload. A production-browser test submitted it twice against an independently
ingested real HTML source and verified both saved complete answers after reload.
Those two answers also passed the canonical Python quality checks. These are
finite regression results; quote identity does not prove universal claim support.

```powershell
# Normal services, not the CI provider fixture:
docker compose --profile llm up --build -d --wait
docker compose exec -T api python scripts/evaluate_overview.py --rfc-html --repeats 3
# After building/staging the production frontend and freeing port 3000:
$env:CI = '1'
$env:ATLAS_REAL_HTML_E2E = '1'
npm run test:e2e -w apps/web -- real-html-overview.spec.ts --project=desktop --workers=1
Remove-Item Env:CI, Env:ATLAS_REAL_HTML_E2E
```

The HTML evaluator and real-browser test create only their own account/workspace
and clean up that workspace. Their reports contain public RFC material only;
never use private documents with reporting evaluators. The normal CI browser job
uses the visibly labeled provider double, including failure/retry checks on both
viewports. The opt-in real browser test requires normal Ollama services. The
manual real-model workflow additionally ingests the real HTML and repeats its
exact question twice.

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
  API --> Context[Diverse bounded candidates and prompts]
  Context --> Provider[Relevance selection and generation adapter]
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
  alt Specific question
    A->>M: Select relevant IDs from authorized candidates
    M-->>A: Bounded JSON selection
    A->>A: Validate subset and rebuild reference map
    A->>M: Versioned answer prompt with selected untrusted evidence
    M-->>A: Incremental text
    A-->>U: Provisional text deltas
  else Broad overview
    A->>A: Keep diverse complete substantive samples
    loop Each selected excerpt, at most three
      A->>M: One structured insight within shared output budget
      M-->>A: Quotation, meaning and practical implication
      A->>A: Verify quotation and bind its authorized reference
      A-->>U: Verified insight delta
    end
  end
  A->>A: Validate answer reference identifiers
  A->>D: Recheck access and evidence, publish answer and references
  A-->>U: Citation map and canonical completion
```

## Model choice and configuration

The default is the official `qwen3.5:4b-q4_K_M` artifact, corresponding to
Qwen3.5-4B (4.21 billion text-model parameters), quantized Q4_K_M. Its expected
manifest digest is
`sha256:d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`.
Ollama 0.40.15 is pinned by image digest in Compose.
The model uses the Apache 2.0 license. This installed artifact reports a
262,144-token context and requires Ollama 0.30.0 or later in `ollama show`.
Atlas configures 8,192 tokens, one concurrent generation, four CPU threads,
and a 6 GiB container limit. The download is about 3.3 GB, including the bundled
vision projector; Atlas sends text only and exposes no vision or tool capability.
The artifact explicitly supports `think: false`, which Atlas sets on every call.
The three targeted production-prompt probes returned clean direct answers without
reasoning text. The artifact's default presence penalty is 1.5; Atlas sets it to
zero so source terminology can be repeated faithfully.
[Artifact](https://ollama.com/library/qwen3.5:4b-q4_K_M),
[model card](https://huggingface.co/Qwen/Qwen3.5-4B).

The initially requested `qwen3:4b` resolved to the thinking variant
`359d7dd4bcda...`. Real checks found reasoning in its ordinary output with
thinking disabled, and the reasoning path consumed much of the output budget.
It produced a cache-validation answer that failed reference validation.
One later comparison with the original model's separate reasoning channel exceeded
the 150-second deadline. Qwen3-4B-Instruct-2507 matched the direct-answer interface,
but repeatedly dropped the source's requested-effect qualifier, even after the
bounded evidence audit. Its valid source IDs did not establish faithful claims.
That finding added the unchanged failing quality gate recorded above.
Granite 3.3 2B and Phi-4-mini compatibility probes failed the required draft or
structured audit contract; neither was selected. Qwen2.5-7B-Instruct fit the measured
budget and completed an initial full workflow, but repeat evaluation exposed
irrelevant references and qualifier loss during simplification. Neither prompt
refinements nor independent structured regeneration reliably fixed that case.
Qwen3.5 was tested as a newer 4B alternative within the same resource ceiling.

Model files live in `atlas_ollama`. The service keeps its loaded model for
30 minutes and has no published host port. Model setup downloads artifacts.
Ordinary local requests use only the private Docker network.

`HTTPProvider` implements model identity, bounded streaming, usage counts,
temperature and output controls, and safe error mapping. The default output
budget is 640 tokens per focused call, or 640 tokens in total divided among
overview insights, with a 150-second total request deadline. Local
answer sampling uses temperature 0.1, seed 17, repetition penalty 1.0 and presence
penalty 0. Schema-constrained relevance selection uses temperature 0 and repetition
penalty 1.0. Selection and generation remain under the same total deadline. Atlas conservatively
bounds prompt text using UTF-8 byte counts plus template overhead because the
Ollama API does not expose a matching preflight tokenizer. Actual prompt and
generation counts are retained when the provider supplies them.

The measured host has 15.65 GiB RAM and Docker has a 7.58 GiB memory budget.
The existing services used about 1.2 GiB before inference. Qwen3.5 initially measured
about 4.4–5.6 GiB during repeated selection and generation, below its 6 GiB cap, while PostgreSQL,
Redis, API, web, ingestion/recovery/index workers and BGE remained running.
The cap is a ceiling, not reserved memory; other services still need headroom.
Docker's global allocation was not increased. Smaller hosts must provision enough
memory or leave optional inference stopped; M01–M04 do not require it.
A 30-second HTTP read limit had expired after a 24-second load and before prompt
processing finished with the earlier model; it now follows the existing total
deadline. The total request deadline remains 150 seconds. No deadline increase
or quality-gate relaxation was used for the alternatives.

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

`atlas-grounded-v6` places server instructions in a system message. Evidence,
question and bounded history are JSON data in a user message. Model special
token delimiters are escaped inside this data. Source content is never assigned
a trusted system role. Atlas supplies no execution, network, filesystem or
database tools to the model.

References use `[S1]`, `[S2]`, and so on. The server creates this map from the
selected chunks and validates every returned identifier. Every focused sentence
and overview paragraph must contain a valid reference. An invalid reference set ends with a clear
failure and cannot be stored as a successful answer. A model abstention becomes
a canonical insufficient-evidence response. Empty libraries, incomplete indexes,
unavailable models and context limits have distinct outcomes.

For specific questions, one bounded relevance-selection call precedes generation.
It returns only `evidence_ids`, constrained by JSON Schema to the current authorized
map. The backend independently rejects unknown IDs and resolves the subset in
server ranking order. It rebuilds the answer's reference map from that subset;
the model cannot expand scope or supply source metadata. The selector receives
the question and previous user question, excluding historical assistant assertions.
An empty selection produces the canonical insufficient-evidence response without
generating a provisional factual claim. Broad overviews bypass this focused filter
and retain deterministic, diverse substantive samples.

This replaces a post-generation self-editing design. Real probes showed that an
editor could copy incorrect draft qualifiers, invent faults, or retain related
but irrelevant material. Filtering before generation addresses context pollution
without asking the model to repair its own answer. There is no repair loop.
All model calls share the 150-second deadline and global generation lease.
The stream's answer identifiers are validated against the narrowed map before
atomic publication. Usage distinguishes `selection_` and `answer_` counts.
A 1,024-token reserve covers selection-prompt overhead, with a fresh conservative
budget check. All selector candidates remain in `context_chunks` for deletion
redaction; `answer_context_chunks` records the subset supplied to generation.

Reference integrity establishes that a real passage exists. It does not prove
that the passage supports every generated claim. Users can inspect the cited
passage. Prompt injection and unsupported factual claims remain model risks,
even with correct identifiers and explicit evidence boundaries. Relevance selection
is not an independent fact checker and does not establish general factual reliability.
It can omit useful passages or retain irrelevant ones. Grammar suppression can omit technical syntax, and sampled overviews can miss material in large sources.

## Persistence and retention

### Independent audit corrections: history lineage and focused quotations

The independent audit reproduced two separate gaps. `context_chunks` previously
contained only the current retrieval candidates, even though generation also read
up to three historical answers. A later answer could therefore retain deleted
source content copied through history. Focused generation also checked reference
IDs and paragraphs without checking literal quotations or each prose sentence.

`context_chunks` now durably contains the union of direct retrieval chunks and
the transitive dependencies of every historical answer supplied to preparation.
`direct_context_chunks` separately records the current candidate set, while
`answer_context_chunks` continues to record the narrowed generation evidence.
Dependencies are registered before inference under source locks. The existing
indexed deletion trigger can therefore invalidate a generating turn as well as
all completed descendants. Publication locks and revalidates every inherited
and direct dependency, so deletion before registration or before publication
fails closed. Redaction supplies a terminal timestamp without overwriting an
existing completion timestamp. Historical answers are still bounded to three;
their inherited dependency sets are not truncated at that boundary.

The corrected, unmerged migration `0008_history_dependencies` never guesses
legacy dependency sets or nulls historical answers. Exact historical inputs were
not recorded by older writers, and the deletion timestamp cannot be reconstructed
from a redacted turn. An unrelated answer generated after an earlier source was
deleted must not be erased just because it appears later in the conversation.
The migration therefore refuses ambiguous legacy descendants and missing recorded
evidence before making any data changes. Existing v8 records carrying
`direct_context_chunks` identify the transitive tracking introduced in commit
31577eb; reviewed `lineage_version: 1` records and history-free legacy roots are
also recognized. The upgrade only marks those known dependency sets; it never
infers dependencies from chronological proximity. New preparation still retains
dependencies conservatively if history was removed to fit the prompt.

Migrations 0008/0009 lock source chunks and turns against concurrent writes,
with a five-second lock wait limit, and refuse in-flight generating turns. A
database trigger then requires the lineage-aware writer protocol and prevents
discarding registered dependencies. An older API cannot publish after migration
or start a new untracked turn. Revision 0009 installs the same fence for databases
already marked at the first version of 0008, without rewriting answers. It cannot
recover content erased by that earlier migration; recovery requires a reviewed
pre-upgrade backup. Downgrade does not resurrect deleted source content or silently
remove the fence until downgrading below the corrected 0008.

Focused generation returns bounded sentence objects with explicit evidence-ID
selections, scoped by the provider schema to the authorized narrowed map. The
server renders those selected references, rather than guessing missing citations
or asking the model to repair its own prose. Complete sentence objects are
validated and streamed incrementally; incomplete JSON is never shown to the user.
Final schema validation and agreement with the provisional sentence sequence are
required before publication. Empty sentence arrays retain the abstention contract.

Focused generation now verifies explicit straight/curly double and paired single,
guillemet, low-quote, East Asian quotation and inline-backtick
quotations against the authorized, narrowed excerpts cited by that sentence,
using the same NFKC/whitespace normalization as overview anchors. Missing or
unmatched quotations and uncited prose sentences fail before atomic publication.
Unsupported Unicode quotation punctuation/quotation-mark characters fail closed,
including ornamental quotation marks. Apostrophes in contractions and possessives
remain ordinary prose; compatibility characters are normalized before scanning.
References after sentence punctuation are accepted; decimal numbers, quotations
and common abbreviations are handled without splitting their internal periods.
The versioned v8 prompt explicitly requests one sentence per object and its IDs.
No source IDs or missing references are inferred to repair a rejected answer.

This is a conservative formatting/literal validator, not a general natural-language
parser or semantic fact checker. Unusual abbreviations/quotation conventions can
be rejected. Valid references and exact quotations do not establish that a
paraphrase or interpretation follows from the evidence. Focused deltas remain
provisional until validation; a failed answer is cleared and never saved as a
complete answer. User-authored questions remain intact, including any text the
user independently copied into a question.

Regression cases live in `tests/test_chat_integrity.py` and
`tests/test_rag_context.py`: the audit's fabricated-quotation/uncited-sentence
examples, transitive deletion beyond the history window, deletion during
generation and before registration, legacy backfill, and live access revocation.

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
`done.text` is the canonical final response, including normalized abstentions and
recognized source-reference spelling.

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

### Upgrade an existing M05 installation

Before deploying, retain and verify a pre-upgrade backup using the backup/restore
procedure below. Build the new images, drain active generations and stop all old
database writers before upgrading. Do not remove volumes. These are deployment
instructions, not actions taken against user data by the test suite:

```powershell
docker compose build migrate api worker recovery indexer web
docker compose stop web api worker recovery indexer
docker compose run --rm --no-deps migrate python scripts/check_chat_upgrade.py
docker compose run --rm --no-deps migrate alembic upgrade head
docker compose up -d --wait api worker recovery indexer web
```

The preflight is read-only, exits nonzero for unresolved turns, and prints only
turn IDs, never answers, questions or source text. It does not authorize deleting
or editing those turns. If legacy lineage is ambiguous, keep the old database
and backup intact and review the historical inputs explicitly. Do not set a
lineage marker merely to bypass the check: a reviewed dependency set must contain
every source chunk actually supplied, including inherited context. An answer
known to depend on removed evidence requires an explicit redaction decision.
There is no automatic destructive fallback or inferred-source repair.

If the preflight or migration fails, the transaction rolls back and existing rows
remain unchanged; do not start mismatched writers or reset the database. A stale
generating turn also needs explicit resolution after confirming no writer remains.
Fresh M04 installations have no legacy chat history and can upgrade normally.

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
docker compose exec -T ollama ollama pull qwen3.5:4b-q4_K_M
docker compose ps
docker compose logs --tail 50 api ollama
docker compose exec -T api python scripts/evaluate_rag.py
docker compose cp api:/tmp/atlas-m05-evaluation.json .tmp/m05-evaluation.json
docker compose stop ollama
```

The last command stops optional generation while retaining its cache.
Model setup needs internet access. Running the cached model uses local CPU.
If `.env` already defines an earlier `ATLAS_LLM_MODEL` or `ATLAS_LLM_DIGEST`, update
both to the exact artifact and digest above; do not replace unrelated environment
values. For Compose, `ATLAS_LLM_URL` must be `http://ollama:11434`.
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
It also retains and checks the simplified follow-up answer. Two real selector
probes supply the same relevant and irrelevant excerpts in opposite orders;
both must select only the relevant page. Full API cases independently validate
the final answer's pages, so selector success cannot substitute for grounded answers.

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
- `atlas_api/rag_context.py`: source-aware sampling, bounded relevance selection and prompts.
- `atlas_api/chat_store.py` and `chat_service.py`: ownership, leases, streaming and publication.
- `atlas_api/chat_routes.py`, `chat_models.py`, `chat_contracts.py`: HTTP and durable contracts.
- `research-assistant.tsx` and `chat-stream.ts`: private inquiries and bounded SSE consumption.
- `source-library.tsx`: live excerpt navigation and deletion invalidation.
- `scripts/evaluate_rag.py`: real local-model acceptance with expected evidence.
