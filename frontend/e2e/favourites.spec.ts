import { expect, test } from "@playwright/test";
import { AS_OF, history, snapshot, station } from "../tests/fixtures";

test("a star on the station, a row among the favourites, also after a restart and offline", async ({ page }) => {
  await page.clock.install({ time: new Date(AS_OF) });
  await page.route("**/api/v1/map/snapshot", (r) => r.fulfill({ json: snapshot() }));
  await page.route("**/api/v1/stations/7/latest", (r) => r.fulfill({ json: station() }));
  await page.route("**/api/v1/stations/7/history?*", (r) => r.fulfill({ json: history() }));
  await page.goto("/#/kedvencek");
  await expect(page.getByText("Még nincs kedvenced")).toBeVisible();

  await page.goto("/#/allomas/7");
  const star = page.getByRole("button", { name: "Kedvenc", exact: true });
  await expect(star).toHaveAttribute("aria-pressed", "false");
  await star.press("Enter");
  await expect(star).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("link", { name: "Kedvencek" }).last().click();
  const row = page.getByRole("listitem");
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("El Rincón");
  await expect(row).toContainText("15,66");

  await page.unroute("**/api/v1/map/snapshot");
  await page.route("**/api/v1/map/snapshot", (r) => r.abort());
  await page.reload();
  await expect(page.getByRole("status")).toContainText("Nincs kapcsolat. Utolsó frissítés: 12:25");
  await expect(row).toContainText("15,66");

  // The way back leads here.
  await row.getByRole("link").click();
  await expect(page.locator(".back")).toHaveText("Kedvencek");
  await star.click();
  await page.locator(".back").click();
  await expect(page.getByText("Még nincs kedvenced")).toBeVisible();
});
