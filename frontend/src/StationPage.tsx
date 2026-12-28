import type { History, Latest, StationLatest } from "./api";
import { historyUrl, stationUrl } from "./api";
import { Chart } from "./Chart";
import { heightText, listText, timeText, windFrom } from "./format";
import { current, unusable } from "./freshness";
import { useLive } from "./live";
import { DIRECTIONS, MEASUREMENTS, networkOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Page, Picture } from "./Page";
import { sceneOf } from "./scene";
import { Value } from "./Value";

interface Link {
  href: string;
  label: string;
}

export function StationPage({ id, back }: { id: string; back: Link }) {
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
          <h1>Nincs ilyen állomás</h1>
        </header>
      </Page>
    );
  const station = data?.station;
  return (
    <Page visual={<Picture scene={sceneOf(now, station?.altitude_m)} />}>
      <header className="station">
        <Back {...back} />
        <h1>{station?.name ?? "Állomás"}</h1>
        {station && (
          <p>
            {listText(
              heightText(station.altitude_m),
              station.municipality,
              `${networkOf(station).station} (${station.source_name})`,
              station.installed_on && `${station.installed_on.slice(0, 4)} óta`,
            )}
          </p>
        )}
      </header>
      <Notice live={live} />
      {station && !station.clock_proven && (
        <p className="notice">
          Ennek az állomásnak az órája nem igazolt, ezért nem mutatunk tőle mérést.
        </p>
      )}
      {temperature && <Big latest={temperature} now={now} />}
      {stream !== undefined && (
        <Day key={stream} station={id} stream={stream} every={station?.every_minutes ?? 10} />
      )}
      {data && station?.clock_proven && (
        <dl className="sensors">
          {MEASUREMENTS.filter(([alias]) => station.sensors.includes(alias))
            .filter(([alias]) => alias !== "TEMP" || !temperature)
            .map(([alias, label]) => (
              <Sensor
                key={alias}
                label={label}
                latest={measurements.find((m) => m.measurement === alias)}
                now={now}
              />
            ))}
        </dl>
      )}
      {measurements.some((m) => m.measurement === "RAIN") && (
        <p className="source">Az eső a műszer egyetlen, adott időpontú értéke, nem napi összeg.</p>
      )}
      {station && networkOf(station).meaning && (
        <p className="source">{networkOf(station).meaning}</p>
      )}
      {station && <Source stations={[station]} />}
    </Page>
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
      <span>Kanári idő</span>
    </div>
  );
}

const when = (latest: Latest, now: number | null) => {
  const at = Date.parse(latest.observed_at);
  return timeText(at, now ?? at);
};

function Big({ latest, now }: { latest: Latest; now: number | null }) {
  const shown = current(latest, now);
  const notes =
    shown.kind === "value"
      ? [shown.raw ? "nyers" : "ellenőrzött", ...(shown.older ? ["régebbi mérés"] : [])]
      : [];
  // Every digit is shown, so a very long number has to be smaller.
  const size = shown.kind === "value" ? `min(clamp(2.4rem, 11vw, 3.25rem), ${440 / shown.text.length}px)` : 0;
  return (
    <div className="big">
      <span className="main">
        Léghőmérséklet
        {shown.kind === "value" ? (
          <span style={{ fontSize: size }}>
            <Value text={shown.text} unit={shown.unit} />
          </span>
        ) : (
          <span className="absent">{shown.reason}</span>
        )}
      </span>
      <span className="when">
        {shown.kind === "value" ? "mérve" : "utolsó mérés"}
        <strong>{when(latest, now)}</strong>
        {notes.join(", ")}
      </span>
    </div>
  );
}

function Day({ station, stream, every }: { station: string; stream: number; every: number }) {
  const live = useLive<History>(historyUrl(station, stream));
  if (live.data === null)
    return live.failed || live.unknown ? (
      <p className="notice">A mai mérések most nem érhetők el.</p>
    ) : null;
  return (
    <>
      <Chart history={live.data} now={live.now} every={every} />
      {live.failed && (
        <p className="source">
          A grafikon {timeText(Date.parse(live.data.as_of), live.now ?? Date.parse(live.data.as_of))}
          -kor frissült utoljára.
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
  if (!latest)
    return (
      <div>
        <dt>{label}</dt>
        <dd className="absent">nincs betöltött mérés</dd>
      </div>
    );
  const shown = current(latest, now);
  const older = shown.kind === "value" && shown.older;
  return (
    <div>
      <dt>
        {label}, {when(latest, now)}
        {older && ", régebbi"}
        {shown.kind === "value" && !shown.raw && ", ellenőrzött"}
      </dt>
      {shown.kind === "value" ? (
        <dd>
          <Value text={shown.text} unit={shown.unit} />
          {DIRECTIONS.includes(latest.measurement) && <Arrow text={shown.text} />}
        </dd>
      ) : (
        <dd className="absent">{shown.reason}</dd>
      )}
    </div>
  );
}

/** Points where the wind goes. The value itself says where it comes from. */
function Arrow({ text }: { text: string }) {
  const degrees = Number(text);
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      role="img"
      aria-label={windFrom(degrees)}
    >
      <path d="M12 21V3M6 9l6-6 6 6" transform={`rotate(${degrees + 180} 12 12)`} />
    </svg>
  );
}
