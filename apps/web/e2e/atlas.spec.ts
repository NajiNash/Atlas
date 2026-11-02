import { mockSession } from "./session-fixture";
import { test, expect } from "@playwright/test";
test.beforeEach(async ({ page }) => { await mockSession(page); });

test("landing, scroll narrative, and workspace are usable", async ({
  page,
  isMobile,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "Knowledge.",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await expect(page.locator(".hero h1 > .serif")).toHaveCSS("opacity", "1");
  await page.screenshot({
    path: `test-results/landing-${isMobile ? "mobile" : "desktop"}.png`,
  });
  const story = page.locator("#approach");
  await story.scrollIntoViewIfNeeded();
  await page.evaluate(() => {
    const el = document.querySelector("#approach")!;
    scrollTo(
      0,
      el.getBoundingClientRect().top +
        scrollY +
        (el.clientHeight - innerHeight) * 0.6,
    );
  });
  await expect(page.locator(".story-panel-2")).toHaveCSS("opacity", "1");
  for (const index of [0, 1, 3]) {
    await expect(page.locator(`.story-panel-${index}`)).toHaveCSS(
      "opacity",
      "0",
    );
  }
  await page.screenshot({
    path: `test-results/story-${isMobile ? "mobile" : "desktop"}.png`,
  });
  await page.getByRole("link", { name: "Enter Atlas", exact: true }).click();
  await expect(
    page.getByRole("heading", {
      name: "Every discovery starts with a first source.",
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Add your first source/ }),
  ).toBeDisabled();
  if (isMobile) {
    await page
      .getByRole("button", { name: "Open workspace navigation" })
      .click();
    await expect(
      page.getByRole("link", { name: "Overview", exact: true }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(
      page.getByRole("button", { name: "Open workspace navigation" }),
    ).toBeFocused();
  }
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: `test-results/workspace-${isMobile ? "mobile" : "desktop"}.png`,
    fullPage: true,
  });
  expect(errors).toEqual([]);
});
test("reduced motion exposes the full story without a pinned animation", async ({
  page,
}) => {
  const hydrationErrors: string[] = [];
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      /hydration|hydrated/i.test(message.text())
    )
      hydrationErrors.push(message.text());
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  for (const title of [
    "Start with the source.",
    "Find what matters.",
    "Connect the dots.",
    "Follow the evidence.",
  ])
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await expect(page.locator(".story-sticky")).toHaveCSS("position", "relative");
  expect(hydrationErrors).toEqual([]);
});
test("workspace renders a confirmed readiness response", async ({ page }) => {
  await page.route("**/ready", (route) =>
    route.fulfill({
      json: { status: "ready", service: "atlas-api", database: "connected" },
    }),
  );
  await page.goto("/workspace");
  await expect(page.locator(".system-panel").getByRole("status")).toHaveText("All systems connected");
});

test("live workspace reaches FastAPI and PostgreSQL", async ({ page }) => {
  test.skip(
    !process.env.ATLAS_INTEGRATION,
    "Enable when the full local stack is running",
  );
  await page.goto("/workspace");
  await expect(page.locator(".system-panel").getByRole("status")).toHaveText("All systems connected");
});
