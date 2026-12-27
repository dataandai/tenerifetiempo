"""Where the instruments are: metres on a map, physical sites and regions."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

import numpy as np
from pyproj import Transformer

from .config import Config
from .snapshot import SnapshotError, Station

LONGITUDES = (-17.0, -16.0)
LATITUDES = (27.9, 28.7)


@cache
def _transformer(crs: str) -> Transformer:
    # always_xy: longitude first in, easting first out, whatever the authority says.
    return Transformer.from_crs("EPSG:4326", crs, always_xy=True)


def project(longitude: float, latitude: float, crs: str = "EPSG:32628") -> tuple[float, float]:
    """Easting and northing in metres. Swapped coordinates are not on Tenerife."""
    if not (LONGITUDES[0] <= longitude <= LONGITUDES[1]) or not (
        LATITUDES[0] <= latitude <= LATITUDES[1]
    ):
        raise SnapshotError(f"not on Tenerife: longitude {longitude}, latitude {latitude}")
    east, north = _transformer(crs).transform(longitude, latitude)
    return float(east), float(north)


@dataclass(frozen=True, slots=True)
class Place:
    key: str  # provider/station
    site: str  # shared by instruments that stand together
    region: str
    side: str
    east: float
    north: float
    altitude: float | None


def places(stations: Sequence[Station], config: Config) -> dict[str, Place]:
    """Stations nearer than ``same_site_m``, also through a third one, are one site."""
    region_of = {m: region for region, names in config.regions.items() for m in names}
    listed = sorted(stations, key=lambda s: (s.provider, s.station))
    keys = [f"{s.provider}/{s.station}" for s in listed]
    at = [project(float(s.longitude), float(s.latitude), config.crs) for s in listed]
    group = list(range(len(listed)))

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i in range(len(listed)):
        for j in range(i):
            if math.dist(at[i], at[j]) <= config.same_site_m:
                low, high = sorted((root(i), root(j)))
                group[high] = low
    found = {}
    for i, s in enumerate(listed):
        if s.municipality not in region_of:
            raise SnapshotError(f"no region for {s.municipality!r}")
        region = region_of[s.municipality]
        altitude = float(s.altitude_m) if s.altitude_m else None
        if altitude is not None and not np.isfinite(altitude):
            raise SnapshotError(f"altitude of {keys[i]}")
        found[keys[i]] = Place(
            keys[i], keys[root(i)], region, config.sides[region], *at[i], altitude
        )
    return found
