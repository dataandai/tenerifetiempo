import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { AS_OF, history, izana, station, valley } from "../tests/fixtures";

const outside: string[] = [];

test.beforeEach(async ({ page, baseURL }) => {
  outside.length = 0;
  page.on("request", (r) => {
    if (!r.url().startsWith(`${baseURL}/`)) outside.push(r.url());
  });
  await page.clock.install({ time: new Date(AS_OF) });
  await page.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: valley() }));
  await page.route("**/api/v1/stations/7/latest", (r) => r.fulfill({ json: station() }));
  await page.route("**/api/v1/stations/7/history?*", (r) => r.fulfill({ json: history() }));
});

async function check(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  const { scroll, client, cut, small } = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
    cut: [...document.querySelectorAll("body *")]
      .filter((e) => {
        const box = e.getBoundingClientRect();
        return box.width > 0 && (box.left < -0.5 || box.right > innerWidth + 0.5);
      })
      .map((e) => e.outerHTML.slice(0, 80)),
    // The closed language panel has no size. It is measured open, in language.spec.ts.
    small: [...document.querySelectorAll("a, button, input")]
      .filter((e) => !e.closest("dialog:not([open])"))
      .filter((e) => e.getBoundingClientRect().height < 44)
      .map((e) => e.outerHTML.slice(0, 80)),
  }));
  expect(scroll).toBe(client);
  expect(cut).toEqual([]);
  expect(small).toEqual([]);
  // Includes the 4.5:1 text contrast.
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(outside).toEqual([]);
  await page.screenshot({ path: `test-results/${test.info().project.name}-${name}.png`, fullPage: true });
}

/** Text of two siblings must not run into each other, and the drawing points at its row. */
async function rowsDoNotOverlap(page: Page) {
  const bad = await page.locator(".valley li a").evaluateAll((rows) =>
    rows
      .filter((row) => {
        const [left, right] = [...row.children].map((c) => c.getBoundingClientRect());
        const box = row.getBoundingClientRect();
        return left!.right > right!.left || left!.top < box.top || left!.bottom > box.bottom;
      })
      .map((row) => row.textContent),
  );
  expect(bad).toEqual([]);
  const apart = await page.locator(".valley").evaluate((valley) => {
    const ends = [...valley.querySelectorAll(".leader")].map((l) => Number(l.getAttribute("d")!.split(" ").at(-1)));
    const top = valley.querySelector("ol")!.getBoundingClientRect().top;
    return [...valley.querySelectorAll("li")].map((li, n) => {
      const box = li.getBoundingClientRect();
      return Math.abs((box.top + box.bottom) / 2 - top - ends[n]!);
    });
  });
  expect(Math.max(...apart)).toBeLessThan(1);
  // The axis is as long as the list, also after the list became shorter.
  const [axis, list] = await page.locator(".valley").evaluate((valley) =>
    [".scale", "li:last-child"].map((s) => valley.querySelector(s)!.getBoundingClientRect().bottom),
  );
  expect(Math.abs(axis! - list!)).toBeLessThan(1);
}

test("valley: values, reasons, times and all three modes", async ({ page }) => {
  await page.goto("/");
  const row = (name: string) => page.getByRole("listitem").filter({ hasText: name });
  await expect(row("Llanadas")).toContainText("15,66");
  await expect(row("Llanadas")).toContainText("1075 m · 12:20");
  await expect(row("Benijos")).toContainText("nincs friss mérés");
  await expect(row("Benijos")).toContainText("jan. 14. 23:50");
  await expect(row("Benijos").locator(".value")).toHaveCount(0);
  await expect(row("Palo Blanco")).toContainText("nincs mérés");
  // Whose it is stands in the row itself, only where it is not the Cabildo's.
  await expect(row("Valle Orotava")).toContainText("371 m · 11:00 · AEMET");
  await expect(row("Valle Orotava")).toContainText("régebbi mérés · nyers");
  await expect(row("Llanadas")).not.toContainText(/AEMET|Cabildo/);
  await expect(page.locator("header.title p")).toContainText("9 állomás");
  await expect(page.locator(".source").last()).toContainText("© AEMET");
  await expect(page.getByText("óránkénti mérések közül")).toHaveCount(0);
  await rowsDoNotOverlap(page);
  await check(page, "volgy-most");
  for (const [label, name] of [["Mai min.", "min"], ["Mai max.", "max"]] as const) {
    await page.getByRole("button", { name: label }).click();
    await rowsDoNotOverlap(page);
    await check(page, `volgy-${name}`);
  }
  await expect(row("Aguamansa")).toContainText("hiányos nap");
  await expect(page.getByText("AEMET-állomás: a szélsőérték az óránkénti")).toBeVisible();
});

test("valley: after midnight yesterday's date still fits in the row", async ({ page }) => {
  const data = valley();
  const late = data.stations.find((s) => s.station.station === "aemet-C458Z")!;
  late.latest!.observed_at = "2026-01-14T23:00:00Z";
  data.as_of = "2026-01-15T00:35:00Z";
  await page.clock.setFixedTime(new Date(data.as_of));
  await page.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: data }));
  await page.goto("/");
  const row = page.getByRole("listitem").filter({ hasText: "Valle Orotava" });
  await expect(row).toContainText("371 m · jan. 14. 23:00 · AEMET");
  await expect(row.locator(".value")).toContainText("15,2");
  await rowsDoNotOverlap(page);
});

