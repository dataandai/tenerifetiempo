import type { Station } from "./api";
import { listText } from "./format";
import { Value } from "./Value";

export interface Note {
  text: string;
  /** Neutral. Without it: something to be careful about. */
  plain?: boolean;
}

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
  reason: string;
}) {
  const text = listText(...about);
  return (
    <a className="line" href={`#/allomas/${station.station}`}>
      <span className="where">
        <span className="name">{station.name}</span>
        <span className="small">
          {text}
          {value &&
            notes.map((note, n) => (
              <span key={note.text}>
                {(n > 0 || text !== "") && " · "}
                <em className={note.plain ? "plain" : undefined}>{note.text}</em>
              </span>
            ))}
        </span>
      </span>
      {value ? <Value {...value} /> : <span className="absent">{reason}</span>}
    </a>
  );
}
