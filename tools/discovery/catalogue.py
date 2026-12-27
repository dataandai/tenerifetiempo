"""Write the catalogue of the sources besides the Cabildo from the kept discovery answers.

    python tools/discovery/catalogue.py > backend/src/tenerife/providers/stations_more.json

Uses the newest files in raw-data/m5/ (fetch.py). Run it with the backend's environment.
Which quantities a station has is what these answers contained, read by the adapters.
Names for the reader are given below; the source's own name is kept beside them.
"""

import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from tenerife.messaging.contract import by_stream, expected
from tenerife.providers import aemet, air, metar
from tenerife.providers.base import Adapter

RAW = Path(__file__).resolve().parents[2] / "raw-data" / "m5"
NAMES = {
    "aemet": {
        "C406G": "Cañadas, Parador",
        "C419L": "Lomo del Balo",
        "C419X": "Adeje, Caldera",
        "C428T": "Arico, La Degollada",
        "C429I": "Déli repülőtér (Tenerife Sur)",
        "C430E": "Izaña",
        "C438N": "Candelaria, Cuevecitas",
        "C439J": "Güímar",
        "C446G": "Las Mercedes, Llano de los Loros",
        "C447A": "Északi repülőtér (Los Rodeos)",
        "C449C": "Santa Cruz de Tenerife",
        "C449F": "Anaga, Colegio Rep. Argentina",
        "C457I": "La Victoria, Marrero",
        "C458A": "Tacoronte",
        "C458Z": "Valle de La Orotava",
        "C468X": "Llanos de Mesa",
        "C469E": "Garachico, La Quinta",
    },
    "metar": {"GCXO": "Északi repülőtér (METAR)", "GCTS": "Déli repülőtér (METAR)"},
    "air": {
        "13": "Caletillas",
        "18": "Las Galletas",
        "20": "El Médano",
        "14": "Igueste",
        "17": "El Río",
        "123": "Depósito La Guancha",
        "117": "Depósito Tristán",
        "140": "Tío Pino",
    },
}


def newest(pattern: str) -> bytes:
    return sorted(RAW.glob(pattern))[-1].read_bytes()


def measured(adapter: Adapter, work: dict[str, str], body: bytes) -> dict[str, list[str]]:
    source = expected(adapter, work, body, UUID(int=0), datetime.now(UTC))
    found = defaultdict(set)
    for stream in by_stream(adapter, source):
        found[stream.station].add(stream.measurement)
    return {station: sorted(names) for station, names in found.items()}


def row(
    provider: str, station: str, name: str, place: tuple[object, object, object], sensors: list[str]
) -> dict[str, object]:
    latitude, longitude, altitude = place
    return {
        "provider": provider,
        "station": station,
        "name": NAMES[provider].get(station, name),
        "source_name": name,
        "latitude": str(latitude),
        "longitude": str(longitude),
        "altitude": None if altitude is None else str(altitude),
        "sensors": sensors,
    }


def main() -> None:
    rows = []
    records = json.loads(newest("aemet-obs-all-data-*.body").decode("latin-1"))
    for station in NAMES["aemet"]:
        own = [record for record in records if record["idema"] == station]
        found = measured(aemet.V1, {"station": station}, json.dumps(own).encode("latin-1"))
        last = own[-1]
        rows.append(
            row(
                "aemet",
                station,
                last["ubi"].strip(),
                (last["lat"], last["lon"], last["alt"]),
                found[station],
            )
        )
    body = newest("lat-metar-*.body")
    found = measured(metar.V1, {}, body)
    reports = {report["icaoId"]: report for report in json.loads(body)}
    for station in metar.STATIONS:
        last = reports[station]
        # A gust is only reported when there is one.
        sensors = sorted({*found[station], "GUST"})
        rows.append(
            row("metar", station, last["name"], (last["lat"], last["lon"], last["elev"]), sensors)
        )
    body = newest("air-realtime-2*.body")
    found = measured(air.V1, {}, body)
    for last in sorted(json.loads(body)["stations"], key=lambda s: s["id"]):
        station = str(last["id"])
        if station in air.STATIONS:
            where = last["coordinates"]
            # 0.0 stands for "not known" in this source.
            place = (where["latitude"], where["longitude"], where["altitude"] or None)
            rows.append(row("air", station, last["name"], place, found[station]))
    text = json.dumps(
        {"catalogued_on": "2026-12-26", "stations": rows}, ensure_ascii=False, indent=1
    )
    sys.stdout.buffer.write(text.encode() + b"\n")


if __name__ == "__main__":
    main()
