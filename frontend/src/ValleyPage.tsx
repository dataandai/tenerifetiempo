import { useState } from "react";
import { type Latest, type Station, type Today, type Valley, valleyUrl } from "./api";
import { heightText, listText, timeText } from "./format";
import { current, unusable } from "./freshness";
import { useLive } from "./live";
import { networkOf, networksOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Value } from "./Value";

type Mode = "now" | "lowest" | "highest";
const MODES: [Mode, string][] = [
  ["now", "Most"],
  ["lowest", "Mai min."],
  ["highest", "Mai max."],
];

const ROW = 80; // as in style.css
const TOP = 1200;

interface Cell {
  value: { text: string; unit: string } | null;
  at: string | null;
  notes: string[];
}

export function cell(
  mode: Mode,
  latest: Latest | null,
  today: Today | null,
  now: number | null,
): Cell {
  if (latest === null || today === null) return { value: null, at: null, notes: ["nincs mérés"] };
  if (mode === "now") {
    const shown = current(latest, now);
    if (shown.kind === "none") return { value: null, at: latest.observed_at, notes: [shown.reason] };
    const notes = [...(shown.raw ? ["nyers"] : []), ...(shown.older ? ["régebbi mérés"] : [])];
    return { value: shown, at: latest.observed_at, notes };
  }
  if (now === null) return { value: null, at: null, notes: ["bizonytalan óra"] };
  const found = today[mode];
  // A stored answer may be from yesterday.
  if (now >= Date.parse(today.end) || found === null || found.value_text === null || !found.unit)
    return { value: null, at: null, notes: ["nincs mai mérés"] };
  return {
    value: { text: found.value_text, unit: found.unit },
    at: found.observed_at,
    notes: [
      ...(found.state === "raw" ? ["nyers"] : []),
      ...(today.complete ? [] : ["hiányos nap"]),
    ],
  };
}

export function ValleyPage() {
  const live = useLive<Valley>(valleyUrl);
  const [mode, setMode] = useState<Mode>("now");
  const rows = live.data?.stations ?? [];
  const cells = rows.map((row): Cell => {
    const reason = unusable(row.station, "TEMP");
    if (reason !== null) return { value: null, at: null, notes: [reason] };
    return cell(mode, row.latest, row.today, live.now);
  });
  const hourly = networksOf(
    rows.map((row) => row.station).filter((station) => station.every_minutes === 60),
  );
  return (
    <main className="page">
      <header className="title">
        <h1>Orotava-völgy</h1>
        <p>{rows.length ? `${rows.length} állomás` : "Az állomások"} léghőmérséklete, saját mérési idővel</p>
      </header>
      <div className="modes" role="group" aria-label="Melyik mérés látszik">
        {MODES.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)}>
            {label}
          </button>
        ))}
      </div>
      <Notice live={live} />
      {rows.length > 0 && (
        <div className="valley">
          <Scale stations={rows.map((row) => row.station)} />
          <ol>
            {rows.map(({ station }, n) => {
              const { value, at, notes } = cells[n]!;
              return (
                <li key={station.station}>
                  <a href={`#/allomas/${station.station}`}>
                    <span className="where">
                      <span className="name">{station.name}</span>
                      <span className="small">
                        {listText(
                          heightText(station.altitude_m),
                          at !== null && timeText(Date.parse(at), live.now ?? Date.parse(at)),
                          networkOf(station).short,
                        )}
                      </span>
                      <span className="small">{value ? notes.join(", ") : ""}</span>
                    </span>
                    {value ? <Value {...value} /> : <span className="absent">{notes.join(", ")}</span>}
                  </a>
                </li>
              );
            })}
          </ol>
        </div>
      )}
      {mode !== "now" && cells.some((c) => c.notes.includes("hiányos nap")) && (
        <p className="source">
          Hiányos nap: a szélsőérték a beérkezett mérésekből való, a hiányzó mérés lehetett
          alacsonyabb vagy magasabb.
        </p>
      )}
      {mode !== "now" &&
        hourly.map(({ station }) => (
          <p key={station} className="source">
            {station}: a szélsőérték az óránkénti mérések közül való, két mérés között lehetett
            alacsonyabb vagy magasabb is.
          </p>
        ))}
      {rows.length > 0 && <Source stations={rows.map((row) => row.station)} />}
    </main>
  );
}

/** True heights on the axis. Only the leader lines are moved apart. */
function Scale({ stations }: { stations: Station[] }) {
  const height = stations.length * ROW;
  const y = (metres: number) => 14 + (1 - metres / TOP) * (height - 28);
  return (
    <svg className="scale" width="92" height={height} viewBox={`0 0 92 ${height}`} aria-hidden="true">
      <line x1="46" x2="46" y1={y(TOP)} y2={y(0)} className="ink" />
      {[1200, 900, 600, 300, 0].map((metres) => (
        <g key={metres}>
          <line x1="38" x2="46" y1={y(metres)} y2={y(metres)} className="ink" />
          <text x="34" y={y(metres) + 4.5} textAnchor="end">
            {metres === 0 ? "0 m" : metres}
          </text>
        </g>
      ))}
      {stations.map((station, n) => {
        const at = y(Number(station.altitude_m));
        return (
          <g key={station.station}>
            <path d={`M46 ${at}L90 ${(n + 0.5) * ROW}`} className="leader" />
            <circle cx="46" cy={at} r="4" className="dot" />
          </g>
        );
      })}
    </svg>
  );
}
