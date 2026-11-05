# M03 document and webpage ingestion

```mermaid
flowchart LR
  UI["Workspace source library"] -->|JSON or bounded multipart| Next["Same-origin Next.js route"]
  Next -->|session + Origin + CSRF header| API["FastAPI source routes"]
  API -->|source state and cleanup receipts| PG[(PostgreSQL)]
  API -->|private original| Files[(Source volume)]
  API -->|ID and generation| Redis[(Redis / RQ)]
  Redis --> Worker["RQ worker"]
  Files --> Worker
  Web["Public HTML"] -->|validated, pinned HTTPS or HTTP| Worker
  Worker -->|fenced atomic publication| PG
  Recovery["Periodic reconciliation"] --> PG
  Recovery -->|repair delivery / cancel queued jobs| Redis
  Recovery -->|remove deleted and aged orphan files| Files
```

## Library and HTTP contracts

Select an authenticated workspace to open its library. Owners can upload a PDF,
submit a public webpage URL, retry failed sources within the attempt budget, and
delete sources. Existing members can list, read metadata, and read excerpts.
A source UUID is looked up inside the authorized workspace. Anonymous requests
receive 401, missing or inaccessible sources/workspaces return 404, and members
attempting mutations receive 403. The UI remounts the library on workspace switch,
polls pending sources every two seconds for up to about four minutes, and stops
polling when processing ends or the library unmounts. Refresh restarts polling.

All paths below are relative to `/workspaces/{workspace_id}/sources`. Browser
requests prepend `/api/atlas`. Mutations require the exact configured Origin and
`X-Atlas-CSRF: 1`. The upload is the sole multipart endpoint. The other mutations
use JSON, including an empty object for retry or delete.

| Method and suffix | Request | Success |
| --- | --- | --- |
| GET (base) | `offset` default 0, `limit` default 20, max 50 | 200 page of metadata, newest first |
| POST `/upload` | One multipart field `file` | 202 queued PDF metadata |
| POST `/url` | JSON `{"url":"https://example.org/article"}` | 202 queued webpage metadata |
| GET `/{source_id}` | Session | 200 source metadata |
| GET `/{source_id}/chunks` | `offset` ordinal default 0, `limit` default 10, max 50 | 200 ready excerpts in source order |
| POST `/{source_id}/retry` | JSON `{}` | 202 same source, new generation |
| DELETE `/{source_id}` | JSON `{}` | 204 record deleted, durable cleanup scheduled |

Pages contain `items`, `next_offset` (null at the end), and `pending`. The source
list counts queued and processing records across the workspace. Chunk responses
contain plaintext, source ID, ordinal, start and end offsets, and optional page
number. The list exposes metadata and safe failure details. The proxy and API
preserve no-store responses, safe error messages and request IDs. Storage keys,
lease details and queue internals stay server-side.

## PDF intake and extraction

Next.js forwards the original browser multipart boundary and streams a bounded
request body. Both proxy and API check declared length and count streamed bytes.
The wire cap is 20 MiB plus 64 KiB for multipart framing. The API checks its
configured PDF limit, authorizes before parsing, and accepts one spooled file and
zero additional fields. Upload reception has a 45 second deadline and at most
four simultaneous streams per API process by default. The proxy has a 55 second
upload deadline. The existing small JSON body cap remains 8 KiB at the proxy.

After validation of a PDF signature, the API writes a UUID-addressed temporary
file, hashes it with SHA-256, syncs it and atomically renames it to the private
original. The original filename is display metadata only. A PostgreSQL advisory
lock protects this storage key until the source transaction ends. No source can
commit before its file is written. A crash after file creation but before database
commit can leave an unowned original or partial file. The reconciler rechecks
ownership under the same lock and removes managed orphan files after the retention
window. The worker only reads existing originals.

pypdf extracts text in the RQ job. It checks page limits, uses stream size/work
limits, and rejects encrypted PDFs, corrupt files, and files with no selectable
text. A PDF that passes signature validation can still fail extraction. Page text
is cleaned independently. Content is never executed, and OCR is outside M03.

## Webpage extraction and SSRF controls

The worker parses HTTP/HTTPS URLs and restricts connections to ports 80 and 443
for their respective schemes. It rejects embedded credentials, alternate numeric
IP forms, special-use addresses, IPv4-mapped IPv6, IPv6 translation/tunneling
ranges, and nonpublic DNS answers. Every hop resolves both A and AAAA with bounded
DNS time. Any nonpublic answer rejects the destination. PycURL supplies the vetted
addresses to libcurl via `CURLOPT_RESOLVE` and verifies the socket destination
against that set before connecting. The URL hostname is retained for TLS SNI and
certificate verification. The worker disables proxy environment settings, netrc,
automatic redirects and automatic decompression. It verifies the connected peer
and revalidates each redirect independently.

Connections have up to five seconds to establish, a low-speed read cutoff and
a shared 30 second total budget across DNS, redirects, and transfers. The worker
counts body bytes during the transfer, caps headers, accepts only static HTML or
XHTML, and rejects compressed responses. Beautiful Soup removes common navigation,
scripts, styles, and other noise, then extracts title and plaintext. Headings
remain in the cleaned text. The final validated URL and response checksum are
stored. The UI renders excerpts as escaped text.

