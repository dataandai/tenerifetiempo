"""Pictures for looking at: EUMETView (WMS) and AEMET's regional radar.

Colours are not a physical quantity here. Everything is ``display_only``.
"""

import io
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from PIL import Image

from ..snapshot import moment, stamp
from .catalogue import Raster
from .web import Reply

WMS = "https://view.eumetsat.int/geoserver/ows"
REGION = "tenerife"
BBOX = (-17.4, 27.7, -15.9, 28.9)  # west, south, east, north
SIZE = (300, 270)
CREDIT = "Contains modified EUMETSAT Meteosat data {year}"
RADAR_CREDIT = "© AEMET"
# "99 Nearest value used: time=2026-12-27T14:00:00.000Z ISO8601 (mtg_fd:ir105_hrfi)"
_USED = re.compile(r"(?:Nearest|Default) value used: time=(\S+)")


class Unusable(Exception):
    """The answer is not what was asked for. The text is a fixed word."""


def wms_url(layer: str, at: datetime) -> str:
    return f"{WMS}?" + urlencode(
        {
            "service": "WMS",
            "version": "1.1.1",
            "request": "GetMap",
            "layers": layer,
            "styles": "",
            "srs": "EPSG:4326",
            "bbox": ",".join(map(str, BBOX)),
            "width": SIZE[0],
            "height": SIZE[1],
            "format": "image/png",
            "time": stamp(at),
        }
    )


def checked_picture(body: bytes, kind: str) -> Image.Image:
    """Decodes every pixel: a file cut short is found here."""
    try:
        with Image.open(io.BytesIO(body)) as image:
            if image.format != kind:
                raise Unusable("other_format")
            image.load()
            return image.convert("RGB")
    except Unusable:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise Unusable("not_a_whole_picture") from None


def read_wms(reply: Reply, name: str, product: Mapping[str, Any], asked: datetime) -> Raster:
    """An error comes as XML with status 200, and an absent time as its nearest neighbour."""
    if reply.status != 200:
        raise Unusable(reply.failure or f"http_{reply.status}")
    if reply.media != "image/png":
        raise Unusable("error_text_instead_of_picture")
    image = checked_picture(reply.body, "PNG")
    if image.size != SIZE:
        raise Unusable("other_size")
    used = _USED.search(reply.headers.get("warning", ""))
    if used is None:
        raise Unusable("time_not_confirmed")
    if moment(used[1]) != asked:
        raise Unusable("other_time")
    colours = image.getcolors(maxcolors=2)
    return Raster(
        product=name,
        region=REGION,
        scan_start=asked,
        scan_end=asked + timedelta(minutes=product["repeat_minutes"]),
        provider_id=f"{product['layer']}@{stamp(asked)}",
        revision=None,
        media="image/png",
        use="display_only",
        meta={
            "provider": product["provider"],
            "crs": "EPSG:4326",
            "bbox": list(BBOX),
            "grid": f"{SIZE[0]}x{SIZE[1]}, not the resolution of the instrument",
            "credit": CREDIT.format(year=asked.year),
            # One colour says nothing: no rain, no data and no scan look the same.
            "single_colour": colours is not None and len(colours) == 1,
        },
    )


def read_radar(body: bytes, name: str, received_at: datetime) -> Raster:
    image = checked_picture(body, "GIF")
    return Raster(
        product=name,
        region="canarias",
        # The time is only drawn into the picture. It is shown there and not guessed here.
        scan_start=None,
        scan_end=None,
        provider_id="red/radar/regional/ca",
        revision=None,
        media="image/gif",
        use="display_only",
        meta={
            "provider": "aemet",
            "unit": "dBZ classes, as colours",
            "crs": None,
            "grid": f"{image.width}x{image.height}",
            "credit": RADAR_CREDIT,
            "received_at": stamp(received_at),
        },
    )
