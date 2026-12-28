/** Synthetic answers for tests only. Not measurements. */
import catalogue from "../../backend/src/tenerife/providers/stations.json" with { type: "json" };
import others from "../../backend/src/tenerife/providers/stations_more.json" with { type: "json" };
import type { History, Latest, Measured, Snapshot, Station, StationLatest, Valley } from "../src/api";

export const AS_OF = "2026-01-15T12:25:00Z";

export const latest = (change: Partial<Latest> = {}): Latest => ({
  stream_id: 1,
  observation_id: "1-20260115T122000Z",
  sensor: "668",
  measurement: "TEMP",
  value_text: "15.66",
  unit: "ºC",
  observed_at: "2026-01-15T12:20:00Z",
  state: "raw",
  source_empty_at: null,
  projection_version: 5,
  ...change,
});

export const point = (at: string, text: string | null, state: Measured["state"] = "raw") => ({
  observation_id: at,
  observed_at: at,
  state,
  value_text: text,
  unit: text === null ? null : "ºC",
});

const place = (id: string, name: string, altitude: string): Station => ({
  station: id,
  provider: "cabildo",
  name,
  source_name: `TESZT_${id}`,
  municipality: "La Orotava",
  altitude_m: altitude,
  latitude: "28.4",
  longitude: "-16.5",
  installed_on: "1996-08-16",
  sensors: ["HUM", "RAD", "RAIN", "TEMP", "WDR", "WSP"],
  clock_proven: true,
  every_minutes: 10,
});

export const PLACES = [
  place("207", "Llanadas", "1075.0"),
  place("87", "Aguamansa", "1065.0"),
  place("70", "Benijos", "906.0"),
  place("106", "Icod el Alto", "800.0"),
  place("71", "Palo Blanco", "595.0"),
  place("69", "La Suerte", "551.0"),
  place("58", "El Ratiño", "380.0"),
  place("7", "El Rincón", "214.0"),
];

const today = (low: string, high: string, complete = true) => ({
  start: "2026-01-15T00:00:00Z",
  end: "2026-01-16T00:00:00Z",
  complete,
  lowest: point("2026-01-15T06:20:00Z", low),
  highest: point("2026-01-15T11:50:00Z", high),
});

/** Another network in the same valley, once an hour. */
const AEMET: Station = {
  ...place("aemet-C458Z", "Valle Orotava", "371.0"),
  provider: "aemet",
  municipality: null,
  installed_on: null,
  every_minutes: 60,
};

/** One station of every kind the page has to tell apart. */
export const valley = (): Valley => ({
  as_of: AS_OF,
  stations: [
    { station: PLACES[0]!, latest: latest({ stream_id: 1 }), today: today("10.26", "16.1") },
    {
      station: PLACES[1]!,
      latest: latest({ stream_id: 2, value_text: "15.8", observed_at: "2026-01-15T11:10:00Z" }),
      today: today("7.9", "15.8", false),
    },
    {
      station: PLACES[2]!,
      latest: latest({ stream_id: 3, value_text: null, unit: null, observed_at: "2026-01-14T23:50:00Z" }),
      today: { ...today("1", "1"), lowest: null, highest: null, complete: false },
    },
    {
      station: PLACES[3]!,
      latest: latest({ stream_id: 4, value_text: null, unit: null, state: "conflict" }),
      today: today("11.6", "18.5", false),
    },
    { station: PLACES[4]!, latest: null, today: null },
    { station: PLACES[5]!, latest: latest({ stream_id: 6, value_text: "0" }), today: today("0", "0.0") },
    {
      station: PLACES[6]!,
      latest: latest({ stream_id: 7, value_text: "-10.25", state: "validated" }),
      today: today("-10.25", "23.8"),
    },
    {
      station: AEMET,
      latest: latest({ stream_id: 9, value_text: "15.2", unit: "°C", observed_at: "2026-01-15T11:00:00Z" }),
      today: today("13.1", "15.2"),
    },
    { station: PLACES[7]!, latest: latest({ stream_id: 8, value_text: "22.6" }), today: today("14.3", "23.9") },
  ],
});

