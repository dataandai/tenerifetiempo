/** M4.5: which answer is newer, after a restore, in several tabs and offline. */
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { isStep, useLive } from "../src/live";
import { AS_OF } from "./fixtures";

const T = Date.parse(AS_OF);
const MIN = 60_000;
const A = 1_700_000_000_000;
const B = 1_760_000_000_000;

interface Body {
  as_of: string;
  projection_epoch: number;
  measurements: { stream_id: number; projection_version: number }[];
}
const body = (minute: number, epoch: number, versions: Record<number, number>): Body => ({
  as_of: `2026-01-15T12:${minute}:00Z`,
  projection_epoch: epoch,
  measurements: Object.entries(versions).map(([id, version]) => ({
    stream_id: Number(id),
    projection_version: version,
  })),
});

test.each([
  ["later, one version lower", body(32, A, { 1: 101 }), body(31, A, { 1: 102 }), false],
  ["later, the same version", body(32, A, { 1: 102 }), body(31, A, { 1: 102 }), true],
  ["later, higher", body(32, A, { 1: 103 }), body(31, A, { 1: 102 }), true],
  ["restored: lower versions of a later epoch", body(32, B, { 1: 3 }), body(31, A, { 1: 102 }), true],
  ["restored, and the server's clock is behind", body(20, B, { 1: 3 }), body(31, A, { 1: 102 }), true],
  ["a late answer from before the restore", body(33, A, { 1: 103 }), body(32, B, { 1: 3 }), false],
  ["one stream forward, another one back", body(32, A, { 1: 9, 2: 19 }), body(31, A, { 1: 8, 2: 20 }), false],
  ["both forward", body(32, A, { 1: 9, 2: 20 }), body(31, A, { 1: 8, 2: 20 }), true],
  ["a stream is replaced", body(32, A, { 3: 1 }), body(31, A, { 1: 102 }), true],
  ["earlier, higher version", body(30, A, { 1: 103 }), body(31, A, { 1: 102 }), true],
  ["earlier, the same version", body(30, A, { 1: 102 }), body(31, A, { 1: 102 }), false],
])("%s", (_, next, held, step) => {
  expect(isStep(next, held)).toBe(step);
});

test("an answer stored before epochs existed gives way to one with an epoch", () => {
  const { projection_epoch: _, ...old } = body(31, 0, { 1: 102 });
  expect(isStep(body(32, A, { 1: 3 }), old as Body)).toBe(true);
  expect(isStep(old as Body, body(32, A, { 1: 3 }))).toBe(false);
});

// --- With storage ---------------------------------------------------------------

let waiting: ((body: Body) => void)[] = [];
const settle = (n: number, answer: Body) => act(async () => waiting[n]!(answer));
const stored = (url = "/x") => JSON.parse(localStorage.getItem("tenerife:1:" + url) ?? "null")?.data;
const version = (data: Body | null) => data?.measurements[0]?.projection_version;

beforeEach(() => {
  vi.useFakeTimers({ now: T });
  localStorage.clear();
  waiting = [];
  vi.stubGlobal("fetch", (_: string, { signal }: { signal: AbortSignal }) =>
    new Promise((resolve, reject) => {
      signal.addEventListener("abort", () => reject(new Error("aborted")));
      waiting.push((answer) => resolve({ ok: true, status: 200, json: async () => answer }));
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a slow tab does not overwrite what a newer one stored", async () => {
  const one = renderHook(() => useLive<Body>("/x"));
  const two = renderHook(() => useLive<Body>("/x"));
  await settle(1, body(32, B, { 1: 3 }));
  await settle(0, body(31, A, { 1: 102 }));
  expect(stored()).toMatchObject({ projection_epoch: B });
  one.unmount();
  two.unmount();
  // Reopened, without any answer: the restored state, not the one before it.
  const again = renderHook(() => useLive<Body>("/x"));
  expect(version(again.result.current.data)).toBe(3);
});

test("a tab takes over what another one stored, but nothing older", async () => {
  const { result } = renderHook(() => useLive<Body>("/x"));
  await settle(0, body(31, A, { 1: 102 }));
  const other = async (data: Body) => {
    const text = JSON.stringify({ data, wall: Date.now() });
    localStorage.setItem("tenerife:1:/x", text);
    await act(async () =>
      window.dispatchEvent(new StorageEvent("storage", { key: "tenerife:1:/x", newValue: text })),
    );
  };
  await other(body(30, A, { 1: 101 }));
  expect(version(result.current.data)).toBe(102);
  await other(body(32, B, { 1: 3 }));
  expect(version(result.current.data)).toBe(3);
});

test("after a restore no page keeps an answer from before it", async () => {
  localStorage.setItem("tenerife:1:/other", JSON.stringify({ data: body(31, A, { 9: 5 }), wall: T }));
  localStorage.setItem("somebody else", "1");
  renderHook(() => useLive<Body>("/x"));
  await settle(0, body(32, B, { 1: 3 }));
  expect(stored("/other")).toBeUndefined();
  expect(localStorage.getItem("somebody else")).toBe("1");
});

test("a late answer from before the restore changes nothing", async () => {
  const { result } = renderHook(() => useLive<Body>("/x"));
  await settle(0, body(32, B, { 1: 3 }));
  await act(async () => vi.advanceTimersByTime(MIN));
  await settle(1, body(33, A, { 1: 103 }));
  expect(version(result.current.data)).toBe(3);
  expect(stored()).toMatchObject({ projection_epoch: B });
});
