import { expect, test } from "@playwright/test";

test("revoked browser session redirects back to login", async ({ page, browser }) => {
  test.skip(!process.env.ATLAS_INTEGRATION, "Requires real authentication");
  await page.goto("/register");
  await page.getByLabel("Email address").fill(`expiry-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("a unique expiry test passphrase");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByLabel("Create a workspace")).toBeVisible();
  const revoker = await browser.newContext({
    baseURL: "http://localhost:3000", storageState: await page.context().storageState(),
  });
  try {
    expect((await revoker.request.post("/api/atlas/auth/logout", {
      headers: { Origin: "http://localhost:3000", "X-Atlas-CSRF": "1" }, data: {},
    })).status()).toBe(204);
  } finally { await revoker.close(); }
  await page.getByLabel("Create a workspace").fill("Expired attempt");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/login\?expired=1$/);
  await expect(page.getByRole("status")).toHaveText("Your session has expired. Log in again to continue.");
});

test("real accounts, sessions, workspace persistence and isolation", async ({
  page,
  browser,
  isMobile,
}) => {
  test.setTimeout(60000);
  test.skip(
    !process.env.ATLAS_INTEGRATION,
    "Requires the real FastAPI/PostgreSQL stack",
  );
  const email = `browser-${crypto.randomUUID()}@example.com`;
  const password = "a unique browser research passphrase";
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/workspace");
  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole("link", { name: "Create an account" }).click();
  await expect(
    page.getByRole("heading", { name: "Create an account", exact: true }),
  ).toBeVisible();
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.screenshot({
    path: `test-results/register-${isMobile ? "mobile" : "desktop"}.png`,
    fullPage: true,
  });
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText(email, { exact: true })).toBeVisible();
  await expect(page.getByText(/Create your first workspace/)).toBeVisible();
  const cookies = await page.context().cookies();
  expect(
    cookies.find((cookie) => cookie.name === "atlas_session")?.httpOnly,
  ).toBe(true);
  expect(await page.evaluate(() => document.cookie)).not.toContain(
    "atlas_session",
  );
  await page.getByLabel("Create a workspace").fill("A field of inquiry");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Workspace created." }),
  ).toBeVisible();
  const workspaceUrl = page.url();
  const workspaceId = new URL(workspaceUrl).searchParams.get("workspace");
  await page
    .getByLabel("Workspace name", { exact: true })
    .fill("Research journal");
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(page.getByText("Workspace renamed.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Workspace name", { exact: true })).toHaveValue(
    "Research journal",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: `test-results/m02-workspace-${isMobile ? "mobile" : "desktop"}.png`,
    fullPage: true,
  });
  // A different browser/account cannot retrieve or mutate the private workspace.
  const outsider = await browser.newContext({
    baseURL: "http://localhost:3000",
  });
  try {
    const anonymous = await outsider.request.get(
      `/api/atlas/workspaces/${workspaceId}`,
    );
    expect(anonymous.status()).toBe(401);
    const signup = await outsider.request.post("/api/atlas/auth/register", {
      headers: { Origin: "http://localhost:3000", "X-Atlas-CSRF": "1" },
      data: { email: `outsider-${crypto.randomUUID()}@example.com`, password },
    });
    expect(signup.status()).toBe(201);
    expect(
      (
        await outsider.request.get(`/api/atlas/workspaces/${workspaceId}`)
      ).status(),
    ).toBe(404);
    expect(
      (
        await outsider.request.patch(`/api/atlas/workspaces/${workspaceId}`, {
          headers: { Origin: "http://localhost:3000", "X-Atlas-CSRF": "1" },
          data: { name: "Stolen" },
        })
      ).status(),
    ).toBe(404);
    const otherPage = await outsider.newPage();
    await otherPage.goto(workspaceUrl);
    await expect(otherPage.getByRole("alert").filter({ hasText: "unavailable to this account" })).toContainText(
      "unavailable to this account",
    );
    await expect(
      otherPage.getByLabel("Workspace name", { exact: true }),
    ).toHaveCount(0);
  } finally {
    await outsider.close();
  }
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  await expect(page.getByLabel("Workspace name", { exact: true })).toHaveValue(
    "Research journal",
  );
  await page
    .getByRole("button", { name: "Delete workspace", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Permanently delete" }),
  ).toBeDisabled();
  await dialog
    .getByLabel("Type the workspace name to confirm")
    .fill("Research journal");
  await page.screenshot({
    path: `test-results/m02-delete-${isMobile ? "mobile" : "desktop"}.png`,
  });
  await dialog.getByRole("button", { name: "Permanently delete" }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page.getByText(/Create your first workspace/)).toBeVisible();
  expect(errors).toEqual([]);
});
