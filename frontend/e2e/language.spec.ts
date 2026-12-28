import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { AS_OF, history, snapshot, station, valley } from "../tests/fixtures";

let asked = 0;
test.beforeEach(async ({ page }) => {
  asked = 0;
  page.on("request", (r) => (asked += Number(r.url().includes("/api/"))));
  await page.clock.install({ time: new Date(AS_OF) });
  await page.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: valley() }));
  await page.route("**/api/v1/map/snapshot", (r) => r.fulfill({ json: snapshot() }));
  await page.route("**/api/v1/stations/7/latest", (r) => r.fulfill({ json: station() }));
  await page.route("**/api/v1/stations/7/history?*", (r) => r.fulfill({ json: history() }));
});
const opener = (page: Page) => page.locator("button.lang");
const pick = async (page: Page, name: string) => {
  await opener(page).click();
  await page.getByRole("dialog").getByRole("button", { name }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
};

test("the panel: focus goes in and comes back, closing changes nothing", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("15,66")).toBeVisible();
  const panel = page.getByRole("dialog");
  for (const close of ["Escape", "x", "backdrop"]) {
    await opener(page).press("Enter");
    await expect(panel).toBeVisible();
    await expect(panel.getByRole("button", { name: "Magyar" })).toBeFocused();
    await expect(panel.locator(".choice > :first-child")).toHaveText(["Español", "English", "Deutsch", "Italiano", "Magyar"]);
    if (close === "Escape") {
      const box = (await panel.boundingBox())!;
      expect(box.y + box.height).toBeCloseTo(844, 0);
      const small = await panel.locator("button").evaluateAll((all) => all.filter((b) => b.getBoundingClientRect().height < 44).length);
      expect(small).toBe(0);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      await page.keyboard.press("Escape");
    } else if (close === "x") await panel.getByRole("button", { name: "Bezárás" }).click();
    else await page.mouse.click(20, 20);
    await expect(panel).toHaveCount(0);
    await expect(opener(page)).toBeFocused();
    await expect(page.locator("html")).toHaveAttribute("lang", "hu");
  }
  // By keyboard alone, one up from Hungarian.
  await opener(page).press("Enter");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  await expect(page.locator("html")).toHaveAttribute("lang", "it");
  await expect(opener(page)).toBeFocused();
});

test("the choice is immediate, kept, and changes nothing but words", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Mai max." }).click();
  await page.evaluate(() => scrollTo(0, 150));
  const before = asked;
  // Not page.click: that scrolls to the header first.
  await opener(page).evaluate((button: HTMLElement) => button.click());
  await page.getByRole("button", { name: "Deutsch" }).click();
  await expect(page.getByRole("button", { name: "Max. heute" })).toHaveAttribute("aria-pressed", "true");
  await expect(page).toHaveTitle(/gemessenes Wetter/);
  expect(await page.evaluate(() => scrollY)).toBe(150);
  await pick(page, "English");
  await expect(page.getByText("0.0")).toBeVisible();
  await expect(page.getByText("16.1")).toBeVisible();
  expect(asked).toBe(before);
  await page.reload();
  await expect(page.getByRole("heading", { name: "La Orotava Valley" })).toBeVisible();
});

test("the map keeps its place and its choice, the station its moment", async ({ page }) => {
  await page.goto("/#/terkep");
  const map = page.locator(".map");
  await map.focus();
  for (let n = 0; n < 5; n++) await map.press("+");
  await map.press("Enter");
  const place = await page.locator(".land").getAttribute("transform");
  await pick(page, "Italiano");
  await expect(page.locator(".card")).toContainText("Qui non c’è nessuno strumento");
  expect(await page.locator(".land").getAttribute("transform")).toBe(place);

  await page.goto("/#/allomas/7");
  const slider = page.getByRole("slider");
  await slider.press("Home");
  const before = asked;
  await pick(page, "Español");
  await expect(page.locator(".reading")).toHaveText("00:00 14 °C");
  await expect(slider).toHaveValue("0");
  await expect(page).toHaveURL(/#\/allomas\/7$/);
  expect(asked).toBe(before);
});

test("a network error meets a change of language", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("15,66")).toBeVisible();
  await page.unroute("**/api/v1/valleys/orotava");
  await page.route("**/api/v1/valleys/orotava", async (r) => {
    await new Promise((done) => setTimeout(done, 300));
    await r.abort();
  });
  await page.clock.fastForward(61_000);
  await pick(page, "English");
  await expect(page.getByRole("status")).toContainText("No connection. Last update: 12:25");
  await expect(page.getByText("15.66")).toBeVisible();
});

for (const [locale, lang] of [["de-AT", "de"], ["en-GB", "en"], ["fr-FR", "es"]] as const)
  test.describe(`a browser in ${locale}`, () => {
    test.use({ locale });
    test(`opens in ${lang}`, async ({ page }) => {
      await page.goto("/");
      await expect(page.locator("html")).toHaveAttribute("lang", lang);
    });
  });

test("with storage forbidden the program still works and changes its language", async ({ page }) => {
  await page.addInitScript(() =>
    Object.defineProperty(window, "localStorage", {
      get() {
        throw new DOMException("denied", "SecurityError");
      },
    }),
  );
  await page.goto("/");
  await expect(page.getByText("15,66")).toBeVisible();
  await pick(page, "English");
  await expect(page.getByText("15.66")).toBeVisible();
});
