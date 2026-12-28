import type { History, Latest, StationLatest } from "./api";
import { historyUrl, stationUrl } from "./api";
import { Chart } from "./Chart";
import { toggle, useFavourites } from "./favourites";
import { listText, windIndex } from "./format";
import { current, unusable } from "./freshness";
import { useWords, type Words } from "./language";
import type { Note } from "./Line";
import { useLive } from "./live";
import { DIRECTIONS, MEASUREMENTS, networkOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Clock, Page, Picture } from "./Page";
import { sceneOf } from "./scene";
import { Value } from "./Value";

interface Link {
  href: string;
  label: string;
}

export function StationPage({ id, back }: { id: string; back: Link }) {
  const { t, f } = useWords();
  const live = useLive<StationLatest>(stationUrl(id));
  const { data, now } = live;
  const measurements = (data?.measurements ?? []).filter(
    (m) => unusable(data!.station, m.measurement) === null,
  );
  const temperature = measurements.find((m) => m.measurement === "TEMP");
  const stream = temperature?.stream_id;
  if (live.unknown && data === null)
    return (
      <Page visual={<Picture scene={sceneOf(null)} />}>
        <header className="station">
          <Back {...back} />
          <h1>{t.noStation}</h1>
        </header>
      </Page>
    );
  const station = data?.station;
  const network = station && t.networks[networkOf(station)];
  return (
    <Page visual={<Picture scene={sceneOf(now, station?.altitude_m)} />}>
      <header className="station">
        <Back {...back} />
        <div className="named">
          <h1>{station?.name ?? t.station}</h1>
          {station && <Star id={station.station} />}
        </div>
        {station && (
          <p>
            {listText(
              f.height(station.altitude_m),
              station.municipality,
              `${network!.station} (${station.source_name})`,
              station.installed_on && t.since(station.installed_on.slice(0, 4)),
            )}
          </p>
        )}
      </header>
      <Notice live={live} />
      {station && !station.clock_proven && (
        <p className="notice">{t.clockUnproven}</p>
      )}
      {temperature && <Big latest={temperature} now={now} />}
      {stream !== undefined && (
        <Day key={stream} station={id} stream={stream} every={station?.every_minutes ?? 10} />
      )}
      {data && station?.clock_proven && (
        <dl className="sensors">
          {MEASUREMENTS.filter((alias) => station.sensors.includes(alias))
            .filter((alias) => alias !== "TEMP" || !temperature)
            .map((alias) => (
              <Sensor
                key={alias}
                label={t.measurements[alias]}
                latest={measurements.find((m) => m.measurement === alias)}
                now={now}
              />
            ))}
        </dl>
      )}
      {measurements.some((m) => m.measurement === "RAIN") && (
        <p className="source">{t.oneRain}</p>
      )}
      {network?.meaning && <p className="source">{network.meaning}</p>}
      {station && <Source stations={[station]} />}
    </Page>
  );
}

/** Of 24 by 24. */
export const STAR = "M12 2.5l2.9 6.2 6.6.8-4.9 4.6 1.3 6.7L12 17.5l-5.9 3.3 1.3-6.7L2.5 9.5l6.6-.8Z";

function Star({ id }: { id: string }) {
  const { t } = useWords();
  const { ids, kept } = useFavourites();
  const chosen = ids.includes(id);
  return (
    <>
      <button type="button" className="star" aria-pressed={chosen} aria-label={t.favourite} onClick={() => toggle(id)}>
        <svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true">
          <path d={STAR} />
        </svg>
      </button>
      {chosen && !kept && (
        <p className="notice" role="status">
          {t.favouritesNotKept}
        </p>
      )}
    </>
  );
}

function Back({ href, label }: Link) {
  return (
    <div className="meta">
      <a className="back" href={href}>
        <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
          <path d="M11 3L5 9l6 6" />
        </svg>
        {label}
      </a>
      <Clock />
    </div>
  );
}

const when = (f: Words["f"], latest: Latest, now: number | null) => {
  const at = Date.parse(latest.observed_at);
  return f.time(at, now ?? at);
};

function Big({ latest, now }: { latest: Latest; now: number | null }) {
  const { t, f } = useWords();
  const shown = current(latest, now);
  const notes: Note[] =
    shown.kind === "value" ? [shown.raw ? "raw" : "checked", ...(shown.older ? (["older"] as const) : [])] : [];
  // Every digit is shown, so a very long number has to be smaller.
  const size = shown.kind === "value" ? `min(clamp(2.4rem, 11vw, 3.25rem), ${440 / shown.text.length}px)` : 0;
  return (
    <div className="big">
      <span className="main">
        {t.temperature}
        {shown.kind === "value" ? (
          <span style={{ fontSize: size }}>
            <Value text={shown.text} unit={shown.unit} />
          </span>
        ) : (
          <span className="absent">{t.reasons[shown.reason]}</span>
        )}
      </span>
      <span className="when">
        {shown.kind === "value" ? t.measured : t.lastReading}
        <strong>{when(f, latest, now)}</strong>
        {notes.map((note) => t.notes[note]).join(", ")}
      </span>
    </div>
  );
}

function Day({ station, stream, every }: { station: string; stream: number; every: number }) {
  const { t, f } = useWords();
  const live = useLive<History>(historyUrl(station, stream));
  if (live.data === null)
    return live.failed || live.unknown ? (
      <p className="notice">{t.noHistory}</p>
    ) : null;
  return (
    <>
      <Chart history={live.data} now={live.now} every={every} />
      {live.failed && (
        <p className="source">
          {t.chartFrom(f.time(Date.parse(live.data.as_of), live.now ?? Date.parse(live.data.as_of)))}
        </p>
      )}
    </>
  );
}

function Sensor({
  label,
  latest,
  now,
}: {
  label: string;
  latest: Latest | undefined;
  now: number | null;
}) {
  const { t, f } = useWords();
  if (!latest)
    return (
      <div>
        <dt>{label}</dt>
        <dd className="absent">{t.reasons.not_loaded}</dd>
      </div>
    );
  const shown = current(latest, now);
  const older = shown.kind === "value" && shown.older;
  return (
    <div>
      <dt>
        {label}, {when(f, latest, now)}
        {older && `, ${t.notes.older}`}
        {shown.kind === "value" && !shown.raw && `, ${t.notes.checked}`}
      </dt>
      {shown.kind === "value" ? (
        <dd>
          <Value text={shown.text} unit={shown.unit} />
          {DIRECTIONS.includes(latest.measurement) && <Arrow text={shown.text} />}
        </dd>
      ) : (
        <dd className="absent">{t.reasons[shown.reason]}</dd>
      )}
    </div>
  );
}

/** Points where the wind goes. The value itself says where it comes from. */
function Arrow({ text }: { text: string }) {
  const { t } = useWords();
  const degrees = Number(text);
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      role="img"
      aria-label={t.windFrom(t.winds[windIndex(degrees)]!)}
    >
      <path d="M12 21V3M6 9l6-6 6 6" transform={`rotate(${degrees + 180} 12 12)`} />
    </svg>
  );
}