test("a station of another network says whose it is and what it measures", async ({ page }) => {
  await page.route("**/api/v1/stations/aemet-C430E/latest", (r) => r.fulfill({ json: izana() }));
  await page.route("**/api/v1/stations/aemet-C430E/history?*", (r) => r.fulfill({ json: history() }));
  await page.goto("/#/allomas/aemet-C430E");
  await expect(page.getByRole("heading", { name: "Izaña" })).toBeVisible();
  await expect(page.locator("header.station p")).toHaveText("2368,93 m · AEMET-állomás (IZAÑA)");
  await expect(page.locator(".big")).toContainText("4,2");
  await expect(page.locator(".chart h2")).toHaveText("Mai mérések, óránként");
  const row = (label: string) => page.locator(".sensors > div").filter({ hasText: label });
  await expect(row("Az óra legkisebb hőmérséklete")).toContainText("3,0");
  await expect(row("Eső egy óra alatt")).toContainText("0,0");
  await expect(row("Páratartalom")).toContainText("nincs betöltött mérés");
  await expect(page.locator(".source").last()).toContainText("Forrás: © AEMET");
  await expect(page.locator(".source").last()).not.toContainText("Cabildo");
  await check(page, "allomas-aemet");
});

test("station: chart with a gap, read by keyboard", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: /El Rincón/ }).press("Enter");
  await expect(page.getByRole("heading", { name: "El Rincón" })).toBeVisible();
  await expect(page.locator(".big")).toContainText("15,66");
  await expect(page.locator("circle.dot")).toHaveCount(62);
  await expect(page.locator(".chart polyline, .chart path")).toHaveCount(0);
  await check(page, "allomas");
  const slider = page.getByRole("slider");
  await slider.press("Home");
  await expect(page.locator(".reading")).toHaveText("00:00 14 °C");
  for (let n = 0; n < 18; n++) await slider.press("ArrowRight");
  await expect(page.locator(".reading")).toHaveText("03:00 a műszer nem adott értéket");
  await expect(page.locator("circle.chosen")).toHaveCount(0);
  await expect(page.locator(".big")).toContainText("15,66");
});

test("T16: offline the numbers age and disappear", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("15,66")).toBeVisible();
  await page.unroute("**/api/v1/valleys/orotava");
  await page.route("**/api/v1/valleys/orotava", (r) => r.abort());
  await page.clock.fastForward("01:00:00");
  await expect(page.getByRole("status")).toContainText("Nincs kapcsolat. Utolsó frissítés: 12:25");
  await expect(page.getByText("régebbi mérés").first()).toBeVisible();
  await check(page, "volgy-offline");
  await page.clock.fastForward("02:30:00");
  await expect(page.getByText("15,66")).toHaveCount(0);
  await expect(page.locator(".value")).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("status")).toContainText("Nincs kapcsolat");
  await expect(page.locator(".value")).toHaveCount(0);
});

test("an unknown station and a dead service say so", async ({ page }) => {
  await page.route("**/api/v1/stations/999/latest", (r) =>
    r.fulfill({ status: 404, json: { detail: "unknown_station" } }),
  );
  await page.route("**/api/v1/stations/58/latest", (r) => r.fulfill({ status: 503, json: {} }));
  await page.goto("/#/allomas/999");
  await expect(page.getByRole("heading", { name: "Nincs ilyen állomás" })).toBeVisible();
  await page.goto("/#/allomas/58");
  await expect(page.getByRole("status")).toContainText("Nem érhető el a mérési szolgáltatás");
});

test("a late answer of the station left behind does not touch the one now open", async ({ page }) => {
  await page.route("**/api/v1/stations/7/latest", async (r) => {
    await new Promise((done) => setTimeout(done, 800));
    await r.fulfill({ json: station() }).catch(() => undefined); // given up by the page
  });
  await page.route("**/api/v1/stations/aemet-C430E/latest", (r) => r.fulfill({ json: izana() }));
  await page.route("**/api/v1/stations/aemet-C430E/history?*", (r) => r.fulfill({ json: history() }));
  await page.goto("/#/allomas/7");
  await expect(page.getByRole("status")).toHaveText("Betöltés…");
  await page.evaluate(() => (location.hash = "#/allomas/aemet-C430E"));
  await expect(page.getByRole("heading", { name: "Izaña" })).toBeVisible();
  await page.waitForTimeout(1200);
  await expect(page.getByRole("heading", { name: "Izaña" })).toBeVisible();
  await expect(page.locator(".big")).toContainText("4,2");
});

test("no picture, no answer: the reason is a sentence and an error, without a number", async ({ page }) => {
  await page.route("**/api/v1/valleys/orotava", (r) => r.abort());
  await page.goto("/");
  await expect(page.locator(".notice.error")).toContainText("Nincs korábbi mentett adat");
  await expect(page.locator(".value, .valley")).toHaveCount(0);
  await check(page, "volgy-hiba");
});
