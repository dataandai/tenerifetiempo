import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// Loopback only. The API is on the same origin for the browser.
const proxy = { "/api": process.env.TENERIFE_API ?? "http://127.0.0.1:8010" };

/** Writes dist/sw.js with the list of the built files. Another content is another version. */
const serviceWorker = (): Plugin => ({
  name: "service-worker",
  apply: "build",
  writeBundle({ dir }) {
    const names = readdirSync(dir!, { recursive: true, withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name !== "sw.js" && !entry.name.endsWith(".woff"))
      .map((entry) => `${entry.parentPath}/${entry.name}`.replaceAll("\\", "/"))
      .sort();
    const code = readFileSync("src/sw.js", "utf-8");
    const version = createHash("sha256").update(code);
    for (const name of names) version.update(name.slice(dir!.length)).update(readFileSync(name));
    const files = names.map((name) => name.slice(dir!.length).replace(/^\/index\.html$/, "/"));
    writeFileSync(
      `${dir}/sw.js`,
      code
        .replace("self.__FILES__", JSON.stringify(files))
        .replace("self.__VERSION__", JSON.stringify(version.digest("hex").slice(0, 16))),
    );
  },
});

export default defineConfig({
  plugins: [react(), serviceWorker()],
  server: { host: "127.0.0.1", port: 5180, strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: 5181, strictPort: true, proxy },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    env: { TZ: "Europe/Budapest" }, // on purpose not the Canaries
  },
});
