import { defineConfig } from "@playwright/test";

// PW_CHROMIUM: path to a full Chromium already on this machine, if Playwright's
// own build isn't installed. Its cut-down "headless shell" won't do: that one
// can't ask for the microphone.
// Its own port, so the tests can run while someone has the preview open.
const PORT = 4174;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 4,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    channel: process.env.PW_CHROMIUM ? undefined : "chromium",
    launchOptions: {
      executablePath: process.env.PW_CHROMIUM || undefined,
      args: [
        "--use-fake-device-for-media-stream", // a microphone that beeps
        // Use the graphics card; drawing 3D in software makes everything slow.
        ...(process.platform === "win32" ? ["--enable-gpu", "--use-angle=d3d11", "--ignore-gpu-blocklist"] : []),
      ],
    },
  },
  webServer: {
    command: `npx vite preview --port ${PORT} --strictPort --bypass-lock`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
  },
});
