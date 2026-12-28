"""Does the drawn coast lie on the coast of the picture? Measured, not looked at.

The picture is moved against the coastline pixel by pixel. Where land and sea differ
most along the shore, the two lie on each other. Under cloud there is no shore to see:
then the answer is "not measurable", never "it fits".
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFilter

from .pictures import BBOX, SIZE

Bools = NDArray[np.bool_]
REACH = 8  # pixels in every direction
BAND = 7  # pixels on both sides of the shore
# Seen on real pictures: below this the shore fades, as in infrared on a morning when land and
# sea are equally warm, and the best place is anywhere.
CLEAR = 3.0


def pixel(lon: float, lat: float) -> tuple[float, float]:
    """In EPSG:4326 both axes are even. The first row is the north."""
    west, south, east, north = BBOX
    return (lon - west) / (east - west) * SIZE[0], (north - lat) / (north - south) * SIZE[1]


def coast(path: Path) -> list[tuple[float, float]]:
    return [(x, y) for x, y in json.loads(path.read_text("utf-8"))["line"]]


@dataclass(frozen=True, slots=True)
class Fit:
    dx: int  # pixels to the east that the picture lies off the coast
    dy: int  # to the south
    score: float  # difference of land and sea at the best place, in standard deviations
    here: float  # the same without moving
    kilometres: float


def shore(line: list[tuple[float, float]]) -> tuple[Bools, Bools]:
    mask = Image.new("L", SIZE)
    ImageDraw.Draw(mask).polygon([pixel(*p) for p in line], fill=255)
    size = 2 * BAND + 1
    wide = np.asarray(mask.filter(ImageFilter.MaxFilter(size))) > 0
    narrow = np.asarray(mask.filter(ImageFilter.MinFilter(size))) > 0
    land = np.asarray(mask) > 0
    return land & ~narrow, wide & ~land


def fit(image: Image.Image, line: list[tuple[float, float]], south_of: float = 28.25) -> Fit:
    """Only the southern shore: the north is mostly under the clouds of the trade wind."""
    if image.size != SIZE:
        raise ValueError("other size than asked for")
    light = np.asarray(image.convert("L"), float)
    land, sea = shore(line)
    first = int(pixel(0, south_of)[1])
    land[:first], sea[:first] = False, False

    def contrast(dx: int, dy: int) -> float:
        moved = np.roll(light, (-dy, -dx), (0, 1))
        a, b = moved[land], moved[sea]
        spread = float(np.sqrt((a.var() + b.var()) / 2))
        return abs(float(a.mean() - b.mean())) / spread if spread else 0.0

    steps = range(-REACH, REACH + 1)
    found = {(dx, dy): contrast(dx, dy) for dx in steps for dy in steps}
    dx, dy = max(found, key=lambda at: (found[at], -abs(at[0]) - abs(at[1])))
    west, south, east, north = BBOX
    east_km = (east - west) / SIZE[0] * 111.32 * float(np.cos(np.radians((south + north) / 2)))
    north_km = (north - south) / SIZE[1] * 110.86
    away = float(np.hypot(dx * east_km, dy * north_km))
    return Fit(dx, dy, found[dx, dy], found[0, 0], away)


def told(found: Fit) -> dict[str, Any]:
    edge = max(abs(found.dx), abs(found.dy)) == REACH
    return {
        "measurable": found.score >= CLEAR and not edge,
        "east_px": found.dx,
        "south_px": found.dy,
        "kilometres": round(found.kilometres, 2),
        "contrast": round(found.score, 2),
        "contrast_without_moving": round(found.here, 2),
    }
