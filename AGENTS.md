# Working on Atlas

Atlas is a staged portfolio project. Complete only the milestone explicitly requested. Do not add authentication, uploads, models, AI endpoints, billing, or placeholder domain tables ahead of scope. Never present planned capabilities as working.

## Boundaries
- `apps/web`: Next.js App Router, React, TypeScript. Routes in `src/app`; reusable UI in `src/components`. Client components only where browser state or Motion requires them.
- `apps/api`: `atlas_api` holds FastAPI configuration, database integration, and HTTP contracts. Introduce domain modules when their milestone needs them. HTTP handlers should stay thin as business logic grows.
- `infra`: Docker images. Root Compose orchestrates local development. `docs`: architecture, design, and validation decisions.
- Use kebab-case TypeScript files, PascalCase components, snake_case Python modules/functions, and explicit types at module boundaries. API field names use snake_case.

## Quality and verification
- Keep TypeScript strict. Run lint, typecheck, component tests, and production build after meaningful frontend changes. Run Playwright for navigation, responsive layout, or motion changes.
- Run pytest and Ruff for API changes. Test failure paths and public contracts, not implementation trivia. Use PostgreSQL for database integration checks, not SQLite substitutes.
- Add reversible Alembic revisions for schema changes and inspect generated migrations. Never call `create_all` on application startup.
- Preserve native scrolling, reduced-motion behavior, keyboard access, focus indicators, and honest disabled states. Keep the empty workspace free of fabricated data.
- Review desktop and mobile rendered output when modifying visual composition.

## Security and dependencies
- Never commit secrets or `.env`; `.env.example` contains local-only examples. Do not expose credentials, exception traces, or database URLs in HTTP responses.
- Use explicit CORS origins. Bind local database/API ports to loopback. Do not imply the unauthenticated foundation is suitable for public deployment.
- Review dependency compatibility and security; commit the npm lockfile and Python requirements lock whenever changing dependencies. No unnecessary libraries.
- Do not log source document content, tokens, or private prompts in future milestones. Avoid unsafe HTML rendering.

## Documentation
Update README, architecture/design docs, and relevant commands when behavior changes. Report checks actually executed and distinguish unit, browser, and real service integration checks. Record limitations honestly. Do not claim a check passed without a successful run.
