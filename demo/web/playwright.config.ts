import { defineConfig } from "@playwright/test";

// PW_CHROMIUM: path to a Chromium already on this machine, if Playwright's own
// build isn't installed.
export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 4,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: "list",
  use: {
    baseURL: "http://localhost:4173",
    launchOptions: {
      executablePath: process.env.PW_CHROMIUM || undefined,
      // Use the graphics card; drawing 3D in software makes everything slow.
      args: process.platform === "win32" ? ["--enable-gpu", "--use-angle=d3d11", "--ignore-gpu-blocklist"] : [],
    },
  },
  webServer: {
    command: "npx vite preview --port 4173 --strictPort",
    url: "http://localhost:4173",
    reuseExistingServer: false,
  },
});
