/** Who measures, and what may be shown. The words for it are in texts/. */

import type { Station } from "./api";
import type { Texts } from "./texts/es";

export type Network = keyof Texts["networks"];
type Measurement = keyof Texts["measurements"];

const SITES: Record<Network, string> = {
  cabildo: "datos.tenerife.es",
  aemet: "opendata.aemet.es",
  metar: "aviationweather.gov",
  air: "gobiernodecanarias.org",
};
export const siteOf = (network: Network) => SITES[network];

export const networkOf = ({ provider }: Pick<Station, "provider">): Network =>
  provider !== undefined && Object.hasOwn(SITES, provider) ? (provider as Network) : "cabildo";

/** Each network once, in the order above. */
export function networksOf(stations: Pick<Station, "provider">[]): Network[] {
  const found = new Set(stations.map(networkOf));
  return (Object.keys(SITES) as Network[]).filter((network) => found.has(network));
}

/** In the order of the station page. A quantity that is not here is not shown. */
export const MEASUREMENTS: Measurement[] = [
  "TEMP",
  "TEMP_MIN_1H",
  "TEMP_MAX_1H",
  "HUM",
  "RAIN",
  "RAIN_1H",
  "RAIN_1H_DISDROMETER",
  "WSP",
  "WDR",
  "GUST",
  "GUST_1H",
  "GUST_DIR_1H",
  "RAD",
  "PRES",
  "VIS",
  "TEMP_SURFACE",
  "TEMP_SOIL_5CM",
  "TEMP_SOIL_20CM",
  "PM10",
  "PM25",
  "PM1",
  "O3",
  "NO2",
  "NO",
  "SO2",
  "CO",
  "BENZENE",
  "TOLUENE",
  "XYLENE",
  "TRS",
];
export const DIRECTIONS = ["WDR", "GUST_DIR_1H"];
