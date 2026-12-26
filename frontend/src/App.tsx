import { useEffect, useSyncExternalStore } from "react";
import { StationPage } from "./StationPage";
import { ValleyPage } from "./ValleyPage";

/** The page of an empty address. Ádám may want the nearest station here later. */
const START = "#/volgy";

const subscribe = (changed: () => void) => {
  window.addEventListener("hashchange", changed);
  return () => window.removeEventListener("hashchange", changed);
};
const address = () => (/^#?\/?$/.test(location.hash) ? START : location.hash);

export function App() {
  const hash = useSyncExternalStore(subscribe, address);
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [hash]);
  const station = /^#\/allomas\/([0-9]{1,9})$/.exec(hash)?.[1];
  return station ? <StationPage key={station} id={station} /> : <ValleyPage />;
}
