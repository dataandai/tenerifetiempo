import { useState } from "react";
import type { History, Measured } from "./api";
import { clockText, dayText, unitText, valueText } from "./format";

const WIDTH = 350;
const LEFT = 30;
const RIGHT = WIDTH - 6;
const TOP = 14;
const BOTTOM = 190;
const HOUR = 3_600_000;

type Item = { at: number; point: Measured | null; why: string };

/** Every time of the day so far: measured, disputed or missing. In time order. */
export function items(history: History): Item[] {
  const points = history.points.map((point) => ({
    at: Date.parse(point.observed_at),
    point: point.value_text === null ? null : point,
    why: point.state === "conflict" ? "ellentmondó mérések" : "visszavont mérés",
  }));
  const missing = history.missing.map(({ observed_at, reason }) => ({
    at: Date.parse(observed_at),
    point: null,
    why: reason === "source_empty" ? "a műszer nem adott értéket" : "nem érkezett mérés",
  }));
  return [...points, ...missing].sort((a, b) => a.at - b.at);
}

export function ticks(low: number, high: number): number[] {
  const span = Math.max(high - low, 1);
  const size = 10 ** Math.floor(Math.log10(span / 3));
  const step = [1, 2, 5, 10].map((n) => n * size).find((s) => span / s <= 4) ?? span;
  const first = Math.floor(low / step);
  const last = Math.max(Math.ceil(high / step), first + 1);
  return Array.from({ length: last - first + 1 }, (_, n) =>
    Number(((first + n) * step).toPrecision(12)),
  );
}

const RHYTHM: Record<number, string> = { 60: "óránként", 30: "félóránként" };

export function Chart({
  history,
  now,
  every,
}: {
  history: History;
  now: number | null;
  every: number;
}) {
  const [chosen, setChosen] = useState<number | null>(null);
  const all = items(history);
  const start = Date.parse(history.start);
  const end = Date.parse(history.end);
  const title =
    now !== null && now < end
      ? `Mai mérések, ${RHYTHM[every] ?? `${every} percenként`}`
      : `${dayText(start)} mérései`;
  const { lowest, highest } = history;
  if (all.length === 0 || lowest === null || highest === null)
    return (
      <section className="chart">
        <h2>{title}</h2>
        <p className="small">Erről a napról nincs ábrázolható mérés.</p>
      </section>
    );

  // By time, so the choice stays where it was when a new answer arrives.
  const found = chosen === null ? all.length - 1 : all.findIndex((item) => item.at >= chosen);
  const index = found < 0 ? all.length - 1 : found;
  const item = all[index]!;
  const scale = ticks(Number(lowest.value_text), Number(highest.value_text));
  const [bottom, top] = [scale[0]!, scale.at(-1)!];
  const x = (at: number) => LEFT + ((at - start) / (end - start)) * (RIGHT - LEFT);
  const y = (value: number) => BOTTOM - ((value - bottom) / (top - bottom)) * (BOTTOM - TOP);
  const measured = all.filter((i) => i.point !== null);
  const gaps = all.length - measured.length;
  const unit = (m: Measured) => `${valueText(m.value_text ?? "")} ${unitText(m.unit ?? "")}`;
  const reading = item.point ? unit(item.point) : item.why;
  const hours = Array.from({ length: Math.floor((end - start) / (3 * HOUR)) + 1 }, (_, n) => n * 3);

  return (
    <section className="chart">
      <h2 id="chart-title">{title}</h2>
      <dl className="extremes">
        <div>
          <dt>Legalacsonyabb, {clockText(Date.parse(lowest.observed_at))}</dt>
          <dd>{unit(lowest)}</dd>
        </div>
        <div>
          <dt>Legmagasabb, {clockText(Date.parse(highest.observed_at))}</dt>
          <dd>{unit(highest)}</dd>
        </div>
      </dl>
      <svg
        className="plot"
        viewBox={`0 0 ${WIDTH} 214`}
        role="img"
        aria-label={`${measured.length} mért érték. Legalacsonyabb ${unit(lowest)} ${clockText(Date.parse(lowest.observed_at))}-kor, legmagasabb ${unit(highest)} ${clockText(Date.parse(highest.observed_at))}-kor.`}
      >
        {scale.map((value) => (
          <g key={value}>
            <line x1={LEFT} x2={RIGHT} y1={y(value)} y2={y(value)} className="grid" />
            <text x="0" y={y(value) + 4.5}>
              {valueText(String(value))}
            </text>
          </g>
        ))}
        {hours.map((hour) => {
          const at = start + hour * HOUR;
          return (
            <text key={hour} x={x(at)} y="209" textAnchor={at >= end ? "end" : "middle"}>
              {at >= end ? "24" : Number(clockText(at).slice(0, 2))}
            </text>
          );
        })}
        <line x1={x(item.at)} x2={x(item.at)} y1={TOP - 6} y2={BOTTOM + 4} className="ink" />
        {measured.map(({ at, point }) => (
          <circle key={at} cx={x(at)} cy={y(Number(point!.value_text))} r="2.2" className="dot" />
        ))}
        {item.point && (
          <circle
            cx={x(item.at)}
            cy={y(Number(item.point.value_text))}
            r="6.5"
            className="chosen"
          />
        )}
      </svg>
      <input
        type="range"
        aria-labelledby="chart-title"
        min={0}
        max={all.length - 1}
        step={1}
        value={index}
        aria-valuetext={`${clockText(item.at)}, ${reading}`}
        onChange={(event) => {
          const next = Number(event.target.value);
          // At the end: follow the newest again.
          setChosen(next === all.length - 1 ? null : all[next]!.at);
        }}
      />
      <p className="reading">
        <span>{clockText(item.at)}</span> <strong>{reading}</strong>
      </p>
      {!history.complete && (
        <p className="small">
          A beérkezett mérésekből. {gaps} időpontban nincs érték, ott a grafikon üres.
        </p>
      )}
    </section>
  );
}
