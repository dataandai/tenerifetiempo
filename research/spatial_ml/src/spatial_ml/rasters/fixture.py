"""Invented files in the layout that the providers describe. They hold no observation."""

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import h5py
import numpy as np

from .pictures import BBOX

STEP = 5.58879902955962e-05  # radians, the 2 km grid of FCI
MTG = {"a": 6378137.0, "rf": 298.257223563, "h": 35786400.0}
HSAF = {"a": 6378169.0, "b": 6356584.0, "h": 35785831.0}


def _centres(h: float, a: float, b: float) -> tuple[Any, Any]:
    """Pixel centres in radians for a patch around the island: x to the east, y downwards."""
    from .grids import to_satellite

    middle = ((BBOX[0] + BBOX[2]) / 2, (BBOX[1] + BBOX[3]) / 2)
    east, north = to_satellite({"a": a, "b": b, "h": h, "lon_0": 0.0}).transform(*middle)
    count = np.arange(-60, 60)
    return (round(east / h / STEP) + 0.5 + count) * STEP, (
        round(north / h / STEP) + 0.5 - count
    ) * STEP


def cloud_file(state: np.ndarray[Any, Any] | None = None, *, words: Any = None) -> bytes:
    """120 x 120 pixels. ``state``: 0 not processed, 1 clear, 2 cloudy."""
    a, h = MTG["a"], MTG["h"]
    x, y = _centres(h, a, a * (1 - 1 / MTG["rf"]))
    if state is None:
        state = np.ones((120, 120), np.int8)
        state[:60] = 2  # the northern half
        state[:, 0] = 0
    out = io.BytesIO()
    with h5py.File(out, "w") as f:
        f.create_dataset("x", data=-x)  # counted to the west
        f.create_dataset("y", data=y)
        p = f.create_dataset("mtg_geos_projection", data=np.int32(0))
        p.attrs["semi_major_axis"], p.attrs["inverse_flattening"] = a, MTG["rf"]
        p.attrs["perspective_point_height"], p.attrs["longitude_of_projection_origin"] = h, 0.0
        p.attrs["sweep_angle_axis"] = "y"
        kind = h5py.enum_dtype(words or {"not_processed": 0, "clear": 1, "cloudy": 2}, "i1")
        f.create_dataset("cloud_state", data=state.astype("i1"), dtype=kind)
    return out.getvalue()


def rain_file(tenths: np.ndarray[Any, Any] | None = None, *, unit: str = "mm/h") -> bytes:
    """As in PUM-40B: 16-bit tenths of mm/h, -990 and -99 for missing."""
    x, y = _centres(HSAF["h"], HSAF["a"], HSAF["b"])
    if tenths is None:
        tenths = np.zeros((120, 120), np.int16)
        tenths[40:60, 50:70] = 25
        tenths[:, :5] = -990
    out = io.BytesIO()
    with h5py.File(out, "w") as f:
        f.create_dataset("nx", data=(x * HSAF["h"]).astype("f4"))
        f.create_dataset("ny", data=(y * HSAF["h"]).astype("f4"))
        p = f.create_dataset("geostationary_projection", data=np.int8(0))
        p.attrs["semi_major_axis"], p.attrs["semi_minor_axis"] = 6378169, 6356584
        p.attrs["perspective_point_height"] = 35785831
        p.attrs["longitude_of_projection_origin"], p.attrs["sweep_angle_axis"] = 0.0, "y"
        rr = f.create_dataset("rr", data=tenths.astype("i2"))
        rr.attrs["units"], rr.attrs["scale_factor"], rr.attrs["add_offset"] = unit, 0.1, 0.0
        for name, value in (("valid_min", 0), ("valid_max", 2000), ("missing_value", -990)):
            rr.attrs[name] = np.int16(value)
        quality = np.where(tenths == -990, -99, 80).astype("i1")
        f.create_dataset("qind", data=quality).attrs["missing_value"] = np.int8(-99)
        f.attrs["parallax_correction"] = "Mode_on"
    return out.getvalue()


def write(folder: Path) -> None:
    from ..snapshot import publish

    publish(folder, {"SYNTHETIC-clm.nc": cloud_file(), "SYNTHETIC-h40b.nc": rain_file()})


def world(folder: Path, cooling: float = 3.0, days: int = 12) -> None:
    """Stations, clouds and rain in which a cloud cools by ``cooling`` °C and rain does nothing.

    It shows that the program finds an effect that is there, and none where there is none.
    About the weather of Tenerife it says nothing.
    """
    from ..fixture import MUNICIPALITIES
    from ..snapshot import RETROSPECTIVE, DecisionRow, Station, select, write
    from . import extract, grids
    from .__main__ import add_file
    from .catalogue import Catalogue

    random = np.random.default_rng(11)
    stations, spots = [], []
    for i in range(30):
        angle, radius = random.uniform(0, 2 * np.pi), np.sqrt(random.uniform(0, 1))
        east, north = radius * np.cos(angle), radius * np.sin(angle)
        longitude, latitude = -16.6 + 0.3 * east, 28.3 + 0.2 * north
        altitude = float(round(2000 * (1 - radius) * random.uniform(0.3, 1.0) + 5))
        spots.append((longitude, latitude, altitude))
        sector = int(np.arctan2(north, east) % (2 * np.pi) / (2 * np.pi) * 7) % 7
        stations.append(Station("synthetic", f"SYN-{i:02}", f"Invented {i:02}",
                                MUNICIPALITIES[sector], f"{longitude:.6f}", f"{latitude:.6f}",
                                f"{altitude:.1f}", True, True))  # fmt: skip
    begin, repeat = datetime(2030, 1, 1, tzinfo=UTC), timedelta(minutes=10)
    rows = []
    for k in range(days * 4):
        t = begin + timedelta(hours=6 * k)
        # Blocks of 4 x 4 pixels, so that neighbours often differ.
        state = np.kron(random.integers(1, 3, (30, 30)), np.ones((4, 4), int))
        rain = np.kron(random.integers(0, 40, (30, 30)), np.ones((4, 4), int)) * (k % 2)
        cloud = grids.read_cloud(cloud_file(state))
        if k % 8 != 5:  # now and then a file never came
            for product, body in (("mtg-clm", cloud_file(state)), ("hsaf-h40b", rain_file(rain))):
                add_file(folder / "store", product, body, f"SYNTHETIC-{product}-{k:03}",
                         t - repeat, t, None, None)  # fmt: skip
        decisions = []
        for i, (longitude, latitude, altitude) in enumerate(spots):
            covered = grids.at_place(cloud, longitude, latitude)["cloud_fraction_3x3"]
            value = 21 - 0.0065 * altitude - cooling * float(covered or 0) + random.normal(0, 0.3)
            name = f"SYN-{i:02}"
            decisions.append(DecisionRow("synthetic", name, "synthetic", i, k, t, t,
                                         "validated", f"{value:.1f}", "ºC", "x"))  # fmt: skip
        rows += select(t, t + timedelta(minutes=5), stations, decisions)
    snapshot = write(folder / "m6", origin="synthetic", mode=RETROSPECTIVE, knowledge="cutoff",
                     stations=stations, rows=rows, source_terms="invented data, no source",
                     extra={"cooling": cooling})  # fmt: skip
    catalogue = Catalogue(folder / "store")
    try:
        ages = dict.fromkeys(extract.NAMES, timedelta(minutes=30))
        spot = [extract.Point("grid/0", -16.6, 28.3, 900.0)]
        extract.extract(catalogue, snapshot, ages, folder / "features", spot)
    finally:
        catalogue.close()
