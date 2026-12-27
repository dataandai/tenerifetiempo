"""From the fields of the kept answers to channels and stored events, as one table.

    python tools/discovery/channels.py

Reads what fetch.py and grafcan_archive.py kept, and the station inventory. No network.
The daily numbers must be those of capacity.py; the script stops if they are not.
"""

import csv
import json
import sys
from collections import defaultdict

import capacity
import overlaps
from coverage import TABLE
from inventory import AEMET, DERIVED, grafcan

# 8 valley stations with every sensor, 51 more with the thermometer only (STATUS.md).
CABILDO_COLLECTED = 44 + 51


def main() -> None:
    with TABLE.open(encoding="utf-8", newline="") as file:
        table = list(csv.DictReader(file))
    pairs: dict[str, int] = defaultdict(int)
    for row in table:
        if row["state"] == "ACTIVE":
            pairs[row["network"]] += int(row["quantity_count"])
    planned = {s.name.split()[0]: s for s in capacity.SOURCES}
    lines: list[tuple[str, int, int, int, int, int]] = []

    lines.append(("cabildo", pairs["cabildo"], 0, CABILDO_COLLECTED, 0, pairs["cabildo"]))

    fields: dict[str, set[str]] = defaultdict(set)
    for row in json.loads(overlaps.latest("aemet-obs-all-data", "latin-1")):
        if overlaps.on_island(row["lat"], row["lon"]):
            fields[row["idema"]] |= {k for k in row if k in AEMET or k in DERIVED}
    raw = sum(map(len, fields.values()))
    derived = sum(len(names & DERIVED) for names in fields.values())
    lines.append(("aemet", raw, derived, raw - derived, 0, pairs["aemet"]))

    summary = json.loads((overlaps.OUT / "grafcan-2026-summary.json").read_text(encoding="utf-8"))
    names = [key.split("|") for key in summary]
    derived = sum(name in DERIVED for _, name in names)
    assert len({(s, grafcan(n)) for s, n in names if n not in DERIVED}) == pairs["grafcan"]
    lines.append(("grafcan", len(names), derived, len(names) - derived, 0, pairs["grafcan"]))

    air = json.loads(overlaps.latest("air-realtime"))
    here = {
        s["id"]
        for s in air["stations"]
        if overlaps.on_island(s["coordinates"]["latitude"], s["coordinates"]["longitude"])
    }
    kind = {
        (p["stationId"], p["parameter"]["id"]): p["parameter"]["name"] for p in air["parameters"]
    }
    signals: dict[tuple[int, int], bool] = defaultdict(bool)
    for row in air["datasets"]:
        if row["stationId"] in here:
            signals[row["stationId"], row["parameterId"]] |= row["temporalValue"] is not None
    measured = {key: seen for key, seen in signals.items() if kind[key] not in DERIVED}
    silent = sum(not seen for seen in measured.values())
    lines.append(
        ("air", len(signals), len(signals) - len(measured), len(measured), silent, pairs["air"])
    )

    print(
        "| Forrás | Nyers mező vagy jel | Számított, kihagyva | Tárolandó folyam"
        " | Ebből érték nélkül a mintában | Állomás × mennyiség a leltárban"
        " | Új érték naponta | Kapott érték naponta |\n|---|---:|---:|---:|---:|---:|---:|---:|"
    )
    for name, raw, derived, streams, silent, quantities in lines:
        source = planned[name]
        per_day = 24 if name in ("aemet", "air") else 144
        assert source.unique == streams * per_day, name
        print(
            f"| {name} | {raw} | {derived} | {streams} | {silent} | {quantities}"
            f" | {source.unique} | {source.received} |"
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
