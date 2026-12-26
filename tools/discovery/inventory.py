"""The station list of every network as one CSV, and what the island gains from it.

    python tools/discovery/inventory.py review/M5.0-STATION-INVENTORY.csv

Reads the files kept by the other scripts and the project's own running API, only GET.
A position is written as the source gives it. Nothing is guessed: an unknown field says UNKNOWN.
"""

import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import overlaps

COAST = Path(__file__).parents[2] / "frontend/src/coast.json"
# Calculated by the network from other readings, so not something an instrument measured.
DERIVED = {"tpr", "pres_nmar", "geo700", "geo850", "geo925", "Dew point (avg.)", "NOX", "NOx"}
# Several statistics of one quantity count once.
AEMET = {
    "ta": "air temperature",
    "tamin": "air temperature",
    "tamax": "air temperature",
    "hr": "relative humidity",
    "prec": "rain",
    "pacutp": "rain (disdrometer)",
    "vv": "wind speed",
    "vmax": "wind speed",
    "stdvv": "wind speed",
    "dv": "wind direction",
    "dmax": "wind direction",
    "stddv": "wind direction",
    "pres": "pressure",
    "inso": "sunshine",
    "vis": "visibility",
    "ts": "soil surface temperature",
    "tss5cm": "soil temperature 5 cm",
    "tss20cm": "soil temperature 20 cm",
}
AIR = {
    "TMP": "air temperature",
    "HR": "relative humidity",
    "PRB": "pressure",
    "VV": "wind speed",
    "DD": "wind direction",
    "LL": "rain",
    "RS": "solar radiation",
}
CABILDO = {
    "TEMP": "air temperature",
    "HUM": "relative humidity",
    "RAIN": "rain",
    "WSP": "wind speed",
    "WDR": "wind direction",
    "RAD": "solar radiation",
}
# Names of the assignment, with a point in the middle of the place (project's own choice).
PLACES = {
    "Izaña": (28.309, -16.499),
    "Teide (csúcs)": (28.272, -16.642),
    "Puerto de la Cruz": (28.414, -16.549),
    "La Orotava": (28.390, -16.523),
    "Los Realejos": (28.385, -16.583),
    "La Laguna": (28.488, -16.316),
    "Tenerife Norte": (28.483, -16.342),
    "Tenerife Sur": (28.045, -16.572),
    "Santa Cruz": (28.467, -16.250),
    "Anaga (Taganana)": (28.560, -16.217),
    "Teno (Punta de Teno)": (28.342, -16.921),
    "Vilaflor": (28.156, -16.636),
    "Adeje": (28.122, -16.726),
    "Arona": (28.100, -16.681),
    "Güímar": (28.311, -16.413),
}


def grafcan(name: str) -> str:
    return name.split(" (")[0].replace("Atmosferic", "Atmospheric").lower()


def quantities() -> dict[tuple[str, str], set[str]]:
    """(network, station) to the quantities with at least one value in the kept answers."""
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in json.loads(overlaps.latest("aemet-obs-all-data", "latin-1")):
        found["aemet", row["idema"]] |= {AEMET[k] for k in row if k in AEMET}
    summary = json.loads((overlaps.OUT / "grafcan-2026-summary.json").read_text(encoding="utf-8"))
    for key in summary:
        thing, name = key.split("|")
        if name not in DERIVED:
            found["grafcan", thing].add(grafcan(name))
    air = json.loads(overlaps.latest("air-realtime"))
    names = {
        (p["stationId"], p["parameter"]["id"]): p["parameter"]["name"] for p in air["parameters"]
    }
    for row in air["datasets"]:
        if row["temporalValue"] is not None:
            name = names[row["stationId"], row["parameterId"]]
            if name not in DERIVED:
                found["air", str(row["stationId"])].add(AIR.get(name, name))
    return found


