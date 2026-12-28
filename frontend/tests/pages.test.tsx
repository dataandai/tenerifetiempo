import { expect, test } from "vitest";
import { items, ticks } from "../src/Chart";
import { cell } from "../src/ValleyPage";
import { AS_OF, history, valley } from "./fixtures";

const T = Date.parse(AS_OF);

test("the valley shows its own value or the reason, never another one", () => {
  const shown = valley().stations.map((s) => {
    const { value, notes, reason } = cell("now", s.latest, s.today, T);
    return [value?.text ?? null, reason || notes.map((note) => note.text).join()];
  });
  expect(shown).toEqual([
    ["15.66", "nyers"],
    ["15.8", "régebbi mérés,nyers"],
    [null, "nincs friss mérés"],
    [null, "ellentmondó mérések"],
    [null, "nincs mérés"],
    ["0", "nyers"],
    ["-10.25", "ellenőrzött"],
    ["15.2", "régebbi mérés,nyers"],
    ["22.6", "nyers"],
  ]);
});

test("the extremes keep their own time and an incomplete day says so", () => {
  const { latest, today } = valley().stations[1]!;
  expect(cell("lowest", latest, today, T)).toEqual({
    value: { text: "7.9", unit: "ºC" },
    at: "2026-01-15T06:20:00Z",
    notes: [{ text: "nyers" }, { text: "hiányos nap" }],
    reason: "",
    incomplete: true,
  });
});

test("T17: after midnight yesterday's extreme is not today's", () => {
  const { latest, today } = valley().stations[0]!;
  const midnight = Date.parse(today!.end);
  expect(cell("highest", latest, today, midnight - 1).value?.text).toBe("16.1");
  expect(cell("highest", latest, today, midnight)).toMatchObject({
    value: null,
    reason: "nincs mai mérés",
  });
});

test("T17: gaps and conflicts keep their place in time", () => {
  const all = items(history());
  expect(all).toHaveLength(75);
  expect(all.every((item, n) => n === 0 || item.at - all[n - 1]!.at === 600_000)).toBe(true);
  expect(all.filter((item) => item.point === null)).toHaveLength(13);
  expect(all[30]).toMatchObject({ point: null, why: "ellentmondó mérések" });
});

test.each([
  [14.3, 23.9],
  [0, 0],
  [-10.25, 23.8],
  [15.6, 15.7],
  [0, 1100],
])("the axis covers %s to %s", (low, high) => {
  const found = ticks(low, high);
  expect(found[0]).toBeLessThanOrEqual(low);
  expect(found.at(-1)).toBeGreaterThanOrEqual(high);
  expect(found.length).toBeGreaterThan(1);
  expect(found.length).toBeLessThan(8);
});
