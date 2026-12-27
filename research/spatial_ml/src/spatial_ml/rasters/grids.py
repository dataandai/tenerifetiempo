"""Numbers from the provider's own netCDF, cut to the island on the native grid.

Nothing is resampled and no class is averaged. What the file does not explain is refused.
"""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import h5py
import numpy as np
from numpy.typing import NDArray
from pyproj import Transformer

from .pictures import BBOX, Unusable

MARGIN = 3  # pixels around the box, for the 3 x 3 window at its edge

# The words of the file itself decide. These are our reading of them, and a word that is
# not here stops the reader. To be confirmed on the first real file.
CLOUDY = {"cloudy", "cloud", "cloud_contaminated", "cloud_filled"}
CLEAR = {"clear", "cloud_free", "clear_sky", "clear_sky_over_water", "clear_sky_over_land"}
NOT_KNOWN = {"undefined", "not_processed", "no_data", "nodata", "fill"}

VALID_CLEAR, VALID_CLOUDY, INVALID = 0, 1, -1


@dataclass(frozen=True, slots=True)
class Grid:
    """``values`` on native pixel centres, ``x`` and ``y`` in metres of ``projection``."""

    kind: str  # "cloud" (0, 1 or -1) or "rain" (mm/h, NaN where there is none)
    values: NDArray[Any]
    quality: NDArray[Any] | None
    x: NDArray[np.float64]
    y: NDArray[np.float64]
    projection: dict[str, float]
    meta: dict[str, Any]


def _attribute(holder: Any, name: str) -> Any:
    if name not in holder.attrs:
        raise Unusable("metadata_missing")
    value = holder.attrs[name]
    if isinstance(value, bytes):
        return value.decode()
    return value.item() if isinstance(value, np.generic | np.ndarray) and value.size == 1 else value


def _projection(holder: Any) -> dict[str, float]:
    if str(holder.attrs.get("sweep_angle_axis", b"y")).strip("b'") != "y":
        raise Unusable("other_projection")
    a = float(_attribute(holder, "semi_major_axis"))
    if "semi_minor_axis" in holder.attrs:
        b = float(_attribute(holder, "semi_minor_axis"))
    else:
        b = a * (1 - 1 / float(_attribute(holder, "inverse_flattening")))
    return {
        "a": a,
        "b": b,
        "h": float(_attribute(holder, "perspective_point_height")),
        "lon_0": float(_attribute(holder, "longitude_of_projection_origin")),
    }


def to_satellite(projection: Mapping[str, float]) -> Transformer:
    crs = "+proj=geos +sweep=y +units=m " + " ".join(f"+{k}={v}" for k, v in projection.items())
    return Transformer.from_crs(
        f"+proj=longlat +a={projection['a']} +b={projection['b']}", crs, always_xy=True
    )


def _unpacked(variable: Any) -> NDArray[np.float64]:
    values = np.asarray(variable[...], dtype=np.float64)
    scale = float(np.ravel(variable.attrs.get("scale_factor", 1.0))[0])
    offset = float(np.ravel(variable.attrs.get("add_offset", 0.0))[0])
    return np.asarray(values * scale + offset, dtype=np.float64)


def _window(projection: Mapping[str, float], x: Any, y: Any) -> tuple[slice, slice]:
    """Rows and columns that cover the box, from all along its edge."""
    west, south, east, north = BBOX
    s = np.linspace(0, 1, 25)
    lon = np.concatenate([west + s * (east - west)] * 2 + [np.full(25, west), np.full(25, east)])
    lat = np.concatenate(
        [np.full(25, south), np.full(25, north)] + [south + s * (north - south)] * 2
    )
    px, py = to_satellite(projection).transform(lon, lat)

    def span(centres: Any, wanted: Any) -> slice:
        inside = np.flatnonzero((centres >= wanted.min()) & (centres <= wanted.max()))
        if len(inside) < 3:
            raise Unusable("does_not_cover_tenerife")
        if inside[0] < MARGIN or inside[-1] + MARGIN >= len(centres):
            raise Unusable("does_not_cover_tenerife")
        return slice(int(inside[0]) - MARGIN, int(inside[-1]) + MARGIN + 1)

    return span(y, py), span(x, px)


def read_cloud(body: bytes) -> Grid:
    """MTG FCI level 2 cloud mask. ``cloud_state`` with its own names of the classes."""
    with _opened(body) as file:
        for name in ("cloud_state", "x", "y", "mtg_geos_projection"):
            if name not in file:
                raise Unusable("variable_missing")
        projection = _projection(file["mtg_geos_projection"])
        # The file counts x towards the west (as satpy's fci_l2_nc reader has it), in radians.
        x = -_unpacked(file["x"]) * projection["h"]
        y = _unpacked(file["y"]) * projection["h"]
        rows, columns = _window(projection, x, y)
        state = file["cloud_state"]
        names = h5py.check_enum_dtype(state.dtype)
        if not names:
            raise Unusable("classes_not_named")
        raw = state[rows, columns]
        values = np.full(raw.shape, INVALID, dtype=np.int8)
        for word, code in names.items():
            plain = word.strip().lower().replace(" ", "_").replace("-", "_")
            if plain in CLOUDY:
                values[raw == code] = VALID_CLOUDY
            elif plain in CLEAR:
                values[raw == code] = VALID_CLEAR
            elif plain not in NOT_KNOWN:
                raise Unusable("unknown_class")
        return Grid("cloud", values, None, x[columns], y[rows], projection,
                    {"classes": {k: int(v) for k, v in names.items()}, "unit": "class",
                     "parallax_corrected": False})  # fmt: skip


