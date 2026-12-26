import { defineConfig } from "@playwright/test";

// The browser of this Windows machine. Elsewhere: PW_CHANNEL=chromium after an install.
export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  use: {
    baseURL: "http://127.0.0.1:5181",
    channel: process.env.PW_CHANNEL ?? "msedge",
    locale: "hu-HU",
    timezoneId: "Europe/Budapest", // on purpose not the Canaries
    hasTouch: true,
    serviceWorkers: "block", // except in pwa.spec.ts
  },
  projects: [360, 390].map((width) => ({
    name: String(width),
    use: { viewport: { width, height: 844 } },
  })),
  webServer: { command: "npm run preview", url: "http://127.0.0.1:5181", reuseExistingServer: false },
});
