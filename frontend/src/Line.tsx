import type { Latest, Station } from "./api";
import { listText } from "./format";
import { current, type Reason, unusable } from "./freshness";
import { useWords } from "./language";
import { networkOf } from "./networks";
import type { Texts } from "./texts/es";
import { Value } from "./Value";

export type Note = keyof Texts["notes"];

/** One station in a list: a link over the whole row, with a number or the reason. */
export function Line({
  station,
  about,
  notes,
  value,
  reason,
}: {
  station: Station;
  about: (string | null | false)[];
  notes: Note[];
  value: { text: string; unit: string } | null;
  reason: Reason | null;
}) {
  const { t } = useWords();
  const text = listText(...about);
  return (
    <a className="line" href={`#/allomas/${station.station}`}>
      <span className="where">
        <span className="name">{station.name}</span>
        <span className="small">
          {text}
          {value &&
            notes.map((note, n) => (
              <span key={note}>
                {(n > 0 || text !== "") && " · "}
                <em className={note === "checked" ? "plain" : undefined}>{t.notes[note]}</em>
              </span>
            ))}
        </span>
      </span>
      {value ? <Value {...value} /> : <span className="absent">{t.reasons[reason ?? "no_reading"]}</span>}
    </a>
  );
}

/** The same with the newest temperature, for stations from anywhere on the island. */
export function LatestLine({
  station,
  latest,
  now,
}: {
  station: Station;
  latest: Latest | null;
  now: number | null;
}) {
  const { t, f } = useWords();
  const unfit = unusable(station, "TEMP");
  const known = unfit === null ? latest : null;
  const shown = known && current(known, now);
  const value = shown?.kind === "value" ? shown : null;
  return (
    <Line
      station={station}
      about={[
        station.municipality ?? t.networks[networkOf(station)].station,
        f.height(station.altitude_m),
        known && f.time(Date.parse(known.observed_at), now ?? Date.parse(known.observed_at)),
      ]}
      notes={[
        ...(value?.older ? (["older"] as const) : []),
        value?.raw ? "raw" : "checked",
      ]}
      value={value}
      reason={unfit ?? (shown?.kind === "none" ? shown.reason : "not_loaded")}
    />
  );
}