def rows() -> list[dict]:
    have = quantities()
    listed = overlaps.own("/stations")["stations"]
    proven = {s["station"] for s in listed if s["clock_proven"]}
    out = []
    summary = json.loads((overlaps.OUT / "grafcan-2026-summary.json").read_text(encoding="utf-8"))
    last_grafcan = defaultdict(str)
    for key, value in summary.items():
        thing = key.split("|")[0]
        last_grafcan[thing] = max(last_grafcan[thing], value["last"])
    last_aemet = defaultdict(str)
    for row in json.loads(overlaps.latest("aemet-obs-all-data", "latin-1")):
        last_aemet[row["idema"]] = max(last_aemet[row["idema"]], row["fint"])
    fixed = {
        "cabildo": ("Cabildo de Tenerife", "Cabildo de Tenerife", "10 min", "RUNNING"),
        "aemet": ("AEMET OpenData", "AEMET", "60 min", "INTEGRABLE"),
        "grafcan": ("GRAFCAN", "Gobierno de Canarias", "10 min", "INTEGRABLE"),
        "air": (
            "Gobierno de Canarias (calidad del aire)",
            "Red de Calidad del Aire de Canarias",
            "60 min",
            "INTEGRABLE",
        ),
        "metar": ("NOAA Aviation Weather Center", "UNKNOWN", "30 min", "INTEGRABLE"),
    }
    for s in overlaps.stations():
        provider, operator, every, use = fixed[s["net"]]
        ident = s["id"]
        measured = sorted(have.get((s["net"], ident), set()))
        state = "ACTIVE"
        last = ""
        if s["net"] == "cabildo":
            measured = sorted(CABILDO[k] for k in s["sensors"])
            state = "ACTIVE" if ident in proven else "NOT COLLECTED"
        elif s["net"] == "metar":
            measured = [
                "air temperature",
                "dew point",
                "pressure",
                "visibility",
                "wind direction",
                "wind speed",
            ]
        elif s["net"] == "aemet":
            last = last_aemet[ident]
        elif s["net"] == "grafcan":
            last = last_grafcan[ident]
        out.append(
            line(
                s["net"],
                provider,
                operator,
                ident,
                s["name"],
                s["lat"],
                s["lon"],
                s["alt"],
                every,
                measured,
                state,
                last,
                use,
            )
        )
    more = [
        (
            "aemet",
            "AEMET OpenData",
            "AEMET",
            "C459Z",
            "PUERTO DE LA CRUZ",
            28.4181,
            -16.5483,
            25,
            "UNKNOWN",
            [],
            "LISTED, NO DATA SEEN",
            "",
            "NO DATA",
        ),
        (
            "puertos",
            "Puertos del Estado (OPeNDAP)",
            "Puertos del Estado",
            "3471",
            "Tenerife 2",
            28.47722,
            -16.24111,
            None,
            "0.5 s",
            ["sea level"],
            "ACTIVE",
            "",
            "LICENCE UNCLEAR",
        ),
        (
            "puertos",
            "Puertos del Estado (Portus)",
            "Puertos del Estado",
            "1421",
            "Boya Santa Cruz",
            None,
            None,
            0,
            "UNKNOWN",
            [],
            "ASHORE",
            "",
            "NO DATA",
        ),
        (
            "puertos",
            "Puertos del Estado (Portus)",
            "Puertos del Estado",
            "2446",
            "Boya Tenerife Sur",
            None,
            None,
            0,
            "UNKNOWN",
            [],
            "ASHORE",
            "",
            "NO DATA",
        ),
        (
            "ioc",
            "UNESCO IOC",
            "Puertos del Estado",
            "tene",
            "Tenerife2",
            28.47722,
            -16.24111,
            None,
            "60 s",
            ["sea level"],
            "ACTIVE, SAME INSTRUMENT AS puertos 3471",
            "",
            "NON-COMMERCIAL",
        ),
        (
            "ioc",
            "UNESCO IOC",
            "JRC / IGN",
            "gara1",
            "Garachico",
            None,
            None,
            None,
            "5-6 s",
            ["sea level"],
            "ACTIVE",
            "",
            "NON-COMMERCIAL",
        ),
    ]
    places = {}
    for s in json.loads(overlaps.latest("portus-WATER_TEMP")):
        places[str(s["id"])] = (s["latitud"], s["longitud"])
    for s in json.loads(overlaps.latest("ioc-list")):
        code = s.get("Code") or s.get("code")
        if code:
            places[code] = (s.get("Lat") or s.get("lat"), s.get("Lon") or s.get("lon"))
    for m in more:
        lat, lon = (m[5], m[6]) if m[5] is not None else places.get(m[3], (None, None))
        out.append(line(*m[:5], lat, lon, *m[7:]))
    return out