export const station = (): StationLatest => ({
  as_of: AS_OF,
  station: PLACES[7]!,
  measurements: [
    latest(),
    latest({ stream_id: 2, measurement: "HUM", value_text: "54.4", unit: "%", observed_at: "2026-01-15T12:10:00Z" }),
    latest({ stream_id: 3, measurement: "RAIN", value_text: "0.0", unit: "mm" }),
    latest({ stream_id: 4, measurement: "WSP", value_text: "0.6", unit: "m/s", observed_at: "2026-01-15T11:00:00Z" }),
    latest({ stream_id: 5, measurement: "WDR", value_text: "326", unit: "deg." }),
  ],
});

/** Every ten minutes until 12:20, without 03:00..04:50, and a conflict at 05:00. */
export function history(until = 74): History {
  const points: Measured[] = [];
  const missing: History["missing"] = [];
  for (let n = 0; n <= until; n++) {
    const at = new Date(Date.parse("2026-01-15T00:00:00Z") + n * 600_000).toISOString();
    if (n >= 18 && n < 30) missing.push({ observed_at: at, reason: n < 24 ? "source_empty" : "not_received" });
    else if (n === 30) points.push(point(at, null, "conflict"));
    else points.push(point(at, n === until ? "15.66" : `${14 + (n % 30) / 10}`));
  }
  const measured = points.filter((p) => p.value_text !== null);
  return {
    as_of: AS_OF,
    stream_id: 1,
    projection_version: 5,
    start: "2026-01-15T00:00:00Z",
    end: "2026-01-16T00:00:00Z",
    points,
    missing,
    complete: false,
    lowest: measured[0]!,
    highest: measured.find((p) => p.value_text === "16.9") ?? null,
  };
}

/** A station of another network: hourly, and its source gives no municipality. */
export const izana = (): StationLatest => ({
  as_of: AS_OF,
  station: {
    ...PLACES[7]!,
    station: "aemet-C430E",
    provider: "aemet",
    name: "Izaña",
    source_name: "IZAÑA",
    municipality: null,
    altitude_m: "2368.93",
    installed_on: null,
    sensors: ["GUST_DIR_1H", "HUM", "RAIN_1H", "TEMP", "TEMP_MIN_1H"],
    every_minutes: 60,
  },
  measurements: [
    latest({ stream_id: 91, measurement: "TEMP", value_text: "4.2", unit: "°C", observed_at: "2026-01-15T11:00:00Z" }),
    latest({ stream_id: 92, measurement: "TEMP_MIN_1H", value_text: "3.0", unit: "°C", observed_at: "2026-01-15T11:00:00Z" }),
    latest({ stream_id: 93, measurement: "RAIN_1H", value_text: "0.0", unit: "mm", observed_at: "2026-01-15T11:00:00Z" }),
    latest({ stream_id: 94, measurement: "GUST_DIR_1H", value_text: "270", unit: "°", observed_at: "2026-01-15T11:00:00Z" }),
  ],
});

/** The real places, with invented numbers. 57 has no proven clock, 60 no thermometer. */
export function snapshot(): Snapshot {
  const unproven = "57 60 89 91 95 198 199 204 215".split(" ");
  const invented: Record<string, Partial<Latest>> = {
    "7": { value_text: "15.66" },
    "12": { observed_at: "2026-01-15T11:10:00Z" },
    "13": { value_text: null, unit: null, state: "conflict" },
  };
  return {
    as_of: AS_OF,
    stations: [...catalogue.stations.map((row, n) => ({
      station: {
        station: row.station,
        provider: "cabildo",
        name: PLACES.find((p) => p.station === row.station)?.name ?? row.name,
        source_name: row.name,
        municipality: row.municipality,
        altitude_m: row.altitude,
        latitude: row.latitude,
        longitude: row.longitude,
        installed_on: row.installed_on,
        sensors: row.sensors,
        clock_proven: !unproven.includes(row.station),
      },
      latest: unproven.includes(row.station)
        ? null
        : latest({ stream_id: n + 1, value_text: `${10 + (n % 15)}.${n % 10}`, ...invented[row.station] }),
    })), ...others.stations.map((row, n) => ({
      station: {
        station: `${row.provider}-${row.station}`,
        provider: row.provider,
        name: row.name,
        source_name: row.source_name,
        municipality: null,
        altitude_m: row.altitude,
        latitude: row.latitude,
        longitude: row.longitude,
        installed_on: null,
        sensors: row.sensors,
        clock_proven: true,
      },
      latest: row.sensors.includes("TEMP")
        ? latest({ stream_id: 201 + n, value_text: `${8 + (n % 12)}`, observed_at: "2026-01-15T11:00:00Z" })
        : null,
    }))],
  };
}
