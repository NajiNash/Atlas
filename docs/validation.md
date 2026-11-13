# M04 verification — 2026-11-06

- Verified a logical M03 backup by restoring it into an isolated PostgreSQL
  17.11 Alpine container with pgvector 0.8.2. Upgrade, downgrade to M03, and
  re-upgrade passed on the restore. Alembic detected no schema drift.
- Applied M04 to the original PostgreSQL volume. Row digests for the original
  66 users, 23 workspaces, 11 sources, and 501 chunks matched after migration
  and backfill. The working index contained 501 vectors for those 501 chunks.
- Ran the pinned model offline from the cache. The tokenizer, normalization,
  dimensions, and evaluation checks passed. Results and limitations are in
  [M04 semantic search](m04-semantic-search.md#evaluation).
- The real-model restart check uploaded a generated PDF, retrieved a
  paraphrased match on page 2, restarted the API, model service and index
  worker, verified the same passage, and confirmed exclusion after deletion.
- A browser run caught a race between the library rows and pending-count
  reads. Both now share a read-only PostgreSQL snapshot. The regression test
  commits the index between the two reads and checks that polling continues.
- The full production-server Playwright suite passed 22 tests with three
  workers. Both Chromium projects exercised the real model, page attribution,
  keyboard submission, reload, and source deletion. The rendered desktop and
  mobile layouts were reviewed. ESLint, TypeScript, the production build,
  and all 22 frontend component tests passed.

# M03 verification — 2026-11-04

| Check | Observed result |
| --- | --- |
| Backend pytest in Python 3.13 Docker | **73 passed**, with PostgreSQL 17 and Redis/RQ enabled |
| Final targeted backend regression rerun | **7 passed**, covering image-only and malformed PDF extraction, streamed multipart limits, and workspace deletion with completed chunks |
| Ruff | Passed |
| Vitest and Testing Library | **20 passed** |
| ESLint and strict TypeScript | Passed |
| Node 22 Docker production build | Passed |
| Playwright with both integration flags | **20 passed** on Chromium desktop and mobile emulation |
| Compose startup and readiness | Web HTTP 200, API ready, PostgreSQL connected, Redis PONG |
| Alembic | 0003 at head, no schema drift, M02 data preservation and M03 downgrade/re-upgrade verified in disposable schemas |
| npm audit | Zero production findings, 16 existing moderate development-tool findings |
| PyPI version-specific advisory queries | No advisories returned for the new pinned ingestion packages and transitives |

The backend suite exercises bounded extraction and actual libcurl socket
connections to a controlled loopback fixture. That test injects the peer at the
transport layer. Production validation rejects it. Separate cases cover private
and alternate addresses, redirects, mixed DNS answers, proxy avoidance, peer
pinning, oversized bodies, deadlines, and PDF text and page provenance.

Real PostgreSQL and Redis/RQ integration tests cover upload, source and chunk
pagination, role enforcement, session expiry, retries, capacity, duplicate
delivery, missing queued delivery, and deletion. The missing-job test removes
its test job and verifies automatic rescheduling. An injected final-commit
failure verifies transaction rollback. An injected cleanup interruption after
unlink leaves a durable receipt and the next pass removes it. A Linux test kills
a disposable RQ process group after the worker claims a source, then advances
the lease and backoff timestamps to exercise recovery and verify one completed
result. Production workers use real clock deadlines.

The local Compose smoke check stopped the worker and recovery, queued a PDF,
restarted Redis and observed the same queued job after restart. Starting the
worker processed that source. The API and worker were restarted again after
completion, and the PDF still had one stored excerpt. A separate source for
`https://example.org/` reached ready with a title, final URL and stored excerpts
through the actual pinned HTTPS fetch. Deleting the smoke workspace removed
its PDF original through reconciliation. The PostgreSQL volume stayed in use.

The browser suite retains M01/M02 regression coverage. M03 workflows use real
PDF upload and real RQ processing. The test-only worker supplies a deterministic
HTML fixture for one URL. Browser checks cover queued acceptance, ready state,
page references, webpage metadata, reload persistence, workspace switching,
cross-user access denial, multipart CSRF, keyboard dialog focus and cancellation,
deletion, invalid upload feedback and horizontal overflow. Desktop and mobile
screenshots were visually reviewed. The review prompted aligned form fields,
larger action text, singular/plural count labels and clipping the unfocused skip
link in tall mobile captures. One six-worker rerun hit the 30 second deadline in the
long M02 account scenario after workspace deletion. With three live browser
workers and a 60 second budget for that scenario, the full suite passed in 53.9
seconds. All assertions were retained.

The two failed push attempts on `970694c` timed out on the initial anonymous
workspace redirect. Both traces captured the expected `/auth/me` 401 after
about 3.1 seconds, followed by a `/login` route request during Next.js development
rebuilding. CI now serves the existing production build for Playwright to remove
on-demand compilation from the redirect path. Both browser projects still
exercise the same five-second URL assertion against the live API. Local runs
without `CI` continue to start or reuse the development server.
The full local run with three workers and both integration flags passed all 20
tests in 31.7 seconds against the standalone server. The development-server
baseline also passed all 20 tests locally and took 53.3 seconds.

The upstream Starlette test adapter deprecation and Playwright color flag
notices remain. Native Windows Turbopack startup was a historical M02 issue.
The M03 production build ran in Docker. Browser validation used emulation.
The Python advisory query does not audit bundled native libraries or establish
security certification. See [M03 ingestion](m03-ingestion.md) for operational
limits and the distinction between storage, Redis and database durability.

---

# M02 verification — 2026-11-02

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
| Live browser â†’ FastAPI â†’ PostgreSQL | Passed on desktop and mobile |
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

## Targeted accessibility fixes â€” 2026-10-28

Three new browser regressions first reproduced the reported defects: a 1:1 closing-CTA focus outline, a 3.20:1 map caption, and a drawer that stayed open and locked after resizing to desktop. All now pass after targeted CSS and drawer lifecycle fixes. No backend, dependency, architecture, or animation implementation changed.

- Component tests: **6 passed**, including preserving the previous overflow value on close and unmount, releasing the lock on desktop, and staying closed when returning to mobile.
- Playwright: **14 passed**, across desktop and mobile, with live integration enabled. New coverage verifies keyboard focus visibility and at least 3:1 outline contrast on dark/chartreuse surfaces; the caption meets the normal-text 4.5:1 threshold, measuring **7.57:1**. Drawer coverage verifies real wheel scrolling and normal Tab navigation after resize, returning to mobile closed, Escape/close-button/backdrop dismissal, and cleanup during route navigation.
- Existing scroll-story, inactive-panel, reduced-motion, empty-state, and live readiness browser checks continue to pass.
- ESLint and strict TypeScript checks: **passed**.
- Next.js production build in an isolated Node 22 Linux container: **passed**.
- Backend pytest in the unchanged Python 3.13 container: **8 passed**. Real PostgreSQL readiness, the database smoke check, and `/health` also passed. The existing Starlette test-adapter deprecation warning remains non-blocking.

The closing CTA's dark focus ring contrasts **14.11:1** against its chartreuse surround. These targeted regression checks do not constitute a complete accessibility certification or verification on every browser engine.


## M05 verification — 2026-11-08

The final local pipeline passed both cold and warm complete real-model workflows.
See [acceptance evidence and the rejected alternatives](m05-rag-chat.md#acceptance-evidence).
Deterministic CI and real-model quality remain separately identified checks.

- Ruff and the full PostgreSQL/Redis pytest suite: **136 passed**. Coverage includes
  private ownership, cross-user/workspace rejection, selected-source scope,
  relevance-map narrowing and rebasing, malformed/unknown identifiers, strict
  paragraph citations, bounded reference-format repair, outage, timeout, duplicate
  requests, cancellation, and deletion during selection or generation.
- A targeted deletion regression also passed after being strengthened to exclude
  the subsequently deleted passage from generation while retaining it in selector
  provenance. Deleting it still redacts the stored answer.
- Frontend component/SSE tests: **27 passed**; ESLint, strict TypeScript and the
  production build passed.
- Final full Playwright suite: **24 passed**, serially with all integration flags.
  These contracts use the labeled provider double with actual PDF extraction,
  PostgreSQL, Redis/RQ and BGE indexing. They verify durable cancellation, reload,
  citation inspection, keyboard focus restoration and desktop/mobile layout.
  Rendered desktop/mobile output was inspected.
- The final browser run and real M04 PDF indexing, paraphrased page retrieval,
  service restart and deletion workflow passed with the Ollama container stopped.
  The normal API, workers, web and optional Ollama service were restored afterward.
- The unchanged BGE evaluation retained Recall@5 **1.0**, MRR **1.0**, and Top-1
  **1.0** on 11 labeled queries over 12 synthetic passages (two irrelevant queries).
- Logical backup restore and reversible migration round trips passed in isolated
  PostgreSQL. Original rows across nine M04 tables matched exactly after the
  working upgrade and integration tests; Docker volumes were retained.
- Real local generation: **8/8 quality cases passed in each of two complete runs**,
  plus simplified follow-up/history reload, source-deletion redaction, workspace
  cleanup and both relevance-order probes. The harness returned zero and both
  reports recorded `contract_passed: true`. Answers were separately reviewed
  against their actual excerpts. These are finite regression results, not a
  general factual-reliability score.

Synthetic reports and logs remain under ignored `.tmp/`. No weights, backups,
private documents, credentials or runtime artifacts are committed. The manual
real-model GitHub workflow is supplied; execution there is not claimed. Normal
push/pull-request quality CI uses the explicit provider double. The pre-existing
Starlette TestClient adapter deprecation warning remains non-blocking.


## M05 broad-insight follow-up — 2026-11-09

- Reproduced the exact three-insight request with actual pinned local Qwen. The
  original profile returned three brief facts under its universal 90-word cap;
  the request also missed overview routing. Existing topic/page checks did not
  measure explanation depth. Provider completion was normal; streaming and the
  bounded reference-format repair did not truncate the response.
- Audited full RFC 9110 sampling. Metadata, an index fragment, clipped evidence,
  and PDF-detached normative words were unsuitable for explained insights. The
  overview-only selector now keeps whole substantive samples and uses more
  candidate positions. M03 extraction, M04 search, and schema are unchanged.
- Ruff and the full PostgreSQL/Redis backend suite: **173 passed**. New regressions
  cover insight routing, distant whole excerpts, history/evidence priority,
  bounded per-insight generation, structured streaming, fabricated quotation and
  reference rejection, incomplete multi-insight failure, index fragments, and
  typical-case qualifiers. The existing Starlette adapter warning remains.
- Frontend: ESLint, strict TypeScript, **27 component tests**, and production build
  passed. No frontend source or dependency changes were needed.
- Unchanged real BGE benchmark: Recall@5 **1.0**, MRR **1.0**, Top-1 **1.0** across
  11 labeled queries over 12 synthetic passages, plus two irrelevant queries.

- Full public RFC 9110: final real-Qwen profile passed, producing **238 words in
  three explained insights**, with independent quoted evidence on pages **19,
  155, and 65**. Generation took **75.65 seconds** in the warm observed run;
  reference integrity, explanation depth, retained typical-case qualifiers,
  history reload and own-workspace cleanup passed. The PDF was the unmodified
  194-page RFC Editor file, SHA-256
  `60b30efa1048900833d1758440247fe8ac85a3134f2327388dcb24e07d814c89`.
  Earlier candidates failed depth, coverage or claim/evidence review and were
  not accepted. “Generally” and “usually” are equivalent qualified paraphrases;
  an unconditional restatement still fails the focused gate.

- Focused synthetic real-Qwen overview evaluation passed in **58.61 seconds**,
  with three explained, independently anchored insights covering all substantive
  fixture pages. Its depth/qualifier/citation negative tests also passed; the final
  focused pure suite contains **66 passing tests**. Reports contain public or
  synthetic material only and remain under ignored `.tmp/`.

- The unchanged complete real-Qwen RAG harness passed **8/8 quality cases**, plus
  simplified follow-up and history reload, both relevance-order probes,
  source-deletion redaction, and own-workspace cleanup. The final report recorded
  `contract_passed: true`. Narrow factual prompts and all original expected-page,
  abstention, contradiction and prompt-injection assertions remain unchanged.

- Full production Playwright suite: **24 passed**, desktop and mobile, with CI’s
  single-worker configuration, the explicitly labeled provider double, and actual
  PostgreSQL, Redis, ingestion and BGE services. Real M04 PDF indexing, page
  retrieval, service restart and deletion also passed with Ollama stopped.
  No frontend source changes were needed.

- Initial push CI exposed a collection error in the new evaluation test: the
  `pytest` console entrypoint could not import the repository’s `scripts`
  namespace, while local `PYTHONPATH=/app` had masked the missing test path.
  Reproduced with `PYTHONPATH` unset, then declared the project root explicitly in
  pytest configuration. No runtime code, assertion, timeout or dependency changed
  in this correction.

## M05 RFC HTML quotations and terminal recovery — 2026-11-09

- Reproduced the reported exact question using normal ingestion of the real RFC
  Editor HTML, with 491 chunks and SHA-256
  `d431760660ea44e130f6e919dab216df2d0b3a490567a98089267523368fe1e5`,
  matching the existing source. Two insights streamed before the third failed
  exact quotation matching: the model removed a parenthetical/alternative and
  inserted a period. The existing user's turn was already persisted failed;
  its raw failed model response was not retained. The offending quote was
  captured in the isolated public-source reproduction.
- Final `atlas-grounded-v7`: three consecutive exact-question HTML API runs
  passed with actual pinned local Qwen3.5 4B, in **51.77, 51.97 and 53.18 s**.
  Three distinct substantive insights, literal source anchors, depth, qualifiers,
  ordered streaming events and complete persisted history were verified each time.
- The production Atlas browser submitted the exact question **twice** against
  independently ingested real HTML. Both answers saved complete with three
  verified citations, survived reload and passed the canonical depth/qualifier
  evaluation. The desktop test passed in 3.7 minutes including ingestion.
- The unchanged eight-case real-Qwen RAG harness passed, including follow-up,
  history, both relevance-order probes, source-deletion redaction and cleanup.
  The synthetic overview passed in **55.66 s**; the complete unmodified 194-page
  RFC PDF (514 chunks) passed in **70.30 s** with the stricter quality gates.
- Ruff and the full PostgreSQL/Redis backend suite: **187 passed**. New checks
  cover extracted HTML boundaries, unchanged parentheticals/negation, unknown
  anchor rejection, long-document evidence selection, bounded complete prose,
  failure committed before the error event, reader cancellation and successful
  retry preserving failed history. No SQLite substitute or working-DB reset.
- Frontend: ESLint, strict TypeScript, **30 component tests**, and final production
  build passed. Error/EOF tests include delayed server cancellation and history
  reconciliation; the client never invents a saved terminal state.
- Complete production Playwright suite with CI's one worker: **26 passed** on
  desktop/mobile with real PostgreSQL/Redis/ingestion/BGE and the explicitly
  labeled generation double. The two opt-in real-Qwen HTML viewport cases are
  skipped in this fixture suite; the desktop real-Qwen case was run separately
  as described above. Existing tests/assertions were not disabled or weakened.
- Real M04 PDF indexing, page retrieval, restart and deletion passed with Ollama
  stopped. The unchanged offline BGE benchmark passed: Recall@5 **1.0**, MRR
  **1.0**, Top-1 **1.0**, over 11 labeled queries and two irrelevant probes.
- All reporting evaluators used their own workspaces and public/synthetic data.
  Reports/screenshots remain ignored under `.tmp/` or `test-results/`. No schema,
  dependency, source-extraction or M04 vector-profile changes were required.
  See [the precise correction and operating commands](m05-rag-chat.md#rfc-html-quotation-and-terminal-state-correction--2026-11-09).

## M05 independent audit fixes — 2026-11-10

Root causes and implementation are described in
[history lineage and focused quotations](m05-rag-chat.md#independent-audit-corrections-history-lineage-and-focused-quotations).
Verification used a separate checkout and disposable PostgreSQL/Redis databases.
The model caches were mounted read-only into separate Qwen/BGE containers.
Original databases, source volumes and working services were not migrated,
reset, restarted or deleted. No volumes were deleted.

- Full final PostgreSQL/Redis backend suite: **216 passed**, one existing
  Starlette test-adapter deprecation warning, in **309.64 s**. Coverage includes
  the audit reproductions, transitive redaction beyond the history window,
  deletion during generation/before registration, legacy backfill, migration
  downgrade/re-upgrade, schema checks, access revocation, partial JSON streaming,
  invalid quotations and per-sentence evidence selection. Ruff passed.
- Frontend: **30 component/SSE tests**, ESLint and TypeScript passed. Production
  **Webpack** build passed. Native Windows Turbopack had the same child-process
  panic observed during the audit; Linux/default-bundler CI is reported separately.
- Final production desktop/mobile Playwright suite: **26 passed, 2 skipped** in
  **2.4 minutes**, using the explicitly labeled provider fixture, real ingestion
  and BGE, and a separate database/Redis namespace from real-model evaluation.
  Cancellation, reload, citation inspection, deletion and error recovery passed.
  The two opt-in real-Qwen viewport cases were not rerun in this fixture suite.
- Pinned real Qwen RAG harness: **8/8 supported cases**, plus simplified follow-up,
  history reload, conflicting sources, ambiguous follow-up, prompt injection,
  reversed relevance probes, deletion redaction and own-workspace cleanup.
  `contract_passed`, `followup_and_reload`, `deletion_redaction` and
  `workspace_cleanup` were all true in `.tmp/fix-rag-final.json`.
- Real-Qwen synthetic overview: **66.14 s**, complete persisted state and all
  quotation/depth gates passed (`.tmp/fix-overview-final.json`).
- Normally ingested real RFC 9110 HTML: **two consecutive passes**, **84.77 s**
  and **64.79 s**, complete persisted state and all quotation/depth gates passed.
  **491 chunks**, checksum
  `d431760660ea44e130f6e919dab216df2d0b3a490567a98089267523368fe1e5`
  (`.tmp/fix-html-final.json`).
- Complete public RFC 9110 PDF: **84.86 s**, **514 chunks**, complete persisted
  state and quotation/depth gates passed (`.tmp/fix-pdf-final.json`).
- Offline real BGE benchmark: Recall@5 **1.0**, MRR **1.0**, Top-1 **1.0**;
  the extraction code, vector profile and dependencies are unchanged.

Earlier verification attempts exposed a missing isolated recovery coordinator,
a web readiness endpoint pointing at the original localhost port, and real Qwen
emitting malformed references/uncited concluding prose. Those setup issues were
corrected; focused generation now explicitly selects evidence IDs per sentence
and the server renders those selections. The integrity gates were not relaxed
and no missing citation/source attribution is inferred. The CI fixture was
updated to emit the same structured contract while retaining cancellation tests.

Limits: legacy dependency backfill is intentionally conservative and can redact
more historical descendants than strictly necessary. Literal/format validation
does not prove semantic entailment. Focused text streams at complete-sentence
boundaries, and unusual punctuation/quotation conventions can fail closed.
Live hosted-provider inference and fresh real-Qwen browser viewport runs are not
claimed. Reports contain only synthetic/public evidence and remain ignored.

## M05 re-audit corrections — 2026-11-10

The re-audit found a guillemet quotation bypass and demonstrated that the first
0008 could erase an unrelated answer generated after an earlier source was
already deleted. Both are now regression cases. The corrected 0008 performs no
chronological dependency union and no answer-nulling backfill. It refuses ambiguous
legacy lineage before mutation, preserving all table contents on failure. A
read-only preflight reports unresolved IDs. Reviewed dependency sets, history-free
roots and the tracked v8 format can upgrade without changing answer text. The
version 0009 path fences old writers on installations already marked at 0008.
Content erased by the first 0008 cannot be reconstructed by code; use a reviewed
pre-upgrade backup rather than guessing or restoring deleted-source content.

Fresh local checks with Docker unavailable:

- **105 context/overview-validator tests passed**, including supported Unicode
  quotation pairs, fabricated guillemets, unsupported ornamental quotation marks,
  unmatched delimiters and ordinary apostrophes. Ruff and diff whitespace checks
  passed.
- **41 chat/migration tests passed; one native concurrency test skipped** using
  isolated in-memory PostgreSQL 18.6/PGlite, pgvector 0.8.7, fake Redis and provider
  doubles. The test-only adapter disables per-connection prepared statement names
  because PGlite multiplexes one backend. Production database code was not changed
  for that adapter. These results do not certify native locking semantics.
- Coverage includes the original transitive deletion and focused quotation
  reproductions, cancellation, SSE completion/error states, unchanged snapshots
  of every table after refused upgrades, reviewed legacy upgrades, existing-0008
  compatibility, root-answer preservation, old-writer rejection and monotonic
  dependency enforcement.
- A native PostgreSQL test holds a conflicting chunk-table write lock and requires
  migration lock timeout/rollback without mutations, then verifies a successful
  retry after release. Native execution and the complete suite run in GitHub CI;
  their results are reported separately at delivery.
- Retained real-Qwen artifacts were revalidated against the updated literal
  validator: eight RAG cases plus follow-up, synthetic overview, two real RFC HTML
  runs and the full PDF overview. No fresh model inference is claimed for this
  correction: Docker and its model services were unavailable, and existing user
  services were not started or restarted to work around that limitation.

No existing user database, document, volume or working service was modified.
Only disposable test resources and the implementation checkout were changed.
See [the upgrade procedure](m05-rag-chat.md#upgrade-an-existing-m05-installation).

## M06 hybrid retrieval and reranking — 2026-11-10

The M05 baseline was measured before runtime ranking changes. A frozen,
versioned 37-passage/36-query corpus includes exact identifiers, status/error
codes, paraphrases, numeric near-neighbors, conflicts, noisy references and three
irrelevant questions. Corpus/labels were not changed to fit the model. Native
PostgreSQL FTS and actual pinned BGE/cross-encoder inference were compared.

- Mixed corpus: semantic Recall@5 **0.98485**, MRR **0.96970**, nDCG@5 **0.96652**;
  final reranked values **1.0**, **1.0**, **0.99901**. The separate PDF rendering /
  M03 extraction round trip retained the same encoded-text checksum and quality.
- Normally ingested real RFC Editor HTML: **491 chunks**, unchanged SHA-256
  `d431760660ea44e130f6e919dab216df2d0b3a490567a98089267523368fe1e5`.
  Across eight labeled questions, semantic MRR/nDCG **0.91667 / 0.90876** became
  **0.93750 / 0.93516**; Recall@5 remained **1.0**. A ninth question was unanswerable.
  One gold definition fell from rank one to two behind a useful adjacent
  explanation. That label and tradeoff remain in the evidence.
- Final two-pair batching: mixed mean/p95 **0.845 / 1.058 s**, PDF round trip
  **0.952 / 1.249 s**, full HTML **1.340 / 1.517 s** (all queries included in these
  latency means). Original semantic-only baseline mean was **42 ms**. These are
  finite warm CPU observations, not latency guarantees.
- Maximum-input real probe: **24 candidates**, **500 query characters**,
  **4,000 characters each**, completed in **2.03 s** under the unchanged four-second
  client deadline. Initial four-pair cgroup peak was **743 MiB**, close to its
  768 MiB cap; two-pair batching was selected and re-evaluated. Final observed
  process high-water RSS was about **513 MiB**. Cgroup and RSS differ for shared
  library/file-cache pages. CPU cap remains two; only one request is admitted.
- Full local PostgreSQL/Redis backend suite: **288 passed**, one existing
  Starlette test-adapter deprecation warning. Tests include source selection,
  cross-workspace membership, live revocation/deletion, Unicode/input escaping,
  GIN use and transactional text replacement, snapshot consistency during indexing,
  fusion identity/dedup/order, cancellation, timeout/busy/error fallback, terminal
  SSE failure, all M05 lineage/quotation/migration cases and prior milestones.
  Ruff passed. After the batch reduction, **14 focused service/evaluation tests**
  passed again. Model-service control tests use explicit doubles; actual inference
  is covered by the separate reported benchmarks and resource/lifecycle probes.
- Frontend: **33 component tests**, ESLint, strict TypeScript and production
  Webpack build passed. Desktop/mobile rendered search screenshots were reviewed.
  New tests cover stale response cancellation, late-response rejection, retry,
  honest result metadata and exact source/excerpt navigation with focus return.
- Full production browser suite: **26 passed, 2 opt-in real-Qwen viewport cases
  skipped**, with CI's single worker, actual PostgreSQL/Redis/ingestion/BGE/reranker
  and the explicitly labeled generation fixture. The initial isolated run's two
  readiness failures came from the build-time public URL still targeting normal
  port 8000; its saved trace confirms that request. Rebuilt for isolated port 8010
  and reran the entire suite without changing or delaying the assertion.
- Live model lifecycle probe passed: real reranking, unavailable-service hybrid
  fallback, restored reranking, API/embedding/indexer restart, retained chunk/page
  identities and deletion of only the probe's own PDF. Repeated after batch tuning.
- The unchanged real BGE benchmark passed Recall@5/MRR/Top-1 **1.0** over 11
  labeled and two irrelevant queries. BGE revision/profile/dimensions are unchanged.
- The full real-Qwen M05 harness passed **8/8 cases**, simplified follow-up and
  reload, conflict/injection/abstention, both reversed relevance probes, deletion
  redaction and own-workspace cleanup. Synthetic overview passed in **69.52 s**.
  The exact RFC HTML insight question passed **twice consecutively**, including
  depth/qualifiers/literal quotations and complete saved state (last **68.24 s**).
  These generation results establish finite regressions, not universal entailment.
  The complete eight-case harness and all ancillary checks passed again with the
  final two-pair reranker; follow-up/reload completed in **43.03 s** and the two
  relevance-order probes in **11.42 / 12.05 s**.

Preservation rehearsal used a fresh backup and separate restored native
PostgreSQL database: all **14 application tables / 2,329 rows** retained their
fingerprints across index creation, downgrade/re-upgrade and a deliberately
blocked/rolled-back migration. Schema checks and the M05 writer fence passed;
expression-index creation took **0.378 s**. Backup SHA-256:
`8dffa189669fec9b081295e4bd18025a3f95472be8f31ec670aac16d5937b129`.
No original database downgrade, reset or volume deletion was used.

The working database then received the **upgrade only**, with before/after row
fingerprints checked inside the same transaction. All **14 application tables /
2,329 rows** were unchanged; preflight remained clear, schema check passed and
the M05 lineage fence remained installed. The additive upgrade and checks took
**1.193 s**. An initial wrapper attempt failed at Python import before connecting;
it was rerun with the correct application import path.
The normal stack was rebuilt and restarted after stopping owned isolated model
services. Landing page returned **HTTP 200**, `/ready` reported a connected
database, the pinned reranker was healthy, and the read-only chat preflight still
reported no generating or ambiguous legacy turns. Existing volumes were retained.

Corpus evaluations run in uniquely generated owned schemas so stable fixture IDs
cannot collide with durable cleanup receipts. Live evaluators delete only their
own workspaces. Model scores did not separate all relevant/irrelevant cases, so
no arbitrary answerability cutoff was introduced. See the [versioned comparison](evaluations/m06-retrieval.json)
and [architecture, commands and limits](m06-hybrid-retrieval.md).

Git normalized the corpus JSON file from Windows CRLF to repository-standard LF.
The frozen-file assertion uses the committed LF hash; parsed JSON, source text
and relevance labels were checked identical. The comparison report retains the
original Windows baseline byte hash separately. This prevents a Linux-only
fingerprint failure without changing the evaluation data or ranking criteria.

## M06 PR #5 audit corrections — 2026-11-11

The regression tests reproduced the three failures on `7ba4fde` before the
fixes. PostgreSQL filled every candidate slot from one 40-chunk document despite
explicit selection of a conflicting one-chunk document. Out-of-order lookup
responses replaced or cleared an already opened excerpt. A 401-digit score
raised `OverflowError`, and four loopback HTTP cases (sync and async clients,
headers and body) completed after the configured deadline without timing out.

- The same selected-source probe now keeps the conflicting source through
  reranking in simultaneous requests. It checks unchanged global search
  ordering and deletion during fallback. The browser component tests resolve
  lookups out of order for citations and search, check exact excerpt/page and
  focus, and exercise close, workspace change, unmount, expiry and deletion.
- HTTP tests exercise invalid score shapes and bounds, response size, slow
  headers and bodies, cancellation and disconnect after an active CPU batch.
  With the production deadline, an unlimited chunked body timed out in
  **4.045 s**, and the socket peer observed disconnect.
- The verified PostgreSQL restore rejected a wrong marker with the correct
  database name and a misleading application URL. The intended clone passed
  upgrade, downgrade, re-upgrade and lock refusal with **14 tables / 2,329 rows**
  preserved. The working database was outside the rehearsal.
- Genuine MiniLM preserved the mixed-corpus and full RFC HTML quality gates.
  The full RFC was freshly ingested and matched the frozen checksum. A maximum
  request of 24 passages completed in **3.004 s** during the parallel test run.

For re-audit, run the focused tests in
`tests/test_hybrid_retrieval.py`, `tests/test_rerank_service.py`,
`tests/test_retrieval_rehearsal.py` and `tests/passage-navigation.test.tsx`.
In the isolated real-model stack, run `python -m scripts.evaluate_rag --uneven-sources`.
It verifies that global fusion selects 24 passages from the larger PDF, then
checks whether focused chat cites both PDFs and persists the comparison.

The live comparison exposed a separate rendering error after both passages
were retrieved. Qwen selected the correct structured ID and repeated it as
plain attribution, `Source S1`. The renderer now checks that any such mention
matches the sentence's structured IDs. Only structured IDs generate links, and
the sentence and literal quotation checks still run. The captured output
failed before the change and passed afterward. A real replay cited both PDFs,
reported both opening times and reloaded the saved answer as complete.

### Follow-up re-audit fixes

Fresh regressions on `626f0f0` reproduced the source loss between reranking and
prompt assembly, the misrouted whole-document possessive, and the admission
slot released by repeated cancellation. After correction, the focused suite
passed **45 tests**. The authenticated long-chunk cases check both the default
context and the 4,096-token minimum, including JSON escapes. An eight-source
probe checks that the serialized prompt fits the budget and all eight excerpts
remain selectable. The cancellation test checks busy responses until the
running CPU batch completes, including after two or three cancellations.

### Overview routing and reranker privacy follow-up

On `b99299b`, topic restrictions after whole-document wording could still
take the broad path. The plain RFC 9110 example already routed broadly, while
a hyphenated identifier and a pronoun variant were misclassified. The expanded
matrix checks all requested examples plus actual indexed titles, punctuation,
case, apostrophe and phrasing variants. The routing change leaves the context
allocator and evidence sampling unchanged.

An unexpected model error could escape an abandoned request and reach the
asyncio unhandled-task hook with the synthetic private marker. The regressions
verify the HTTP response, diagnostic categories, the loop exception hook,
capacity during failed work, and the next successful request after zero, one
or repeated cancellations. The repeated-cancellation slot wait remains in
place.
# M07 research verification

Run `ruff check --no-cache .` and `pytest -q -p no:cacheprovider` from
`apps/api` against disposable PostgreSQL and Redis. The research tests use
deterministic model and embedding doubles for timing, revocation, source
deletion, malformed tool calls, and report validation. They exercise the real
PostgreSQL claims, source indexes, and redaction trigger.

The migration rehearsal applies `alembic upgrade 0010_lexical_retrieval`,
`alembic upgrade head`, and `alembic check`, downgrades to
`0010_lexical_retrieval`, then repeats the upgrade and check on a fresh test
database. Legacy chat migration tests compare the existing rows before and
after upgrade and require the new M07 tables to start empty.

Run `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build`
for the frontend. [M07 acceptance instructions](m07-research-runs.md#run-and-verify)
cover the opt-in Chromium test with real local Qwen, BGE, and MiniLM.
The local disposable run passed 391 backend tests and 43 frontend tests.
Ruff, ESLint, TypeScript, the production Webpack build, and the migration
round trip passed. Real local Qwen completed the uneven-source comparison
in desktop and mobile Chromium, with citations that reopened after reload.
The real-model case checked that a retrieved injection could not change the
available tool and that the report cited both closing times and the patrol
procedure. The browser also passed both exact M06 RFC 9110 regressions on
the M07 stack. With integration enabled, the targeted `atlas.spec.ts` and
`auth-workspaces.spec.ts` run passed 12 browser checks.
