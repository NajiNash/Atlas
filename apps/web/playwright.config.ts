import { defineConfig, devices } from "@playwright/test";
import { browserOrigin } from "./e2e/test-origin";

if (process.env.ATLAS_REAL_RESEARCH_E2E || process.env.ATLAS_M12_RFC_E2E) {
  const origin = URL.parse(process.env.ATLAS_E2E_BASE_URL ?? "");
  if (!origin || origin.protocol !== "http:" ||
      !["localhost", "127.0.0.1", "[::1]"].includes(origin.hostname) ||
      !origin.port || origin.port === "3000" ||
      origin.username || origin.password || origin.pathname !== "/" || origin.search || origin.hash) {
    throw new Error("Real Research Runs tests require ATLAS_E2E_BASE_URL on a disposable loopback port other than 3000.");
  }
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(
    process.env.ATLAS_RESEARCH_E2E_STACK_ID ?? "",
  )) {
    throw new Error("Real Research Runs tests require ATLAS_RESEARCH_E2E_STACK_ID from the disposable stack.");
  }
}

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  workers: process.env.ATLAS_CHAT_E2E ? 1 : process.env.ATLAS_INTEGRATION ? 3 : undefined,
  use: { baseURL: browserOrigin, trace: "retain-on-failure" },
  webServer: process.env.ATLAS_E2E_BASE_URL ? undefined : {
    command: process.env.CI
      ? "node .next/standalone/apps/web/server.js"
      : "npm run dev",
    env: { HOSTNAME: "127.0.0.1" },
    url: "http://localhost:3000",
    reuseExistingServer: !process.env.CI,
    timeout: 120000,
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    {
      name: "mobile",
      use: { ...devices["iPhone 13"], defaultBrowserType: "chromium" },
    },
  ],
});
