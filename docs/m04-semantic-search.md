# M04 semantic search

Atlas indexes passages from ready PDF and webpage sources, then retrieves them
by meaning within one authorized workspace. Search shows original excerpts,
their position, source and page or URL. Cosine similarity measures closeness in
the embedding space. Even an unrelated query can return nearest passages.

```mermaid
flowchart LR
  PDF[PDF or webpage] --> M03[M03 ingestion]
  M03 --> PG[(PostgreSQL + pgvector)]
  PG --> Recovery[Reconciliation and backfill]
  Recovery --> Redis[(Redis / RQ)]
  Redis --> Indexer[Dedicated index worker]
  Indexer -->|document batches| CPU[Private CPU model]
  Indexer -->|checkpoint and publish| PG
  Browser --> Proxy[Same-origin Next.js proxy]
  Proxy --> API[FastAPI session + membership]
  API -->|query vector| CPU
  API -->|authorized exact cosine ranking| PG
```

## Model and resources

[BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5/tree/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a)
is MIT licensed. Atlas uses revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`,
Sentence Transformers 6.2.0, and PyTorch 2.15.0 CPU. It uses 384 dimensions,
L2 normalization, and the model's 512-token sequence limit including special
tokens. Queries use the model card's retrieval instruction. Natural-language
questions about preventing accidental overwrites combine the original query
embedding with a second embedding for lost updates. Documents use no
prefix. Query input is capped at 500 characters and rejected if the prefixed
query exceeds the token budget.

The service counts actual tokenizer tokens without truncation. For a chunk
over budget it recursively splits the string near its midpoint and checks
each segment. Every segment contributes a normalized vector to a mean that
Atlas normalizes again. This preserves one vector per chunk/profile and keeps
M03's original text, offsets, and page attribution. Averaging can soften a
very specific match inside a long, mixed-topic chunk.

The private service warms one model in a single process with two Torch CPU
threads. One document batch and two queries may enter the service concurrently.
Model calls serialize under a lock with a bounded wait. The API rejects excess
search concurrency and uses a six-second inference read timeout and a three-second
PostgreSQL statement timeout. Index jobs request at most eight chunks per batch
and use a separate RQ queue from ingestion.

On first startup, the service downloads only pinned configuration, tokenizer,
and safetensors files into `atlas_model_cache`. It loads from disk with remote
code disabled and reuses the cached snapshot across restarts. Ordinary encoding
runs locally. The inference container has no host port, a two-CPU limit, and a
2 GiB memory limit. Docker Desktop reported about 372 MiB while idle after
startup and 512 MiB after indexing. The model cache occupied 129 MiB.
These are local observations.

`ATLAS_EMBEDDING_URL` is set to `http://embedding:8001` by Compose. Native
account and workspace development can leave it empty. In that mode search
reports inference unavailable.

## Upgrade an existing M03 database

Use the working database's actual username and database name in the commands.
Stop writers for a consistent before/after comparison. Inspect the original
image digest, mount, PostgreSQL version, extension list, and Alembic revision.
The M04 image compiles pgvector 0.8.2 from a checksum-pinned release on the
same PostgreSQL 17 Alpine base used by Atlas. If the existing deployment uses
a different PostgreSQL build, validate that base and the migration separately
before changing the working container.

```powershell
docker inspect atlas-db-1 --format '{{.Config.Image}} {{json .Mounts}}'
docker exec atlas-db-1 psql -U atlas -d atlas -c 'SELECT version();' -c 'TABLE alembic_version;'
New-Item -ItemType Directory -Force .tmp | Out-Null
docker exec atlas-db-1 pg_dump -U atlas -d atlas -Fc -f /tmp/atlas-before-m04.dump
docker cp atlas-db-1:/tmp/atlas-before-m04.dump .tmp/atlas-before-m04.dump
Get-FileHash .tmp/atlas-before-m04.dump

docker build -f infra/postgres.Dockerfile -t atlas-postgres-m04 .
docker run -d --name atlas-restore-check -e POSTGRES_USER=atlas -e POSTGRES_DB=atlas -e POSTGRES_PASSWORD=atlas_restore_local atlas-postgres-m04
docker exec atlas-restore-check pg_isready -h 127.0.0.1 -U atlas -d atlas
docker cp .tmp/atlas-before-m04.dump atlas-restore-check:/tmp/atlas-before-m04.dump
docker exec atlas-restore-check pg_restore -U atlas -d atlas --exit-on-error --single-transaction /tmp/atlas-before-m04.dump
```

Wait for `pg_isready` to succeed before restoring. Compare row counts and
ordered row digests in `users`, `workspaces`, `sources`, and `source_chunks`
on the original and restored databases. Verify `CREATE EXTENSION vector` and
an M04 upgrade on the restore before applying M04 to the working volume.
An archive contains private data. Keep it protected and outside Git.

For the M04 upgrade on this machine, the isolated restore and the migrated
working database matched all four original tables by row digest. Counts were
66 users, 23 workspaces, 11 sources and 501 chunks. PostgreSQL remained on
17.11 Alpine with the same `atlas_atlas_postgres` volume. The isolated restore
passed upgrade, downgrade to M03, upgrade, and Alembic schema checks. Downgrade
drops only M04 tables and retains the shared `vector` extension.

## Persistence and recovery

