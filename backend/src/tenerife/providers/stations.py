"""The Cabildo station catalogue of one day, for names, places and heights.

``stations.json`` comes from ``python -m tenerife.ingestion.inventory stations``.
"""

import json
from dataclasses import dataclass
from importlib.resources import files

from tenerife.providers.cabildo import PROVEN_UTC

# From the brief: names a reader knows instead of the source's codes.
NAMES = {
    "7": "El Rincón",
    "58": "El Ratiño",
    "69": "La Suerte",
    "71": "Palo Blanco",
    "106": "Icod el Alto",
    "70": "Benijos",
    "87": "Aguamansa",
    "207": "Llanadas",
}
# The source says El Rosario, its coordinates are in Los Realejos.
MUNICIPALITIES = {"106": "Los Realejos"}


@dataclass(frozen=True, slots=True)
class Station:
    station: str
    name: str
    source_name: str
    municipality: str
    altitude_m: str
    latitude: str
    longitude: str
    installed_on: str
    sensors: list[str]
    clock_proven: bool  # otherwise its measurements have no certain time, not collected


def _load() -> tuple[str, dict[str, Station]]:
    found = json.loads(files(__package__).joinpath("stations.json").read_text("utf-8"))
    return found["catalogued_on"], {
        row["station"]: Station(
            station=row["station"],
            name=NAMES.get(row["station"], row["name"]),
            source_name=row["name"],
            municipality=MUNICIPALITIES.get(row["station"], row["municipality"]),
            altitude_m=row["altitude"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            installed_on=row["installed_on"],
            sensors=row["sensors"],
            clock_proven=row["station"] in PROVEN_UTC,
        )
        for row in found["stations"]
    }


CATALOGUED_ON, STATIONS = _load()
# From the highest to the lowest.
OROTAVA = sorted((STATIONS[s] for s in NAMES), key=lambda s: -float(s.altitude_m))
