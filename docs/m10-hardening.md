# M10 application hardening

The Next.js proxy forwards the configured browser origin, CSRF marker and
session cookie to FastAPI. FastAPI authorizes each workspace operation. The
API image disables Uvicorn proxy-header processing because no trusted
forwarding hop is configured. The address throttle sees the socket peer,
which can be shared by several browsers behind the proxy. The account limit
still applies independently. Production configuration requires HTTPS origins
and a Secure host-only cookie. Use exact origins including any non-default port.

Multipart uploads are bounded even without Content-Length. Atlas requires the
closing multipart delimiter and closes staged spools on rejection, timeout or
disconnect. Durable originals use server-generated UUIDs in private storage.
The existing pinned DNS and connected-peer checks apply to each redirect.

Chat checks live authorization before yielding evidence-derived text and again
inside the publication transaction. Publication holds shared locks on the
session and membership rows through commit. A revocation can withhold output
that has yet to be sent. Content already delivered remains with the client.
Research Runs are durable background work. Disconnecting a browser leaves
the run active, while cancellation fences publication until inference releases
its lease. Terminal run telemetry follows the database commit.

## Interrupted worker

Check the source or run status and correlate its ID in the API and worker JSON
logs. For a stopped ingestion worker, restart the affected worker and verify
that recovery is running. After the lease expires, recovery reschedules
eligible work with a new generation and applies the existing backoff and
attempt limits. For a stopped Research Runs worker, restart it and let expired
leases clear before submitting another run. Keep the database, Redis, and
sources volumes attached. Avoid editing job state manually.

M10 uses the existing schema, session cookies, and provider configuration.

## API image maintenance

The API image uses Debian trixie, applies the zlib security update during
build, and checks that zlib1g meets Debian's fixed version. It installs
dnspython 2.9.2 from the lockfile and removes pip and its bundled libraries
after checking the installed dependencies.

An offline Trivy scan of the rebuilt API image, using the same advisory
database as the baseline scan, cleared all eight high-severity entries that
listed fixes. The remaining 47 high-severity entries were Debian package
findings without fixed versions listed. This comparison covers the API
image. The ingestion and security test suites passed 62 checks against
isolated PostgreSQL and Redis.
