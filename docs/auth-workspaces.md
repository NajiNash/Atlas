# M02: authentication and personal workspaces

## Request boundaries

The public landing page remains unchanged. `/register` creates an account and signs
it in; `/login` signs in an existing account. `/workspace` checks `/auth/me` before
rendering account data. Unauthorized navigation redirects to `/login`. A 401 during
a workspace operation clears its loaded workspace list and redirects to
`/login?expired=1`. The API enforces authentication independently of this UI gate.

Browser account/workspace requests use `/api/atlas/...` on the Next.js origin. A
Node route handler proxies only the explicit M02 path allowlist to
`ATLAS_API_INTERNAL_URL` (native default `http://127.0.0.1:8000`, Compose
`http://api:8000`). It forwards only cookies, content type, Origin and the CSRF
header; it forwards Set-Cookie back unchanged, disables caching, limits JSON
payloads to 8 KiB, and times out after ten seconds. It does not accept a caller's
upstream URL or forwarded client-address headers. Next.js never accesses PostgreSQL.
The original browser-to-API `/ready` check and explicit GET-only CORS remain intact.

## Passwords and account policy

Emails are trimmed, validated by email-validator without DNS/deliverability checks,
normalized and case-folded in their entirety. Atlas deliberately treats local-part
case variants as one identity; it does not strip dots or plus aliases. A unique
database constraint prevents duplicate accounts, including racing registrations.
Duplicate registration returns a generic 409; it can still disclose that a
registration is unavailable. Login uses the same 401 message for a missing account
or incorrect password and verifies a dummy hash for missing accounts.

Registration requires 15–128 characters with at least five distinct characters.
Spaces and Unicode are accepted, passwords are never trimmed or silently truncated.
Argon2id uses 64 MiB memory, three iterations and one lane, with independent salts.
Successful login rehashes a password when parameters need updating. There is no
password reset, email verification, account recovery, MFA or account deletion UI in
M02. Do not rely on an unverified email as proof of mailbox ownership.

## Session lifecycle

Each registration/login generates a new 32-byte cryptographically random opaque
token. Only its SHA-256 digest is persisted. The token exists in an HttpOnly,
host-only, `Path=/`, `SameSite=Lax` cookie, never in JSON or browser storage. A
successful reauthentication revokes the previous session in that browser. Other
browser sessions remain independent. Every protected request checks the digest,
expiry, revocation state and user in PostgreSQL. Logout records `revoked_at` and
expires the cookie. Expired, missing, revoked and unknown cookies produce the same
401. Expiration is absolute (default seven days); there is no sliding renewal.

`ATLAS_SESSION_HOURS` accepts 1–720 hours. `ATLAS_COOKIE_SECURE=false` is for local
HTTP development only. With `true`, the cookie is Secure and named
`__Host-atlas_session`. `ATLAS_ENVIRONMENT=production` refuses to start without
Secure cookies and HTTPS allowed origins. Changing cookie mode requires logging
in again. Cookies are not an encryption or TLS substitute.

M02 state-changing requests, including login and registration, require all three:

- Exact `Origin` membership in `ATLAS_CORS_ORIGINS` (no wildcard or null origin).
- `Content-Type: application/json`.
- `X-Atlas-CSRF: 1`, a custom header that cross-origin HTML forms cannot set.

The custom header is a request-shape defense, not a secret. Cross-origin JavaScript
cannot pass credentialed preflight: the API keeps GET-only, noncredentialed CORS,
and the same-origin proxy exposes no CORS permission. Origin validation does not
trust forwarded headers. SameSite is an additional layer. XSS would still defeat
CSRF defenses; React escaping is preserved and no unsafe HTML is introduced.

Shared PostgreSQL counters atomically limit authentication attempts to 10 per
normalized email and 100 per API-visible peer address in a fixed 15-minute window.
Both successful and failed register/login requests count. Counters persist across
workers/restarts, contain only digests of keys, and reset after their window. The
proxy intentionally shares an address cap; it does not trust user-supplied IPs.
This is conservative local protection, not distributed bot/DDoS protection. The
fixed-window design allows bursts at a window boundary and can temporarily block
a targeted account. Production needs a reviewed trusted-proxy/edge rate-limit policy.