These controls constrain application-level fetches. Host routing, DNS resolver
integrity, certificate trust and installed native library updates remain
operational dependencies. A public server can serve harmful or misleading text.
Static extraction may miss JS-rendered, login-gated, compressed-only, or complex
pages. Use public URLs suitable for sharing with workspace members.

## Chunks and provenance

Migration `0003_document_ingestion` adds `sources`, `source_chunks`, and
`source_cleanup`. Sources carry ownership, original and final locations, detected
media, digest, timestamps, status, attempt budget state, lease and generation,
and summary counts. Chunk order is unique per source. Source and chunk foreign
keys cascade on deletion. A database trigger records cleanup receipts on source
deletion, including deletion through the workspace cascade.

Cleaning normalizes Unicode and line endings, removes control characters, and
retains meaningful paragraph breaks. Chunks prefer paragraph boundaries, then
line or word boundaries. Long runs split deterministically at a character limit.
Defaults are 1,200 characters and 150 characters of overlap. Ordinals and character
offsets start at zero, offsets are end-exclusive and refer to cleaned text, and
PDF pages start at one. A virtual double newline separates cleaned PDF pages.
Chunks stay within a single page. URL chunks are associated with the source's
original and final URLs. Chunk order and PDF page references provide a future
citation anchor.

## Delivery and cleanup guarantees

PostgreSQL owns the visible state and Redis delivers attempts. Successful creates
commit `queued` before best-effort enqueue. RQ uses JSON arguments and a unique
job ID per source generation. The periodic reconciler schedules due PostgreSQL
records even after a delivery is lost. Redis AOF preserves queued jobs across
normal restarts. Expiring Redis job records and reconciliation handle incomplete
deliveries. Redis must be treated as a private trusted service.

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> processing: claim lease and increment attempt
  processing --> ready: atomically publish metadata and chunks
  processing --> failed: permanent failure or exhausted attempts
  processing --> queued: stale lease or transient error with backoff
  failed --> queued: owner retries with a new generation
  queued --> [*]: delete
  processing --> [*]: delete
  ready --> [*]: delete
  failed --> [*]: delete
```

Claims serialize the global concurrency check and lock the source row. A lease
extends past the job deadline. Publication locks the row again and checks the
same generation, processing status, and unexpired lease. Chunks and ready state
commit together. A crash before publication leaves no partial ready record.
After lease expiry, the reconciler moves interrupted work to a new generation
with exponential backoff, or fails it when the budget is exhausted. Permanent
extraction errors require an owner retry. Duplicate and late jobs cannot overwrite
completed data or revive a deleted source.

Deleting a source or its workspace immediately hides its rows and chunks. The
trigger commits a cleanup receipt in the same transaction. The reconciler
unlinks the original and partial file and cancels queued Redis references when
possible. Repeating unlink after a crash is safe. A running worker can finish
reading an already-open file but its result is fenced out. Old Redis job
references expire or are collected by RQ after processing resumes. PostgreSQL,
the filesystem, and Redis have separate durability boundaries. Cleanup and
delivery repair are eventual.

## Operations and limits

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/ready
docker compose logs --tail 80 worker recovery
docker compose exec -T api alembic current
docker compose down
```

Open [Atlas](http://localhost:3000/workspace). PostgreSQL, Redis AOF and original
files use separate persistent named volumes. Redis, worker and recovery expose
no host ports. Keep the original-file and database volumes together in backups.
Never use `docker compose down -v` to troubleshoot. Downgrading M03 destroys M03
database records. Test downgrade only in a disposable PostgreSQL schema. Removing
database metadata outside the API can leave files until orphan reconciliation.

| Limit | Default |
| --- | --- |
| PDF file and pages | 20 MiB, 200 pages |
| HTML body, redirects, fetch budget | 5 MiB, 5 hops, 30 seconds |
| Extracted text | 2 million characters |
| Worker execution and memory | 180 seconds, 512 MiB |
| Upload streams and concurrent processing | 4 per API process, 1 processing lease globally |
| Workspace source records and pending | 100 total, 10 queued/processing |
| Attempts, reconciliation, orphan retention | 5 per source, 5 seconds, 1 hour |

Settings use the `ATLAS_` prefix and local defaults in `.env.example`. The
container starts one RQ worker. The processing setting caps active database
leases if more workers are configured. A workspace can retain up to roughly
2 GiB of PDF originals at default limits. Temporary upload files are bounded by
the stream count and receive deadline. The worker container memory cap and RQ
deadline are the final defenses against pathological parsers. The local Compose
stack has no TLS termination or public production hardening.

For deterministic browser integration, the explicit test Compose override
uses `tests/fixture_worker.py` for one fixture URL. Standard Compose runs the
normal SSRF-protected worker. Backend integration tests use disposable PostgreSQL
schemas and separate Redis test queues. See [validation](validation.md).

Reference implementations and constraints are described in the upstream
[libcurl address pinning documentation](https://curl.se/libcurl/c/CURLOPT_RESOLVE.html),
[pypdf security guidance](https://pypdf.readthedocs.io/en/latest/user/security.html),
and [RQ worker interruption and timeout notes](https://python-rq.org/docs/results/).
