import type { Page } from "@playwright/test";

// M01 visual regressions isolate the shell from authentication/network state.
// Real registration, cookies, isolation and persistence are covered separately.
export async function mockSession(page: Page): Promise<void> {
  await page.route("**/api/atlas/auth/me", (route) =>
    route.fulfill({
      json: { id: "m01-regression-user", email: "regression@example.com" },
    }),
  );
  await page.route("**/api/atlas/workspaces", (route) =>
    route.fulfill({ json: [] }),
  );
}
