/** The keys of every language are the keys of this one, see ``Texts``. */
const es = {
  title: "TenerifeTiempo – tiempo medido",
  language: "Idioma",
  close: "Cerrar",
  views: "Vistas",
  valley: "Valle",
  map: "Mapa",
  favourites: "Favoritos",
  canaryTime: "Hora canaria",

  valleyTitle: "Valle de La Orotava",
  temperature: "Temperatura del aire",
  stations: (n: number) => (n === 1 ? "1 estación" : `${n} estaciones`),
  which: "Qué medición se muestra",
  now: "Ahora",
  lowest: "Mín. hoy",
  highest: "Máx. hoy",
  incompleteDay:
    "Día incompleto: el extremo procede de las mediciones recibidas; una medición ausente pudo ser más baja o más alta.",
  hourlyExtreme: (network: string) =>
    `${network}: el extremo procede de mediciones horarias; entre dos mediciones pudo haber un valor más bajo o más alto.`,

  /** Why there is no number. */
  reasons: {
    conflict: "mediciones contradictorias",
    withdrawn: "medición retirada",
    clock_unknown: "hora incierta",
    future: "hora errónea",
    not_fresh: "sin medición reciente",
    no_thermometer: "no tiene termómetro",
    no_sensor: "no tiene este sensor",
    clock_unproven: "su reloj no está verificado",
    no_reading: "sin medición",
    none_today: "sin medición hoy",
    not_loaded: "sin mediciones cargadas",
    source_empty: "el instrumento no dio ningún valor",
    not_received: "no llegó la medición",
  },
  /** What to know about a number. */
  notes: {
    raw: "sin validar",
    checked: "validado",
    older: "medición anterior",
    incomplete: "día incompleto",
  },

  loading: "Cargando…",
  noService: "El servicio de mediciones no está disponible. No hay datos guardados.",
  clockChanged:
    "El reloj del dispositivo ha cambiado y no se conoce la antigüedad de las mediciones. Esperando datos nuevos.",
  offline: (time: string) =>
    `Sin conexión. Última actualización: ${time}. El estado de las estaciones también es de entonces.`,
  source: "Fuente",
  sourceNote: "El proveedor aún no ha validado los valores marcados como «sin validar». Las horas son hora canaria.",

  station: "Estación",
  noStation: "No existe esa estación",
  since: (year: string) => `desde ${year}`,
  clockUnproven: "El reloj de esta estación no está verificado, por eso no mostramos sus mediciones.",
  oneRain: "La lluvia es un único valor del instrumento en ese momento, no el total del día.",
  measured: "medido",
  lastReading: "última medición",
  noHistory: "Las mediciones de hoy no están disponibles ahora.",
  chartFrom: (time: string) => `Última actualización del gráfico: ${time}.`,
  winds: ["norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste"],
  windFrom: (wind: string) => `viento del ${wind}`,

  chartToday: (minutes: number) =>
    `Mediciones de hoy, ${minutes === 60 ? "cada hora" : minutes === 30 ? "cada media hora" : `cada ${minutes} minutos`}`,
  chartOf: (day: string) => `Mediciones del ${day}`,
  noChart: "No hay mediciones de este día para el gráfico.",
  chartSummary: (n: number, low: string, lowAt: string, high: string, highAt: string) =>
    `${n === 1 ? "1 valor medido" : `${n} valores medidos`}. Mínimo ${low} a las ${lowAt}, máximo ${high} a las ${highAt}.`,
  chartLowest: "Mínimo",
  chartHighest: "Máximo",
  gaps: (n: number) =>
    `De las mediciones recibidas. ${n === 1 ? "En 1 momento no hay valor" : `En ${n} momentos no hay valor`}; ahí el gráfico está vacío.`,

  mapTitle: "Donde hay instrumentos",
  mapNote: "Temperatura del aire, °C. No hay datos entre los puntos.",
  mapLabel:
    "Mapa de Tenerife. Se mueve con las flechas, más y menos cambian el zoom, Intro elige la estación más cercana al centro del mapa.",
  zoomIn: "Acercar",
  zoomOut: "Alejar",
  wholeIsland: "Toda la isla",
  group: (n: number) => `${n} estaciones, acercar`,
  legendFull: "valor medido",
  legendOlder: "medición anterior",
  legendEmpty: "sin valor reciente",
  legendMany: "número de estaciones",
  mapHint: (n: number) =>
    `${n === 1 ? "Ahora 1 muestra" : `Ahora ${n} muestran`} temperatura. Toca un punto o un lugar vacío.`,
  noInstrument: "Aquí no hay ningún instrumento",
  youAreHere: "Estás aquí. En este punto no hay ningún instrumento",
  nearest: (distance: string) => `Estación más cercana, en línea recta a ${distance}:`,
  whereAmI: "¿Dónde estoy?",
  whereRefused: "Tu ubicación no está disponible. El mapa funciona igualmente.",
  whereWaiting: "Buscando tu ubicación…",
  wherePrivate: "Tu ubicación no sale del dispositivo.",
  coastline: "Línea de costa",
  osm: "colaboradores de OpenStreetMap",

  noFavourites: "Aún no hay favoritos. Abre una estación y toca la estrella junto a su nombre.",
  favouritesNotKept: "El dispositivo no permite guardar la lista; durará hasta que cierres la página.",
  stationGone: "Esta estación ya no está en la lista.",
  remove: "Quitar",
  favourite: "Favorito",

  networks: {
    cabildo: { station: "estación del Cabildo", short: null, meaning: null, source: "Cabildo de Tenerife", terms: "CC BY" },
    aemet: {
      station: "estación de AEMET",
      short: "AEMET",
      meaning: "Una medición por hora, publicada 30–40 minutos después.",
      source: "© AEMET",
      terms: "datos del servicio meteorológico español",
    },
    metar: {
      station: "informe de aeropuerto",
      short: "METAR",
      meaning: "Un informe cada media hora, redondeado a grados y nudos enteros.",
      source: "METAR de aeropuerto, NOAA/NWS",
      terms: "informe de acceso público",
    },
    air: {
      station: "estación de calidad del aire",
      short: "calidad del aire",
      meaning: "Medias horarias, no valores instantáneos.",
      source: "Gobierno de Canarias, calidad del aire",
      terms: "solo para uso propio",
    },
  } as Record<"cabildo" | "aemet" | "metar" | "air", NetworkTexts>,

  measurements: {
    TEMP: "Temperatura del aire",
    TEMP_MIN_1H: "Temperatura mínima de la hora",
    TEMP_MAX_1H: "Temperatura máxima de la hora",
    HUM: "Humedad",
    RAIN: "Lluvia",
    RAIN_1H: "Lluvia en una hora",
    RAIN_1H_DISDROMETER: "Lluvia en una hora, con disdrómetro",
    WSP: "Viento",
    WDR: "Dirección del viento",
    GUST: "Racha",
    GUST_1H: "Racha máxima de la hora",
    GUST_DIR_1H: "Dirección de la racha",
    RAD: "Radiación solar",
    PRES: "Presión a la altura del instrumento",
    VIS: "Visibilidad",
    TEMP_SURFACE: "Temperatura junto al suelo",
    TEMP_SOIL_5CM: "Temperatura del suelo, 5 cm",
    TEMP_SOIL_20CM: "Temperatura del suelo, 20 cm",
    PM10: "Partículas, PM10",
    PM25: "Partículas, PM2,5",
    PM1: "Partículas, PM1",
    O3: "Ozono",
    NO2: "Dióxido de nitrógeno",
    NO: "Monóxido de nitrógeno",
    SO2: "Dióxido de azufre",
    CO: "Monóxido de carbono",
    BENZENE: "Benceno",
    TOLUENE: "Tolueno",
    XYLENE: "m- y p-xileno",
    TRS: "Compuestos reducidos de azufre",
  },
};

interface NetworkTexts {
  /** After the place: "2368,93 m · AEMET-állomás". */
  station: string;
  /** In a row of the valley. Null: the Cabildo's, as most of them are. */
  short: string | null;
  /** What a number of this network means, where it differs from the Cabildo's. */
  meaning: string | null;
  source: string;
  terms: string;
}

export type Texts = typeof es;
export default es;
