import { browserOrigin } from "./test-origin";
import { expect, test } from "@playwright/test";
import { pdfFixture } from "./pdf-fixture";

test("streams a private inquiry, inspects citations, reloads and redacts deleted evidence", async ({
  page, isMobile,
}) => {
  test.skip(!process.env.ATLAS_CHAT_E2E, "Requires the explicit chat contract fixture stack");
  test.setTimeout(120000);
  await page.goto("/register");
  await page.getByLabel("Email address").fill(`chat-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("a unique research inquiry passphrase");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("Create a workspace").fill("Protocol research");
  await page.getByRole("button", { name: "Create workspace" }).click();
  const library = page.getByRole("region", { name: "Source library" });
  await expect(library.getByText("No sources in this workspace yet.")).toBeVisible();
  const workspace = new URL(page.url()).searchParams.get("workspace");
  expect(workspace).toBeTruthy();
  const uploaded = await page.request.post(`/api/atlas/workspaces/${workspace}/sources/upload`, {
    headers: { Origin: browserOrigin, "X-Atlas-CSRF": "1" },
    multipart: { file: {
      name: "Protocol field guide.pdf", mimeType: "application/pdf",
      buffer: pdfFixture(
        "ETag validators let clients reuse unchanged representations after a 304 Not Modified response.",
        "Safe methods do not request state changes. Idempotent methods have the same effect when repeated.",
      ),
    } },
  });
  expect(uploaded.status()).toBe(202);
  await library.getByRole("button", { name: "Refresh sources" }).click();
  await expect(library.getByText("Search index ready.")).toBeVisible({ timeout: 60000 });
  const desk = page.getByRole("region", { name: "Ask a better question." });
  await expect(desk.getByText("Test fixture · CI contract fixture")).toBeVisible();
  const field = desk.getByLabel("Your question", { exact: true });
  await field.fill("Explain how ETag validators avoid unnecessary downloads.");
  await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
  await expect(desk.getByRole("button", { name: "Stop generation" })).toBeVisible();
  await expect(desk.getByRole("status").filter({ hasText: "Answer saved" })).toBeVisible();
  await expect(desk.getByText("ETag validators", { exact: false }).last()).toBeVisible();
  const citation = desk.getByRole("button", { name: /Inspect S1, Protocol field guide/ }).first();
  await citation.click();
  await expect(library.getByRole("heading", { name: "Protocol field guide.pdf" }).last()).toBeFocused();
  await library.getByRole("button", { name: "Close excerpts" }).click();
  await expect(citation).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await desk.screenshot({ path: `test-results/m05-research-${isMobile ? "mobile" : "desktop"}.png` });
  await page.reload();
  await expect(citation).toBeVisible();
  await field.fill("Explain that more simply.");
  await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
  await expect(desk.getByRole("status").filter({ hasText: "Answer saved" })).toBeVisible();
  await expect(desk.locator(".research-turn")).toHaveCount(2);

  const submissions: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/chat/stream")) submissions.push(request.postData() || "");
  });
  await field.fill("Give a slow answer about validators.");
  await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
  await expect(desk.locator(".research-turn[aria-busy]")).toContainText("The source");
  await desk.getByRole("button", { name: "Stop generation" }).click();
  await expect(desk.getByRole("status").filter({ hasText: "Generation stopped" })).toBeVisible();
  await expect(desk.locator(".research-turn[aria-busy]")).toHaveCount(0);
  expect(submissions).toHaveLength(1);
  const inquiry = new URL(page.url()).searchParams.get("inquiry");
  await expect.poll(async () => {
    const history = await page.request.get(
      `/api/atlas/workspaces/${workspace}/conversations/${inquiry}`,
    );
    return (await history.json()).turns.at(-1)?.status;
  }).toBe("cancelled");
  await page.reload();
  await expect(desk.getByText(/did not finish/)).toBeVisible();

  await library.getByRole("button", { name: /Delete source Protocol field guide/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Permanently delete source" }).click();
  await expect(desk.getByText(/answer was removed/).first()).toBeVisible();
  await expect(desk.getByRole("button", { name: /Inspect S1/ })).toHaveCount(0);
  await desk.getByLabel("Inquiry title").fill("Cache investigation");
  await desk.getByRole("button", { name: "Rename inquiry" }).click();
  await expect(desk.getByRole("button", { name: "Cache investigation", exact: true })).toBeVisible();
  await desk.getByRole("button", { name: "Delete inquiry", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Permanently delete inquiry" }).click();
  await expect(desk.getByRole("button", { name: "Cache investigation", exact: true })).toHaveCount(0);
});


test("a rejected quotation ends the inquiry and recovers on retry without stale progress", async ({ page }) => {
  test.skip(!process.env.ATLAS_CHAT_E2E, "Requires the explicit chat contract fixture stack");
  test.setTimeout(100000);
  await page.goto("/register");
  await page.getByLabel("Email address").fill(`failed-chat-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("a unique failed inquiry passphrase");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("Create a workspace").fill("Quotation recovery");
  await page.getByRole("button", { name: "Create workspace" }).click();
  const library = page.getByRole("region", { name: "Source library" });
  await expect(library.getByText("No sources in this workspace yet.")).toBeVisible();
  const workspace = new URL(page.url()).searchParams.get("workspace");
  const upload = await page.request.post(`/api/atlas/workspaces/${workspace}/sources/upload`, {
    headers: { Origin: browserOrigin, "X-Atlas-CSRF": "1" },
    multipart: { file: { name: "Recovery notes.pdf", mimeType: "application/pdf",
      buffer: pdfFixture("ETag validators let clients reuse unchanged representations.") } },
  });
  expect(upload.status()).toBe(202);
  await library.getByRole("button", { name: "Refresh sources" }).click();
  await expect(library.getByText("Search index ready.")).toBeVisible({ timeout: 60000 });
  const desk = page.getByRole("region", { name: "Ask a better question." });
  const question = "Identify three useful insights: invalid quotation.";
  await desk.getByLabel("Your question", { exact: true }).fill(question);
  await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
  await expect(desk.getByRole("alert")).toContainText("could not validate the references");
  await expect(desk.getByText(/This answer did not finish/)).toBeVisible();
  await expect(desk.getByText(/still in progress/)).toHaveCount(0);
  await expect(desk.getByLabel("Your question", { exact: true })).toHaveValue(question);
  const inquiry = new URL(page.url()).searchParams.get("inquiry");
  const historyPath = `/api/atlas/workspaces/${workspace}/conversations/${inquiry}`;
  const failed = (await (await page.request.get(historyPath)).json()).turns.at(-1);
  expect(failed.status).toBe("failed");
  expect(failed.outcome).toBe("invalid_citations");
  expect(failed.answer).toBeNull();
  expect(failed.citations).toEqual([]);
  await page.reload();
  await expect(desk.getByText(/This answer did not finish/)).toBeVisible();
  await expect(desk.getByText(/still in progress/)).toHaveCount(0);
  await desk.getByLabel("Your question", { exact: true }).fill("Explain ETag validators.");
  await desk.getByRole("button", { name: "Ask Atlas", exact: true }).click();
  await expect(desk.getByRole("status").filter({ hasText: "Answer saved" })).toBeVisible();
  const turns = (await (await page.request.get(historyPath)).json()).turns;
  expect(turns.map((turn: { status: string }) => turn.status)).toEqual(["failed", "complete"]);
});
