# What to study after Milestone 01

1. **App Router and React boundaries**: routes, layouts, metadata, server rendering, client components, and why hydration must reproduce the server's initial snapshot.
2. **TypeScript and API contracts**: strict types, Pydantic response models, HTTP status codes, browser fetch, AbortController timeouts, and CORS origins.
3. **Visual composition**: typographic scale, tracking, editorial serif/grotesk pairing, spacing, responsive grids, contrast, and restrained color systems. Read the design document alongside `globals.css`.
4. **MotionValues**: `useScroll`, `useTransform`, springs, SVG path drawing, native sticky positioning, and how progress maps to four intentional states without a React update per scroll event.
5. **Accessible interaction**: semantic HTML, visible keyboard focus, disabled actions, live status text, drawer focus management, `prefers-reduced-motion`, and `useSyncExternalStore` for hydration-safe media preferences.
6. **FastAPI foundations**: application factories, lifespan resource cleanup, environment configuration, middleware, error redaction, correlation IDs, and liveness versus readiness.
7. **SQLAlchemy and Alembic**: connection pools, engine lifecycle, declarative metadata, schema migration history, upgrades/downgrades, and why schema creation should not happen implicitly on startup.
8. **Containers and networking**: images versus containers, Compose service names versus browser hostnames, Windows/WSL2 networking, named volumes, healthchecks, and startup dependencies.
9. **Testing layers and CI**: isolated component/HTTP tests, real database checks, browser integration, dependency locks, lint/type/build gates, and what each kind of evidence does and does not prove.

Start by tracing one real interaction: the workspace's connection indicator calls `/ready`, which opens a PostgreSQL connection and executes `SELECT 1`. Then trace the scroll section independently from page layout through MotionValues to the rendered panel styles.

## M02 reading path

Trace registration from `auth-form.tsx` through the allowlisted Next.js route handler to FastAPI `routes.py`, Argon2id hashing and a digested session in `security.py`. Then follow one workspace read and one cross-user rejection through PostgreSQL memberships and the canonical owner check. Read [M02 contracts](auth-workspaces.md) alongside the isolated-schema PostgreSQL tests. Compare a browser-held HttpOnly cookie, its database digest, CSRF request-shape defenses, and password hashing: they serve different purposes.

## M03 reading path

1. Follow the upload from `source-library.tsx` through the same-origin route and `source_routes.py`.
2. Trace streamed byte limits, the browser multipart boundary, and Starlette spooling.
3. Read `source_storage.py` for generated names, hashing, atomic rename and orphan ownership locks.
4. Read `ingestion_queue.py` and `ingestion_worker.py` for Redis delivery and RQ JSON arguments.
5. Follow the transaction boundaries in `ingestion_jobs.py` from claim to atomic publication.
6. Compare Redis job IDs with PostgreSQL leases and generations to understand duplicate delivery.
7. Read `source_extract.py` and `source_text.py` for deterministic extraction and chunks.
8. Trace page numbers and cleaned-text offsets through `source_models.py` and the excerpt route.
9. Review `safe_fetch.py` and the pinned-transport tests for redirect and DNS-rebinding defenses.
10. Walk through the Alembic cleanup trigger and `ingestion_recovery.py` for crash repair and deletion.

## M04 reading path

1. Compare document and query encoding in `embedding_profile.py` and `inference/service.py`. Inspect the tokenizer budget, document segmentation, pooling, normalization, and profile fingerprint.
2. Follow a ready M03 source through `indexing.py`. Compare Redis delivery, the generation and lease, committed checkpoints, and the final visibility transition.
3. Read `0004_semantic_search.py` and trace how cascading source and chunk relationships fence publication after deletion.
4. Follow a query through `semantic-search.tsx`, the same-origin proxy, and `search_routes.py`. Examine the SQL membership and profile filters before cosine ranking.
5. Run `inference.evaluate` and compare Recall@5, MRR, and Top-1 accuracy with the scores on unlabeled queries. See [M04 semantic search](m04-semantic-search.md).
