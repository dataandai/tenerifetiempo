/** M4.5: a number stored earlier is not shown once the station is known to be unusable. */
import { cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Snapshot, Station, StationLatest, Valley } from "../src/api";
import { choose } from "../src/language";
import { MapPage } from "../src/MapPage";
import { StationPage } from "../src/StationPage";
import { ValleyPage } from "../src/ValleyPage";
import { AS_OF, snapshot, station, valley } from "./fixtures";

const NUMBER = /\d[,.]\d+\s*°|22[,.]6|15[,.]66/;

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse(AS_OF) });
  localStorage.clear();
  choose("hu");
  vi.stubGlobal("fetch", () => new Promise(() => undefined));
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const store = (url: string, data: unknown) =>
  localStorage.setItem("tenerife:1:" + url, JSON.stringify({ data, wall: Date.now() }));

const CHANGES: [string, Partial<Station>, string][] = [
  ["the clock is no longer proven", { clock_proven: false }, "az órája nem igazolt"],
  ["the catalogue lists no thermometer", { sensors: ["HUM"] }, "nincs hőmérője"],
];

test.each(CHANGES)("map: %s", (_, change, reason) => {
  const data: Snapshot = snapshot();
  // Two stations far from each other, so that both have a marker of their own.
  data.stations = data.stations.filter((s) => ["7", "12"].includes(s.station.station));
  const row = data.stations.find((s) => s.station.station === "7")!;
  row.latest = { ...row.latest!, value_text: "22.6" };
  store("/api/v1/map/snapshot", data);
  const before = render(<MapPage />);
  expect(before.container.textContent).toContain("22,6");
  expect(before.container.textContent).toContain("Most 2 mutat");
  before.unmount();

  row.station = { ...row.station, ...change };
  store("/api/v1/map/snapshot", data);
  const { container, getByRole } = render(<MapPage />);
  expect(container.textContent).not.toMatch(/22[,.]6/);
  expect(container.textContent).toContain("Most 1 mutat");
  const marker = getByRole("button", { name: /El Rincón/ });
  expect(marker.textContent).toContain("nincs friss érték");
  expect(reason).toBeTruthy();
});

test.each(CHANGES)("valley: %s", (_, change, reason) => {
  const data: Valley = valley();
  for (const row of data.stations) row.station = { ...row.station, ...change };
  store("/api/v1/valleys/orotava", data);
  const { container, getByRole } = render(<ValleyPage />);
  for (const mode of ["Most", "Mai min.", "Mai max."]) {
    getByRole("button", { name: mode }).click();
    expect(container.querySelectorAll(".value")).toHaveLength(0);
    expect(container.querySelector("ol")!.textContent).toContain(reason);
  }
});

test("station: neither a number nor a chart from an unproven clock", () => {
  const data: StationLatest = station();
  data.station = { ...data.station, clock_proven: false };
  store("/api/v1/stations/7/latest", data);
  const { container } = render(<StationPage id="7" back={{ href: "#/", label: "x" }} />);
  expect(container.querySelectorAll(".value")).toHaveLength(0);
  expect(container.textContent).not.toMatch(NUMBER);
  expect(container.textContent).toContain("órája nem igazolt");
});

test("station: a sensor the catalogue no longer lists is not shown", () => {
  const data: StationLatest = station();
  data.station = { ...data.station, sensors: ["HUM"] };
  store("/api/v1/stations/7/latest", data);
  const { container } = render(<StationPage id="7" back={{ href: "#/", label: "x" }} />);
  expect(container.querySelectorAll(".value")).toHaveLength(1);
  expect(container.textContent).toContain("54,4");
});
