import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "../src/App";
import { choose, type Language, LANGUAGES, preferred, wordsOf } from "../src/language";
import { AS_OF, history, izana, snapshot, station, valley } from "./fixtures";

const ALL = Object.keys(LANGUAGES) as Language[];

test.each([
  ["de", ["hu-HU"], "de"],
  [null, ["de-AT", "en"], "de"],
  [null, ["en-GB"], "en"],
  [null, ["fr-FR", "pt", "it-CH", "en"], "it"],
  [null, ["fr-FR", "zh-Hant"], "es"],
  [null, [], "es"],
  ["xx", ["hu"], "hu"],
  ["", ["hu"], "hu"],
  ["toString", ["en-GB"], "en"],
])("stored %s, browser %s: %s", (stored, browser, found) =>
  expect(preferred(stored, browser)).toBe(found),
);

/** "networks.air.short" -> its text; a function is called with plain arguments. */
function leaves(value: unknown, path = ""): [string, string][] {
  if (typeof value === "function")
    return [1, 2, 60].map((n) => [`${path}(${n})`, String(value(...Array(value.length).fill(n)))]);
  if (value === null) return [[path, "null"]];
  if (typeof value === "object")
    return Object.entries(value).flatMap(([key, v]) => leaves(v, path ? `${path}.${key}` : key));
  return [[path, String(value)]];
}

test("every language has every text, none is empty or left in another language", () => {
  const spanish = new Map(leaves(wordsOf("es").t));
  for (const language of ALL) {
    const texts = leaves(wordsOf(language).t);
    expect(texts.map(([key]) => key).sort()).toEqual([...spanish.keys()].sort());
    expect(texts.filter(([, text]) => text.trim() === "" || /undefined|NaN|\[object/.test(text))).toEqual([]);
    if (language === "es") continue;
    // A sentence of several words is nowhere the Spanish one.
    const same = texts.filter(([key, text]) => text === spanish.get(key) && text.split(" ").length > 3);
    expect(same).toEqual([]);
  }
  expect(spanish.size).toBeGreaterThan(130);
});

const requests: string[] = [];
beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse(AS_OF) });
  localStorage.clear();
  requests.length = 0;
  vi.stubGlobal("scrollTo", () => undefined);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("fetch", async (url: string) => {
    requests.push(url);
    const json = url.includes("history") ? history() : url.includes("C430E") ? izana()
      : url.includes("stations") ? station() : url.includes("map") ? snapshot() : valley();
    return { ok: true, status: 200, json: async () => json };
  });
});
afterEach(() => {
  cleanup();
  location.hash = "";
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** What the reader and the screen reader get. */
const spoken = (root: Element) =>
  `${root.textContent} ${[...root.querySelectorAll("[aria-label], [aria-valuetext]")]
    .map((e) => `${e.getAttribute("aria-label")} ${e.getAttribute("aria-valuetext")}`)
    .join(" ")}`;

test.each(["#/volgy", "#/terkep", "#/allomas/7", "#/allomas/aemet-C430E", "#/kedvencek"])(
  "%s: another language is only another text",
  async (hash) => {
    location.hash = hash;
    choose("hu");
    const { container } = render(<App />);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    const before = requests.length;
    const page = container.querySelector("main")!;
    const digits = (text: string) => text.match(/\d+[.,]\d+/g)?.map((n) => n.replace(",", "."));
    const first = digits(page.textContent!);
    for (const language of ALL) {
      await act(async () => choose(language));
      // The same elements: nothing was taken down and built again.
      expect(container.querySelector("main")).toBe(page);
      expect(document.documentElement.lang).toBe(language);
      expect(document.title).toBe(wordsOf(language).t.title);
      expect(digits(page.textContent!)).toEqual(first);
      if (language !== "hu") expect(spoken(container)).not.toMatch(/állomás|mérés|nyers|Kanári|nincs/);
      if (language !== "de") expect(spoken(container)).not.toMatch(/Messung|Station(en)?\b(?!e)/);
      if (language !== "es") expect(spoken(container)).not.toMatch(/medici|estaci[oó]n/);
    }
    expect(requests).toHaveLength(before);
  },
);

test("forbidden storage: the choice still works until the page is closed", async () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  const { container } = render(<App />);
  await act(async () => choose("it"));
  expect(container.textContent).toContain("Valle di La Orotava");
  vi.restoreAllMocks();
});
