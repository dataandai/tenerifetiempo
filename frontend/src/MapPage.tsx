import { type PointerEvent, useLayoutEffect, useMemo, useRef, useState } from "react";
import { type Latest, type Snapshot, type Station, snapshotUrl } from "./api";
import coast from "./coast.json";
import { heightText, listText, timeText, valueText } from "./format";
import { current, unusable } from "./freshness";
import { distanceText, grouped, metresBetween, type Place, toPlace, toPlane, type XY } from "./geo";
import { useLive } from "./live";
import { networkOf } from "./networks";
import { Notice, Source } from "./Notice";
import { Value } from "./Value";

/** The space of one marker: the point, its number and its time. */
export const BOX = { width: 50, height: 48 };
export const SQUARE = 44; // of a group
const HEIGHT = 360;
export const CLOSEST = 80; // pixels per kilometre
const DRAG = 8;

const OUTLINE = `M${coast.line
  .map(([lon, lat]) => toPlane({ lon: lon!, lat: lat! }))
  .map(({ x, y }) => `${x.toFixed(3)} ${y.toFixed(3)}`)
  .join("L")}Z`;
const EDGE = (() => {
  const all = coast.line.map(([lon, lat]) => toPlane({ lon: lon!, lat: lat! }));
  const xs = all.map((p) => p.x);
  const ys = all.map((p) => p.y);
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) };
})();

interface Site extends XY {
  station: Station;
  latest: Latest | null;
  place: Place;
}
/** What the middle of the map shows and how large. ``zoom`` 1 is the whole island. */
interface View extends XY {
  zoom: number;
}
type Choice =
  | { kind: "station"; id: string }
  | { kind: "group"; ids: string[] }
  | { kind: "place"; place: Place; mine: boolean };

const WHOLE: View = { x: (EDGE.left + EDGE.right) / 2, y: (EDGE.top + EDGE.bottom) / 2, zoom: 1 };
// Kept while the app is open, so that the way back from a station leads to the same place.
let kept: { view: View; choice: Choice | null } = { view: WHOLE, choice: null };

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

export function MapPage() {
  const live = useLive<Snapshot>(snapshotUrl);
  const [view, setView] = useState(kept.view);
  const [choice, setChoice] = useState(kept.choice);
  const [asking, setAsking] = useState<"" | "waiting" | "refused">("");
  kept = { view, choice };

  const sites = useMemo<Site[]>(
    () =>
      (live.data?.stations ?? []).map(({ station, latest }) => {
        const place = { lat: Number(station.latitude), lon: Number(station.longitude) };
        // Here once for the marker, the count, the lists and the nearest one.
        const known = unusable(station, "TEMP") === null ? latest : null;
        return { station, latest: known, place, ...toPlane(place) };
      }),
    [live.data],
  );

  function locate() {
    setAsking("waiting");
    if (!navigator.geolocation) return setAsking("refused");
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const place = { lat: coords.latitude, lon: coords.longitude };
        const at = toPlane(place);
        setAsking("");
        setChoice({ kind: "place", place, mine: true });
        if (at.x > EDGE.left && at.x < EDGE.right && at.y > EDGE.top && at.y < EDGE.bottom)
          setView((old) => ({ ...at, zoom: Math.max(old.zoom, 3) }));
      },
      () => setAsking("refused"),
      { timeout: 15_000, maximumAge: 60_000 },
    );
  }

  return (
    <main className="page">
      <header className="title">
        <h1>Ahol műszer áll</h1>
        <p>Léghőmérséklet, °C. A pontok között nincs adat.</p>
      </header>
      <Notice live={live} />
      {sites.length > 0 && (
        <>
          <Island
            sites={sites}
            now={live.now}
            view={view}
            setView={setView}
            choice={choice}
            setChoice={setChoice}
          />
          <div className="card" aria-live="polite">
            <Card choice={choice} sites={sites} now={live.now} />
          </div>
          <ul className="legend">
            <li><i className="full" />mért érték</li>
            <li><i className="aged" />régebbi mérés</li>
            <li><i className="empty" />nincs friss érték</li>
            <li><i className="many">5</i>ennyi állomás</li>
          </ul>
          <div className="locate">
            <button type="button" onClick={locate} disabled={asking === "waiting"}>
              Hol vagyok?
            </button>
            <span className="small" role="status">
              {asking === "refused"
                ? "A helyzeted nem érhető el. A térkép enélkül is működik."
                : asking === "waiting"
                  ? "Helyzet lekérése…"
                  : "A helyzeted a készüléken marad."}
            </span>
          </div>
        </>
      )}
      {sites.length > 0 && <Source stations={sites.map((s) => s.station)} />}
      <p className="source">
        Partvonal: ©{" "}
        <a className="inline" href="https://www.openstreetmap.org/copyright" rel="noreferrer">
          OpenStreetMap közreműködői
        </a>
        , ODbL
      </p>
    </main>
  );
}

