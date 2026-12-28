"""One local page: measured points, cloud picture and radar on one time line.

Not the product. A layer shows what was seen in the ten minutes up to the chosen time, or
that there is nothing. No picture and no measurement is carried over to a later time.
The radar stands beside the map: its projection is not documented.
"""

import io
import json
from base64 import b64encode
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PIL import Image

from ..snapshot import STEP, Snapshot, moment, stamp
from .catalogue import Catalogue, Version
from .fit import fit, pixel, told
from .pictures import SIZE

CLOUDS = {
    "eumetview-geocolour": "Színes összeállítás",
    "eumetview-ir105": "Infravörös, 10,5 µm",
}


def _uri(catalogue: Catalogue, v: Version, media: str) -> str:
    return f"data:{media};base64,{b64encode(catalogue.read(v.sha256)).decode()}"


def _clouds(catalogue: Catalogue, name: str, line: list[tuple[float, float]]) -> dict[str, Any]:
    """By the end of the scan. A file that cannot be read is a gap with its reason."""
    frames: dict[str, Any] = {}
    # The server draws the same scan in two ways. The choice does not hang on arrival.
    for v in sorted(catalogue.versions(name, "tenerife"), key=lambda v: v.sha256):
        assert v.scan_start is not None and v.scan_end is not None
        key = stamp(v.scan_end)
        if "uri" in frames.get(key, {}):
            continue
        try:
            with Image.open(io.BytesIO(catalogue.read(v.sha256))) as image:
                found = told(fit(image.convert("RGB"), line))
            frames[key] = {
                "start": stamp(v.scan_start),
                "end": key,
                "uri": _uri(catalogue, v, "image/png"),
                "credit": v.meta["credit"],
                "fit": found,
            }
        except (OSError, ValueError) as error:
            frames[key] = {"end": key, "problem": type(error).__name__}
    return frames


def data(
    catalogue: Catalogue | None, snapshot: Snapshot, line: list[tuple[float, float]], at: datetime
) -> dict[str, Any]:
    """Without a catalogue, or with an empty one, the measured points are the same."""
    clouds = {n: _clouds(catalogue, n, line) if catalogue else {} for n in CLOUDS}
    radar = (
        [
            {"received": v.meta["received_at"], "uri": _uri(catalogue, v, "image/gif")}
            for v in catalogue.versions("aemet-radar-ca", "canarias")
        ]
        if catalogue
        else []
    )
    times = sorted({moment(r.t) for r in snapshot.rows})
    ends = [moment(key) for frames in clouds.values() for key in frames]
    # On the grid, after it was there.
    got = [moment(r["received"]) for r in radar]
    ends += [times[0] - (times[0] - t) // STEP * STEP for t in got]
    last = max([*times, *(e for e in ends if e >= times[0])])
    steps = [times[0] + n * STEP for n in range((last - times[0]) // STEP + 1)]
    places = {
        f"{s.provider}/{s.station}": {
            "name": s.name,
            "at": [round(p, 1) for p in pixel(float(s.longitude), float(s.latitude))],
        }
        for s in snapshot.stations
    }
    points: dict[str, list[list[str]]] = {stamp(t): [] for t in steps}
    for r in snapshot.rows:
        if not r.excluded:
            points[r.t].append([f"{r.provider}/{r.station}", r.value_text, r.observed_at, r.state])
    return {
        "made": stamp(at),
        "steps": [stamp(t) for t in steps],
        "places": places,
        "points": points,
        "clouds": clouds,
        "labels": CLOUDS,
        "radar": sorted(
            (r for r in radar if moment(r["received"]) >= times[0] - timedelta(hours=1)),
            key=lambda r: r["received"],
        ),
        "coast": [[round(c, 1) for c in pixel(*p)] for p in line],
        "size": SIZE,
    }


def page(found: dict[str, Any]) -> str:
    # Nothing in the data can end the script element.
    text = json.dumps(found, ensure_ascii=False).replace("<", "\\u003c")
    return Path(__file__).with_name("timeline.html").read_text("utf-8").replace('"@DATA@"', text)
