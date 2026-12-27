import { useEffect, useSyncExternalStore } from "react";
import { MapPage } from "./MapPage";
import { StationPage } from "./StationPage";
import { ValleyPage } from "./ValleyPage";

const LISTS = {
  "#/volgy": { label: "Völgy", back: "Orotava-völgy", page: ValleyPage },
  "#/terkep": { label: "Térkép", back: "Térkép", page: MapPage },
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
    <>
      {station ? (
        <StationPage key={station} id={station} back={{ href: last, label: LISTS[last].back }} />
      ) : (
        <Page />
      )}
      <nav aria-label="Nézetek">
        {(Object.keys(LISTS) as List[]).map((href) => (
          <a key={href} href={href} aria-current={!station && href === last ? "page" : undefined}>
            <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
              {href === "#/volgy" ? (
                <path d="M5 2v18M5 5h4M5 11h4M5 17h4M13 5h6M13 11h6M13 17h6" />
              ) : (
                <path d="M3 7a3 3 0 1 0 6 0a3 3 0 1 0-6 0M14 5a2 2 0 1 0 4 0a2 2 0 1 0-4 0M11 15a3 3 0 1 0 6 0a3 3 0 1 0-6 0" />
              )}
            </svg>
            {LISTS[href].label}
          </a>
        ))}
      </nav>
    </>
  );
}
