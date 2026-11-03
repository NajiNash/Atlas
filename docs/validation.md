# M02 verification � 2026-11-02

The results below were executed locally for M02; the M01 evidence later in this file is historical.

| Check | Actual result |
| --- | --- |
| Backend pytest (Python 3.13, real PostgreSQL) | **31 passed** natively and in Docker, no skips; one upstream Starlette/httpx deprecation warning |
| Ruff | Passed |
| Frontend component tests | **14 passed** |
| ESLint / strict TypeScript | Passed |
| Playwright Chromium desktop + mobile emulation, `ATLAS_INTEGRATION=1` | **18 passed**, no skips |
| Production build, standard Turbopack in Node 22 Docker | Passed |
| Native Windows production build with `--webpack` | Passed (before the final session-expiration copy change; final source verified in Docker) |
| Docker Compose image builds and coordinated startup | Passed, existing PostgreSQL volume retained |
| Alembic upgrade + schema drift check | Passed on the application database |
| Alembic upgrade/check/downgrade to M01/re-upgrade | Passed inside a unique temporary PostgreSQL test schema |
| Real PostgreSQL readiness + M02 schema smoke script | Passed natively and in final Docker rerun |
| npm production audit | **0 vulnerabilities** |
| Full npm development dependency audit | **16 moderate findings**, involving minimatch/ESLint and dependent lint tooling; no high/critical findings |

Backend tests include normalization, duplicate/invalid registration, Argon2id, safe invalid-login errors, session digest/cookie policy, expiration/revocation/logout, fixed-window throttling/recovery, CSRF, CRUD, confirmation, validation, cross-user isolation, owner/member policy and production configuration. Temporary test schemas use Alembic and are removed without resetting the working database.

M01 browser regressions isolate account/session responses and continue to verify the landing page, map caption contrast, closing CTA focus, scroll panels, reduced motion, mobile drawer cleanup, navigation, overflow, disabled sources and readiness. Separate M02 browser workflows use the real Next.js proxy, FastAPI and PostgreSQL: registration, HttpOnly cookies, creation/rename, reload and logout/login persistence, anonymous/cross-account denial, confirmation/deletion, and a revoked-session redirect. Screenshots of account forms, workspaces and deletion dialogs were inspected at desktop/mobile sizes. The mobile logout control was adjusted after review to prevent wrapping. Test accounts and failed-run workspaces may remain in the local database; screenshots/traces are ignored by Git.

