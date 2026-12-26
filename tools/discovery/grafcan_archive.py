"""One year of the official GRAFCAN archive, read as a stream. Only Tenerife rows are looked at.

    python tools/discovery/grafcan_archive.py 2026 KEEP_FROM_DATE

Writes counts per station and stream, and the rows from KEEP_FROM_DATE on, to raw-data/m5/.
About 280 MB of transfer. The archive itself is not stored.
"""

import csv
import io
import json
import sys
import zipfile
from collections import Counter

from fetch import OUT
from remote_zip import Remote

URL = "https://opendata.sitcan.es/upload/meteorologia/observaciones.zip"


def main(year: str, keep_from: str) -> None:
    file = sorted(OUT.glob("grafcan-stations-2*.body"))[-1]
    stations = list(csv.DictReader(io.StringIO(file.read_text(encoding="utf-8"))))
    things = {s["thing_id"] for s in stations if "(Tenerife)" in s["location_description"]}
    found: dict[str, dict] = {}
    kept = (OUT / f"grafcan-{year}-tail.csv").open("w", encoding="utf-8", newline="")
    archive = zipfile.ZipFile(io.BufferedReader(Remote(URL), 1 << 22))
    with archive.open(f"observaciones_{year}.csv") as raw:
        lines = io.TextIOWrapper(raw, encoding="utf-8")
        kept.write(next(lines))
        for line in lines:
            thing = line[: line.index(",")]
            if thing not in things:
                continue
            _, name, begin, end, at, value, unit, validity = next(csv.reader([line]))
            entry = found.setdefault(
                f"{thing}|{name}",
                {
                    "n": 0,
                    "first": at,
                    "last": at,
                    "unit": Counter(),
                    "validity": Counter(),
                    "offset": Counter(),
                    "decimals": Counter(),
                    "days": Counter(),
                    "same_time": 0,
                },
            )
            entry["n"] += 1
            entry["first"], entry["last"] = min(entry["first"], at), max(entry["last"], at)
            entry["unit"][unit] += 1
            entry["validity"][validity.strip()] += 1
            entry["offset"][at[19:]] += 1
            entry["decimals"][len(value.partition(".")[2])] += 1
            entry["same_time"] += begin == end
            if at[5:10] in ("03-29", "06-21", "10-25"):
                entry["days"][at[:10]] += 1
            if at >= keep_from:
                kept.write(line)
    kept.close()
    (OUT / f"grafcan-{year}-summary.json").write_text(json.dumps(found, indent=1), "utf-8")
    print(len(found), "streams,", sum(e["n"] for e in found.values()), "rows")


if __name__ == "__main__":
    main(*sys.argv[1:])
