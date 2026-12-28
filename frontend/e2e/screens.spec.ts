/**
 * The seven pictures for the reviewer, in the order of the design package.
 * Invented numbers, a fixed Canary clock. SCREENS=<folder> npx playwright test screens
 */
import { type Page, test } from "@playwright/test";
import { AS_OF, history, latest, PLACES, snapshot, station, valley } from "../tests/fixtures";

const folder = process.env.SCREENS;
const EVENING = "2026-01-15T20:25:00Z";

test.skip(({ viewport }) => !folder || viewport?.width !== 390, "only on request, once");

async function open(page: Page, address: string, now = AS_OF) {
  await page.clock.install({ time: new Date(now) });
  const llanadas = station();
  llanadas.station = PLACES[0]!;
  const evening = station();
  evening.as_of = EVENING;
  evening.measurements = [
    latest({ value_text: "19.0", observed_at: "2026-01-15T20:20:00Z", state: "validated" }),
    latest({ stream_id: 2, measurement: "HUM", value_text: "54.4", unit: "%", observed_at: "2026-01-15T20:20:00Z" }),
  ];
  const answers: Record<string, unknown> = {
    "valleys/orotava": valley(),
    "map/snapshot": snapshot(),
    "stations/207/latest": llanadas,
    "stations/207/history?*": history(),
    "stations/7/latest": evening,
    "stations/7/history?*": { ...history(122), as_of: EVENING },
  };
  for (const [path, json] of Object.entries(answers))
    await page.route(`**/api/v1/${path}`, (r) => r.fulfill({ json }));
  await page.goto(address);
  await page.evaluate(() => document.fonts.ready);
}
const shot = async (page: Page, name: string) => {
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${folder}/${name}.jpg`, type: "jpeg", quality: 82 });
};

test("01 valley", async ({ page }) => {
  await open(page, "/");
  await page.getByText("Llanadas").waitFor();
  await shot(page, "01-valley");
});
test("02 station by day", async ({ page }) => {
  await open(page, "/#/allomas/207");
  await page.locator(".chart svg").waitFor();
  await shot(page, "02-pine");
});
test("03 station in the evening", async ({ page }) => {
  await open(page, "/#/allomas/7", EVENING);
  await page.locator(".chart svg").waitFor();
  await shot(page, "03-night");
});
test("04 map", async ({ page }) => {
  await open(page, "/#/terkep");
  await page.locator(".marker").first().waitFor();
  await shot(page, "04-map");
});
test("05 language", async ({ page }) => {
  await open(page, "/");
  await page.getByText("Llanadas").waitFor();
  const button = page.locator("button.lang");
  test.skip((await button.count()) === 0, "no language panel yet");
  await button.click();
  await shot(page, "05-language");
});
test("06 desktop, highest of today", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 960 });
  await page.addInitScript(() => localStorage.setItem("tenerifetiempo.locale.v1", "de"));
  await open(page, "/");
  await page.getByText("Llanadas").waitFor();
  await page.locator(".modes button").nth(2).click();
  await shot(page, "06-desktop");
});
test("07 stored answer without a network", async ({ page }) => {
  await open(page, "/");
  await page.getByText("Llanadas").waitFor();
  await page.unroute("**/api/v1/valleys/orotava");
  await page.route("**/api/v1/valleys/orotava", (r) => r.abort());
  await page.clock.fastForward("00:20:00");
  await page.getByRole("status").waitFor();
  await shot(page, "07-offline");
});
