import { unitText, valueText } from "./format";

export function Value({ text, unit }: { text: string; unit: string }) {
  const shown = unitText(unit);
  return (
    <span className="value">
      {valueText(text)}
      <span className="unit">{shown === "°" ? shown : `\u00a0${shown}`}</span>
    </span>
  );
}
