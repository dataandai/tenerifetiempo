import { expect, test } from "vitest";
import { sceneOf } from "../src/scene";

const at = (text: string) => Date.parse(text);

test.each([
  // Winter, the Canary clock is UTC.
  ["2026-01-15T06:59:59Z", "night"],
  ["2026-01-15T07:00:00Z", "coast"],
  ["2026-01-15T19:59:59Z", "coast"],
  ["2026-01-15T20:00:00Z", "night"],
  ["2026-01-15T00:00:00Z", "night"],
  // Summer, an hour ahead.
  ["2026-07-15T05:59:59Z", "night"],
  ["2026-07-15T06:00:00Z", "coast"],
  ["2026-07-15T18:59:59Z", "coast"],
  ["2026-07-15T19:00:00Z", "night"],
])("%s is %s", (now, scene) => expect(sceneOf(at(now))).toBe(scene));

test("the height only counts by day, and only if it is known", () => {
  const noon = at("2026-01-15T12:00:00Z");
  expect(["799", "799.9", "800", "800.0", "2368.93", null].map((m) => sceneOf(noon, m))).toEqual([
    "coast",
    "coast",
    "pine",
    "pine",
    "pine",
    "coast",
  ]);
  expect(sceneOf(at("2026-01-15T22:00:00Z"), "2368.93")).toBe("night");
});

test("without a known time only the height decides", () => {
  expect([sceneOf(null), sceneOf(null, "214.0"), sceneOf(null, "1075.0")]).toEqual(["coast", "coast", "pine"]);
});
