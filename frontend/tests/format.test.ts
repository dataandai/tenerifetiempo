import { expect, test } from "vitest";
import { clockText, formats, unitText, windIndex } from "../src/format";
import { wordsOf } from "../src/language";

const hu = formats("hu");

test.each([
  ["15.66", "15,66"],
  ["15.60", "15,60"],
  ["0", "0"],
  ["-0.0", "-0,0"],
  ["1.50e1", "1,50e1"],
  ["12345678901234567890.10", "12345678901234567890,10"],
])("%s keeps every digit", (text, shown) => {
  for (const language of ["es", "de", "it", "hu"]) expect(formats(language).value(text)).toBe(shown);
  expect(formats("en").value(text)).toBe(text);
});

test("units and heights", () => {
  expect([unitText("ºC"), unitText("deg."), unitText("mm")]).toEqual(["°C", "°", "mm"]);
  expect([hu.altitude("1075.0"), hu.altitude("381.9"), hu.altitude("130.0")]).toEqual([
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
  expect(hu.time(Date.parse("2026-01-14T23:50:00Z"), now)).toBe("jan. 14. 23:50");
  expect(hu.time(now, now)).toBe("00:05");
});

test("a day is named in the language, its hours are the same everywhere", () => {
  const at = Date.parse("2026-07-14T23:30:00Z");
  const texts = ["es", "en", "de", "it", "hu"].map((l) => formats(l).time(at, at + 86_400_000));
  expect(texts).toEqual(["15 jul 00:30", "15 Jul 00:30", "15. Juli 00:30", "15 lug 00:30", "júl. 15. 00:30"]);
});

test("wind names", () =>
  expect([0, 326, 359, 90, 202].map((d) => wordsOf("hu").t.winds[windIndex(d)])).toEqual([
    "észak",
    "északnyugat",
    "észak",
    "kelet",
    "dél",
  ]));
