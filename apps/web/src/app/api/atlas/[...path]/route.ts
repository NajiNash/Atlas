import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const uuid = "[0-9a-fA-F-]{36}";
const workspace = new RegExp(`^workspaces/${uuid}$`);
const sourceList = new RegExp(`^workspaces/${uuid}/sources$`);
const source = new RegExp(`^workspaces/${uuid}/sources/${uuid}$`);
const uploadPath = new RegExp(`^workspaces/${uuid}/sources/upload$`);
const urlPath = new RegExp(`^workspaces/${uuid}/sources/url$`);
const retryPath = new RegExp(`^workspaces/${uuid}/sources/${uuid}/retry$`);
const reindexPath = new RegExp(`^workspaces/${uuid}/sources/${uuid}/reindex$`);
const searchPath = new RegExp(`^workspaces/${uuid}/search$`);
const chunksPath = new RegExp(`^workspaces/${uuid}/sources/${uuid}/chunks$`);
const conversations = new RegExp(`^workspaces/${uuid}/conversations$`);
const conversation = new RegExp(`^workspaces/${uuid}/conversations/${uuid}$`);
const chatConfig = new RegExp(`^workspaces/${uuid}/chat/config$`);
const chatStream = new RegExp(`^workspaces/${uuid}/chat/stream$`);
const researchRuns = new RegExp(`^workspaces/${uuid}/research-runs$`);
const researchRun = new RegExp(`^workspaces/${uuid}/research-runs/${uuid}$`);
const cancelResearch = new RegExp(`^workspaces/${uuid}/research-runs/${uuid}/cancel$`);
const uploadLimit = 20 * 1024 ** 2 + 64 * 1024;
const jsonLimit = 8192;

function allowed(route: string, method: string): boolean {
  switch (method) {
    case "GET":
      return (
        route === "ready" ||
        route === "auth/me" ||
        route === "workspaces" ||
        route === "test/research-stack" ||
        [workspace, sourceList, source, chunksPath, conversations, conversation, chatConfig,
          researchRuns, researchRun].some((pattern) =>
          pattern.test(route),
        )
      );
    case "POST":
      return (
        /^(auth\/(register|login|logout)|workspaces)$/.test(route) ||
        [uploadPath, urlPath, retryPath, searchPath, reindexPath, conversations, chatStream,
          researchRuns, cancelResearch].some((pattern) =>
          pattern.test(route),
        )
      );
    case "PATCH":
      return workspace.test(route) || conversation.test(route);
    case "DELETE":
      return workspace.test(route) || source.test(route) || conversation.test(route);
    default:
      return false;
  }
}

function error(status: number, message: string): Response {
  const requestId = crypto.randomUUID();
  console.warn(JSON.stringify({
    timestamp: new Date().toISOString(),
    level: "WARN",
    service: "atlas-web",
    event: "proxy.error",
    request_id: requestId,
    status,
  }));
  return Response.json(
    { error: { code: "proxy_error", message, request_id: requestId } },
    {
      status,
      headers: { "Cache-Control": "no-store", "X-Request-ID": requestId },
    },
  );
}

class BodyLimit extends Error {}

async function boundedJson(
  stream: ReadableStream<Uint8Array>,
  signal: AbortSignal,
): Promise<Uint8Array<ArrayBuffer>> {
  const reader = stream.getReader();
  const output = new Uint8Array(jsonLimit);
  let length = 0;
  const cancel = () => {
    void reader.cancel().catch(() => {});
  };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    while (true) {
      signal.throwIfAborted();
      const item = await reader.read();
      signal.throwIfAborted();
      if (item.done) return output.subarray(0, length);
      if (length + item.value.byteLength > jsonLimit) throw new BodyLimit();
      output.set(item.value, length);
      length += item.value.byteLength;
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    cancel();
  }
}

function uploadOriginAllowed(request: NextRequest): boolean {
  const configured: unknown = JSON.parse(
    process.env.ATLAS_CORS_ORIGINS || '["http://localhost:3000"]',
  );
  return (
    Array.isArray(configured) &&
    configured.includes(request.headers.get("origin"))
  );
}

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  const route = path.join("/");
  if (!allowed(route, request.method)) return error(404, "Not found.");
  const upload = request.method === "POST" && uploadPath.test(route);
  const streaming = request.method === "POST" && chatStream.test(route);
  const limit = upload ? uploadLimit : jsonLimit;
  const length = request.headers.get("content-length");
  if (length && (!/^\d{1,12}$/.test(length) || Number(length) > limit)) {
    return error(
      413,
      upload ? "The PDF exceeds the upload limit." : "Request too large.",
    );
  }
  const headers = new Headers();
  for (const key of ["cookie", "content-type", "origin", "x-atlas-csrf"]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  const signal = AbortSignal.any([
    request.signal,
    AbortSignal.timeout(streaming ? 185000 : upload ? 55000 : 10000),
  ]);
  let overflow = false;
  try {
    if (
      upload &&
      (!uploadOriginAllowed(request) ||
        headers.get("x-atlas-csrf") !== "1" ||
        headers.get("content-type")?.split(";")[0] !== "multipart/form-data")
    ) {
      return error(403, "Upload origin rejected.");
    }
    const options: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers,
      cache: "no-store",
      redirect: "error",
      signal,
    };
    if (request.method !== "GET" && request.body) {
      if (upload) {
        let bytes = 0;
        options.body = request.body.pipeThrough(
          new TransformStream<Uint8Array, Uint8Array>({
            transform(block, controller) {
              bytes += block.byteLength;
              if (bytes > uploadLimit) {
                overflow = true;
                controller.error(new BodyLimit());
              } else controller.enqueue(block);
            },
          }),
        );
        options.duplex = "half";
      } else options.body = await boundedJson(request.body, signal);
    }
    const upstreamUrl = new URL(
      `${process.env.ATLAS_API_INTERNAL_URL || "http://127.0.0.1:8000"}/${route}`,
    );
    if (sourceList.test(route) || chunksPath.test(route)) {
      for (const key of ["offset", "limit"]) {
        const value = request.nextUrl.searchParams.get(key);
        if (value !== null) upstreamUrl.searchParams.set(key, value);
      }
    }
    const upstream = await fetch(upstreamUrl, options);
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
  } catch (cause) {
    if (overflow || cause instanceof BodyLimit) {
      return error(
        413,
        upload ? "The PDF exceeds the upload limit." : "Request too large.",
      );
    }
    return error(503, "Atlas is unavailable. Please try again.");
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
