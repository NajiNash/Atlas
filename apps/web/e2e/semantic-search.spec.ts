import { browserOrigin } from "./test-origin";
import { expect, test } from "@playwright/test";
import { pdfFixture } from "./pdf-fixture";

test("indexes a real PDF and finds a paraphrased passage with its page", async ({
  page,
  isMobile,
}) => {
  test.skip(!process.env.ATLAS_SEMANTIC_E2E, "Requires the pinned local CPU model");
  test.setTimeout(100000);
  await page.goto("/register");
  await page.getByLabel("Email address").fill(`semantic-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("a unique semantic atlas passphrase");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("Create a workspace").fill("Field research");
  await page.getByRole("button", { name: "Create workspace" }).click();
  const library = page.getByRole("region", { name: "Source library" });
  await expect(library.getByText("No sources in this workspace yet.")).toBeVisible();
  const workspace = new URL(page.url()).searchParams.get("workspace");
  expect(workspace).toBeTruthy();
  // Use the same authenticated proxy for setup. The M03 suite exercises the file input.
  const upload = await page.request.post(
    `/api/atlas/workspaces/${workspace}/sources/upload`,
    {
      headers: { Origin: browserOrigin, "X-Atlas-CSRF": "1" },
      multipart: {
        file: {
          name: "Survey notebook.pdf",
          mimeType: "application/pdf",
          buffer: pdfFixture(
            "The museum catalog describes glazed pottery and painted ceramic bowls.",
            "Mangrove roots slow storm surges and shield coastal homes from flooding.",
          ),
        },
      },
    },
  );
  expect(upload.status()).toBe(202);
  await library.getByRole("button", { name: "Refresh sources" }).click();
  await expect(library.getByText("Search index ready.")).toBeVisible({ timeout: 60000 });

  const search = page.getByRole("region", { name: "Search by meaning" });
  const input = search.getByRole("searchbox", { name: "Search workspace sources" });
  const results = search.getByRole("list", { name: "Ranked passages" });
  const first = results.getByRole("listitem").first();
  const question = "How do shoreline trees protect settlements from high water?";
  await input.fill(question);
  await input.press("Tab");
  await expect(search.getByRole("button", { name: "Find passages" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(first).toContainText("Mangrove roots");
  await expect(first).toContainText("PDF · Page 2");
  await expect(first).toContainText("Survey notebook.pdf");
  await expect(first.getByRole("button", { name: /Open excerpt/ })).toBeVisible();
  await expect(first).not.toContainText(/Similarity/);
  await first.getByRole("button", { name: /Open excerpt/ }).click();
  const preview = page.getByRole("region", { name: "Survey notebook.pdf", exact: true });
  await expect(preview).toContainText("EXCERPT 02 / PAGE 2");
  await expect(preview).toContainText("Mangrove roots");
  await preview.getByRole("button", { name: "Close excerpts" }).click();
  await expect(first.getByRole("button", { name: /Open excerpt/ })).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await search.screenshot({ path: `test-results/m04-search-${isMobile ? "mobile" : "desktop"}.png` });

  await page.reload();
  await input.fill(question);
  await input.press("Enter");
  await expect(first).toContainText("PDF · Page 2");
  await library.getByRole("button", { name: /Delete source Survey notebook/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Permanently delete source" }).click();
  await expect(library.getByText("No sources in this workspace yet.")).toBeVisible();
  await input.fill(question);
  await input.press("Enter");
  await expect(search.getByRole("status")).toContainText("No indexed passages");
  await expect(results).toHaveCount(0);
});
