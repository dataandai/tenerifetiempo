"""Distance on the sphere. Of its own, so that coverage.py needs no other module."""

import math


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    la, lb = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(dlon / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))
