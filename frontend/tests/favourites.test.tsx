import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { parsed, toggle } from "../src/favourites";
import { FavouritesPage } from "../src/FavouritesPage";
import { choose } from "../src/language";
import { AS_OF, snapshot } from "./fixtures";

const KEY = "tenerifetiempo.favourites.v1";
let asked = 0;

/** As if another tab had written it. */
const stored = (text: string | null) => {
  if (text === null) localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, text);
  window.dispatchEvent(new StorageEvent("storage", { key: KEY, newValue: text }));
};
beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse(AS_OF) });
  localStorage.clear();
  choose("hu");
  asked = 0;
  vi.stubGlobal("fetch", async () => {
    asked += 1;
    return { ok: true, status: 200, json: async () => snapshot() };
  });
});
afterEach(() => {
  act(() => stored(null));
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
const open = async () => {
  const page = render(<FavouritesPage />);
  await act(async () => vi.advanceTimersByTimeAsync(1));
  return page;
};

test.each([
  [null, []],
  ["", []],
  ["{", []],
  ['{"a":1}', []],
  ['["7","7","aemet-C430E"]', ["7", "aemet-C430E"]],
  ['["7",7,null,"../x","<b>","aemet-c430e"]', ["7"]],
])("stored %s", (text, ids) => expect(parsed(text)).toEqual(ids));

test("an empty list says what to do and asks for nothing", async () => {
  const { container } = await open();
  expect(container.textContent).toContain("Még nincs kedvenced");
  expect(asked).toBe(0);
});

test("the order of choosing, with the reasons of the other lists", async () => {
  const { container } = await open();
  await act(async () => {
    for (const id of ["60", "7", "57", "13"]) toggle(id);
  });
  const rows = [...container.querySelectorAll("li")].map((li) => li.textContent!);
  expect(rows).toHaveLength(4);
  expect(rows[0]).toContain("nincs hőmérője");
  expect(rows[1]).toContain("El Rincón");
  expect(rows[1]).toContain("15,66");
  expect(rows[2]).toContain("az órája nem igazolt");
  expect(rows[3]).toContain("ellentmondó mérések");
  expect(container.querySelectorAll(".value")).toHaveLength(1);
  await act(async () => toggle("7"));
  expect(parsed(localStorage.getItem(KEY))).toEqual(["60", "57", "13"]);
});

test("a station that is gone keeps its row, says so, and can be removed", async () => {
  act(() => stored('["7","aemet-GONE"]'));
  const { container, getByRole } = await open();
  expect(container.textContent).toContain("Ez az állomás már nincs a listában");
  await act(async () => getByRole("button", { name: "Eltávolítás: aemet-GONE" }).click());
  expect(container.querySelectorAll("li")).toHaveLength(1);
  expect(localStorage.getItem(KEY)).toBe('["7"]');
});

test("another tab's change is taken over, not overwritten", () => {
  act(() => stored('["7"]'));
  // Written, but its event has not arrived yet.
  localStorage.setItem(KEY, '["7","87"]');
  act(() => toggle("60"));
  expect(parsed(localStorage.getItem(KEY))).toEqual(["7", "87", "60"]);
});

test("forbidden storage: the list works and says that it will not last", async () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  const { container } = await open();
  await act(async () => toggle("7"));
  await act(async () => toggle("87"));
  expect(container.querySelectorAll("li")).toHaveLength(2);
  expect(container.textContent).toContain("nem engedi elmenteni a listát");
});
