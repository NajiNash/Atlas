# Atlas

**Knowledge. In a new light.**

Atlas is an AI knowledge and research platform, being built one milestone at a time. Milestone 01 established the visual identity and technical foundation. Milestone 02 adds email/password accounts, server-side sessions, and persistent personal workspaces while preserving the public site, motion, and accessible workspace shell.

Document ingestion, semantic search, AI answers, citations, agents, and analytics are **planned, not implemented**. The public workflow is explicitly a conceptual preview. The workspace has no fabricated collections, activity, or responses.

## Run on Windows 11

Install Git, VS Code, and Docker Desktop with the WSL2 backend; switch Docker to Linux containers and ensure it is running. In PowerShell, from the repository root:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up --build
```

The first build downloads dependencies. Compose waits for PostgreSQL, runs `alembic upgrade head`, starts the API, then starts Next.js. Visit:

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

The named database volume persists after `down`. Never remove it to resolve startup or migration failures. Ports 3000, 8000, and 5432 must be available. The Compose stack is for local development; it has M02 authentication but no TLS termination or public-deployment hardening.

## Native development with hot reload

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
& .\apps\api\.venv\Scripts\python.exe -m uvicorn atlas_api.main:app --reload --port 8000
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
apps/api/migrations/  Alembic foundation + M02 identity/workspace migration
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

Existing installations use `docker compose up --build -d`; Compose applies `0002_auth_workspaces` without resetting the volume. Local HTTP uses HttpOnly SameSite cookies. Production configuration requires `ATLAS_COOKIE_SECURE=true` and HTTPS `ATLAS_CORS_ORIGINS`; this is not a deployment guide. Session lifetime defaults to 168 hours (`ATLAS_SESSION_HOURS`). No authentication secret is stored in localStorage.

Real PostgreSQL tests create a temporary schema and require `ATLAS_TEST_DATABASE_URL` (otherwise they are explicitly skipped). Never point tests at production. Browser tests create local test accounts; see [authentication, API contracts and security limitations](docs/auth-workspaces.md) and [validation evidence](docs/validation.md). GitHub Actions enables the real integration paths.

On this Windows machine the native Turbopack build encountered a child-process startup failure. The supported Linux Docker build passes; `npm run build -w apps/web -- --webpack` also verifies a native production build. The default build remains unchanged.
