# M06 hybrid retrieval and relevance ranking

Search and focused research questions share one authorized retrieval subsystem.
Broad document synthesis still samples dispersed complete excerpts; it does not
mistake the nearest passage for an overview of an entire document.

## Pipeline

1. Authenticate and scope ready sources to workspace membership, the unchanged
   BGE profile, a complete source index, and optional selected source IDs.
2. Retrieve up to 32 independently ranked cosine candidates and 32 PostgreSQL
   full-text candidates. Both channels apply authorization before ranking.
3. Deduplicate by chunk UUID and combine ranks with equal-weight Reciprocal Rank
   Fusion, `sum(1 / (60 + rank))`. Retain at most 24 fused candidates.
4. A resident CPU cross-encoder scores query/passage pairs in batches of two.
   Scores order the candidates; RRF rank and stable source/chunk identities break
   ties. Cosine similarity retains its original meaning in the API and is not
   displayed as if it were the final relevance score.
5. After inference, recheck live membership, source eligibility, current chunks
   and unchanged excerpt text. Search also reauthenticates the session before
   returning results. Chat rechecks its private conversation and registers direct
   and inherited dependencies under the existing source locks.
6. Existing bounded evidence assembly, sentence-level references, exact quotations,
   deletion redaction, writer fencing and atomic chat publication remain in force.

Database connections are released during reranking. Adjacent chat excerpts are
loaded in one bounded query instead of one query per parent. Broad sampling keeps
the existing 16 positions per source, eight-source limit, whole-excerpt budget and
separate explanatory generation. Topic-specific summaries use focused retrieval.
For focused chat with multiple explicit sources, each eligible source gets up to
three slots in the 24-candidate pool. If the global list has fewer, scoped
semantic and lexical queries supply the missing candidates in the same read-only
snapshot. Remaining slots go to global matches and nearby excerpts. The model
still ranks the combined pool and selects evidence for the question.
Before relevance selection, focused chat budgets one informative excerpt from
each selected source, up to the eight-source limit. The budget includes the
serialized prompt, including JSON escapes and source metadata. Short excerpts
keep their full text when they fit, and long excerpts share the remaining
space. If the minimum evidence cannot fit, Atlas can remove old conversation
wording and then return a context-limit error. The model can still exclude
irrelevant excerpts from the answer.
When a conditional question names a hyphenated or underscored identifier,
context assembly prioritizes retrieved excerpts that discuss that exact name
across distinct paragraphs. When the relevance selector chooses an excerpt
that names the mechanism, Atlas also keeps excerpts that discuss the same
identifier across multiple paragraphs in that source. This keeps complementary
trigger, comparison and outcome evidence available for generation. The model
still assigns citations to each sentence, and an empty selection still abstains.

Overview routing recognizes document references such as RFC identifiers,
pronouns, and titles of indexed sources in the current workspace or selection.
An explicit section or topic scope routes the request through focused retrieval,
including when the request uses “overview” or “main ideas.” Presentation
instructions such as bullet points or plain English keep the document scope.
After a recognized document target, separate sentences asking for explanations,
practical significance or citations also keep that scope.

## Lexical index

Revision `0010_lexical_retrieval` adds one GIN expression index on
`to_tsvector('english'::regconfig, source_chunks.text)`. No columns or domain tables
are added. PostgreSQL maintains the index transactionally during ingestion,
replacement, recovery and deletion. No source text, offsets, embeddings or lineage
metadata are rewritten and no re-embedding is needed.

Bound SQL parameters go to `websearch_to_tsquery`; raw input is never interpolated
as SQL or `tsquery` syntax. Quoted phrases are supported. The English dictionary
retains identifiers such as ETag, If-None-Match, 304 and HTTP/3 while removing
ordinary stopwords. NFKC/whitespace normalization applies to query input only.
Unmatched quotes and punctuation do not cause a syntax exception. Ordinary words
are conjunctive, so a document matching only a common word does not win a lexical
vote. Paraphrases that have no lexical hit still have the independent vector
channel. English stemming is not multilingual relevance evaluation.

Index creation takes a write-conflicting lock. The migration waits at most five
seconds for locks and has a 60-second statement budget; failure rolls back rather
than guessing or repairing data. Stop/drain old writers before applying it. A GIN
expression index avoids a stored-column/table-rewrite dependency and preserves
the existing M05 legacy-migration test paths.

## Model and resource boundaries

