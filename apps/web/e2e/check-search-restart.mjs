// Run separately from the parallel browser suite because this restarts services.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import { pdfFixture } from "./pdf-fixture.ts";

const api = process.env.ATLAS_TEST_API_URL || "http://127.0.0.1:8000";
const verifyReranker = process.env.ATLAS_RERANK_E2E === "1";
if (verifyReranker) {
  assert.ok(process.env.COMPOSE_PROJECT_NAME?.startsWith("atlas-m06"),
    "Reranker lifecycle checks require an isolated M06 Compose project");
  assert.notEqual(new URL(api).port, "8000", "Do not target the working API");
}
const workspaceName = "Semantic restart smoke check";
const query = "How do shoreline trees protect settlements from high water?";
let cookie;

function request(path, method = "GET", data) {
  const headers = {};
  if (cookie) headers.Cookie = cookie;
  if (method !== "GET") {
    headers.Origin = "http://localhost:3000";
    headers["X-Atlas-CSRF"] = "1";
    if (!(data instanceof FormData)) headers["Content-Type"] = "application/json";
  }
  return fetch(api + path, {
    method,
    headers,
    body: data instanceof FormData ? data : JSON.stringify(data),
    signal: AbortSignal.timeout(12000),
  });
}

async function json(response, status) {
  assert.equal(response.status, status);
  return response.json();
}

async function until(check, description) {
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    const value = await check();
    if (value) return value;
    await delay(1000);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

const account = await request("/auth/register", "POST", {
  email: `semantic-smoke-${randomUUID()}@example.com`,
  password: randomUUID(),
});
assert.equal(account.status, 201);
cookie = account.headers.getSetCookie()[0]?.split(";")[0];
assert.ok(cookie);
const workspace = await json(await request("/workspaces", "POST", { name: workspaceName }), 201);
const path = `/workspaces/${workspace.id}`;

try {
  const form = new FormData();
  form.set("file", new Blob([
    pdfFixture(
      "The museum catalog describes glazed pottery and painted ceramic bowls.",
      "Mangrove roots slow storm surges and shield coastal homes from flooding.",
    ),
  ], { type: "application/pdf" }), "Restart test.pdf");
  const source = await json(await request(`${path}/sources/upload`, "POST", form), 202);
  const sourcePath = `${path}/sources/${source.id}`;
  await until(async () => {
    const current = await json(await request(sourcePath), 200);
    assert.notEqual(current.status, "failed");
    assert.notEqual(current.indexing?.status, "failed");
    return current.indexing?.status === "indexed";
  }, "the PDF's real model index");

  const before = await json(await request(`${path}/search`, "POST", { query }), 200);
  assert.equal(before.items[0].source_id, source.id);
  assert.equal(before.items[0].page_number, 2);
  assert.match(before.items[0].text, /Mangrove roots/);

  if (verifyReranker) {
    const scored = await request(`${path}/search`, "POST", { query });
    assert.equal(scored.headers.get("X-Atlas-Rerank"), "applied");
    execFileSync("docker", ["compose", "stop", "reranker"], { stdio: "inherit", timeout: 30000 });
    try {
      const fallbackResponse = await request(`${path}/search`, "POST", { query });
      assert.ok(["unavailable", "timeout"].includes(fallbackResponse.headers.get("X-Atlas-Rerank")));
      const fallback = await json(fallbackResponse, 200);
      assert.equal(fallback.items[0].source_id, source.id);
      assert.equal(fallback.items[0].page_number, 2);
      assert.deepEqual(fallback.items.map((item) => item.chunk_id).sort(),
        before.items.map((item) => item.chunk_id).sort());
    } finally {
      execFileSync("docker", ["compose", "up", "-d", "--no-deps", "reranker"], {
        stdio: "inherit", timeout: 30000,
      });
    }
    await until(async () => {
      const response = await request(`${path}/search`, "POST", { query });
      return response.status === 200 && response.headers.get("X-Atlas-Rerank") === "applied";
    }, "the restored pinned reranker");
    console.log("Real reranker scoring, unavailable-service hybrid fallback and model restart passed.");
  }

  execFileSync("docker", ["compose", "restart", "api", "embedding", "indexer"], {
    stdio: "inherit",
    timeout: 150000,
  });
  const after = await until(async () => {
    const response = await request(`${path}/search`, "POST", { query }).catch(() => null);
    if (response === null || response.status === 503) return null;
    return json(response, 200);
  }, "search after restarting the services");
  assert.deepEqual(after.items.map((item) => item.chunk_id), before.items.map((item) => item.chunk_id));
  assert.equal(after.items[0].page_number, 2);
  assert.equal((await request(sourcePath, "DELETE", {})).status, 204);
  const deleted = await json(await request(`${path}/search`, "POST", { query }), 200);
  assert.deepEqual(deleted.items, []);
  console.log("Real-model PDF indexing, page retrieval, service restart, and deletion passed.");
} finally {
  assert.equal((await request(path, "DELETE", { confirmation: workspaceName })).status, 204);
}