interface IslandProps {
  sites: Site[];
  now: number | null;
  view: View;
  setView: (change: (old: View) => View) => void;
  choice: Choice | null;
  setChoice: (choice: Choice | null) => void;
}

function Island({ sites, now, view, setView, choice, setChoice }: IslandProps) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(360);
  useLayoutEffect(() => {
    const measure = () => setWidth(box.current?.clientWidth || 360);
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);

  // Room for the marker of a station on the very shore.
  const whole = Math.min(
    (width - BOX.width) / (EDGE.right - EDGE.left),
    (HEIGHT - 2 * BOX.height) / (EDGE.bottom - EDGE.top),
  );
  const closest = CLOSEST / whole;
  const scale = whole * view.zoom;
  const toScreen = ({ x, y }: XY): XY => ({
    x: width / 2 + (x - view.x) * scale,
    y: HEIGHT / 2 + (y - view.y) * scale,
  });
  const fromScreen = ({ x, y }: XY): XY => ({
    x: view.x + (x - width / 2) / scale,
    y: view.y + (y - HEIGHT / 2) / scale,
  });
  const allowed = (next: View): View => ({
    x: clamp(next.x, EDGE.left, EDGE.right),
    y: clamp(next.y, EDGE.top, EDGE.bottom),
    zoom: clamp(next.zoom, 1, closest),
  });
  const zoomBy = (factor: number) =>
    setView((old) => {
      const next = allowed({ ...old, zoom: old.zoom * factor });
      return next.zoom === 1 ? WHOLE : next;
    });

  // Dragging and pinching. A finger that stayed in place is a tap, see onClick.
  const fingers = useRef(new Map<number, XY>());
  const start = useRef<XY>({ x: 0, y: 0 });
  const dragged = useRef(false);

  function down(event: PointerEvent) {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    if (fingers.current.size === 0) {
      dragged.current = false;
      start.current = { x: event.clientX, y: event.clientY };
    }
    fingers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
  }
  function move(event: PointerEvent) {
    const from = fingers.current.get(event.pointerId);
    if (!from) return;
    const to = { x: event.clientX, y: event.clientY };
    if (!dragged.current) {
      const far = Math.hypot(to.x - start.current.x, to.y - start.current.y) >= DRAG;
      if (!far && fingers.current.size < 2) return;
      dragged.current = true;
    }
    box.current?.setPointerCapture(event.pointerId);
    const other = [...fingers.current].find(([id]) => id !== event.pointerId)?.[1];
    fingers.current.set(event.pointerId, to);
    const frame = box.current!.getBoundingClientRect();
    setView((old) => {
      const size = whole * old.zoom;
      if (!other)
        return allowed({ ...old, x: old.x - (to.x - from.x) / size, y: old.y - (to.y - from.y) / size });
      const apart = (p: XY) => Math.max(Math.hypot(p.x - other.x, p.y - other.y), 1);
      const zoom = clamp((old.zoom * apart(to)) / apart(from), 1, closest);
      const middle = (p: XY) => ({
        x: (p.x + other.x) / 2 - frame.left - width / 2,
        y: (p.y + other.y) / 2 - frame.top - HEIGHT / 2,
      });
      // The ground between the fingers stays between them.
      return allowed({
        x: old.x + middle(from).x / size - middle(to).x / (whole * zoom),
        y: old.y + middle(from).y / size - middle(to).y / (whole * zoom),
        zoom,
      });
    });
  }
  function up(event: PointerEvent) {
    fingers.current.delete(event.pointerId);
    // After the click that ends a drag. A later click by keyboard counts again.
    if (fingers.current.size === 0) setTimeout(() => (dragged.current = false), 50);
  }

  const pick = (point: XY) =>
    setChoice({ kind: "place", place: toPlace(fromScreen(point)), mine: false });

  const markers = grouped(
    sites.map((site) => ({ ...site, ...toScreen(site) })),
    BOX,
    SQUARE,
  );
  const visible = markers.filter(
    ({ x, y }) => x > -BOX.width && x < width + BOX.width && y > -BOX.height && y < HEIGHT + 12,
  );
  const near = choice?.kind === "place" ? nearest(choice.place, sites) : null;
  const from = choice?.kind === "place" ? toScreen(toPlane(choice.place)) : null;
  const to = near && toScreen(near.site);
  const chosen = choice?.kind === "station" ? choice.id : near?.site.station.station;

  return (
    <div
      ref={box}
      className="map"
      role="group"
      tabIndex={0}
      aria-label="Tenerife térképe. Nyilakkal mozgatható, plusz és mínusz a nagyítás, Enter a térkép közepéhez legközelebbi állomás."
      style={{ height: HEIGHT }}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onClick={(event) => {
        if (dragged.current) return;
        const frame = event.currentTarget.getBoundingClientRect();
        pick({ x: event.clientX - frame.left, y: event.clientY - frame.top });
      }}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        const step = 60 / scale;
        const moves: Record<string, () => void> = {
          ArrowLeft: () => setView((old) => allowed({ ...old, x: old.x - step })),
          ArrowRight: () => setView((old) => allowed({ ...old, x: old.x + step })),
          ArrowUp: () => setView((old) => allowed({ ...old, y: old.y - step })),
          ArrowDown: () => setView((old) => allowed({ ...old, y: old.y + step })),
          "+": () => zoomBy(1.6),
          "-": () => zoomBy(1 / 1.6),
          Enter: () => pick({ x: width / 2, y: HEIGHT / 2 }),
        };
        const act = moves[event.key];
        if (!act) return;
        event.preventDefault();
        act();
      }}
    >
      <svg width={width} height={HEIGHT} aria-hidden="true">
        <path
          d={OUTLINE}
          className="land"
          transform={`translate(${width / 2 - view.x * scale} ${HEIGHT / 2 - view.y * scale}) scale(${scale})`}
        />
        {from && to && (
          <>
            <line x1={from.x} y1={from.y} x2={to.x} y2={to.y} className="toward" />
            <circle cx={from.x} cy={from.y} r="7" className="tapped" />
          </>
        )}
      </svg>
      {visible.map(({ x, y, members }) => {
        const [only] = members;
        const size = members.length > 1 ? { width: SQUARE, height: SQUARE } : BOX;
        const style = { left: x - size.width / 2, top: y - 10, ...size };
        if (members.length > 1 || !only) {
          const ids = members.map((m) => m.station.station);
          return (
            <button
              key={ids.join()}
              type="button"
              className="marker group"
              style={style}
              aria-label={`${members.length} állomás, nagyítás`}
              onClick={(event) => {
                event.stopPropagation();
                if (dragged.current) return;
                setChoice({ kind: "group", ids });
                setView((old) => allowed(around(sites.filter((s) => ids.includes(s.station.station)), old)));
              }}
            >
              <b>{members.length}</b>
            </button>
          );
        }
        const { station, latest } = only;
        const shown = latest && current(latest, now);
        const value = shown?.kind === "value" ? shown : null;
        const time = latest && timeText(Date.parse(latest.observed_at), now ?? 0);
        const look = value === null ? "empty" : value.older ? "aged" : "full";
        return (
          <button
            key={station.station}
            type="button"
            className={`marker ${station.station === chosen ? "chosen" : ""}`}
            style={style}
            onClick={(event) => {
              event.stopPropagation();
              if (!dragged.current) setChoice({ kind: "station", id: station.station });
            }}
          >
            <i className={look} />
            <span className="spoken">{station.name}, </span>
            {value ? (
              <>
                <b>{valueText(value.text)}</b>
                <span className="spoken"> °C, </span>
                <small>{time}</small>
                {value.older && <span className="spoken">, régebbi mérés</span>}
              </>
            ) : (
              <span className="spoken">nincs friss érték</span>
            )}
          </button>
        );
      })}
      <div className="zoom" onClick={(event) => event.stopPropagation()}>
        <button type="button" aria-label="Nagyítás" onClick={() => zoomBy(1.6)}>+</button>
        <button type="button" aria-label="Kicsinyítés" onClick={() => zoomBy(1 / 1.6)}>−</button>
        <button type="button" aria-label="Egész sziget" onClick={() => setView(() => WHOLE)}>⤢</button>
      </div>
    </div>
  );

  /** Shows these stations as large as possible, but never smaller than now. */
  function around(found: Site[], old: View): View {
    const xs = found.map((s) => s.x);
    const ys = found.map((s) => s.y);
    const [left, right] = [Math.min(...xs), Math.max(...xs)];
    const [top, bottom] = [Math.min(...ys), Math.max(...ys)];
    const fit = Math.min(
      (width - 2 * BOX.width) / Math.max(right - left, 0.1),
      (HEIGHT - 2 * BOX.height) / Math.max(bottom - top, 0.1),
    );
    return { x: (left + right) / 2, y: (top + bottom) / 2, zoom: Math.max(fit / whole, old.zoom * 1.6) };
  }
}

