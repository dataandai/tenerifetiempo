/** Every view at every width of the plan, with large letters, long names and no picture. */
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { AS_OF, history, snapshot, station, valley } from "../tests/fixtures";

test.skip(({ viewport }) => viewport?.width !== 390, "sets its own sizes, once is enough");

const VIEWS = { "#/volgy": ".valley li", "#/terkep": ".marker", "#/allomas/7": ".plot", "#/kedvencek": ".lines li" };

async function open(page: Page, hash: string, ready: string, language = "hu") {
  await page.addInitScript((l) => {
    localStorage.setItem("tenerifetiempo.locale.v1", l);
    localStorage.setItem("tenerifetiempo.favourites.v1", '["7","13","60","aemet-C430E","aemet-GONE"]');
  }, language);
  const data = valley();
  data.stations[1]!.station.name = "Las Cañadas del Teide-Montaña de las Vegas Superior";
  data.stations[6]!.latest!.value_text = "-10.254";
  await page.clock.install({ time: new Date(AS_OF) });
  await page.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: data }));
  await page.route("**/api/v1/map/snapshot", (r) => r.fulfill({ json: snapshot() }));
  await page.route("**/api/v1/stations/7/latest", (r) => r.fulfill({ json: station() }));
  await page.route("**/api/v1/stations/7/history?*", (r) => r.fulfill({ json: history() }));
  await page.goto(`/${hash}`);
  await page.locator(ready).first().waitFor();
  await page.evaluate(() => document.fonts.ready);
}

/** Nothing sticks out sideways, no text is cut, nothing hides behind the bar at the end. */
async function sound(page: Page) {
  const found = await page.evaluate(() => {
    const out = [...document.querySelectorAll("body *")].filter((e) => {
      const box = e.getBoundingClientRect();
      return box.width > 0 && !e.closest(".map") && (box.left < -0.5 || box.right > innerWidth + 0.5);
    });
    const cut = [...document.querySelectorAll(".line, .big, .tabs a, .modes button, .top, h1, .source")].filter(
      // The letters of a heading are higher than its lines, on purpose.
      (e) => e.scrollWidth > e.clientWidth + 1 || (e.tagName !== "H1" && e.scrollHeight > e.clientHeight + 2),
    );
    scrollTo(0, document.documentElement.scrollHeight);
    const last = document.querySelector(".content")!.getBoundingClientRect().bottom;
    const bar = document.querySelector(".tabs")!.getBoundingClientRect().top;
    scrollTo(0, 0);
    return {
      wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      out: out.map((e) => e.outerHTML.slice(0, 80)),
      cut: cut.map((e) => e.outerHTML.slice(0, 80)),
      hidden: last > bar + 0.5,
    };
  });
  expect(found).toEqual({ wide: 0, out: [], cut: [], hidden: false });
}

for (const [hash, ready] of Object.entries(VIEWS)) {
  for (const width of [320, 360, 390, 768, 1280])
    test(`${hash} at ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width > 700 ? 960 : 844 });
      await open(page, hash, ready);
      await sound(page);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      const name = hash.replace(/\W+/g, "-");
      await page.screenshot({ path: `test-results/layout${name}-${width}.png`, fullPage: true });
    });

  test(`${hash} with letters twice as large, and turned`, async ({ page }) => {
    await open(page, hash, ready);
    await page.addStyleTag({ content: ":root:root { font-size: 200% }" });
    await sound(page);
    await page.screenshot({ path: `test-results/layout${hash.replace(/\W+/g, "-")}-200.png`, fullPage: true });
    await page.setViewportSize({ width: 844, height: 390 });
    await sound(page);
  });

  test(`${hash} by keyboard: the focus is seen, never behind the bar`, async ({ page }) => {
    await open(page, hash, ready);
    for (let n = 0; n < 25; n++) {
      await page.keyboard.press("Tab");
      const seen = await page.evaluate(() => {
        const e = document.activeElement!;
        if (e === document.body || e.closest(".tabs") || e.closest(".map")) return true;
        const box = e.getBoundingClientRect();
        const bar = document.querySelector(".tabs")!.getBoundingClientRect().top;
        return box.bottom <= bar + 0.5 && getComputedStyle(e).outlineStyle !== "none";
      });
      expect(seen).toBe(true);
    }
  });
}

for (const language of ["es", "en", "de", "it"])
  for (const [hash, ready] of Object.entries(VIEWS))
    test(`${hash} in ${language}, narrow, with large letters, and wide`, async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 844 });
      await open(page, hash, ready, language);
      await sound(page);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      await page.setViewportSize({ width: 390, height: 844 });
      const name = hash.replace(/\W+/g, "-");
      await page.screenshot({ path: `test-results/language${name}-${language}.png`, fullPage: true });
      await page.setViewportSize({ width: 1280, height: 960 });
      await sound(page);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.addStyleTag({ content: ":root:root { font-size: 200% }" });
      await sound(page);
    });

test("without its picture the page keeps its place and its numbers", async ({ page }) => {
  await page.route("**/*.webp", (r) => r.abort());
  await open(page, "#/volgy", ".valley li");
  const box = (await page.locator(".art").boundingBox())!;
  expect(Math.round(box.width / 2.55)).toBe(Math.round(box.height));
  await expect(page.getByText("15,66")).toBeVisible();
});