def line(net, provider, operator, ident, name, lat, lon, alt, every, measured, state, last, use):  # type: ignore[no-untyped-def]
    known = "UNKNOWN"
    return {
        "network": net,
        "provider": provider,
        "network_operator": operator,
        "station_id": ident,
        "name": name,
        "latitude": known if lat is None else lat,
        "longitude": known if lon is None else lon,
        "altitude_m": known if alt is None else alt,
        "interval": every,
        "measured_quantities": "; ".join(measured) or known,
        "quantity_count": len(measured),
        "state": state,
        "last_row_seen": last or "",
        "use": use,
        "evidence": "DOCUMENTED (position, name); MEASURED (state, quantities)"
        if state.startswith("ACTIVE")
        else "DOCUMENTED",
    }


def rings() -> list[list[tuple[float, float]]]:
    """The coast as lists of (lon, lat), however deep the file nests them."""
    found: list[list[tuple[float, float]]] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list) and node:
            if isinstance(node[0], list) and len(node[0]) == 2 and isinstance(node[0][0], float):
                found.append([(float(a), float(b)) for a, b in node])
            else:
                for value in node:
                    walk(value)

    walk(json.loads(COAST.read_text(encoding="utf-8")))
    return found


def inside(lon: float, lat: float, ring: list[tuple[float, float]]) -> bool:
    odd = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            odd = not odd
    return odd


def coverage(stations: list[dict]) -> None:
    old = [s for s in stations if s["network"] == "cabildo" and s["state"] == "ACTIVE"]
    new = old + [
        s
        for s in stations
        if s["network"] in ("aemet", "grafcan", "air")
        and s["state"] == "ACTIVE"
        and "air temperature" in s["measured_quantities"]
    ]
    old = [s for s in old if "air temperature" in s["measured_quantities"]]

    def nearest(place: tuple[float, float], among: list[dict]) -> tuple[float, dict]:
        here = {"lat": place[0], "lon": place[1]}
        return min(
            ((overlaps.km(here, {"lat": s["latitude"], "lon": s["longitude"]}), s) for s in among),
            key=lambda p: p[0],
        )

    coast = max(rings(), key=len)
    grid = [
        (la / 200, lo / 200)
        for la in range(5580, 5730)
        for lo in range(-3400, -3210)
        if inside(lo / 200, la / 200, coast)
    ]
    print(f"grid points on land {len(grid)}; with thermometer {len(old)} -> {len(new)} stations")
    for name, group in (("before", old), ("after", new)):
        away = sorted(nearest(p, group)[0] for p in grid)
        print(
            f"{name}: distance to the nearest thermometer mean {sum(away) / len(away):.2f} km,"
            f" median {away[len(away) // 2]:.2f}, p95 {away[int(len(away) * 0.95)]:.2f},"
            f" max {away[-1]:.2f}, land within 3 km {sum(a <= 3 for a in away) / len(away):.1%}"
        )
    for name, place in PLACES.items():
        a, b = nearest(place, old), nearest(place, new)
        print(
            f"{name}: {a[0]:.1f} km {a[1]['station_id']} {a[1]['name'][:20]}"
            f" -> {b[0]:.1f} km {b[1]['network']} {b[1]['station_id']} {b[1]['name'][:40]}"
        )
    for name, group in (("before", old), ("after", new)):
        bands = Counter(
            min(int(float(s["altitude_m"]) // 500), 4)
            for s in group
            if s["altitude_m"] != "UNKNOWN"
        )
        print(
            name,
            "per 500 m of altitude",
            dict(sorted(bands.items())),
            "unknown",
            sum(s["altitude_m"] == "UNKNOWN" for s in group),
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    table = rows()
    with open(sys.argv[1], "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, table[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)
    print(Counter((s["network"], s["state"]) for s in table))
    for net in ("cabildo", "aemet", "grafcan", "air"):
        mine = [s for s in table if s["network"] == net and s["state"] == "ACTIVE"]
        print(
            net,
            len(mine),
            "stations,",
            sum(s["quantity_count"] for s in mine),
            "quantities:",
            dict(Counter(q for s in mine for q in s["measured_quantities"].split("; "))),
        )
    coverage(table)
