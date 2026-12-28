import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { AS_OF, snapshot, station } from "../tests/fixtures";

let requests: string[] = [];

test.beforeEach(async ({ page }) => {
  requests = [];
  page.on("request", (r) => requests.push(r.url()));
  await page.clock.install({ time: new Date(AS_OF) });
  await page.route("**/api/v1/map/snapshot", (r) => r.fulfill({ json: snapshot() }));
  await page.route("**/api/v1/stations/7/latest", (r) => r.fulfill({ json: station() }));
  await page.goto("/#/terkep");
  await expect(page.locator(".marker").first()).toBeVisible();
});

const card = (page: Page) => page.locator(".card");

async function check(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  const { wide, small, overlaps } = await page.evaluate(() => {
    const boxes = [...document.querySelectorAll(".marker")].map((e) => e.getBoundingClientRect());
    return {
      wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      // The closed language panel has no size. It is measured open, in language.spec.ts.
      small: [...document.querySelectorAll("a, button")]
        .filter((e) => !e.closest("dialog:not([open])"))
        .filter((e) => {
          const box = e.getBoundingClientRect();
          return box.height < 44 || box.width < 44;
        })
        .map((e) => e.outerHTML.slice(0, 80)),
      overlaps: boxes.filter((a, n) =>
        boxes.slice(0, n).some(
          (b) =>
            a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
            a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5,
        ),
      ).length,
    };
  });
  expect({ wide, small, overlaps }).toEqual({ wide: 0, small: [], overlaps: 0 });
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.screenshot({ path: `test-results/${test.info().project.name}-${name}.png`, fullPage: true });
}

test("every station is on the island map once, groups only count", async ({ page }) => {
  await check(page, "terkep");
  const { alone, together, texts } = await page.evaluate(() => {
    const groups = [...document.querySelectorAll(".marker.group")];
    return {
      alone: document.querySelectorAll(".marker:not(.group)").length,
      together: groups.reduce((sum, g) => sum + Number(g.textContent), 0),
      texts: groups.map((g) => g.textContent!),
    };
  });
  expect(alone + together).toBe(105);
  expect(texts.every((t) => /^[0-9]+$/.test(t))).toBe(true);
  await expect(card(page)).toContainText("105 állomás. Most 90 mutat hőmérsékletet.");
});

test("a group opens into its members", async ({ page }) => {
  const group = page.locator(".marker.group").first();
  const count = Number(await group.textContent());
  await group.click();
  await expect(card(page).getByRole("link")).toHaveCount(count);
  await check(page, "terkep-csoport");
});

test("T18: an empty place has no number, only the nearest instrument", async ({ page }) => {
  // Top left corner of the map: the sea.
  await page.locator(".map").click({ position: { x: 12, y: 12 } });
  await expect(card(page)).toContainText("Itt nincs műszer");
  await expect(card(page)).toContainText(/Legközelebbi állomás, légvonalban \d+(,\d)? km:/);
  await expect(card(page)).toContainText(/\d+ m · \d\d:\d\d|az órája nem igazolt/);
  await expect(page.locator(".tapped")).toHaveCount(1);
  await check(page, "terkep-ures");
});

test("instruments side by side stay two lines, each with its own number", async ({ page }) => {
  // The southern airport: AEMET and the airport's own report, some 15 metres apart.
  const data = snapshot();
  const both = ["aemet-C429I", "metar-GCTS"];
  data.stations = data.stations.filter((s) => both.includes(s.station.station));
  await page.unroute("**/api/v1/map/snapshot");
  await page.route("**/api/v1/map/snapshot", (r) => r.fulfill({ json: data }));
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  const group = page.locator(".marker.group");
  for (let n = 0; n < 3; n++) await group.click(); // as near as it gets
  await expect(group).toHaveText("2");
  const lines = card(page).getByRole("link");
  await expect(lines.filter({ hasText: "METAR" })).toHaveCount(1);
  await expect(lines.filter({ hasText: "Tenerife Sur" })).toHaveCount(1);
});

test("dragging moves the map and is not a tap", async ({ page }) => {
  await page.getByRole("button", { name: "Nagyítás", exact: true }).click();
  const land = page.locator(".land");
  const before = await land.getAttribute("transform");
  const box = (await page.locator(".map").boundingBox())!;
  await page.mouse.move(box.x + 100, box.y + 200);
  await page.mouse.down();
  await page.mouse.move(box.x + 160, box.y + 230, { steps: 5 });
  await page.mouse.up();
  const [x0, y0] = before!.match(/-?[\d.]+/g)!.map(Number);
  const [x1, y1] = (await land.getAttribute("transform"))!.match(/-?[\d.]+/g)!.map(Number);
  expect(x1! - x0!).toBeCloseTo(60, 0);
  expect(y1! - y0!).toBeCloseTo(30, 0);
  await expect(card(page)).not.toContainText("Itt nincs műszer");
});

test("T18: by keyboard to a station and back to the same place", async ({ page }) => {
  const map = page.locator(".map");
  await map.focus();
  for (let n = 0; n < 6; n++) await map.press("+");
  await map.press("ArrowUp");
  await map.press("Enter");
  await expect(card(page)).toContainText("Itt nincs műszer");
  const place = await page.locator(".land").getAttribute("transform");
  await page.evaluate(() => (location.hash = "#/allomas/7"));
  await expect(page.locator(".big")).toContainText("15,66");
  await page.locator("header").getByRole("link", { name: "Térkép" }).press("Enter");
  await expect(card(page)).toContainText("Itt nincs műszer");
  expect(await page.locator(".land").getAttribute("transform")).toBe(place);
});

test("T18: without permission the map still works", async ({ page }) => {
  await page.getByRole("button", { name: "Hol vagyok?" }).click();
  await expect(page.getByRole("status")).toContainText("A helyzeted nem érhető el");
  await expect(page.locator(".marker").first()).toBeVisible();
});

test("T18: my position is asked for only on request and stays here", async ({ page, context, baseURL }) => {
  await context.grantPermissions(["geolocation"]);
  await context.setGeolocation({ latitude: 28.3951, longitude: -16.5213 });
  await expect(page.locator(".tapped")).toHaveCount(0);
  const sent = requests.length;
  await page.getByRole("button", { name: "Hol vagyok?" }).click();
  await expect(card(page)).toContainText("Itt vagy. Ezen a ponton nincs műszer");
  await expect(card(page)).toContainText("El Rincón");
  await page.clock.fastForward(61_000);
  await expect.poll(() => requests.length).toBeGreaterThan(sent);
  expect(requests.filter((url) => !url.startsWith(`${baseURL}/`))).toEqual([]);
  expect(requests.filter((url) => /28[.,]39|16[.,]52/.test(url))).toEqual([]);
  const stored = await page.evaluate(() =>
    Object.entries({ ...localStorage }).filter(([, text]) => text.includes("28.3951")).length,
  );
  expect(stored).toBe(0);
});
