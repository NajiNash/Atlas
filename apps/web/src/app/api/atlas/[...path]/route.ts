import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  const route = path.join("/");
  if (
    !/^(auth\/(register|login|logout|me)|workspaces(?:\/[0-9a-f-]{36})?)$/.test(
      route,
    )
  ) {
    return Response.json({ error: { message: "Not found." } }, { status: 404 });
  }
  const headers = new Headers();
  for (const key of ["cookie", "content-type", "origin", "x-atlas-csrf"]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  const body = ["GET", "HEAD"].includes(request.method)
    ? undefined
    : await request.text();
  if (body && new TextEncoder().encode(body).length > 8192) {
    return Response.json(
      { error: { message: "Request too large." } },
      { status: 413 },
    );
  }
  try {
    const upstream = await fetch(
      `${process.env.ATLAS_API_INTERNAL_URL || "http://127.0.0.1:8000"}/${route}`,
      {
        method: request.method,
        headers,
        body,
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(10000),
      },
    );
    const outgoing = new Headers({ "Cache-Control": "no-store" });
    for (const key of ["content-type", "x-request-id"]) {
      const value = upstream.headers.get(key);
      if (value) outgoing.set(key, value);
    }
    for (const cookie of upstream.headers.getSetCookie())
      outgoing.append("set-cookie", cookie);
    return new Response(upstream.body, {
      status: upstream.status,
      headers: outgoing,
    });
  } catch {
    return Response.json(
      { error: { message: "Atlas is unavailable. Please try again." } },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
