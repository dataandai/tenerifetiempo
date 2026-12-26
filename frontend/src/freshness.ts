/** What may be shown as current, judged again on the device as time passes. */

import type { Latest, Station } from "./api";

// The same limits as in backend/src/tenerife/domain/freshness.py.
const FRESH = 30 * 60_000;
const HIDDEN_AFTER = 3 * 60 * 60_000;

export type Shown =
  | { kind: "value"; text: string; unit: string; older: boolean; raw: boolean }
  | { kind: "none"; reason: string };

const none = (reason: string): Shown => ({ kind: "none", reason });

/**
 * Why nothing of this kind may be shown from this station, or null. It goes before
 * every stored number: the newest known station data decides, not that of its time.
 */
export function unusable(station: Station, measurement: string): string | null {
  if (!station.sensors.includes(measurement))
    return measurement === "TEMP" ? "nincs hőmérője" : "nincs ilyen műszere";
  return station.clock_proven ? null : "az órája nem igazolt";
}

/** ``now`` is null if the device's clock cannot tell how much time has passed. */
export function current(latest: Latest, now: number | null): Shown {
  if (latest.state === "conflict") return none("ellentmondó mérések");
  if (latest.state === "withdrawn") return none("visszavont mérés");
  if (now === null) return none("bizonytalan óra");
  const age = now - Date.parse(latest.observed_at);
  if (age < 0) return none("hibás időpont");
  // The server also hides an old number, so the text can be null before our limit.
  if (age > HIDDEN_AFTER || latest.value_text === null || latest.unit === null)
    return none("nincs friss mérés");
  return {
    kind: "value",
    text: latest.value_text,
    unit: latest.unit,
    older: age > FRESH,
    raw: latest.state === "raw",
  };
}