- Model: [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2),
  Apache-2.0, revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`.
- Uses the existing pinned inference lock: PyTorch `2.15.0+cpu`, Transformers
  `5.22.1`, Sentence Transformers `6.2.0`. No new Python/npm libraries.
- Separate private `reranker:8002` process reuses the embedding image/dependency
  build and persistent model-artifact cache. It has no published port. Isolation
  prevents cross-encoder work from holding the embedding service's model lock.
- One resident model, one request in progress, no inference queue, two pairs per
  CPU batch, 24 candidates, 4,000 source characters each, 384 total pair tokens.
  The reranker uses at most the first 128 query tokens; only inference input is
  truncated. Returned passages remain unchanged. Existing query validation and
  BGE token-limit errors remain intact.
- Two CPU threads, one interop thread, two container CPUs, 768 MiB container cap.
  The four-second client deadline includes connection, headers and the complete
  response body. The client accepts up to 4 KiB and checks the score list against
  the pinned model's finite float32 range before conversion or sorting. The server
  stops scheduling batches before the deadline and checks disconnects between
  batches. Cancellation of the request
  closes its async upstream call through an explicit AnyIO worker-thread bridge.
  A currently executing CPU batch must finish before capacity is released.
  Model failures are converted to a safe outcome inside the worker. Diagnostics
  record the failure category and batch size without exception details or input.
- No result cache, shared query history, private-text logging or model tools.
  Artifact cache sharing never caches query/passage pairs.

Unavailable, busy, incompatible or timed-out reranking falls back to the exact
authorized fused order. The API stays available independently of reranker health.
Content-free fallback logs include reason, count and elapsed time; direct search
responses include `X-Atlas-Retrieval` and `X-Atlas-Rerank`. Chat records the chosen
strategy and status with its retrieval metadata.

## Evaluation

`evaluation/retrieval-v1.json` was frozen before ranking changes: 37 passages,
36 queries, including technical near-neighbors, paraphrases, phrases, conflicting
documents, noisy references and three irrelevant requests. Its SHA-256 is
`0a3054d2fdb81e57d6a8b7e31cc58b26fd80eea185b000a8ef9207ba1464224f`.
The original M05 baseline was run before implementation with actual BGE. No
relevance labels were changed to fit the reranker.

Final real-model measurements on that unchanged corpus:

| Mode | Recall@5 | MRR | nDCG@5 | Mean end-to-end retrieval |
| --- | ---: | ---: | ---: | ---: |
| M05 semantic baseline | 0.98485 | 0.96970 | 0.96652 | 42 ms |
| Lexical | 0.30303 | 0.30303 | 0.30303 | 38 ms |
| RRF hybrid | 1.00000 | 0.96970 | 0.97824 | 45 ms |
| Hybrid + real cross-encoder | 1.00000 | 1.00000 | 0.99901 | 845 ms |

These are finite warm-model observations, not general accuracy or latency
guarantees. Timings include query embedding for the shared passage contract. Raw
semantic scores and cross-encoder logits are not probabilities. A score probe
found overlap between relevant and irrelevant cases, so no arbitrary cutoff is
used to claim that retrieval can certify answerability. M05's source-grounded
selection and abstention remain necessary. Retrieval returns ranked candidates;
valid references likewise do not prove semantic entailment.

The separate PDF-roundtrip mode keeps the same labels while rendering synthetic
PDFs and extracting them with M03 before comparison. The full-RFC evaluator uses
normal live URL ingestion, a checksum-gated 491-chunk source, and separately frozen
section-relevance labels in `evaluation/rfc9110-queries-v1.json`.

Final two-pair batches retained the same quality metrics. On the mixed set,
reranking averaged 0.845 seconds with a 1.058-second p95; PDF round-trip retrieval
averaged 0.952 seconds with a 1.249-second p95. Normally ingested full RFC HTML
improved MRR from 0.91667 to 0.93750 and nDCG@5 from 0.90876 to 0.93516 while
retaining Recall@5 of 1.0. Across all nine RFC queries, mean reranked latency was
1.340 seconds and p95 was 1.517 seconds. One labeled idempotency definition moved
from rank one to two; its adjacent retry/logging explanation ranked first. The
labels were not changed to remove that tradeoff. All previously retrieved gold
passages remained in the top five. Unknown queries are excluded from undefined
ranking means and included in the versioned report's latency means.

[The committed comparison](evaluations/m06-retrieval.json) records code/model/data
identity, measurements, query counts and the finite evaluation limits. The gate
requires at least one percentage point of MRR improvement, no mean nDCG loss and
no per-query Recall@5 loss against semantic-only retrieval.

Run evaluators only with their isolated resources. The corpus evaluator uses a
new PostgreSQL schema per invocation so stable fixture IDs cannot collide with
deletion receipts; the live RFC evaluator deletes only its own workspace. They
write public/synthetic reports; never feed private documents
to reporting scripts. Exact final test counts and real-service results are recorded
in `docs/validation.md`.

## Preservation and manual acceptance

Before upgrading an existing installation, retain a fresh backup and verify an
independent restore. The rehearsal script has a dedicated connection target and
checks the actual database, role and startup cluster marker before allowing
Alembic to connect. It exercises upgrade, downgrade and lock refusal on the
independently restored database.

After verified backup/restore, build the images, drain generations and stop
writers. Run the existing read-only chat preflight, then apply Alembic head and
start the normal services. Keep the `.env`, source storage, PostgreSQL, Redis and
model-cache volumes. Do not remove volumes or re-ingest existing sources merely
to add the lexical index.

In the existing workspace:

1. Search for `ETag`, `304 Not Modified`, then
   `"If-None-Match" "weak comparison"`. Check result titles, page/excerpt metadata
   and relevance order.
2. Open a passage and verify the viewer starts at that exact excerpt. Close it
   and check keyboard focus returns to its button.
3. Edit a running search and submit another query; old results must not reappear.
   Switch workspace and verify the old query/results are cleared.
4. Ask a focused conditional-request question with the intended sources selected,
   inspect its citations, and reload the saved answer.
5. Ask for three broad insights from the document. It should still use sampled
   excerpts and produce verified, explained insights, rather than replacing
   coverage with the nearest technical matches.

Use a separate throwaway workspace for deletion or failure/restart acceptance;
do not delete existing user sources to exercise a test.

## Exact operating commands

After verifying an independent restore of a fresh backup, drain existing writers
and apply the additive index. These commands do not delete volumes or sources:

```powershell
docker compose build migrate api worker recovery indexer embedding reranker web
docker compose stop web api worker recovery indexer
docker compose run --rm --no-deps migrate python -m scripts.check_chat_upgrade
docker compose run --rm --no-deps migrate alembic upgrade head
docker compose --profile llm up -d --wait
Invoke-RestMethod http://localhost:8000/ready
```

To rehearse on a saved dump, start a dedicated PostgreSQL container on its own
network. Set `$backup` to the absolute path of a verified dump and wait for
`pg_isready` to succeed before restoring it.

```powershell
$clusterId = [guid]::NewGuid().ToString('N')
$container = "atlas-m06-rehearsal-$clusterId"
docker network create $container
docker run -d --name $container --network $container --network-alias atlas-m06-rehearsal-db -e POSTGRES_USER=atlas -e POSTGRES_PASSWORD=atlas_m06_rehearsal -e POSTGRES_DB=atlas_m06_restore --mount "type=bind,source=$backup,target=/backup.dump,readonly" atlas-db postgres -c "cluster_name=$container"
docker exec $container pg_isready -h 127.0.0.1 -U atlas -d atlas_m06_restore
docker exec $container pg_restore --exit-on-error -U atlas -d atlas_m06_restore /backup.dump
docker run --rm --network $container atlas-api python -m scripts.verify_retrieval_upgrade --cluster-id $clusterId
docker stop $container
```

The script ignores application database URLs and checks the supplied marker
against PostgreSQL on each new connection. If the working database's upgrade
cannot acquire its lock, drain active writers and retry.

The normal stack starts the private reranker automatically. The artifact cache
allows subsequent offline startups. To exercise reversible degraded search:

```powershell
docker compose stop reranker
# Search again; the API remains available and logs its authorized hybrid fallback.
docker compose up -d --no-deps reranker
```

For automated isolated checks, use the dedicated project and override:

```powershell
$env:COMPOSE_PROJECT_NAME = 'atlas-m06-test'
$env:COMPOSE_FILE = 'docker-compose.yml;infra/compose.m06-test.yml;infra/compose.ingestion-test.yml;infra/compose.chat-test.yml'
docker compose up --build -d --wait api worker recovery indexer reranker
$env:ATLAS_TEST_API_URL = 'http://127.0.0.1:8010'
$env:ATLAS_RERANK_E2E = '1'
node --experimental-strip-types apps/web/e2e/check-search-restart.mjs
Remove-Item Env:COMPOSE_PROJECT_NAME, Env:COMPOSE_FILE, Env:ATLAS_TEST_API_URL, Env:ATLAS_RERANK_E2E
```

Browser checks also need a production frontend built with
`NEXT_PUBLIC_API_URL=http://localhost:8010` and runtime
`ATLAS_API_INTERNAL_URL=http://127.0.0.1:8010`. Merely changing the runtime proxy URL
does not change Next's build-time public readiness URL. Stage standalone assets
as in M05 and use the existing CI integration flags and one worker. Linux CI uses
the normal API port; its default build configuration is unchanged.

The maximum-input probe uses 24 candidates, 500 query characters and 4,000
characters per passage. The initial four-pair run peaked at 743 MiB cgroup
memory, so the final service uses two-pair batches. Its repeated probe completed
in 2.03 seconds; process high-water RSS was about 513 MiB. Cgroup values can
differ because shared file-cache pages are charged separately. The 768 MiB cap
and four-second inference deadline were not raised. The initial model download
took about 237 seconds on the observed connection, so cold-start health grace is
300 seconds; warm readiness is not delayed. This does not change request timeouts.

### Query wording

For natural-language questions about preventing overwrites, the lexical channel
also searches the phrases "lost update" and "accidental overwrites". Explicit
search syntax retains its existing behavior. The semantic-only evaluation still
measures cosine ranking against the original query.

Whole-document chat reads indexed passages in document order without a query
embedding. When an overview request includes a separate "Focus on" instruction,
focused retrieval uses that topic and generation receives the original question.
