"""Which stations of different networks may be one instrument? Distance first, then the numbers.

    python tools/discovery/overlaps.py

Reads the files kept by the other scripts and, read-only, the project's own running API for
the Cabildo values. Closeness alone proves nothing: every pair is compared hour by hour.
"""

import csv
import io
import json
import math
import re
import sys
import urllib.request
from datetime import UTC, datetime, timedelta

from fetch import OUT

OWN = "http://127.0.0.1:8010/api/v1"
NEAR_KM = 1.5


def latest(name: str, encoding: str = "utf-8") -> str:
    return sorted(OUT.glob(f"{name}-2*.body"))[-1].read_text(encoding=encoding)


def own(path: str):  # type: ignore[no-untyped-def]
    with urllib.request.urlopen(OWN + path, timeout=30) as answer:
        return json.load(answer)


def km(a: dict, b: dict) -> float:
    la, lb = math.radians(a["lat"]), math.radians(b["lat"])
    dlon = math.radians(b["lon"] - a["lon"])
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(dlon / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def on_island(lat: float, lon: float) -> bool:
    """A box that holds Tenerife and no part of another island (La Gomera ends at -17.10)."""
    return 27.95 < lat < 28.65 and -16.95 < lon < -16.05


def stations() -> list[dict]:
    found = []
    for s in own("/stations")["stations"]:
        found.append(
            {
                "net": "cabildo",
                "id": s["station"],
                "name": s["name"],
                "lat": float(s["latitude"]),
                "lon": float(s["longitude"]),
                "alt": float(s["altitude_m"]),
                "sensors": s["sensors"],
            }
        )
    aemet = json.loads(latest("aemet-obs-all-data", "latin-1"))
    for row in {r["idema"]: r for r in aemet if on_island(r["lat"], r["lon"])}.values():
        found.append(
            {
                "net": "aemet",
                "id": row["idema"],
                "name": row["ubi"].strip(),
                "lat": row["lat"],
                "lon": row["lon"],
                "alt": row["alt"],
            }
        )
    for row in csv.DictReader(io.StringIO(latest("grafcan-stations"))):
        lon, lat = map(float, re.findall(r"-?[\d.]+", row["location_coordinates"]))
        if on_island(lat, lon):
            found.append(
                {
                    "net": "grafcan",
                    "id": row["thing_id"],
                    "name": row["location_description"],
                    "lat": lat,
                    "lon": lon,
                    "alt": None,
                    "until": row["date_to"],
                }
            )
    for s in json.loads(latest("air-realtime"))["stations"]:
        place = s["coordinates"]
        if on_island(place["latitude"], place["longitude"]):
            found.append(
                {
                    "net": "air",
                    "id": str(s["id"]),
                    "name": s["name"],
                    "lat": place["latitude"],
                    "lon": place["longitude"],
                    "alt": place["altitude"] or None,
                }
            )
    for row in json.loads(latest("awc-station")):
        found.append(
            {
                "net": "metar",
                "id": row["icaoId"],
                "name": row["site"],
                "lat": row["lat"],
                "lon": row["lon"],
                "alt": row["elev"],
            }
        )
    return found


def temperatures(net: str, ident: str) -> dict[str, float]:
    """Time (UTC, whole ten minutes) to air temperature."""
    if net == "aemet":
        rows = json.loads(latest("aemet-obs-all-data", "latin-1"))
        return {r["fint"][:16]: r["ta"] for r in rows if r["idema"] == ident and "ta" in r}
    if net == "metar":
        rows = json.loads(latest("metar"))
        return {r["reportTime"][:16]: r["temp"] for r in rows if r["icaoId"] == ident}
    if net == "air":
        rows = json.loads(latest("air-realtime"))["datasets"]
        return {
            r["timestamp"][:16]: r["temporalValue"]
            for r in rows
            if str(r["stationId"]) == ident
            and r["parameterId"] == 83
            and r["temporalValue"] is not None
        }
    if net == "grafcan":
        file = OUT / "grafcan-2026-tail.csv"
        if not file.exists():
            return {}
        with file.open(encoding="utf-8") as lines:
            return {
                r["result_time"][:16].replace(" ", "T"): float(r["result"])
                for r in csv.DictReader(lines)
                if r["thing_id"] == ident
                and r["datastream_name"] == "Air temperature (avg.)"
                and r["result_time"][19:] == "+00"
            }
    streams = [
        m for m in own(f"/stations/{ident}/latest")["measurements"] if m["measurement"] == "TEMP"
    ]
    if not streams:
        return {}
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    found = {}
    for start in (day - timedelta(days=1), day):
        path = (
            f"/stations/{ident}/history?stream={streams[0]['stream_id']}"
            f"&from={start:%Y-%m-%dT%H:%M:%SZ}&to={start + timedelta(days=1):%Y-%m-%dT%H:%M:%SZ}"
        )
        for point in own(path)["points"]:
            if point["value_text"] is not None:
                found[point["observed_at"][:16]] = float(point["value_text"])
    return found


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    known = stations()
    pairs = []
    for i, a in enumerate(known):
        for b in known[i + 1 :]:
            if a["net"] != b["net"] and (away := km(a, b)) < NEAR_KM:
                pairs.append((away, a, b))
    for away, a, b in sorted(pairs, key=lambda p: p[0]):
        x, y = temperatures(a["net"], a["id"]), temperatures(b["net"], b["id"])
        both = sorted(x.keys() & y.keys())
        apart = [abs(x[t] - y[t]) for t in both]
        text = "no common hour"
        if both:
            same = sum(d < 0.0001 for d in apart)
            text = f"{len(both)} common, {same} equal, "
            text += f"mean {sum(apart) / len(apart):.2f}, max {max(apart):.2f}"
        print(
            f"{away * 1000:5.0f} m  {a['net']} {a['id']} {a['name'][:38]} ({a['alt']}) | "
            f"{b['net']} {b['id']} {b['name'][:46]} ({b['alt']}) | {text}"
        )
