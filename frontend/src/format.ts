/** Text for the reader. Values are only re-punctuated, times are Canary time. */

const ZONE = "Atlantic/Canary";
const UNITS: Record<string, string> = { "ºC": "°C", "deg.": "°", Grd: "°" };
const HOUR = 3_600_000;

export const unitText = (unit: string) => UNITS[unit] ?? unit;
/** One after the other, without what is not known. */
export const listText = (...parts: (string | null | false)[]) => parts.filter(Boolean).join(" · ");

const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: ZONE,
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const hour = new Intl.DateTimeFormat("en-GB", { timeZone: ZONE, hour: "2-digit", hourCycle: "h23" });
const fullDay = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE });
const offset = new Intl.DateTimeFormat("en-GB", { timeZone: ZONE, timeZoneName: "longOffset" });

/** 0..23 on the Canary clock. */
export const canaryHour = (at: number) => Number(hour.format(at));
export const sameDay = (a: number, b: number) => fullDay.format(a) === fullDay.format(b);

/** "12:20". In the hour that happens twice in October also which one: "01:20 (UTC+1)". */
export function clockText(at: number): string {
  const text = clock.format(at);
  if (text !== clock.format(at - HOUR) && text !== clock.format(at + HOUR)) return text;
  const zone = offset.formatToParts(at).find((part) => part.type === "timeZoneName")?.value ?? "";
  return `${text} (UTC${zone.replace("GMT", "").replace(/([+-])0?(\d+):00/, "$1$2") || "+0"})`;
}

/** What differs from language to language: the decimal sign and the name of a day. */
export function formats(language: string) {
  const day = new Intl.DateTimeFormat(language === "en" ? "en-GB" : language, {
    timeZone: ZONE,
    month: "short",
    day: "numeric",
  });
  // Every digit of the source stays, also the zeros at the end.
  const value = (text: string) => (language === "en" ? text : text.replace(".", ","));
  /** A height from the catalogue, "1075.0" -> "1075". */
  const altitude = (metres: string) => value(metres.replace(/\.0+$/, ""));
  return {
    value,
    altitude,
    height: (metres: string | null) => (metres === null ? null : `${altitude(metres)} m`),
    day: (at: number) => day.format(at),
    /** With the date, unless it is from the same Canary day as ``now``. */
    time: (at: number, now: number) =>
      sameDay(at, now) ? clockText(at) : `${day.format(at)} ${clockText(at)}`,
  };
}

/** Which of the eight winds, from the north clockwise. */
export const windIndex = (degrees: number) => Math.round((((degrees % 360) + 360) % 360) / 45) % 8;
