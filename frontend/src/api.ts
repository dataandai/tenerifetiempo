/** The JSON of the project's own API (backend/src/tenerife/api.py). */

export type State = "raw" | "validated" | "conflict" | "withdrawn";

export interface Measured {
  observation_id: string;
  observed_at: string;
  state: State;
  /** The source's own text. Never turn it into a number to show it. */
  value_text: string | null;
  unit: string | null;
}

export interface Latest extends Measured {
  stream_id: number;
  sensor: string;
  measurement: string;
  source_empty_at: string | null;
  projection_version: number;
}

export interface Station {
  station: string;
  /** Missing in answers from before 2026-12-27: the Cabildo. */
  provider?: string;
  name: string;
  source_name: string;
  /** Null here and below: the source does not say. */
  municipality: string | null;
  altitude_m: string | null;
  latitude: string;
  longitude: string;
  installed_on: string | null;
  sensors: string[];
  clock_proven: boolean;
  every_minutes?: number;
}

export interface Today {
  start: string;
  end: string;
  complete: boolean;
  lowest: Measured | null;
  highest: Measured | null;
}

export interface Valley {
  as_of: string;
  stations: { station: Station; latest: Latest | null; today: Today | null }[];
}

export interface Snapshot {
  as_of: string;
  stations: { station: Station; latest: Latest | null }[];
}

export interface StationLatest {
  as_of: string;
  station: Station;
  measurements: Latest[];
}

export interface History extends Today {
  as_of: string;
  stream_id: number;
  projection_version: number;
  points: Measured[];
  missing: { observed_at: string; reason: "source_empty" | "not_received" }[];
}

export const valleyUrl = "/api/v1/valleys/orotava";
export const snapshotUrl = "/api/v1/map/snapshot";
export const stationUrl = (station: string) => `/api/v1/stations/${station}/latest`;
export const historyUrl = (station: string, stream: number) =>
  `/api/v1/stations/${station}/history?stream=${stream}`;
