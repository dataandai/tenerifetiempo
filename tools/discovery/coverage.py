"""How far the nearest thermometer is, one network after the other. Reads only the repository.

    python tools/discovery/coverage.py

Input: review/M5.0-STATION-INVENTORY.csv and the coast of the map. Distance along the earth,
nothing else: no height, valley, ridge, exposure or distance to the sea. It says where an
instrument stands, not that it was reporting at that moment (freshness.py), and not that two
stations are two instruments (review/M5.0-OVERLAPS.md).
"""

import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

from geometry import km

ROOT = Path(__file__).parents[2]
COAST = ROOT / "frontend/src/coast.json"
TABLE = ROOT / "review/M5.0-STATION-INVENTORY.csv"
STEP = 200  # grid lines per degree: about 556 m north-south and 489 m east-west
SCENARIOS = {
    "Cabildo": ["cabildo"],
    "+ AEMET": ["cabildo", "aemet"],
    "+ GRAFCAN": ["cabildo", "aemet", "grafcan"],
    "+ levegőhálózat": ["cabildo", "aemet", "grafcan", "air"],
}
# Names of the assignment, with a point in the middle of the place (project's own choice).
PLACES = {
    "Izaña": (28.309, -16.499),
    "Teide (csúcs)": (28.272, -16.642),
    "Puerto de la Cruz": (28.414, -16.549),
    "La Orotava": (28.390, -16.523),
    "Los Realejos": (28.385, -16.583),
    "La Laguna": (28.488, -16.316),
    "Tenerife Norte": (28.483, -16.342),
    "Tenerife Sur": (28.045, -16.572),
    "Santa Cruz": (28.467, -16.250),
    "Anaga (Taganana)": (28.560, -16.217),
    "Teno (Punta de Teno)": (28.342, -16.921),
    "Vilaflor": (28.156, -16.636),
    "Adeje": (28.122, -16.726),
    "Arona": (28.100, -16.681),
    "Güímar": (28.311, -16.413),
}

type Ring = list[tuple[float, float]]


def rings() -> list[Ring]:
    """The coast as lists of (lon, lat), however deep the file nests them."""
    found: list[Ring] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list) and node:
            if isinstance(node[0], list) and len(node[0]) == 2 and isinstance(node[0][0], float):
                found.append([(float(a), float(b)) for a, b in node])
            else:
                for value in node:
                    walk(value)

    walk(json.loads(COAST.read_text(encoding="utf-8")))
    return found


def inside(lon: float, lat: float, ring: Ring) -> bool:
    odd = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            odd = not odd
    return odd


def grid() -> list[tuple[float, float]]:
    coast = max(rings(), key=len)
    return [
        (la / STEP, lo / STEP)
        for la in range(5580, 5730)
        for lo in range(-3400, -3210)
        if inside(lo / STEP, la / STEP, coast)
    ]


def thermometers(networks: list[str]) -> list[dict[str, str]]:
    with TABLE.open(encoding="utf-8", newline="") as file:
        return [
            row
            for row in csv.DictReader(file)
            if row["network"] in networks
            and row["state"] == "ACTIVE"
            and "air temperature" in row["measured_quantities"]
        ]


def nearest(place: tuple[float, float], among: list[dict[str, str]]) -> tuple[float, str]:
    return min(
        (
            km(*place, float(s["latitude"]), float(s["longitude"])),
            f"{s['network']} {s['station_id']}",
        )
        for s in among
    )


def main() -> None:
    points = grid()
    groups = {name: thermometers(networks) for name, networks in SCENARIOS.items()}
    print("| Forgatókönyv | Hely | Rácspont | Átlag km | Medián | p95 | Maximum | 3 km-en belül |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for name, group in groups.items():
        away = sorted(nearest(p, group)[0] for p in points)
        print(
            f"| {name} | {len(group)} | {len(away)} | {statistics.mean(away):.2f}"
            f" | {away[len(away) // 2]:.2f} | {away[int(len(away) * 0.95)]:.2f}"
            f" | {away[-1]:.2f} | {sum(a <= 3 for a in away) / len(away):.1%} |"
        )
    print("\n| Hely | " + " | ".join(groups) + " |\n|---|" + "---|" * len(groups))
    for place, at in PLACES.items():
        cells = ("{:.1f} km, {}".format(*nearest(at, group)) for group in groups.values())
        print(f"| {place} | " + " | ".join(cells) + " |")
    print(
        "\n| Hálózat | Hőmérő | Ismert magasság | Ebből 500 m-es sávonként |\n|---|---:|---:|---|"
    )
    for network in SCENARIOS["+ levegőhálózat"]:
        group = thermometers([network])
        known = [float(s["altitude_m"]) for s in group if s["altitude_m"] != "UNKNOWN"]
        bands = Counter(int(height // 500) * 500 for height in known)
        text = ", ".join(f"{band}–{band + 500} m: {bands[band]}" for band in sorted(bands))
        print(f"| {network} | {len(group)} | {len(known)} | {text or '–'} |")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
