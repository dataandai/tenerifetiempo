"""The stations a reader may see, with names, places and heights. As of one day.

``stations.json`` comes from ``python -m tenerife.ingestion.inventory stations`` and has
the Cabildo's, ``stations_more.json`` from ``tools/discovery/catalogue.py`` and has those
of the other providers.
"""

import json
from dataclasses import dataclass
from datetime import timedelta
from importlib.resources import files

from tenerife.providers import aemet, air, cabildo, metar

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
# Shown only by a program that is told so: nobody has allowed us to pass them on yet.
LOCAL_ONLY = frozenset({air.PROVIDER})


@dataclass(frozen=True, slots=True)
class Rhythm:
    every: timedelta  # one measurement per sensor
    delay: timedelta  # younger than this and absent is not called missing yet


RHYTHMS = {
    cabildo.PROVIDER: Rhythm(cabildo.EVERY, timedelta(minutes=30)),
    aemet.PROVIDER: Rhythm(aemet.EVERY, aemet.DELAY),
    metar.PROVIDER: Rhythm(metar.EVERY, metar.DELAY),
    air.PROVIDER: Rhythm(air.EVERY, air.DELAY),
}


@dataclass(frozen=True, slots=True)
class Station:
    station: str  # the name in this program's addresses, unique among all providers
    provider: str
    source_id: str  # the provider's own, together with ``provider`` as in the ledger
    name: str
    source_name: str
    municipality: str | None  # None: the source does not say
    altitude_m: str | None
    latitude: str
    longitude: str
    installed_on: str | None
    sensors: list[str]
    clock_proven: bool  # otherwise its measurements have no certain time, not collected
    every_minutes: int


def public_id(provider: str, source_id: str) -> str:
    """Two providers use the same numbers. The Cabildo's keep their old addresses."""
    return source_id if provider == cabildo.PROVIDER else f"{provider}-{source_id}"


def _read(name: str) -> dict[str, object]:
    found: dict[str, object] = json.loads(files(__package__).joinpath(name).read_text("utf-8"))
    return found


def _minutes(provider: str) -> int:
    return RHYTHMS[provider].every // timedelta(minutes=1)


def _load() -> dict[str, Station]:
    found = {}
    rows = _read("stations.json")["stations"]
    assert isinstance(rows, list)
    for row in rows:
        found[row["station"]] = Station(
            station=row["station"],
            provider=cabildo.PROVIDER,
            source_id=row["station"],
            name=NAMES.get(row["station"], row["name"]),
            source_name=row["name"],
            municipality=MUNICIPALITIES.get(row["station"], row["municipality"]),
            altitude_m=row["altitude"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            installed_on=row["installed_on"],
            sensors=row["sensors"],
            clock_proven=row["station"] in cabildo.PROVEN_UTC,
            every_minutes=_minutes(cabildo.PROVIDER),
        )
    rows = _read("stations_more.json")["stations"]
    assert isinstance(rows, list)
    for row in rows:
        name = public_id(row["provider"], row["station"])
        found[name] = Station(
            station=name,
            provider=row["provider"],
            source_id=row["station"],
            name=row["name"],
            source_name=row["source_name"],
            municipality=None,
            altitude_m=row["altitude"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            installed_on=None,
            sensors=row["sensors"],
            clock_proven=True,  # every single row is judged by the adapter
            every_minutes=_minutes(row["provider"]),
        )
    return found


STATIONS = _load()
# The eight of the brief and AEMET's own in the same valley, from the highest to the lowest.
OROTAVA = sorted(
    (STATIONS[s] for s in (*NAMES, public_id(aemet.PROVIDER, "C458Z"))),
    key=lambda s: -float(s.altitude_m or 0),
)
AEMET = [s.source_id for s in STATIONS.values() if s.provider == aemet.PROVIDER]


def shown(local_only: bool) -> dict[str, Station]:
    return {
        name: station
        for name, station in STATIONS.items()
        if local_only or station.provider not in LOCAL_ONLY
    }
