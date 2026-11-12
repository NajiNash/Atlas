import { defineConfig, devices } from "@playwright/test";
import { browserOrigin } from "./e2e/test-origin";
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
