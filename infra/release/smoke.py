"""Synthetic acceptance through the standalone web proxy on two HTTPS origins."""

import argparse
from pathlib import Path

from deploy import Compose, manifest, require

BROWSER = r"""
const origin = process.argv[1];
const app = "http://127.0.0.1:3000";
const prefix = "/api/atlas";
let session;
async function request(path, method = "GET", data) {
  const headers = {Origin: origin, "X-Atlas-CSRF": "1"};
  if (session) headers.Cookie = session;
  if (data && !(data instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    data = JSON.stringify(data);
  }
  const result = await fetch(app + prefix + path, {method, headers, body: data,
    signal: AbortSignal.timeout(20000)});
  if (!result.ok) throw Error(method + " " + path + ": HTTP " + result.status);
  const cookie = result.headers.get("set-cookie");
  if (cookie?.startsWith("__Host-atlas_session=")) {
    if (!/; secure/i.test(cookie) || !/; httponly/i.test(cookie) || /; domain=/i.test(cookie)) {
      throw Error("Invalid session cookie");
    }
    session = cookie.split(";")[0];
  }
  return result.status === 204 ? null : result.json();
}
(async () => {
  const document = await fetch(app, {signal: AbortSignal.timeout(10000)});
  if (!document.ok || (await request("/ready")).status !== "ready") throw Error("Readiness");
  const credentials = {email: "release-" + crypto.randomUUID() + "@example.com",
    password: crypto.randomUUID()};
  await request("/auth/register", "POST", credentials);
  if (!session) throw Error("Missing registration cookie");
  session = undefined;
  await request("/auth/login", "POST", credentials);
  if (!session) throw Error("Missing login cookie");
  const workspace = await request("/workspaces", "POST", {name: "Release acceptance"});
  const base = "/workspaces/" + workspace.id;
  const form = new FormData();
  const fs = require("node:fs");
  form.append("file", new Blob([fs.readFileSync("/tmp/atlas-smoke.pdf")],
     {type: "application/pdf"}), "Release field guide.pdf");
  const source = await request(base + "/sources/upload", "POST", form);
  const sourcePath = base + "/sources/" + source.id;
  let ready = false;
  for (let i = 0; i < 90; i++) {
    const info = await request(sourcePath);
    if (info.status === "failed" || info.indexing?.status === "failed") throw Error("Index failed");
    if (info.indexing?.status === "indexed") {ready = true; break;}
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  if (!ready) throw Error("Index timeout");
  const search = await request(base + "/search", "POST",
    {query: "What time does the coastal gate close?", source_ids: [source.id]});
  if (!search.items?.some(item => item.source_id === source.id)) throw Error("Search empty");
  const excerpts = await request(sourcePath + "/chunks");
  if (!excerpts.items?.some(item => item.text.includes("coastal gate"))) {
    throw Error("Excerpt missing");
  }
  if (process.argv[2] === "fixture") {
    const conversation = await request(base + "/conversations", "POST", {});
    const stream = await fetch(app + prefix + base + "/chat/stream", {
      method: "POST", signal: AbortSignal.timeout(60000),
      headers: {Origin: origin, Cookie: session, "X-Atlas-CSRF": "1",
        "Content-Type": "application/json"},
      body: JSON.stringify({conversation_id: conversation.id, request_id: crypto.randomUUID(),
        question: "When does the coastal gate close?", source_ids: [source.id]}),
    });
    if (!stream.ok || !stream.headers.get("content-type")?.includes("text/event-stream")) {
      throw Error("Chat stream unavailable");
    }
    const events = (await stream.text()).split("\n")
      .filter(line => line.startsWith("data: ")).map(line => JSON.parse(line.slice(6)));
    if (!events.some(event => event.type === "delta") || events.at(-1)?.type !== "done") {
      throw Error("Chat stream did not finish");
    }
    const history = await request(base + "/conversations/" + conversation.id);
    const citation = history.turns.at(-1)?.citations?.[0];
    if (!citation) throw Error("Saved citation missing");
    if (!excerpts.items.some(chunk => chunk.id === citation.chunk_id)) {
      throw Error("Saved citation failed to resolve");
    }
    console.log("Passed fixture-backed chat stream and saved citation");
  }
  const run = await request(base + "/research-runs", "POST", {
    request_id: crypto.randomUUID(), source_ids: [source.id],
    question: "When does the coastal gate close?"});
  const stopped = await request(base + "/research-runs/" + run.id + "/cancel", "POST", {});
  if (stopped.status !== "cancelled") throw Error("Research cancellation failed");
  console.log("Passed readiness, registration, sign-in, upload, real indexing, " +
    "search, excerpt and Research cancellation: " + origin);
})().catch(error => {console.error(error.message); process.exitCode = 1;});
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--fixture-chat", action="store_true")
    args = parser.parse_args()
    args.profile = []
    release = manifest(args.manifest)
    target = Compose(args, release)
    require(
        args.project.startswith(("atlas-release-", "atlas-m11-")),
        "Use a disposable Atlas release test project",
    )
    target.verify_running(release, "api", "web", "db", "embedding", "indexer")
    require(target.revision() == release["schema"], "Acceptance schema mismatch")
    target.call(
        "Could not generate synthetic PDF",
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        'import sys; sys.path.insert(0,"tests"); from pdf_fixture import pdf_bytes; '
        'open("/tmp/atlas-smoke.pdf","wb").write(pdf_bytes('
        '"The coastal gate closes at 18:00. A patrol checks the gate every evening."))',
    )
    data = target.call(
        "Could not read synthetic PDF",
        "exec",
        "-T",
        "api",
        "cat",
        "/tmp/atlas-smoke.pdf",
        capture=True,
    )
    target.call(
        "Could not stage synthetic PDF",
        "exec",
        "-T",
        "web",
        "sh",
        "-c",
        "cat > /tmp/atlas-smoke.pdf",
        input=data,
    )
    for origin in ("https://atlas-one.test", "https://atlas-two.test"):
        target.call(
            "Release proxy acceptance failed",
            "exec",
            "-T",
            "web",
            "node",
            "-e",
            BROWSER,
            origin,
            "fixture" if args.fixture_chat else "normal",
        )


if __name__ == "__main__":
    import sys

    from deploy import ReleaseError

    try:
        main()
    except ReleaseError as error:
        sys.exit(str(error))