Failures found and resolved during verification: a cookie-domain collision in the HTTP test fixture; missing jsdom dialog methods in the component fixture; browser navigation/assertion races (registration form readiness and Next.js's extra route-announcer alert); and the old M01 smoke script's assertion that only Alembic's table exists. The smoke script now checks the M02 metadata tables. The local Windows default Turbopack build failed during child-process startup, both inside and outside the sandbox; the supported Linux Docker build passed, and Windows webpack also passed. No security check was disabled to resolve these failures.

Warnings/limits: Starlette's test adapter deprecation, Playwright NO_COLOR/FORCE_COLOR notices and Motion's expected reduced-motion diagnostic remain non-blocking. Native Python 3.15 is unsupported; checks used the project's Python 3.13 virtual environment. Development audit findings remain unresolved because the suggested automatic fixes downgrade major framework/lint packages. No physical devices, Safari/Firefox, public deployment or accessibility certification are claimed. See [M02 security and operational limits](auth-workspaces.md). Remote CI status is reported separately at delivery.

---

# Milestone 01 verification

Verified locally on Windows 11 with Docker Desktop Linux containers on 2026-10-27. Remote GitHub Actions has been configured but has not been run from this workspace.

| Check | Result |
| --- | --- |
| Frontend ESLint | Passed, no lint warnings |
| TypeScript strict check | Passed |
| Vitest component tests | 3 passed |
| Next.js production build | Passed, `/` and `/workspace` prerendered |
| Playwright desktop + mobile | 8 passed with live integration enabled |
| Backend pytest | 8 passed on Windows and Linux |
| Ruff | Passed on Windows and inside the final API container |
| Alembic upgrade / downgrade / upgrade | Passed against real PostgreSQL |
| Alembic schema drift check | Passed, no new upgrade operations |
| Database smoke check | Passed; only `alembic_version` exists |
| Docker Compose image builds and startup | Passed; API and database healthy |
| Live browser → FastAPI → PostgreSQL | Passed on desktop and mobile |
| npm dependency audit | Zero reported vulnerabilities after upgrading test tooling |

The final frontend lint/typecheck/component/build sequence was also run in an isolated Node 22 Linux container. Python container checks use Python 3.13. Browser tests use Chromium, with a desktop viewport and an iPhone-sized emulated viewport; they do not imply verification on physical iOS devices or every browser engine.

## Checks worth reproducing

From the root with the Compose stack running:

```powershell
$env:ATLAS_INTEGRATION = '1'
npm run test:e2e
Remove-Item Env:ATLAS_INTEGRATION
docker compose exec -T api python -m pytest
docker compose exec -T api ruff check .
docker compose exec -T api alembic check
docker compose exec -T api python scripts/check_database.py
Invoke-RestMethod http://localhost:8000/ready
```

Without `ATLAS_INTEGRATION`, two live-service browser checks are intentionally skipped; twelve isolated browser checks still run. The mocked readiness browser test is separate from the live end-to-end check. Component tests verify network failures, manual retry, and rejection of an invalid readiness response.

## Review and fixes

Rendered landing and workspace screenshots were reviewed at desktop and mobile sizes. Checks cover horizontal overflow, disabled future actions, the semantic-connections scroll stage, the full reduced-motion narrative, hydration warnings under reduced motion, and mobile drawer Escape/focus restoration. Screenshots are generated under `apps/web/test-results` and intentionally ignored by Git.

The native database URL uses `127.0.0.1` to avoid Windows IPv6 `localhost` resolution against an IPv4-only Docker published port. Migration connection attempts time out after five seconds. The Docker API uses the internal `db` hostname. Container source ownership permits the non-root API user to write test/lint caches.

## Remaining limitations and warnings

- The Starlette TestClient emits an upstream deprecation warning for its current httpx adapter; all tests pass. A future dependency update can migrate this test-only adapter.
- npm emits upstream package deprecation notices for ESLint 9 and jsdom's `whatwg-encoding`. The tested dependency graph has no reported npm audit vulnerabilities; those notices do not fail the checks.
- No public deployment, physical-device testing, Safari/Firefox run, formal accessibility audit, or remote CI run is claimed.
- The Compose stack serves the frontend in development mode. Source is copied into images; use native development for hot reload and rebuild Compose after changes.
- Backend status is a point-in-time readiness check with manual recheck, not continuous monitoring.
- This M01 snapshot predates M02. AI features, uploads, analytics, and background jobs remain unimplemented; authentication and workspace domain data now exist as described above.

Final visual review also checked 320px phone, 820px tablet, and 1440px desktop widths. The story regression test verifies both the active panel and zero opacity for all inactive panels; this caught and resolved a native scroll-timeline interpolation overlap.

## Targeted accessibility fixes — 2026-10-28

Three new browser regressions first reproduced the reported defects: a 1:1 closing-CTA focus outline, a 3.20:1 map caption, and a drawer that stayed open and locked after resizing to desktop. All now pass after targeted CSS and drawer lifecycle fixes. No backend, dependency, architecture, or animation implementation changed.

- Component tests: **6 passed**, including preserving the previous overflow value on close and unmount, releasing the lock on desktop, and staying closed when returning to mobile.
- Playwright: **14 passed**, across desktop and mobile, with live integration enabled. New coverage verifies keyboard focus visibility and at least 3:1 outline contrast on dark/chartreuse surfaces; the caption meets the normal-text 4.5:1 threshold, measuring **7.57:1**. Drawer coverage verifies real wheel scrolling and normal Tab navigation after resize, returning to mobile closed, Escape/close-button/backdrop dismissal, and cleanup during route navigation.
- Existing scroll-story, inactive-panel, reduced-motion, empty-state, and live readiness browser checks continue to pass.
- ESLint and strict TypeScript checks: **passed**.
- Next.js production build in an isolated Node 22 Linux container: **passed**.
- Backend pytest in the unchanged Python 3.13 container: **8 passed**. Real PostgreSQL readiness, the database smoke check, and `/health` also passed. The existing Starlette test-adapter deprecation warning remains non-blocking.

The closing CTA's dark focus ring contrasts **14.11:1** against its chartreuse surround. These targeted regression checks do not constitute a complete accessibility certification or verification on every browser engine.
