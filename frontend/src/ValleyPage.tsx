import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { type Latest, type Station, type Today, type Valley, valleyUrl } from "./api";
import { altitudeText, heightText, timeText } from "./format";
import { current, unusable } from "./freshness";
import { Line, type Note } from "./Line";
import { useLive } from "./live";
import { networkOf, networksOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Page, Picture } from "./Page";
import { sceneOf } from "./scene";

type Mode = "now" | "lowest" | "highest";
const MODES: [Mode, string][] = [
  ["now", "Most"],
  ["lowest", "Mai min."],
  ["highest", "Mai max."],
];

interface Cell {
  value: { text: string; unit: string } | null;
  at: string | null;
  notes: Note[];
  /** Why there is no value. */
  reason: string;
  /** The extreme is of an incomplete day. */
  incomplete?: boolean;
}

const none = (reason: string, at: string | null = null): Cell => ({ value: null, at, notes: [], reason });

export function cell(
  mode: Mode,
  latest: Latest | null,
  today: Today | null,
  now: number | null,
): Cell {
  if (latest === null || today === null) return none("nincs mérés");
  if (mode === "now") {
    const shown = current(latest, now);
    if (shown.kind === "none") return none(shown.reason, latest.observed_at);
    const notes: Note[] = [
      ...(shown.older ? [{ text: "régebbi mérés" }] : []),
      shown.raw ? { text: "nyers" } : { text: "ellenőrzött", plain: true },
    ];
    return { value: shown, at: latest.observed_at, notes, reason: "" };
  }
  if (now === null) return none("bizonytalan óra");
  const found = today[mode];
  // A stored answer may be from yesterday.
  if (now >= Date.parse(today.end) || found === null || found.value_text === null || !found.unit)
    return none("nincs mai mérés");
  return {
    value: { text: found.value_text, unit: found.unit },
    at: found.observed_at,
    notes: [
      ...(found.state === "raw" ? [{ text: "nyers" }] : []),
      ...(today.complete ? [] : [{ text: "hiányos nap" }]),
    ],
    reason: "",
    incomplete: !today.complete,
  };
}

export function ValleyPage() {
  const live = useLive<Valley>(valleyUrl);
  const [mode, setMode] = useState<Mode>("now");
  const rows = live.data?.stations ?? [];
  const cells = rows.map((row): Cell => {
    const reason = unusable(row.station, "TEMP");
    return reason !== null ? none(reason) : cell(mode, row.latest, row.today, live.now);
  });
  const hourly = networksOf(
    rows.map((row) => row.station).filter((station) => station.every_minutes === 60),
  );
  return (
    <Page visual={<Picture scene={sceneOf(live.now)} />}>
      <header className="title">
        <div className="meta">
          <span>Kanári idő</span>
        </div>
        <h1>Orotava-völgy</h1>
        <p>Léghőmérséklet{heights(rows.map((row) => row.station))}</p>
      </header>
      <Notice live={live} />
      <div className="modes" role="group" aria-label="Melyik mérés látszik">
        {MODES.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)}>
            {label}
          </button>
        ))}
      </div>
      {rows.length > 0 && (
        <Rows stations={rows.map((row) => row.station)}>
          {rows.map(({ station }, n) => {
            const { value, at, notes, reason } = cells[n]!;
            return (
              <li key={station.station}>
                <Line
                  station={station}
                  about={[
                    heightText(station.altitude_m),
                    at !== null && timeText(Date.parse(at), live.now ?? Date.parse(at)),
                    networkOf(station).short,
                  ]}
                  notes={notes}
                  value={value}
                  reason={reason}
                />
              </li>
            );
          })}
        </Rows>
      )}
      {cells.some((c) => c.incomplete) && (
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
    </Page>
  );
}

/** " · 9 állomás · 214–1075 m", from what the answer holds. */
function heights(stations: Station[]): string {
  const known = stations.flatMap((s) => (s.altitude_m === null ? [] : [s.altitude_m]));
  if (known.length === 0) return "";
  known.sort((a, b) => Number(a) - Number(b));
  return ` · ${stations.length} állomás · ${altitudeText(known[0]!)}–${altitudeText(known.at(-1)!)} m`;
}

/** The list, and beside it where each row stands on the slope. */
function Rows({ stations, children }: { stations: Station[]; children: ReactNode }) {
  const list = useRef<HTMLOListElement>(null);
  const [rows, setRows] = useState<{ height: number; middles: number[] }>({ height: 0, middles: [] });
  // The rows are as high as their text needs, so the drawing asks them.
  useLayoutEffect(() => {
    const measure = () => {
      const items = [...list.current!.children] as HTMLElement[];
      const middles = items.map((item) => item.offsetTop + item.offsetHeight / 2);
      const height = list.current!.offsetHeight;
      setRows((old) =>
        old.height === height && old.middles.join() === middles.join() ? old : { height, middles },
      );
    };
    measure();
    const watch = new ResizeObserver(measure);
    for (const item of [list.current!, ...list.current!.children]) watch.observe(item);
    return () => watch.disconnect();
  }, [stations.length]);
  return (
    <div className="valley">
      <Scale stations={stations} {...rows} />
      <ol ref={list}>{children}</ol>
    </div>
  );
}

const STEP = 300; // metres between two numbers of the scale

/** True heights on the axis. Only the leader lines are moved apart. */
function Scale({
  stations,
  height,
  middles,
}: {
  stations: Station[];
  height: number;
  middles: number[];
}) {
  const known = stations.flatMap((s) => (s.altitude_m === null ? [] : [Number(s.altitude_m)]));
  const top = Math.max(4, Math.ceil(Math.max(0, ...known) / STEP)) * STEP;
  const y = (metres: number) => 14 + (1 - metres / top) * (height - 28);
  return (
    <svg className="scale" width="67" height={height} viewBox={`0 0 67 ${height}`} aria-hidden="true">
      {height > 0 && (
        <>
          <line x1="40" x2="40" y1={y(top)} y2={y(0)} className="ink" />
          {Array.from({ length: top / STEP + 1 }, (_, n) => n * STEP).map((metres) => (
            <g key={metres}>
              <line x1="35" x2="40" y1={y(metres)} y2={y(metres)} className="ink" />
              <text x="32" y={y(metres) + 4.5} textAnchor="end">
                {metres === 0 ? "0 m" : metres}
              </text>
            </g>
          ))}
          {stations.map((station, n) => {
            if (station.altitude_m === null || middles[n] === undefined) return null;
            const at = y(Number(station.altitude_m));
            return (
              <g key={station.station}>
                <path d={`M40 ${at}L66 ${middles[n]}`} className="leader" />
                <circle cx="40" cy={at} r="4" className="dot" />
              </g>
            );
          })}
        </>
      )}
    </svg>
  );
}
