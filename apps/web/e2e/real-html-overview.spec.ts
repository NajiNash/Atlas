import { browserOrigin } from "./test-origin";
import { expect, test } from "@playwright/test";
import { mkdir, writeFile } from "node:fs/promises";

const sourceUrl = "https://www.rfc-editor.org/rfc/rfc9110.html";
const question = "Identify three genuinely useful or surprising insights from RFC 9110. For each, " +
  "explain what it means, why it matters in real applications, and cite the supporting " +
  "passage. Avoid merely listing definitions.";
const headers = { Origin: browserOrigin, "X-Atlas-CSRF": "1" };
const m12 = process.env.ATLAS_M12_RFC_E2E === "1";
const focusedQuestion =
  "Under what conditions does a server return 304 Not Modified when processing If-None-Match?";
const broadQuestion =
  "Identify three important insights from RFC 9110. Explain each insight, why it matters, and cite its source.";
const normalize = (text: string) => text.normalize("NFKC").replace(/\s+/g, " ").trim();
interface Reference { label: string; text: string; kind: string; url: string; chunk_id: string }
interface SavedTurn {
  status: string; answer: string; question: string; outcome: string; citations: Reference[];
}

test("real Qwen answers the exact RFC HTML question repeatedly through the research desk", async ({
  page, isMobile,
}) => {
  test.skip(!process.env.ATLAS_REAL_HTML_E2E && !m12,
    "Requires normal real-Qwen services and RFC network access");
  // One real ingestion (up to 300 s) and two individually bounded 150 s generations.
  test.setTimeout(660000);
  const workspaceName = "Isolated real RFC HTML verification";
  let workspace: string | null = null;
  const reports: SavedTurn[] = [];
  if (m12) {
    const preflight = await page.request.get("/api/atlas/test/research-stack", { maxRedirects: 0 });
    expect(preflight.status()).toBe(200);
    expect(await preflight.json()).toEqual({ stack_id: process.env.ATLAS_RESEARCH_E2E_STACK_ID });
  }
  try {
    await page.goto("/register");
    await page.getByLabel("Email address").fill(`real-html-${crypto.randomUUID()}@example.com`);
    await page.getByLabel("Password", { exact: true }).fill("an isolated real HTML evaluation passphrase");
    await page.getByRole("button", { name: "Create account" }).click();
    await page.getByLabel("Create a workspace").fill(workspaceName);
    await page.getByRole("button", { name: "Create workspace" }).click();
    const library = page.getByRole("region", { name: "Source library" });
    await expect(library.getByText("No sources in this workspace yet.")).toBeVisible();
    workspace = new URL(page.url()).searchParams.get("workspace");
    expect(workspace).toBeTruthy();
    const base = `/api/atlas/workspaces/${workspace}`;
    const config = await (await page.request.get(`${base}/chat/config`)).json();
    expect(config.provider).toBe("ollama");
    expect(config.available).toBe(true);
    const created = await page.request.post(`${base}/sources/url`, { headers, data: { url: sourceUrl } });
    expect(created.status()).toBe(202);
    const source = await created.json();
    await expect.poll(async () => (await (await page.request.get(
      `${base}/sources/${source.id}`,
    )).json()).indexing?.status, { timeout: 300000 }).toBe("indexed");
    const ready = await (await page.request.get(`${base}/sources/${source.id}`)).json();
    expect(ready.kind).toBe("url");
    // M08's live stack uses larger ingestion chunks for its synthetic PDF fixture.
    expect(ready.chunk_count).toBeGreaterThan(m12 ? 100 : 300);
    await library.getByRole("button", { name: "Refresh sources" }).click();
    await expect(library.getByText("Search index ready.")).toBeVisible();
    const desk = page.getByRole("region", { name: "Ask a better question." });
    await expect(desk.getByText(/Local · qwen/)).toBeVisible();
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const selectedQuestion = m12 ? [focusedQuestion, broadQuestion][attempt] : question;
      await desk.getByLabel("Your question", { exact: true }).fill(selectedQuestion);
      await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
      await expect(desk.getByRole("status").filter({ hasText: "Answer saved" })
        .or(desk.getByRole("alert"))).toBeVisible({ timeout: 180000 });
      await expect(desk.getByRole("alert")).toHaveCount(0);
      const inquiry = new URL(page.url()).searchParams.get("inquiry");
      const turns: SavedTurn[] = (await (await page.request.get(
        `${base}/conversations/${inquiry}`,
      )).json()).turns;
      expect(turns).toHaveLength(attempt + 1);
      const saved = turns.at(-1)!;
      reports.push(saved);
      expect(saved.status).toBe("complete");
      expect(saved.question).toBe(selectedQuestion);
      if (m12 && attempt === 0) {
        expect(saved.answer).toMatch(/weak comparison/i);
        expect(saved.answer).toMatch(/false/i);
        expect(saved.answer).toMatch(/GET.*HEAD|HEAD.*GET/i);
        expect(saved.answer).toMatch(/304/);
        expect(saved.citations.length).toBeGreaterThan(0);
      } else {
        expect(saved.outcome).toBe("overview");
        expect(new Set(saved.citations.map((item) => item.chunk_id)).size).toBe(3);
        const sections = saved.answer.split(/(?:^|\n\n)[123]\. /).filter(Boolean);
        expect(sections).toHaveLength(3);
        for (const section of sections) {
          expect(section.match(/\b[\w'-]+\b/g)!.length).toBeGreaterThanOrEqual(40);
          expect(section).toContain("Meaning:");
          expect(section).toContain("Practical implication:");
          const anchor = section.match(/Evidence: "(.+)" \[(S[0-9]+)\]/)!;
          expect(anchor).toBeTruthy();
          const reference = saved.citations.find((item) => item.label === anchor[2])!;
          expect(reference.kind).toBe("url");
          expect(reference.url).toBe(sourceUrl);
          expect(normalize(reference.text)).toContain(normalize(anchor[1]));
        }
      }
      await expect(desk.getByRole("alert")).toHaveCount(0);
      await expect(desk.getByText(/still in progress/)).toHaveCount(0);
      await page.reload();
      await expect(desk.locator(".research-turn")).toHaveCount(attempt + 1);
      await expect(desk.getByRole("button", { name: /Inspect S1,/ }).first()).toBeVisible();
      if (m12) {
        const last = desk.locator(".research-turn").last();
        const citation = last.getByRole("button", { name: /Inspect S1,/ }).first();
        await citation.focus();
        await citation.press("Enter");
        await expect(library.getByRole("button", { name: "Close excerpts" })).toBeVisible();
        await library.getByRole("button", { name: "Close excerpts" }).click();
        await expect(citation).toBeFocused();
      }
      await expect(desk.getByText(/still in progress/)).toHaveCount(0);
    }
    await desk.screenshot({ path: `test-results/m05-real-html-${isMobile ? "mobile" : "desktop"}.png` });
  } finally {
    await mkdir("test-results", { recursive: true });
    await writeFile(`test-results/m05-real-html-${isMobile ? "mobile" : "desktop"}.json`,
      JSON.stringify({ sourceUrl, question, reports }, null, 2));
    if (workspace) {
      const deleted = await page.request.delete(`/api/atlas/workspaces/${workspace}`, {
        headers, data: { confirmation: workspaceName },
      });
      expect(deleted.status()).toBe(204);
    }
  }
});