M03 adds a constrained multipart upload route with the same Origin and CSRF header checks. See [M03 upload security](m03-ingestion.md#pdf-intake-and-extraction).

## Schema and authorization

`0001_foundation` is preserved. Reversible `0002_auth_workspaces` adds:

| Table | Contract |
| --- | --- |
| `users` | UUID PK, unique normalized email, password hash, UTC created/updated timestamps |
| `sessions` | UUID PK, user FK, unique token digest, created/expiry/revoked timestamps; user and expiry indexes |
| `workspaces` | UUID PK, name (1–100 characters), owner FK, UTC created/updated timestamps; owner index |
| `workspace_memberships` | UUID PK, user/workspace FKs, role check (`owner`/`member`), unique workspace/user pair; FK indexes |
| `auth_rate_limits` | Digest PK, window timestamp index, attempt count |

User deletion cascades to sessions, owned workspaces and memberships. Workspace
deletion cascades to memberships. Workspace creation inserts both the workspace
and its owner membership in one transaction. The canonical deletion/rename
authority is `workspaces.owner_id`, not a client-supplied role. Membership is the
read-access boundary. Owners may read, rename and delete; members may read only.
No invite, membership-edit or ownership-transfer API is exposed in M02.

Inaccessible/nonexistent workspace IDs both return 404. An existing member trying
to change a workspace receives 403. Anonymous requests receive 401. Input schemas
reject extra owner/role fields. Names are stripped of edge whitespace and reject
empty/control-character names. Deletion requires JSON `confirmation` matching the
current stored name exactly; the UI uses a native modal dialog with keyboard focus
containment, Escape/cancel, and a disabled action until confirmation matches.

## HTTP contracts

All error bodies use `{ "error": { "code", "message", "request_id" } }`, with
`X-Request-ID` and `Cache-Control: no-store`. Validation errors never echo passwords.
Unhandled failures log the request ID, without exception traces or request content.

| Method/path (API; prefix with `/api/atlas` in browser) | Input | Success |
| --- | --- | --- |
| POST `/auth/register` | `email`, `password` | 201 `{id,email}` and session cookie |
| POST `/auth/login` | `email`, `password` | 200 `{id,email}` and fresh session cookie |
| GET `/auth/me` | Cookie | 200 `{id,email}` |
| POST `/auth/logout` | Cookie, JSON `{}` | 204, session revoked and cookie expired |
| GET `/workspaces` | Cookie | 200 array of accessible workspace summaries |
| POST `/workspaces` | `name` | 201 workspace summary and owner membership |
| GET `/workspaces/{uuid}` | Cookie | 200 workspace summary |
| PATCH `/workspaces/{uuid}` | `name` | 200 updated summary (owner only) |
| DELETE `/workspaces/{uuid}` | `confirmation` | 204 (owner only) |

A summary contains `id`, `name`, `owner_id`, current user's `role`, `created_at`,
and `updated_at`. `/health`, `/ready` and `/docs` remain public operational routes.

## Verification and operations

Backend integration tests require `ATLAS_TEST_DATABASE_URL`. They create a unique
`atlas_test_<uuid>` PostgreSQL schema, apply/check/downgrade/reapply Alembic there,
and remove only that temporary schema. Individual tests roll back their own
transactions. They never reset the application database or use SQLite. The test
database account must be allowed to create schemas; use a separate test database
or local development credentials, never production credentials.

Run `alembic upgrade head` for existing installations. Downgrading M02 destroys its
identity/workspace tables; exercise downgrades only in disposable test databases
or schemas. Do not downgrade the working database or remove Docker volumes to fix
migration issues. `alembic check` verifies model/schema consistency.

Browser workflows create uniquely named test accounts in the configured local
application database. They delete their test workspace on successful completion;
test accounts and failed-run workspaces remain until explicitly cleaned up. Test
artifacts can contain test credentials/cookies: they are ignored by Git, and CI
artifacts should remain private and short-lived. Never use a real account in tests.

Expired/revoked session rows and obsolete rate-limit keys remain persisted; M02
adds no background job. Operators can remove expired/revoked sessions and counters
older than their 15-minute window with a reviewed database maintenance query.
No public deployment hardening, TLS termination, automatic retention, formal
accessibility certification, or physical-device/browser-engine coverage is claimed.

Security design references: [OWASP session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
[password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html),
and [CSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).
