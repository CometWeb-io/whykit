import { defineConfig, devices } from "@playwright/test";
import { PAYMENTS_PORT } from "./e2e/ports.ts";

// Serve the already assembled artifact, including the /demo/ subdirectory.
export default defineConfig({
  testDir: "e2e",
  testMatch: "demo.spec.ts",
  forbidOnly: true,
  use: { trace: "retain-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: `python3 -m http.server ${PAYMENTS_PORT} --bind 127.0.0.1 --directory ../../_site`,
    cwd: import.meta.dirname,
    url: `http://127.0.0.1:${PAYMENTS_PORT}/`,
    reuseExistingServer: false,
  },
});
