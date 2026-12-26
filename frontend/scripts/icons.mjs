/** public/icon.svg -> the PNG sizes phones ask for. node scripts/icons.mjs */
import { readFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const folder = new URL("../public/", import.meta.url);
const svg = readFileSync(new URL("icon.svg", folder), "utf-8");
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? "msedge" });
for (const size of [180, 192, 512]) {
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  await page.setContent(`<style>body{margin:0}svg{display:block}</style>${svg}`);
  const { pathname } = new URL(`icon-${size}.png`, folder);
  await page.screenshot({ path: decodeURIComponent(pathname).replace(/^\/([A-Za-z]:)/, "$1") });
}
await browser.close();
