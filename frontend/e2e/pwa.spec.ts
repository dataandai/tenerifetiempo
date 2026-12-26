import { expect, test } from "@playwright/test";
import { AS_OF, valley } from "../tests/fixtures";

test.use({ serviceWorkers: "allow" });

test("T16: opened without a network, the program starts and the numbers are old", async ({
  page,
  context,
}) => {
  await context.clock.install({ time: new Date(AS_OF) });
  await context.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: valley() }));
  await page.goto("/");
  await expect(page.getByText("15,66")).toBeVisible();
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller)
      await new Promise((done) => navigator.serviceWorker.addEventListener("controllerchange", done));
  });
  // Now the service worker sees the question for measurements too.
  await page.reload();
  await expect(page.getByText("15,66")).toBeVisible();
  // Only the program is stored, no answer of the API.
  const stored = await page.evaluate(async () => {
    const urls: string[] = [];
    for (const name of await caches.keys())
      for (const request of await (await caches.open(name)).keys()) urls.push(new URL(request.url).pathname);
    return urls;
  });
  expect(stored).toContain("/");
  expect(stored.filter((path) => path.startsWith("/api") || path.endsWith(".woff"))).toEqual([]);

  await context.unroute("**/api/v1/valleys/orotava");
  await context.setOffline(true);
  await page.close();
  const again = await context.newPage();
  await again.clock.setSystemTime(new Date(Date.parse(AS_OF) + 40 * 60_000));
  await again.goto("/");
  await expect(again.getByRole("status")).toContainText("Nincs kapcsolat. Utolsó frissítés: 12:25");
  await expect(again.getByText("15,66")).toBeVisible();
  await expect(again.getByRole("listitem").filter({ hasText: "Llanadas" })).toContainText("régebbi mérés");
  expect(await again.evaluate(() => document.fonts.ready.then(() => document.fonts.check("16px Barlow")))).toBe(true);

  await again.clock.setSystemTime(new Date(Date.parse(AS_OF) + 4 * 3_600_000));
  await again.reload();
  await expect(again.locator(".valley")).toBeVisible();
  await expect(again.locator(".value")).toHaveCount(0);
});

test("the program can be installed", async ({ page }) => {
  await page.goto("/");
  const session = await page.context().newCDPSession(page);
  const { errors } = await session.send("Page.getAppManifest");
  expect(errors).toEqual([]);
  const { installabilityErrors } = await session.send("Page.getInstallabilityErrors");
  // The tests use a private window.
  expect(installabilityErrors.map((e) => e.errorId).filter((id) => id !== "in-incognito")).toEqual([]);
});
