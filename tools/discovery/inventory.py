"""The station list of every network as one CSV. The coverage comes from it: coverage.py.

    python tools/discovery/inventory.py review/M5.0-STATION-INVENTORY.csv

Reads the files kept by the other scripts and the project's own running API, only GET.
A position is written as the source gives it. Nothing is guessed: an unknown field says UNKNOWN.
"""

import csv
import json
import sys
from collections import Counter, defaultdict

import overlaps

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

# What stands between a network and the application, each question of its own. PROVEN means an
# answer we have seen, DOCUMENTED what the operator writes. Sources: M5.0-PROVIDER-MATRIX.md.
TERMS = {
    "cabildo": (
        "PROVEN",
        "PROVEN",
        "DOCUMENTED (catalogue licence)",
        "PROVEN UTC for the ACTIVE stations",
        "licence of the readings API itself",
    ),
    "aemet": (
        "PROVEN (key)",
        "PROVEN",
        "DOCUMENTED yes, with attribution",
        "PROVEN, offset in the data",
        "none known",
    ),
    "grafcan": (
        "PROVEN for the daily archive only",
        "NOT PROVEN, the live API asks for a key",
        "DOCUMENTED yes, for the archive",
        "PROVEN, offset in the data",
        "key and terms of the live API; altitude",
    ),
    "air": (
        "PROVEN",
        "PROVEN",
        "UNCLEAR for the JSON of the web page",
        "UNKNOWN in summer",
        "written permission; summer time zone",
    ),
    "metar": (
        "PROVEN",
        "PROVEN",
        "DOCUMENTED yes",
        "DOCUMENTED UTC",
        "operator of the instruments",
    ),
    "puertos": (
        "PROVEN",
        "PROVEN",
        "CONTRADICTORY documents",
        "DOCUMENTED UTC",
        "written permission; reference and sign of the level",
    ),
    "ioc": (
        "PROVEN",
        "PROVEN",
        "DOCUMENTED non-commercial only",
        "DOCUMENTED UTC",
        "purpose of the application; reference and sign of the level",
    ),
}
# Levels: review/M5.0-OVERLAPS.md. The weak candidates are only there.
RELATIONS = {
    ("ioc", "tene"): "PROBABLE same instrument: puertos 3471",
    ("puertos", "3471"): "PROBABLE same instrument: ioc tene",
    ("cabildo", "210"): "PROBABLE same instrument: OCCET file Vilaflor",
    ("cabildo", "211"): "PROBABLE same instrument: OCCET file Cascajo",
    ("cabildo", "212"): "PROBABLE same instrument: OCCET file Erjos",
    ("cabildo", "213"): "PROBABLE same instrument: OCCET file Siete Fuentes",
    ("aemet", "C429I"): "CANDIDATE: metar GCTS",
    ("metar", "GCTS"): "CANDIDATE: aemet C429I",
    ("aemet", "C447A"): "CANDIDATE: metar GCXO",
    ("metar", "GCXO"): "CANDIDATE: aemet C447A",
    ("aemet", "C458Z"): "CANDIDATE: air 43",
    ("air", "43"): "CANDIDATE: aemet C458Z",
    ("aemet", "C449C"): "CANDIDATE: air 37",
    ("air", "37"): "CANDIDATE: aemet C449C",
    ("cabildo", "194"): "CANDIDATE: aemet C469E",
    ("aemet", "C469E"): "CANDIDATE: cabildo 194",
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
            "CATALOGUED, NO LIVE DATA SEEN",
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
            "ACTIVE",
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
    access, live, share, zone, still_open = TERMS[net]
    if use == "NO DATA":
        access = live = "NO DATA SEEN"
    if net == "cabildo" and state != "ACTIVE":
        zone = "NOT PROVEN"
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
        "access": access,
        "live_data": live,
        "redistribution": share,
        "time_zone": zone,
        "open_conditions": still_open,
        "instrument_relation": RELATIONS.get((net, ident), "NONE RECORDED"),
        "evidence": "DOCUMENTED (position, name); MEASURED (state, quantities)"
        if state.startswith("ACTIVE")
        else "DOCUMENTED",
    }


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
