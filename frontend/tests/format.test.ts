import { expect, test } from "vitest";
import { altitudeText, clockText, timeText, unitText, valueText, windFrom } from "../src/format";

test.each([
  ["15.66", "15,66"],
  ["15.60", "15,60"],
  ["0", "0"],
  ["-0.0", "-0,0"],
  ["1.50e1", "1,50e1"],
  ["12345678901234567890.10", "12345678901234567890,10"],
])("%s keeps every digit", (text, shown) => expect(valueText(text)).toBe(shown));

test("units and heights", () => {
  expect([unitText("ºC"), unitText("deg."), unitText("mm")]).toEqual(["°C", "°", "mm"]);
  expect([altitudeText("1075.0"), altitudeText("381.9"), altitudeText("130.0")]).toEqual([
    "1075",
    "381,9",
    "130",
  ]);
});

test("times are Canary time in summer too, wherever the phone is", () => {
  expect(clockText(Date.parse("2026-01-15T12:20:00Z"))).toBe("12:20");
  expect(clockText(Date.parse("2026-07-15T12:20:00Z"))).toBe("13:20");
});

test("T17: the double hour in October says which one it is", () => {
  const texts = ["2026-10-24T23:50Z", "2026-10-25T00:20Z", "2026-10-25T01:20Z", "2026-10-25T02:00Z"];
  expect(texts.map((t) => clockText(Date.parse(t)))).toEqual([
    "00:50",
    "01:20 (UTC+1)",
    "01:20 (UTC+0)",
    "02:00",
  ]);
});

test("a time from another day says which day", () => {
  const now = Date.parse("2026-01-15T00:05:00Z");
  expect(timeText(Date.parse("2026-01-14T23:50:00Z"), now)).toBe("jan. 14. 23:50");
  expect(timeText(now, now)).toBe("00:05");
});

test("wind names", () =>
  expect([0, 326, 359, 90, 202].map(windFrom).map((t) => t.split(" ")[0])).toEqual([
    "észak",
    "északnyugat",
    "észak",
    "kelet",
    "dél",
  ]));
