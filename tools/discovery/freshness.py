"""How old the newest temperature of every station was, in samples that carry their own time.

    python tools/discovery/freshness.py

Age is the time of our request minus the time of the measurement. The networks were asked at
different moments, so the lines are not one picture of the island. The GRAFCAN archive is a
daily file: its age says nothing about the live service. Cabildo comes from the project's
own running API, only GET, at the moment of this run.
"""

import json
import statistics
import sys
from datetime import UTC, datetime

import overlaps
from coverage import thermometers


def asked(name: str) -> datetime:
    """When fetch.py began the request of the newest kept file of this name."""
    newest = ""
    with (overlaps.OUT / "index.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            if entry["name"] == name and entry["status"] == 200:
                newest = max(newest, entry["started_at"])
    return datetime.fromisoformat(newest)


def show(name: str, at: datetime, newest: dict[str, datetime], expected: int) -> None:
    ages = sorted((at - seen).total_seconds() / 60 for seen in newest.values())
    limits = " | ".join(str(sum(age <= limit for age in ages)) for limit in (30, 60, 120))
    print(
        f"| {name} | {at:%m-%d %H:%M} | {expected} | {len(ages)} | {statistics.median(ages):.0f}"
        f" | {ages[-1]:.0f} | {limits} |"
    )


def main() -> None:
    print("| Forrás | Lekérés (UTC) | Hely | Időbélyeges érték | Medián kor, perc", end=" ")
    print("| Legnagyobb | ≤30 | ≤60 | ≤120 perc |\n|---|---|---:|---:|---:|---:|---:|---:|---:|")
    newest: dict[str, datetime] = {}
    mine = {s["station_id"] for s in thermometers(["cabildo"])}
    now = datetime.now(UTC)
    for station in sorted(mine):
        for m in overlaps.own(f"/stations/{station}/latest")["measurements"]:
            if m["measurement"] == "TEMP":
                newest[station] = datetime.fromisoformat(m["observed_at"])
    show("Cabildo, saját API", now, newest, len(mine))

    newest = {}
    mine = {s["station_id"] for s in thermometers(["aemet"])}
    for row in json.loads(overlaps.latest("aemet-obs-all-data", "latin-1")):
        if row["idema"] in mine and row.get("ta") is not None:
            at = datetime.fromisoformat(row["fint"])
            newest[row["idema"]] = max(at, newest.get(row["idema"], at))
    show("AEMET", asked("aemet-obs-all-data"), newest, len(mine))

    newest = {}
    mine = {s["station_id"] for s in thermometers(["air"])}
    air = json.loads(overlaps.latest("air-realtime"))
    kind = {(p["stationId"], p["parameter"]["id"]): p["parameter"]["name"]
            for p in air["parameters"]}  # fmt: skip
    for row in air["datasets"]:
        station = str(row["stationId"])
        if station in mine and row["temporalValue"] is not None:
            if kind[row["stationId"], row["parameterId"]] == "TMP":
                # Winter: local time is UTC. Nothing is known about summer.
                at = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=UTC)
                newest[station] = max(at, newest.get(station, at))
    show("Levegőhálózat", asked("air-realtime"), newest, len(mine))

    summary = json.loads((overlaps.OUT / "grafcan-2026-summary.json").read_text(encoding="utf-8"))
    last = {
        key.split("|")[0]: datetime.fromisoformat(value["last"])
        for key, value in summary.items()
        if "Air temperature (avg.)" in key
    }
    print(
        f"\nGRAFCAN, daily archive: {len(last)} stations, last row between"
        f" {min(last.values()):%Y-%m-%d %H:%M} and {max(last.values()):%Y-%m-%d %H:%M} UTC."
        " Not a sample of the live service."
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