def read_rain(body: bytes) -> Grid:
    """H SAF H40B as its manual (PUM-40B) describes it: tenths of mm/h and a quality in %."""
    with _opened(body) as file:
        for name in ("rr", "qind", "nx", "ny", "geostationary_projection"):
            if name not in file:
                raise Unusable("variable_missing")
        rain, quality = file["rr"], file["qind"]
        if _attribute(rain, "units") != "mm/h":
            raise Unusable("unit_unknown")
        projection = _projection(file["geostationary_projection"])
        x, y = _unpacked(file["nx"]), _unpacked(file["ny"])
        rows, columns = _window(projection, x, y)
        raw, sure = rain[rows, columns], quality[rows, columns]
        low, high = _attribute(rain, "valid_min"), _attribute(rain, "valid_max")
        good = (raw >= low) & (raw <= high) & (raw != _attribute(rain, "missing_value"))
        good &= (sure >= 0) & (sure <= 100)
        scale, offset = _attribute(rain, "scale_factor"), _attribute(rain, "add_offset")
        values = np.where(good, raw * float(scale) + float(offset), np.nan)
        return Grid("rain", values, np.where(good, sure, -99).astype(np.int8), x[columns],
                    y[rows], projection,
                    {"unit": "mm/h", "parallax": str(file.attrs.get("parallax_correction", "")),
                     "run": str(file.attrs.get("original_run_time", ""))})  # fmt: skip


def _opened(body: bytes) -> h5py.File:
    try:
        return h5py.File(io.BytesIO(body), "r")
    except OSError:
        raise Unusable("not_a_whole_file") from None


READERS = {"clm": read_cloud, "h40b": read_rain}


def dump(grid: Grid) -> bytes:
    """The cut as one file. The same grid always makes the same bytes."""
    out = io.BytesIO()
    head = {"kind": grid.kind, "projection": grid.projection, "meta": grid.meta}
    np.savez(
        out,
        head=np.frombuffer(json.dumps(head, sort_keys=True).encode(), dtype=np.uint8),
        values=grid.values,
        quality=np.empty(0) if grid.quality is None else grid.quality,
        x=grid.x,
        y=grid.y,
    )
    return out.getvalue()


def load(body: bytes) -> Grid:
    with np.load(io.BytesIO(body), allow_pickle=False) as found:
        head = json.loads(found["head"].tobytes())
        quality = found["quality"]
        return Grid(head["kind"], found["values"], quality if quality.size else None,
                    found["x"], found["y"], head["projection"], head["meta"])  # fmt: skip


def cut(reader: str, body: bytes) -> tuple[bytes, dict[str, Any]]:
    """For a process of its own: from the provider's file to the small one."""
    grid = READERS[reader](body)
    valid = np.isfinite(grid.values) if grid.kind == "rain" else grid.values != INVALID
    return dump(grid), {
        "unit": grid.meta["unit"],
        "crs": {"name": "geostationary, sweep y", **grid.projection},
        "grid": f"native, {len(grid.y)} rows x {len(grid.x)} columns",
        "quality": {"valid_fraction": float(valid.mean())},
    }


def pixel(grid: Grid, longitude: float, latitude: float) -> tuple[int, int] | None:
    """Row and column of the pixel that holds the place. None outside of the grid."""
    east, north = to_satellite(grid.projection).transform(longitude, latitude)
    if not np.isfinite([east, north]).all():
        return None
    found = []
    for centres, at in ((grid.y, north), (grid.x, east)):
        i = int(np.argmin(np.abs(centres - at)))
        if abs(centres[i] - at) > abs(centres[1] - centres[0]) / 2:
            return None
        found.append(i)
    return found[0], found[1]


def at_place(grid: Grid, longitude: float, latitude: float) -> dict[str, float | str | None]:
    """The features of one place. A class is never interpolated, a gap is never a zero."""
    where = pixel(grid, longitude, latitude)
    if where is None:
        return {"missing_reason": "outside_grid"}
    row, column = where
    around = (
        slice(max(row - 1, 0), row + 2),
        slice(max(column - 1, 0), column + 2),
    )
    window, value = grid.values[around], grid.values[row, column]
    if grid.kind == "cloud":
        valid = window != INVALID
        count = int(valid.sum())
        return {
            "cloud_class": None if value == INVALID else float(value),
            "cloud_fraction_3x3": float((window == VALID_CLOUDY).sum() / count) if count else None,
            "valid_fraction": count / 9,
            "missing_reason": "" if count else "no_valid_pixel",
        }
    known = bool(np.isfinite(value))
    assert grid.quality is not None
    return {
        "rain_rate_mm_h": float(value) if known else None,
        "quality_percent": float(grid.quality[row, column]) if known else None,
        "valid_fraction": float(np.isfinite(window).sum() / 9),
        "missing_reason": "" if known else "no_valid_pixel",
    }
