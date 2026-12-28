import { defineConfig } from "@playwright/test";

// Its own build and port: the preview on 5181 may be in use, and dist belongs to it.
const APP = "http://127.0.0.1:5182";

// The browser of this Windows machine. Elsewhere: PW_CHANNEL=chromium after an install.
export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  use: {
    baseURL: APP,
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
  webServer: {
    // The lock is against a second preview by mistake. This one shares nothing with the first.
    command: "npx vite preview --outDir dist-e2e --port 5182 --bypass-lock",
    url: APP,
    reuseExistingServer: false,
  },
});
