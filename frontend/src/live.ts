/** The newest answer of one URL, kept on the device, with an honest idea of its age. */

import { useCallback, useEffect, useRef, useState } from "react";

const EVERY = 60_000;
const TIMEOUT = 20_000;
/** A clock set back by less than this is ordinary correction. */
const TOLERANCE = 60_000;
const PREFIX = "tenerife:1:";

export interface Answer {
  as_of: string;
  /**
   * The generation of the database. A restore starts a later one, in which the
   * versions begin lower again. Missing in answers from before 2026-12-26.
   */
  projection_epoch?: number;
}

interface Held<T> {
  data: T;
  /** The device's wall clock when the request was sent. */
  wall: number;
  /** The monotonic clock at the same moment. Missing after a reload. */
  steady?: number;
}

/**
 * The server's time now, or null if it cannot be known. Counted from the sending
 * of the request, so a slow answer looks older, never younger.
 */
export function serverNow(held: Held<Answer>, wall: number, steady: number): number | null {
  const byWall = wall - held.wall;
  // The steady clock may stop while the device sleeps, the wall clock may be set.
  const bySteady = held.steady === undefined ? 0 : steady - held.steady;
  if (byWall < bySteady - TOLERANCE) return null;
  return Date.parse(held.data.as_of) + Math.max(byWall, bySteady);
}

/** stream -> version, wherever they are in the answer. */
function versions(data: unknown, found = new Map<number, number>()): Map<number, number> {
  if (Array.isArray(data)) for (const item of data) versions(item, found);
  else if (data !== null && typeof data === "object") {
    const { stream_id, projection_version } = data as Record<string, unknown>;
    if (typeof stream_id === "number" && typeof projection_version === "number")
      found.set(stream_id, projection_version);
    for (const item of Object.values(data)) versions(item, found);
  }
  return found;
}

const epochOf = (answer: Answer) => answer.projection_epoch ?? 0;

/**
 * Whether ``next`` may replace ``held``. The epoch decides first, then the versions:
 * within one epoch no stream may go back, whatever the clock says. The time only
 * decides between answers that agree about every stream.
 */
export function isStep(next: Answer, held: Answer): boolean {
  if (epochOf(next) !== epochOf(held)) return epochOf(next) > epochOf(held);
  const before = versions(held);
  let newer = false;
  for (const [stream, version] of versions(next)) {
    const old = before.get(stream);
    if (old !== undefined && version < old) return false;
    if (old !== undefined && version > old) newer = true;
  }
  return newer || Date.parse(next.as_of) >= Date.parse(held.as_of);
}

function load<T extends Answer>(url: string): Held<T> | null {
  try {
    return parse<T>(localStorage.getItem(PREFIX + url));
  } catch {
    return null;
  }
}

function parse<T extends Answer>(text: string | null): Held<T> | null {
  try {
    const found = JSON.parse(text ?? "null") as Held<T> | null;
    if (found === null || Number.isNaN(Date.parse(found.data.as_of))) return null;
    return typeof found.wall === "number" ? { data: found.data, wall: found.wall } : null;
  } catch {
    return null;
  }
}

function save(url: string, { data, wall }: Held<Answer>): void {
  try {
    // Another tab may have stored a newer one.
    const other = load(url);
    if (other !== null && !isStep(data, other.data)) return;
    if (other === null || epochOf(data) > epochOf(other.data)) forgetBefore(epochOf(data));
    localStorage.setItem(PREFIX + url, JSON.stringify({ data, wall }));
  } catch {
    // Full or forbidden storage: only the offline copy is lost.
  }
}

/** All stored answers are of one epoch: stream numbers may mean something else after a restore. */
function forgetBefore(epoch: number): void {
  for (const key of Object.keys(localStorage))
    if (key.startsWith(PREFIX)) {
      const found = load(key.slice(PREFIX.length));
      if (found === null || epochOf(found.data) < epoch) localStorage.removeItem(key);
    }
}

export interface Live<T> {
  data: T | null;
  now: number | null;
  /** The last attempt failed. ``data`` may still hold an earlier answer. */
  failed: boolean;
  /** The server answered that there is no such thing. */
  unknown: boolean;
}

/** Give the component a key when ``url`` changes to something unrelated. */
export function useLive<T extends Answer>(url: string | null): Live<T> {
  const [held, setHeld] = useState<Held<T> | null>(() => (url === null ? null : load<T>(url)));
  const [status, setStatus] = useState<"ok" | "failed" | "unknown">("ok");
  const [, setTick] = useState(0);
  const request = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    if (url === null) return;
    // At most one request: an earlier one can no longer deliver.
    request.current?.abort();
    const mine = new AbortController();
    request.current = mine;
    const timer = setTimeout(() => mine.abort(), TIMEOUT);
    const wall = Date.now();
    const steady = performance.now();
    let outcome: typeof status = "failed";
    try {
      const answer = await fetch(url, { signal: mine.signal, cache: "no-store" });
      if (answer.status === 404) outcome = "unknown";
      if (answer.ok) {
        const data = (await answer.json()) as T;
        if (request.current !== mine) return;
        if (Number.isNaN(Date.parse(data.as_of))) throw new Error("no as_of");
        const next = { data, wall, steady };
        setHeld((old) => (old === null || isStep(data, old.data) ? next : old));
        outcome = "ok";
      }
    } catch {
      // Offline, too slow, or not our JSON.
    } finally {
      clearTimeout(timer);
    }
    if (request.current === mine) setStatus(outcome);
  }, [url]);

  useEffect(() => {
    if (held?.steady !== undefined && url !== null) save(url, held);
  }, [held, url]);

  useEffect(() => {
    const taken = ({ key, newValue }: StorageEvent) => {
      if (url === null || key !== PREFIX + url) return;
      const other = parse<T>(newValue);
      if (other) setHeld((old) => (old === null || isStep(other.data, old.data) ? other : old));
    };
    window.addEventListener("storage", taken);
    return () => window.removeEventListener("storage", taken);
  }, [url]);

  useEffect(() => {
    void refresh();
    const poll = setInterval(() => void refresh(), EVERY);
    // Ages grow without any answer too.
    const tick = setInterval(() => setTick((n) => n + 1), 10_000);
    const wake = () => {
      setTick((n) => n + 1);
      if (document.visibilityState === "visible") void refresh();
    };
    const lost = () => setStatus("failed");
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    window.addEventListener("offline", lost);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
      window.removeEventListener("offline", lost);
      request.current?.abort();
      request.current = null;
    };
  }, [refresh]);

  return {
    data: held?.data ?? null,
    now: held === null ? null : serverNow(held, Date.now(), performance.now()),
    failed: status === "failed",
    unknown: status === "unknown",
  };
}
