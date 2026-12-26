import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Loopback only. The API is on the same origin for the browser.
const proxy = { "/api": process.env.TENERIFE_API ?? "http://127.0.0.1:8010" };

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5180, strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: 5181, strictPort: true, proxy },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    env: { TZ: "Europe/Budapest" }, // on purpose not the Canaries
  },
});
