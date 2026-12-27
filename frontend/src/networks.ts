/** Who measures, how often, and what each measurement is called. */

import type { Station } from "./api";

interface Network {
  /** After the place: "2368,93 m, AEMET-állomás". */
  station: string;
  /** In a row of the valley. Null: the Cabildo's, as most of them are. */
  short: string | null;
  /** What a number of this network means, where it differs from the Cabildo's. */
  meaning: string | null;
  source: string;
  site: string;
  terms: string;
}

const CABILDO: Network = {
  station: "Cabildo-állomás",
  short: null,
  meaning: null,
  source: "Cabildo de Tenerife",
  site: "datos.tenerife.es",
  terms: "CC BY",
};
const NETWORKS: Record<string, Network> = {
  cabildo: CABILDO,
  aemet: {
    station: "AEMET-állomás",
    short: "AEMET",
    meaning: "Óránként egy mérés, 30–40 perccel később jelenik meg.",
    source: "© AEMET",
    site: "opendata.aemet.es",
    terms: "a spanyol meteorológiai szolgálat adata",
  },
  metar: {
    station: "repülőtéri jelentés",
    short: "METAR",
    meaning: "Félóránként egy jelentés, egész fokra és egész csomóra kerekítve adják ki.",
    source: "repülőtéri METAR, NOAA/NWS",
    site: "aviationweather.gov",
    terms: "nyilvánosan elérhető jelentés",
  },
  air: {
    station: "légszennyezettség-mérő állomás",
    short: "levegőminőség",
    meaning: "Órás átlagok, nem pillanatnyi értékek.",
    source: "Gobierno de Canarias, levegőminőség",
    site: "gobiernodecanarias.org",
    terms: "csak saját használatra",
  },
};

export const networkOf = (station: Pick<Station, "provider">): Network =>
  NETWORKS[station.provider ?? "cabildo"] ?? CABILDO;

/** Each network once, in the order above. */
export function networksOf(stations: Pick<Station, "provider">[]): Network[] {
  const found = new Set(stations.map(networkOf));
  return Object.values(NETWORKS).filter((network) => found.has(network));
}

/** In the order of the station page. A quantity that is not here is not shown. */
export const MEASUREMENTS: [string, string][] = [
  ["TEMP", "Léghőmérséklet"],
  ["TEMP_MIN_1H", "Az óra legkisebb hőmérséklete"],
  ["TEMP_MAX_1H", "Az óra legnagyobb hőmérséklete"],
  ["HUM", "Páratartalom"],
  ["RAIN", "Eső"],
  ["RAIN_1H", "Eső egy óra alatt"],
  ["RAIN_1H_DISDROMETER", "Eső egy óra alatt, cseppmérővel"],
  ["WSP", "Szél"],
  ["WDR", "Szélirány"],
  ["GUST", "Széllökés"],
  ["GUST_1H", "Az óra legerősebb széllökése"],
  ["GUST_DIR_1H", "A széllökés iránya"],
  ["RAD", "Napsugárzás"],
  ["PRES", "Légnyomás a műszer magasságában"],
  ["VIS", "Látótávolság"],
  ["TEMP_SURFACE", "Hőmérséklet a talaj fölött"],
  ["TEMP_SOIL_5CM", "Talajhőmérséklet, 5 cm"],
  ["TEMP_SOIL_20CM", "Talajhőmérséklet, 20 cm"],
  ["PM10", "Szálló por, PM10"],
  ["PM25", "Szálló por, PM2,5"],
  ["PM1", "Szálló por, PM1"],
  ["O3", "Ózon"],
  ["NO2", "Nitrogén-dioxid"],
  ["NO", "Nitrogén-monoxid"],
  ["SO2", "Kén-dioxid"],
  ["CO", "Szén-monoxid"],
  ["BENZENE", "Benzol"],
  ["TOLUENE", "Toluol"],
  ["XYLENE", "m- és p-xilol"],
  ["TRS", "Redukált kénvegyületek"],
];
export const DIRECTIONS = ["WDR", "GUST_DIR_1H"];
