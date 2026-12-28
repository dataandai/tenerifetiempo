/** Text for the reader. Values are only re-punctuated, times are Canary time. */

const ZONE = "Atlantic/Canary";
const UNITS: Record<string, string> = { "ºC": "°C", "deg.": "°", Grd: "°" };

export const valueText = (text: string) => text.replace(".", ",");
export const unitText = (unit: string) => UNITS[unit] ?? unit;
/** A height from the catalogue, "1075.0" -> "1075". */
export const altitudeText = (metres: string) => valueText(metres.replace(/\.0+$/, ""));

/** One after the other, without what is not known. */
export const listText = (...parts: (string | null | false)[]) => parts.filter(Boolean).join(" · ");
export const heightText = (metres: string | null) =>
  metres === null ? null : `${altitudeText(metres)} m`;

const clock = new Intl.DateTimeFormat("hu-HU", {
  timeZone: ZONE,
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const day = new Intl.DateTimeFormat("hu-HU", { timeZone: ZONE, month: "short", day: "numeric" });
const fullDay = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE });
const offset = new Intl.DateTimeFormat("en-GB", { timeZone: ZONE, timeZoneName: "longOffset" });

const HOUR = 3_600_000;
const hour = new Intl.DateTimeFormat("en-GB", { timeZone: ZONE, hour: "2-digit", hourCycle: "h23" });

/** 0..23 on the Canary clock. */
export const canaryHour = (at: number) => Number(hour.format(at));

export const dayText = (at: number) => day.format(at);
export const sameDay = (a: number, b: number) => fullDay.format(a) === fullDay.format(b);

/** "12:20". In the hour that happens twice in October also which one: "01:20 (UTC+1)". */
export function clockText(at: number): string {
  const text = clock.format(at);
  if (text !== clock.format(at - HOUR) && text !== clock.format(at + HOUR)) return text;
  const zone = offset.formatToParts(at).find((part) => part.type === "timeZoneName")?.value ?? "";
  return `${text} (UTC${zone.replace("GMT", "").replace(/([+-])0?(\d+):00/, "$1$2") || "+0"})`;
}

/** With the date, unless it is from the same Canary day as ``now``. */
export const timeText = (at: number, now: number) =>
  sameDay(at, now) ? clockText(at) : `${dayText(at)} ${clockText(at)}`;

const WINDS = [
  "észak",
  "északkelet",
  "kelet",
  "délkelet",
  "dél",
  "délnyugat",
  "nyugat",
  "északnyugat",
];
export const windFrom = (degrees: number) =>
  `${WINDS[Math.round((((degrees % 360) + 360) % 360) / 45) % 8]} felől fúj`;
