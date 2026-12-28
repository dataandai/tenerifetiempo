import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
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
  for (const kind of [/coast.*webp$/, /pine.*webp$/, /night.*webp$/, /nunito-400.*woff2$/, /nunito-700.*woff2$/, /space-grotesk.*woff2$/])
    expect(stored.filter((path) => kind.test(path))).toHaveLength(1);
  // Nothing of the design package or of the tests is in the program.
  expect(stored.filter((path) => /screens|demo|labels|isla|fixture|\.ttf|triptych/i.test(path))).toEqual([]);

  await context.unroute("**/api/v1/valleys/orotava");
  await context.setOffline(true);
  await page.close();
  const again = await context.newPage();
  await again.clock.setSystemTime(new Date(Date.parse(AS_OF) + 40 * 60_000));
  await again.goto("/");
  await expect(again.getByRole("status")).toContainText("Nincs kapcsolat. Utolsó frissítés: 12:25");
  await expect(again.getByText("15,66")).toBeVisible();
  await expect(again.getByRole("listitem").filter({ hasText: "Llanadas" })).toContainText("régebbi mérés");
  expect(await again.evaluate(() => document.fonts.ready.then(() => document.fonts.check("16px Nunito")))).toBe(true);

  await again.clock.setSystemTime(new Date(Date.parse(AS_OF) + 4 * 3_600_000));
  await again.reload();
  await expect(again.locator(".valley")).toBeVisible();
  await expect(again.locator(".value")).toHaveCount(0);

  // The other languages, the pictures and the letters are on the device too.
  await again.locator("button.lang").click();
  await again.getByRole("button", { name: "Deutsch" }).click();
  await again.reload();
  await expect(again.getByRole("status")).toContainText("Keine Verbindung. Letzte Aktualisierung");
  const picture = again.locator(".art");
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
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

test("M4.5: after a restore every tab and the offline copy follow the new state", async ({ context }) => {
  await context.clock.install({ time: new Date(AS_OF) });
  const answer = (epoch: number, version: number, text: string, minute: number) => {
    const data = valley();
    data.stations = data.stations.slice(0, 1);
    Object.assign(data.stations[0]!.latest!, { value_text: text, projection_version: version });
    return { ...data, projection_epoch: epoch, as_of: `2026-01-15T12:${minute}:00Z` };
  };
  let now = answer(1, 102, "15.66", 25);
  await context.route("**/api/v1/valleys/orotava", (r) => r.fulfill({ json: now }));
  const first = await context.newPage();
  await first.goto("/");
  await expect(first.getByText("15,66")).toBeVisible();
  await first.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));

  // The same epoch with a lower version, though later: a mistake, not shown.
  now = answer(1, 101, "11.11", 26);
  const second = await context.newPage();
  await second.goto("/");
  await expect(second.getByText("15,66")).toBeVisible();
  await expect(second.getByText("11,11")).toHaveCount(0);

  // Restored. Only the second tab asks, the first one takes it over.
  now = answer(2, 3, "20.10", 27);
  await second.reload();
  await expect(second.getByText("20,10")).toBeVisible();
  await expect(first.getByText("20,10")).toBeVisible();
  // An old server answers late.
  now = answer(1, 103, "15.99", 28);
  await second.reload();
  await expect(second.getByText("20,10")).toBeVisible();

  await context.unroute("**/api/v1/valleys/orotava");
  await context.setOffline(true);
  await first.close();
  await second.close();
  const again = await context.newPage();
  await again.goto("/");
  await expect(again.getByRole("status")).toContainText("Nincs kapcsolat");
  await expect(again.getByRole("status")).toContainText("állomások állapota is akkori");
  await expect(again.getByText("20,10")).toBeVisible();
});

test("a new version replaces the old one whole, and opens without a network", async ({ context, page }) => {
  // A server of its own: the browser asks for the script of the worker by itself, past any route.
  let version = "";
  const types: Record<string, string> = { js: "text/javascript", css: "text/css", svg: "image/svg+xml" };
  const server = createServer((request, answer) => {
    const path = request.url!.split("?")[0]!;
    if (path.startsWith("/api/")) return answer.setHeader("content-type", "application/json").end(JSON.stringify(valley()));
    let body = readFileSync(`dist-e2e${path === "/" ? "/index.html" : path}`);
    if (path === "/sw.js" && version)
      body = Buffer.from(body.toString().replace(/"[0-9a-f]{16}"/, `"${version}"`));
    answer.setHeader("content-type", types[path.split(".").at(-1)!] ?? (path === "/" ? "text/html" : "application/octet-stream"));
    answer.setHeader("cache-control", "no-store").end(body);
  });
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  await page.goto(`http://127.0.0.1:${(server.address() as AddressInfo).port}/`);
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  const names = () => page.evaluate(async () => (await caches.keys()).filter((n) => n.startsWith("tenerife-app-")));
  expect(await names()).toHaveLength(1);
  version = "0123456789abcdef";
  await page.evaluate(async () => void (await (await navigator.serviceWorker.ready).update()));
  await expect.poll(names).toEqual([`tenerife-app-${version}`]);
  server.closeAllConnections();
  server.close();
  await context.setOffline(true);
  await page.reload();
  await expect(page.locator(".valley")).toBeVisible();
});
