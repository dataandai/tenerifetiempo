"""How long after its own time does a measurement appear? Asks a few sources every few minutes.

    python tools/discovery/latency.py MINUTES EVERY_MINUTES

The result is an upper bound: the row appeared between the last answer without it and the first
answer with it. Both ends are written, to raw-data/m5/latency.jsonl.
"""

import json
import sys
import time
from datetime import UTC, datetime

from aemet import dataset
from fetch import OUT, get

AIR = "https://www3.gobiernodecanarias.org/calidadambiental/calidadaire/assets/data"
METAR = "https://aviationweather.gov/api/data/metar?ids=GCXO,GCTS&format=json&hours=3"
IOC = "https://www.ioc-sealevelmonitoring.org/service.php?query=station&format=json&code="


def newest() -> dict[str, str]:
    """Source and station to the time of its newest row."""
    found: dict[str, str] = {}
    for station in ("C430E", "C447A", "C458Z", "C419X", "C449F"):
        body = dataset(
            f"lat-aemet-{station}", f"/observacion/convencional/datos/estacion/{station}"
        )
        if body:
            found[f"aemet {station}"] = max(r["fint"] for r in json.loads(body.decode("latin-1")))
    if body := get("lat-metar", METAR):
        for row in json.loads(body):
            key = f"metar {row['icaoId']}"
            found[key] = max(found.get(key, ""), row["reportTime"])
    if body := get("lat-air", f"{AIR}/realtime-version.json"):
        answer = json.loads(body)
        found["air"] = f"{answer['referenceTimestamp']} generated {answer['generatedAt']}"
    for code in ("tene", "gara1"):
        if body := get(f"lat-ioc-{code}", IOC + code):
            found[f"ioc {code}"] = json.loads(body)["sensors"][0]["lasttime"]
    return found


if __name__ == "__main__":
    end = time.monotonic() + 60 * float(sys.argv[1])
    before: dict[str, tuple[str, str]] = {}
    while time.monotonic() < end:
        begun = time.monotonic()
        try:
            answers = newest()
        except (ValueError, KeyError, TypeError) as error:
            print(type(error).__name__, file=sys.stderr)
            answers = {}
        at = datetime.now(UTC).isoformat()
        with (OUT / "latency.jsonl").open("a", encoding="utf-8") as log:
            for key, value in answers.items():
                old = before.get(key)
                if old and old[0] != value:
                    line = {"source": key, "row": value, "not_yet_at": old[1], "seen_at": at}
                    log.write(json.dumps(line) + "\n")
                before[key] = (value, at)
        time.sleep(max(0.0, 60 * float(sys.argv[2]) - (time.monotonic() - begun)))
