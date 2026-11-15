# Atlas release and recovery

M11 starts at M10 merge `5befee06a80abfaaf5efd9dcbe0a22c105d6d30a`. The
[Atlas release workflow](../.github/workflows/release.yml) accepts a full SHA
from a maintainer dispatch on `main`. It checks ancestry and successful push
CI (API and web) for the requested SHA. PR jobs have read-only credentials.
Only the candidate build job can write GHCR packages. The downloadable
`atlas-release-manifest` appears after acceptance. A SHA tag identifies
candidate images and may exist independently of an accepted manifest.

The JSON manifest records its format version, full commit SHA, Linux amd64
platform, Alembic revision, public API build value, and four immutable image
references. The API image also runs migrations, ingestion, recovery, indexing,
and Research Runs. Embedding and reranking share an inference image.
PostgreSQL includes pgvector. The production web image uses the relative
`/api/atlas` URL. Acceptance checks the same web container with two explicit
HTTPS origins as HTTP request headers at the internal proxy boundary. TLS
termination and browser cookie transport require verification on the target.

## Deploy

Use Docker Compose with support for `!reset`, Python 3.11+, a named project,
a dedicated state directory, and enough disk for database and source backups.
Authenticate Docker to GHCR with pull access if packages are private. Keep the
environment file at mode 0600 and state directory at 0700 on Linux. Set
`POSTGRES_PASSWORD` to a unique URL-safe secret of at least 20 characters,
and `ATLAS_CORS_ORIGINS` to a JSON list of exact HTTPS origins. Use the same
database credentials across upgrades. Set `ATLAS_RELEASE_API_PORT` and
`ATLAS_RELEASE_WEB_PORT` in the environment file for a parallel rehearsal. Bind the public TLS reverse proxy to
the loopback web port, allow PDF uploads, and disable buffering of chat SSE.
Keep the API, database, Redis, and observability services private. Add
`--profile observability` or `--profile llm` when needed. For local generation,
install the pinned Qwen weights with the README commands. The inference
services need access to their pinned model weights on first boot.

```sh
python3 infra/release/deploy.py ./candidate.json --project atlas-rehearsal \
  --env-file ./rehearsal.env --state ./rehearsal-state
```

Append `--preflight` to validate configuration, pull digests and verify labels
without changing running services. Deployment locks its state directory and
reserves a uniquely named lock container on the target Docker daemon, so
operators using different state directories cannot deploy to the same project
concurrently. After an interrupted deploy, verify no operator is still running
and inspect the active release before removing the stopped
`<project>-release-lock` container. The deployment then
checks the real database revision, quiesces Atlas writers, and saves the
PostgreSQL dump and source archive together. Redis contains delivery state.
Its pending ingestion and indexing work can be reconstructed from PostgreSQL
by the recovery worker. Back up deployment configuration separately. Model
volumes can be reconstructed using the pinned weights. Preserve observability
volumes separately if retaining historical metrics and traces matters.

The candidate migration always runs in a fresh one-shot container. A failed
pull leaves the active services running. If migration, startup, readiness, or
writing the verified release to `current.json` fails, deployment stops the
candidate application services and returns nonzero. If the database revision
still matches the previous manifest, deployment attempts to restart the previous
image digests. Preserve the backup if deployment reports that database restore
is required. Use a single state
directory per target and keep its current manifest when moving operators.

## Roll back and restore

```sh
python3 infra/release/deploy.py ./rehearsal-state/previous.json --rollback \
  --project atlas-rehearsal --env-file ./rehearsal.env --state ./rehearsal-state
```

Image rollback requires the previous manifest's schema to equal the current
database schema. For an incompatible schema, restore the verified backup into
a fresh project. Keep the existing project stopped and retain its volumes.
The restore command verifies both checksums before loading the archive.

```sh
python3 infra/release/restore.py ./rehearsal-state/backup-ID \
  --project atlas-restore-rehearsal --env-file ./rehearsal.env
mkdir -m 700 restore-state
cp ./rehearsal-state/backup-ID/manifest.json restore-state/current.json
python3 infra/release/deploy.py ./restore-state/current.json \
  --project atlas-restore-rehearsal --env-file ./rehearsal.env --state ./restore-state
```

After recovery, sign in with an existing account and check workspace search,
the original uploaded file, and a saved citation before switching TLS traffic.
Coordinate downtime and separate host-level backups before migrating an
existing M10 installation. For first adoption, supply a current manifest
that identifies the actual M10 images and schema; a directory containing
unidentified data is rejected.
