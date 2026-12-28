import type { Station } from "./api";
import { listText } from "./format";
import type { Reason } from "./freshness";
import { useWords } from "./language";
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
