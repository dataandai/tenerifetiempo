import { useEffect, useSyncExternalStore } from "react";
import roseta from "./assets/roseta.svg";
import { MapPage } from "./MapPage";
import { StationPage } from "./StationPage";
import { ValleyPage } from "./ValleyPage";

const LISTS = {
  "#/volgy": {
    label: "Völgy",
    page: ValleyPage,
    icon: "M1 20 9 5l4 7 3-5 7 13ZM6 11l3 2 3-2",
  },
  "#/terkep": {
    label: "Térkép",
    page: MapPage,
    icon: "M2 5l7-3 6 3 7-3v17l-7 3-6-3-7 3ZM9 2v17M15 5v17",
  },
};
type List = keyof typeof LISTS;

/** The page of an empty address. Ádám may want the nearest station here later. */
const START: List = "#/volgy";

const subscribe = (changed: () => void) => {
  window.addEventListener("hashchange", changed);
  return () => window.removeEventListener("hashchange", changed);
};
const address = () => location.hash;

// Where a station page leads back to.
let last: List = START;

export function App() {
  const hash = useSyncExternalStore(subscribe, address);
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [hash]);
  const station = /^#\/allomas\/([0-9]{1,9}|[a-z]{1,9}-[0-9A-Z]{1,9})$/.exec(hash)?.[1];
  if (!station) last = hash in LISTS ? (hash as List) : START;
  const Page = LISTS[last].page;
  return (
    <div className="shell">
      <header className="top">
        <span className="brand">
          <img src={roseta} alt="" width="35" height="35" />
          TenerifeTiempo
        </span>
      </header>
      {station ? (
        <StationPage key={station} id={station} back={{ href: last, label: LISTS[last].label }} />
      ) : (
        <Page />
      )}
      <nav className="tabs" aria-label="Nézetek">
        {(Object.keys(LISTS) as List[]).map((href) => (
          <a key={href} href={href} aria-current={href !== last ? undefined : station ? "true" : "page"}>
            <svg width="21" height="21" viewBox="0 0 24 24" aria-hidden="true">
              <path d={LISTS[href].icon} />
            </svg>
            {LISTS[href].label}
          </a>
        ))}
      </nav>
    </div>
  );
}
