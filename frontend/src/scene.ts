/**
 * Which picture stands above a page. Decoration only: it knows the clock and the
 * height of the place, nothing about the weather, and claims nothing about it.
 */
import { canaryHour } from "./format";

export type Scene = "coast" | "pine" | "night";

const EVENING = 20;
const MORNING = 7;
const MOUNTAIN = 800; // metres

/** ``now`` is the present, never the time of a measurement. Null: not known. */
export function sceneOf(now: number | null, altitude: string | null = null): Scene {
  if (now !== null) {
    const hour = canaryHour(now);
    if (hour >= EVENING || hour < MORNING) return "night";
  }
  return altitude !== null && Number(altitude) >= MOUNTAIN ? "pine" : "coast";
}