/** The nearest instrument, whether or not it has a fresh value. */
export function nearest<T extends { place: Place }>(place: Place, sites: T[]) {
  let best: { site: T; metres: number } | null = null;
  for (const site of sites) {
    const metres = metresBetween(place, site.place);
    if (best === null || metres < best.metres) best = { site, metres };
  }
  return best;
}

function Card({ choice, sites, now }: { choice: Choice | null; sites: Site[]; now: number | null }) {
  if (choice === null) {
    const shown = sites.filter((s) => s.latest && current(s.latest, now).kind === "value").length;
    return (
      <p>
        <strong>{sites.length} állomás.</strong> Most {shown} mutat hőmérsékletet. Koppints egy
        pontra vagy üres helyre.
      </p>
    );
  }
  if (choice.kind === "group")
    return (
      <>
        <strong>{choice.ids.length} állomás</strong>
        <ul>
          {sites
            .filter((s) => choice.ids.includes(s.station.station))
            .map((s) => (
              <li key={s.station.station}>
                <a href={`#/allomas/${s.station.station}`}>
                  <Line site={s} now={now} />
                </a>
              </li>
            ))}
        </ul>
      </>
    );
  if (choice.kind === "place") {
    const found = nearest(choice.place, sites);
    if (!found) return null;
    return (
      <>
        <strong>{choice.mine ? "Itt vagy. Ezen a ponton nincs műszer" : "Itt nincs műszer"}</strong>
        <span className="small">Legközelebbi állomás, légvonalban {distanceText(found.metres)}:</span>
        <a href={`#/allomas/${found.site.station.station}`}>
          <Line site={found.site} now={now} />
        </a>
      </>
    );
  }
  const site = sites.find((s) => s.station.station === choice.id);
  return site ? (
    <a href={`#/allomas/${site.station.station}`}>
      <Line site={site} now={now} />
    </a>
  ) : null;
}

function Line({ site: { station, latest }, now }: { site: Site; now: number | null }) {
  const shown = latest && current(latest, now);
  const reason =
    unusable(station, "TEMP") ??
    (shown?.kind === "none" ? shown.reason : "nincs betöltött mérés");
  return (
    <>
      <span className="where">
        <span className="name">{station.name}</span>
        <span className="small">
          {listText(
            station.municipality ?? networkOf(station).station,
            heightText(station.altitude_m),
            latest &&
              timeText(Date.parse(latest.observed_at), now ?? Date.parse(latest.observed_at)),
          )}
        </span>
        {shown?.kind === "value" && (
          <span className="small">
            {[shown.raw ? "nyers" : "ellenőrzött", ...(shown.older ? ["régebbi mérés"] : [])].join(", ")}
          </span>
        )}
      </span>
      {shown?.kind === "value" ? (
        <Value text={shown.text} unit={shown.unit} />
      ) : (
        <span className="absent">{reason}</span>
      )}
    </>
  );
}
