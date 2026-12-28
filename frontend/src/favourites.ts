/** The reader's own stations, by their stable ids. They never leave the device. */

import { useSyncExternalStore } from "react";

const KEY = "tenerifetiempo.favourites.v1";
/** The same form as in the address of a station page. */
export const STATION_ID = /^([0-9]{1,9}|[a-z]{1,9}-[0-9A-Z]{1,9})$/;

/** What is damaged or repeated is left out. */
export function parsed(text: string | null): string[] {
  try {
    const found: unknown = JSON.parse(text ?? "[]");
    if (!Array.isArray(found)) return [];
    return [...new Set(found.filter((id): id is string => typeof id === "string" && STATION_ID.test(id)))];
  } catch {
    return [];
  }
}

export interface Favourites {
  ids: string[];
  /** False: the storage is forbidden or full, the list lasts until the page is closed. */
  kept: boolean;
}
let now: Favourites = { ids: [], kept: true };
try {
  now = { ids: parsed(localStorage.getItem(KEY)), kept: true };
} catch {
  // Forbidden storage. It is said only once there is something to keep.
}
const listeners = new Set<() => void>();
const set = (next: Favourites) => {
  now = next;
  for (const tell of listeners) tell();
};

export function toggle(id: string): void {
  const change = (ids: string[], add: boolean) =>
    add ? [...ids.filter((other) => other !== id), id] : ids.filter((other) => other !== id);
  const add = !now.ids.includes(id);
  try {
    // Another tab may have changed the stored list. Only this one station is ours.
    const ids = change(now.kept ? parsed(localStorage.getItem(KEY)) : now.ids, add);
    localStorage.setItem(KEY, JSON.stringify(ids));
    set({ ids, kept: true });
  } catch {
    set({ ids: change(now.ids, add), kept: false });
  }
}

// Always, not only while a page shows the list: it may be opened later.
window.addEventListener("storage", ({ key, newValue }) => {
  // A null key: everything was deleted.
  if (key === KEY || key === null) set({ ids: parsed(key === null ? null : newValue), kept: true });
});
const subscribe = (tell: () => void) => {
  listeners.add(tell);
  return () => listeners.delete(tell);
};
export const useFavourites = (): Favourites => useSyncExternalStore(subscribe, () => now);