```mermaid
erDiagram
  WORKSPACES ||--o{ SOURCES : contains
  SOURCES ||--o{ SOURCE_CHUNKS : owns
  SOURCES ||--o{ SOURCE_INDEXES : tracks
  EMBEDDING_PROFILES ||--o{ SOURCE_INDEXES : qualifies
  SOURCE_CHUNKS ||--o{ CHUNK_EMBEDDINGS : stores
  EMBEDDING_PROFILES ||--o{ CHUNK_EMBEDDINGS : qualifies
```

```mermaid
stateDiagram-v2
  [*] --> Pending: ready source discovered
  Pending --> Processing: claim generation and lease
  Processing --> Pending: checkpoint or backoff
  Processing --> Indexed: final checkpoint commits
  Processing --> Failed: retry budget exhausted
  Indexed --> Pending: owner reindex
  Failed --> Pending: owner reindex
```

The recovery service periodically creates missing index records for ready
sources in bounded groups. This handles both existing documents and newly
committed chunks. PostgreSQL stores the progress, retry schedule, lease, and
generation. Redis carries identifiers only. A failed enqueue leaves the
checkpoint eligible for reconciliation. Deliveries are deduplicated when
possible and may be repeated. Workers claim the source and index row under
locks. Each committed batch advances the checkpoint, and a failed attempt
uses capped backoff with five consecutive attempts per checkpoint. Expired
leases are fenced with a new generation. The final commit makes all of a
source's vectors visible together. M03 extraction status stays independent.

The profile ID hashes the model revision and encoding settings. Search and
workers use the active fingerprint. To change compatible model settings,
update and verify the profile and redeploy the model, API, worker, and
recovery services together. Reconciliation builds the new profile while
search excludes old vectors. A different dimensionality requires a schema
migration. Old profiles remain until explicitly retired.

The owner-only `POST /workspaces/{workspace_id}/sources/{source_id}/reindex`
resets the active checkpoint and removes its partial or stale vectors.
Source and workspace deletes cascade through index state and vectors.
The publisher rechecks the source, generation, and lease after inference,
so stale jobs cannot restore deleted or reindexed data. M03 retains ownership
of stored PDF cleanup.

## Search contract

`POST /workspaces/{workspace_id}/search` accepts `{"query":"…","limit":5}`.
The limit defaults to 5 and accepts 1–20. Call through the same-origin proxy
with the session cookie, JSON, allowed Origin, and `X-Atlas-CSRF: 1`.
The API checks membership before inference and again before ranking. The
SQL candidate set includes only ready sources, complete active-profile
indexes, and authorized workspace rows. It orders by exact cosine distance
with stable source and chunk tie breaks. Similarity is `1 - distance`.
The response includes source/chunk IDs, original passage, title, position,
page or URL, and counts of complete and incomplete indexes.

Search returns 401 for an absent or expired session, 404 for an inaccessible
workspace, 403 for rejected request origin or CSRF, and 503 when inference is
unavailable or busy. The library remains usable during inference outages.

## Run and verify

```powershell
docker compose up --build -d --wait
docker compose ps
docker compose logs --tail 50 embedding indexer recovery
docker compose run --rm --no-deps migrate alembic check
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 embedding python -m inference.evaluate
node --experimental-strip-types apps/web/e2e/check-search-restart.mjs
```

For the complete browser suite, start the test worker overlay on a local test
stack and use the same precompiled Next.js server as CI. Stop the Compose web
service before starting Playwright on port 3000.

```powershell
docker compose stop web
docker compose -f docker-compose.yml -f infra/compose.ingestion-test.yml up --build -d --wait api worker recovery indexer
npm ci
npx playwright install chromium
npm run build
$server = 'apps/web/.next/standalone/apps/web'
Copy-Item -Recurse -Force apps/web/.next/static "$server/.next/"
if (Test-Path apps/web/public) { Copy-Item -Recurse -Force apps/web/public $server }
$env:CI = 'true'
$env:ATLAS_INTEGRATION = '1'
$env:ATLAS_INGESTION_E2E = '1'
$env:ATLAS_SEMANTIC_E2E = '1'
npm run test:e2e
docker compose up -d worker
```

If startup stalls, check `docker compose ps` and the embedding and migration
logs. A cold model cache needs internet access during startup. Check Redis,
indexer, and recovery logs if progress stalls. A failed source index can be
retried by its owner after recovery of the service. Do not remove persistent
volumes to troubleshoot.

## Evaluation

The reproducible dataset has 12 synthetic English passages, 11 queries with
relevance labels, and 2 irrelevant queries. It includes paraphrases, ambiguous
labels, and overlapping vocabulary such as banks, currents, and cells.
The actual pinned model produced Recall@5 **1.00**, MRR **1.00**, and Top-1
accuracy **1.00** on the labeled subset. Irrelevant queries had top cosine scores
of 0.3796 and 0.4194. Recall averages the fraction of expected passages in the
top five, and MRR averages the reciprocal rank of the first relevant passage.

These short, authored English passages establish a local baseline. They cannot
establish production relevance, multilingual quality, or a reliable cutoff for
irrelevant results. Exact retrieval scans the authorized candidate set and
should be measured at larger workspace sizes before considering an approximate
index. Future RAG can consume authorized passages and provenance through the
same retrieval boundary.
