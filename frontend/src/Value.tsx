import { unitText } from "./format";
import { useWords } from "./language";

export function Value({ text, unit }: { text: string; unit: string }) {
  const { f } = useWords();
  const shown = unitText(unit);
  return (
    <span className="value">
      {f.value(text)}
      <span className="unit">{shown === "°" ? shown : `\u00a0${shown}`}</span>
    </span>
  );
}
