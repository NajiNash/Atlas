# Atlas

**Knowledge. In a new light.**

Atlas is an AI knowledge and research platform, being built one milestone at a time. Milestone 01 established the visual identity and technical foundation. Milestone 02 adds email/password accounts, server-side sessions, and persistent personal workspaces while preserving the public site, motion, and accessible workspace shell.

Milestone 03 adds workspace source libraries with background ingestion of text-based PDFs and public HTML webpages, ordered excerpts, and PDF page references. Milestone 04 automatically indexes those excerpts with a local CPU model and ranks passages by meaning inside the selected workspace. Milestone 05 adds private research conversations, streamed answers grounded in selected excerpts, and inspectable source references. Optional local Ollama inference uses the pinned Qwen3.5 4B model in non-thinking mode. The public workflow is a conceptual preview.

M05 includes reproducible real-model quality gates alongside deterministic tests.
Broad insight requests use distinct sampled excerpts and explain each insight’s
meaning and practical implication with a verified source quotation. The real-model
regressions cover the full RFC 9110 HTML webpage as well as PDFs; interrupted
answers reconcile their saved terminal state before retry.
See [acceptance evidence and operating limits](docs/m05-rag-chat.md#acceptance-evidence).

Milestone 06 combines authorized PostgreSQL full-text and vector candidates with
reciprocal-rank fusion and a pinned local CPU reranker. Search and focused chat
share the pipeline; broad document overviews retain dispersed sampling. Search
results open their exact source passages. Reranker failures fall back to authorized
hybrid results. See [M06 architecture, measurements and safe upgrade](docs/m06-hybrid-retrieval.md)
and the [versioned retrieval comparison](docs/evaluations/m06-retrieval.json).

Milestone 07 adds private Research Runs in the workspace. Atlas plans
subquestions, searches indexed sources through a bounded tool, and saves a
cited report. See [M07 operation, migration, and acceptance](docs/m07-research-runs.md).

[M08 evaluation](docs/m08-rag-evaluation.md) measures retrieval, grounded answers,
citations, and Research Runs with deterministic checks and an opt-in real-model suite.

## Run on Windows 11

Install Git, VS Code, and Docker Desktop with the WSL2 backend; switch Docker to Linux containers and ensure it is running. In PowerShell, from the repository root:

For an existing M04 database, see [M05 migration safety and setup](docs/m05-rag-chat.md#database-preservation) before upgrading. If upgrading an existing M03 database, complete the [backup and restore verification](docs/m04-semantic-search.md#upgrade-an-existing-m03-database) before the first M04 startup.

For an existing M05 installation, follow the [read-only preflight and writer-drain
upgrade procedure](docs/m05-rag-chat.md#upgrade-an-existing-m05-installation).
M06 adds one transactional GIN expression index, without rewriting sources or
re-embedding. Retain a verified backup before applying its migration.
Ambiguous legacy history blocks the upgrade without erasing answers; never
override that check by resetting the database or removing volumes.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up --build
```

The first build downloads dependencies. The private embedding service downloads its pinned model snapshot on first startup and reuses it from a persistent cache. Compose waits for PostgreSQL and applies Alembic migrations. The index worker starts when inference is healthy. Existing ready sources and new excerpts enter the index automatically. Visit:

- Website: http://localhost:3000
- Register: http://localhost:3000/register
- Log in: http://localhost:3000/login
- Workspace (requires login): http://localhost:3000/workspace
- API documentation: http://localhost:8000/docs
- Liveness: http://localhost:8000/health
- Readiness (checks PostgreSQL): http://localhost:8000/ready

```powershell
Invoke-RestMethod http://localhost:8000/ready
docker compose logs api
docker compose run --rm migrate alembic current
docker compose down
```

The database, Redis, source storage, and model cache volumes persist after `down`. Never remove them to resolve startup or migration failures. Ports 3000, 8000, and 5432 must be available. See [M04 operations and validation](docs/m04-semantic-search.md) for startup, search, and recovery commands.

## Optional M05 research assistant

```powershell
docker compose --profile llm up --build -d --wait
docker compose exec -T ollama ollama pull qwen3.5:4b-q4_K_M
```

The model download is about 3.3 GB; measured inference RAM was about 4.4–5.6 GiB under a 6 GiB cap, plus the existing stack. The tested Docker memory budget was 7.58 GiB on a 16 GB laptop. It uses four CPU threads and a persistent cache, with no exposed inference port. [M05 operations, architecture and evaluation](docs/m05-rag-chat.md) explains source selection, citations, private history, safe failures and hosted configuration. Stopping Ollama leaves M01–M04 available.

## Native development with hot reload

For live ingestion and search, run the API, worker, recovery, and indexer in Compose. To
hot-reload the frontend, stop the Compose web service and run `npm run dev`
with the backend services running. The fully native API steps below are useful
for account/workspace development. PDF ingestion needs a worker and shared
storage, which the standard Compose setup provides.

Use Node.js 22 LTS (24 also works), Python 3.13, and the database from Compose. Prefer a short local path; avoid synchronized folders when Docker bind mounts are used. Open the root folder in VS Code.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d db
npm ci
py -3.13 -m venv apps/api/.venv
& .\apps\api\.venv\Scripts\python.exe -m pip install -r apps/api/requirements.lock
& .\apps\api\.venv\Scripts\python.exe -m pip install --no-deps -e apps/api
```

Terminal 1, from the root (this makes the root `.env` available to the API):

```powershell
$env:PYTHONPATH = "$PWD/apps/api"
& .\apps\api\.venv\Scripts\alembic.exe -c apps/api/alembic.ini upgrade head
& .\apps\api\.venv\Scripts\python.exe -m uvicorn atlas_api.main:app --reload --port 8000 --no-proxy-headers
```

Terminal 2:

```powershell
npm run dev
```

The readiness indicator defaults to `http://localhost:8000`; to override for native development, put `NEXT_PUBLIC_API_URL` in `apps/web/.env.local`. Account/workspace requests use the same-origin `/api/atlas` proxy; configure its server-only `ATLAS_API_INTERNAL_URL` there if the API runs elsewhere. `NEXT_PUBLIC_API_URL` is browser-facing; `ATLAS_API_INTERNAL_URL` is server-only. CORS must include the exact frontend origin. Native API config reads the `.env` in its current working directory; Compose supplies explicit environment variables. Do not use the internal hostname `db` in a browser URL.

Compose runs from image copies. After editing source, rebuild with `docker compose up --build`. Use native development for hot reload.

## Checks

```powershell
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local@127.0.0.1:5432/atlas"
& .\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests
& .\apps\api\.venv\Scripts\ruff.exe check apps/api
```

For pytest from the root, set `$env:PYTHONPATH = "$PWD/apps/api"` first. Alternatively run checks inside Compose:

```powershell
docker compose run --rm -e ATLAS_TEST_DATABASE_URL=postgresql+psycopg://atlas:atlas_local@db:5432/atlas api python -m pytest
docker compose run --rm api ruff check .
```

Playwright starts Next.js if necessary. Browser tests cover desktop/mobile navigation, disabled future actions, overflow, the scroll narrative, reduced motion, and the readiness display. Component tests exercise authentication forms, loading/errors, protected navigation, workspace operations, session expiry, connection retry, and response contracts. Backend tests cover health/readiness plus real PostgreSQL authentication, sessions, throttling, CSRF, workspace ownership, cross-user isolation and migrations. CI enables the real integration paths.

## Structure and decisions

```text
apps/web/             Next.js App Router + custom visual components
apps/api/atlas_api/   FastAPI, settings, SQLAlchemy engine
apps/api/migrations/  Alembic foundation, identity and source migrations
infra/                Local development Docker images
docs/                 Architecture, design, dependency and validation notes
.github/workflows/    Quality gates and PostgreSQL integration
```

Next.js 16, React 19, Tailwind 4, and Motion 12 form the frontend. FastAPI/Pydantic 2, SQLAlchemy 2, psycopg 3, and Alembic form the synchronous Python foundation. PostgreSQL 17 is a maintained, conservative choice. Python 3.13 and Node 22 are the container/CI runtimes. Resolved dependency versions are committed in lockfiles; see [dependency notes](docs/dependencies.md).

The frontend calls `/ready` directly from the browser with a six-second timeout. A green indicator requires a successful database check, not just an HTTP server. Rechecking is explicit; this is a point-in-time result, not continuous monitoring. There is no database access from Next.js.

See [architecture](docs/architecture.md), [visual system](docs/design.md), [validation](docs/validation.md), and [working conventions](AGENTS.md).

For a guided reading path, see [what to study](docs/learning.md). To include all live-service browser checks and account workflows, set $env:ATLAS_INTEGRATION = '1' before running npm run test:e2e while Compose is running.

## M02 authentication and workspaces

Register an account, create a workspace, rename it, log out and log in again to verify persistence. Choose a workspace from the selector; its ID is reflected in the URL. Deletion requires typing its current name. Owners can rename/delete; members have read access. Membership invitations and management are not exposed in M02.

Existing installations use `docker compose up --build -d`. Compose applies `0002_auth_workspaces` and preserves the database volume. Local HTTP uses HttpOnly SameSite cookies. See the [production Compose configuration](docs/m10-hardening.md#production-compose-configuration) for HTTPS origins, Secure cookies, and database credentials. Session lifetime defaults to 168 hours (`ATLAS_SESSION_HOURS`). No authentication secret is stored in localStorage.

Real PostgreSQL tests create a temporary schema and require `ATLAS_TEST_DATABASE_URL` (otherwise they are explicitly skipped). Never point tests at production. Browser tests create local test accounts; see [authentication, API contracts and security limitations](docs/auth-workspaces.md) and [validation evidence](docs/validation.md). GitHub Actions enables the real integration paths.

On this Windows machine the native Turbopack build encountered a child-process startup failure. The supported Linux Docker build passes; `npm run build -w apps/web -- --webpack` also verifies a native production build. The default build remains unchanged.

## M03 source library

Select a workspace and add a text-based PDF or a public HTML URL. Queued sources
progress in the background. Ready sources show ordered plaintext excerpts, with
1-based PDF page references. Owners can retry failures and confirm deletion.
Members can read sources and excerpts. See [M03 ingestion](docs/m03-ingestion.md)
for contracts, resource limits, and operations.

Run backend integration checks against the local services:

```powershell
docker compose run --rm -e ATLAS_TEST_DATABASE_URL=postgresql+psycopg://atlas:atlas_local@db:5432/atlas -e ATLAS_TEST_REDIS_URL=redis://redis:6379/14 api python -m pytest -q --basetemp=/tmp/atlas-m03-tests
```

For the deterministic PDF/HTML browser workflow, start the explicit test override
and enable both integration flags. This uses an isolated fixture URL in the
worker and creates local test accounts and source records.

```powershell
docker compose -f docker-compose.yml -f infra/compose.ingestion-test.yml up --build -d
$env:ATLAS_INTEGRATION = "1"
$env:ATLAS_INGESTION_E2E = "1"
npm run test:e2e
docker compose up -d worker
```

## Local observability

The optional M09 Compose overlay provides an Atlas Grafana dashboard, metrics,
traces, and correlated JSON logs. See the [M09 observability guide](docs/m09-observability.md)
for startup and a worked debugging example.

Application trust boundaries and worker recovery are documented in
[M10 hardening](docs/m10-hardening.md).

## Releases

See [Atlas release and recovery](docs/m11-release.md) for the digest manifest, production deployment, and rollback.

## Performance and demo

Atlas supports source ingestion, hybrid search, grounded conversations and
durable Research Runs. See the [architecture](docs/architecture.md), the
[disposable benchmark](docs/m12-performance.md), and the
[step-by-step demo](docs/m12-demo.md).
