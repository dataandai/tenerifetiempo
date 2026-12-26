import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { current } from "../src/freshness";
import { isStep, serverNow, useLive } from "../src/live";
import { AS_OF, latest } from "./fixtures";

const T = Date.parse(AS_OF);
const MIN = 60_000;

test("T16: limits of freshness, to the millisecond", () => {
  const at = Date.parse(latest().observed_at);
  const kind = (age: number) => {
    const shown = current(latest(), at + age);
    return shown.kind === "none" ? shown.reason : shown.older ? "older" : "fresh";
  };
  expect([0, 30 * MIN, 30 * MIN + 1, 180 * MIN, 180 * MIN + 1, -1].map(kind)).toEqual([
    "fresh",
    "fresh",
    "older",
    "older",
    "nincs friss mérés",
    "hibás időpont",
  ]);
});

test("no number without a value, a certain time or an agreement", () => {
  expect(current(latest(), null).kind).toBe("none");
  for (const state of ["conflict", "withdrawn"] as const)
    // Even if a number came by mistake.
    expect(current(latest({ state }), T).kind).toBe("none");
  expect(current(latest({ value_text: null, unit: null }), T).kind).toBe("none");
  expect(current(latest({ value_text: "0" }), T)).toMatchObject({ kind: "value", text: "0" });
});

test("the age counts sleep, a clock set forward, and refuses one set back", () => {
  const held = { data: { as_of: AS_OF }, wall: 1_000 * MIN, steady: 0 };
  expect(serverNow(held, 1_005 * MIN, 5 * MIN)).toBe(T + 5 * MIN);
  expect(serverNow(held, 1_090 * MIN, 5 * MIN)).toBe(T + 90 * MIN);
  expect(serverNow(held, 1_004.5 * MIN, 5 * MIN)).toBe(T + 5 * MIN);
  expect(serverNow(held, 900 * MIN, 5 * MIN)).toBeNull();
  const stored = { data: held.data, wall: held.wall };
  expect(serverNow(stored, 1_090 * MIN, 1)).toBe(T + 90 * MIN);
  expect(serverNow(stored, 900 * MIN, 1)).toBeNull();
});

test("an earlier answer is no step, versions of other streams say nothing", () => {
  const answer = (as_of: string, stream_id: number, projection_version: number) => ({
    as_of,
    measurements: [{ stream_id, projection_version }],
  });
  const held = answer("2026-01-15T12:25:00Z", 1, 5);
  expect(isStep(answer("2026-01-15T12:26:00Z", 1, 5), held)).toBe(true);
  // Later, with lower versions. Only a new epoch may do that, see restore.test.tsx.
  expect(isStep(answer("2026-01-15T12:26:00Z", 1, 3), held)).toBe(false);
  expect(isStep({ ...answer("2026-01-15T12:26:00Z", 1, 3), projection_epoch: 1 }, held)).toBe(true);
  expect(isStep(answer("2026-01-15T12:24:00Z", 1, 4), held)).toBe(false);
  expect(isStep(answer("2026-01-15T12:24:00Z", 1, 5), held)).toBe(false);
  expect(isStep(answer("2026-01-15T12:24:00Z", 1, 6), held)).toBe(true);
  expect(isStep(answer("2026-01-15T12:24:00Z", 2, 9), held)).toBe(false);
  // One stream forward, another one back: not later as a whole.
  const mixed = [answer("", 1, 6), answer("", 2, 1)];
  expect(isStep({ as_of: "2026-01-15T12:24:00Z", mixed } as never, {
    as_of: held.as_of,
    rows: [held, answer("", 2, 2)],
  } as never)).toBe(false);
});

interface Body {
  as_of: string;
  n: number;
}
let waiting: ((body: Body) => void)[] = [];
const settle = (n: number, body: Body) => act(async () => waiting[n]!(body));

beforeEach(() => {
  vi.useFakeTimers({ now: T });
  localStorage.clear();
  waiting = [];
  vi.stubGlobal("fetch", (_: string, { signal }: { signal: AbortSignal }) =>
    new Promise((resolve, reject) => {
      signal.addEventListener("abort", () => reject(new Error("aborted")));
      waiting.push((body) => resolve({ ok: true, status: 200, json: async () => body }));
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("T16: a slow old answer cannot replace the newer one", async () => {
  const { result } = renderHook(() => useLive<Body>("/x"));
  await act(async () => window.dispatchEvent(new Event("online")));
  expect(waiting).toHaveLength(2);
  await settle(1, { as_of: "2026-01-15T12:25:30Z", n: 2 });
  await settle(0, { as_of: "2026-01-15T12:25:00Z", n: 1 });
  expect(result.current.data?.n).toBe(2);
  expect(result.current.failed).toBe(false);
});

test("an answer from an earlier moment of the server is not shown", async () => {
  const { result } = renderHook(() => useLive<Body>("/x"));
  await settle(0, { as_of: AS_OF, n: 1 });
  await act(async () => window.dispatchEvent(new Event("online")));
  await settle(1, { as_of: "2026-01-15T12:20:00Z", n: 2 });
  expect(result.current.data?.n).toBe(1);
});

test("a request without an answer ends, says so, and the next one recovers", async () => {
  const { result } = renderHook(() => useLive<Body>("/x"));
  await settle(0, { as_of: AS_OF, n: 1 });
  await act(async () => vi.advanceTimersByTime(80_000));
  expect(result.current).toMatchObject({ failed: true, data: { n: 1 } });
  await act(async () => vi.advanceTimersByTime(40_000));
  await settle(2, { as_of: "2026-01-15T12:27:00Z", n: 3 });
  expect(result.current).toMatchObject({ failed: false, data: { n: 3 } });
});

test("T16: reopened offline, the stored answer has aged", async () => {
  const first = renderHook(() => useLive<Body>("/x"));
  await settle(0, { as_of: AS_OF, n: 1 });
  first.unmount();
  vi.setSystemTime(T + 100 * MIN);
  const { result } = renderHook(() => useLive<Body>("/x"));
  expect(result.current.data?.n).toBe(1);
  expect(result.current.now).toBe(T + 100 * MIN);
});

test("damaged storage is ignored", () => {
  for (const bad of ["{", "null", "{}", '{"data":{},"wall":1}', '{"data":{"as_of":"x"},"wall":1}']) {
    localStorage.setItem("tenerife:1:/x", bad);
    const { result, unmount } = renderHook(() => useLive<Body>("/x"));
    expect(result.current.data).toBeNull();
    unmount();
  }
});
