import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { type Latest, type Station, type Today, type Valley, valleyUrl } from "./api";
import { listText } from "./format";
import { current, type Reason, unusable } from "./freshness";
import { useWords } from "./language";
import { Line, type Note } from "./Line";
import { useLive } from "./live";
import { networkOf, networksOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Clock, Page, Picture } from "./Page";
import { sceneOf } from "./scene";

type Mode = "now" | "lowest" | "highest";
const MODES: Mode[] = ["now", "lowest", "highest"];

interface Cell {
  value: { text: string; unit: string } | null;
  at: string | null;
  notes: Note[];
  /** Why there is no value. */
  reason: Reason | null;
}

const none = (reason: Reason, at: string | null = null): Cell => ({ value: null, at, notes: [], reason });

export function cell(
  mode: Mode,
  latest: Latest | null,
  today: Today | null,
  now: number | null,
): Cell {
  if (latest === null || today === null) return none("no_reading");
  if (mode === "now") {
    const shown = current(latest, now);
    if (shown.kind === "none") return none(shown.reason, latest.observed_at);
    const notes: Note[] = [
      ...(shown.older ? (["older"] as const) : []),
      shown.raw ? "raw" : "checked",
    ];
    return { value: shown, at: latest.observed_at, notes, reason: null };
  }
  if (now === null) return none("clock_unknown");
  const found = today[mode];
  // A stored answer may be from yesterday.
  if (now >= Date.parse(today.end) || found === null || found.value_text === null || !found.unit)
    return none("none_today");
  return {
    value: { text: found.value_text, unit: found.unit },
    at: found.observed_at,
    notes: [
      ...(found.state === "raw" ? (["raw"] as const) : []),
      ...(today.complete ? [] : (["incomplete"] as const)),
    ],
    reason: null,
  };
}

export function ValleyPage() {
  const { t, f } = useWords();
  const live = useLive<Valley>(valleyUrl);
  const [mode, setMode] = useState<Mode>("now");
  const rows = live.data?.stations ?? [];
  const cells = rows.map((row): Cell => {
    const reason = unusable(row.station, "TEMP");
    return reason !== null ? none(reason) : cell(mode, row.latest, row.today, live.now);
  });
  const known = rows
    .flatMap(({ station }) => (station.altitude_m === null ? [] : [station.altitude_m]))
    .sort((a, b) => Number(a) - Number(b));
  const range = known.length > 0 && `${f.altitude(known[0]!)}–${f.altitude(known.at(-1)!)}`;
  const hourly = networksOf(
    rows.map((row) => row.station).filter((station) => station.every_minutes === 60),
  );
  return (
    <Page visual={<Picture scene={sceneOf(live.now)} />}>
      <header className="title">
        <div className="meta">
          <Clock />
        </div>
        <h1>{t.valleyTitle}</h1>
        <p>{listText(t.temperature, rows.length > 0 && t.stations(rows.length), range && `${range} m`)}</p>
      </header>
      <Notice live={live} />
      <div className="modes" role="group" aria-label={t.which}>
        {MODES.map((id) => (
          <button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)}>
            {t[id]}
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
                    f.height(station.altitude_m),
                    at !== null && f.time(Date.parse(at), live.now ?? Date.parse(at)),
                    t.networks[networkOf(station)].short,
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
      {cells.some((c) => c.notes.includes("incomplete")) && (
        <p className="source">{t.incompleteDay}</p>
      )}
      {mode !== "now" &&
        hourly.map((network) => (
          <p key={network} className="source">
            {t.hourlyExtreme(t.networks[network].station)}
          </p>
        ))}
      {rows.length > 0 && <Source stations={rows.map((row) => row.station)} />}
    </Page>
  );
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
