"""Ask every Cabildo station once: sensors, freshness and evidence for its clock.

    python -m tenerife.ingestion.inventory fetch ../raw-data/m2c-inventory
    python -m tenerife.ingestion.inventory report ../raw-data/m2c-inventory
    python -m tenerife.ingestion.inventory stations ../raw-data/m2c-inventory \\
        > src/tenerife/providers/stations.json

``fetch`` sends about 270 live requests in 35 minutes and skips the answers it
already has. Do not run it next to the collector: the request limit is shared.
Pass a new folder for a new inventory. Nothing is written to the database.
"""

import asyncio
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from tenerife.domain.reading import loads_exact
from tenerife.ingestion.collector import SPACING
from tenerife.ingestion.http import fetch
from tenerife.providers import cabildo, timeproof
from tenerife.providers.timeproof import Check, Sample

SUMMER = (date(2026, 6, 19), date(2026, 6, 24))
SPRING = (timeproof.SPRING_DAY, timeproof.SPRING_DAY + timedelta(days=1))


@dataclass(frozen=True, slots=True)
class Answer:
    status: int | None
    received_at: datetime
    body: bytes


def load(folder: Path, name: str) -> Answer | None:
    meta = folder / f"{name}.json"
    if not meta.exists():
        return None
    found = json.loads(meta.read_text("utf-8"))
    return Answer(
        found["status"],
        datetime.fromisoformat(found["received_at"]),
        (folder / f"{name}.body").read_bytes(),
    )


async def ask(client: httpx.AsyncClient, folder: Path, name: str, url: str) -> Answer | None:
    """The stored answer, or one request with up to two repeats."""
    for _ in range(3):
        if (stored := load(folder, name)) is not None:
            return stored
        attempt = await fetch(client, url)
        await asyncio.sleep(SPACING.total_seconds())
        print(f"{attempt.received_at:%H:%M:%S} {name} {attempt.status} {attempt.failure or ''}")
        if attempt.status in (401, 403, 429):
            raise SystemExit("the provider refuses requests, stop and try later")
        if attempt.status in (200, 404):
            (folder / f"{name}.body").write_bytes(attempt.body or b"")
            meta = {
                "url": url,
                "status": attempt.status,
                "received_at": attempt.received_at.isoformat(),
            }
            (folder / f"{name}.json").write_text(json.dumps(meta), "utf-8")
    return load(folder, name)


def stations(folder: Path) -> list[dict[str, Any]]:
    answer = load(folder, "stations")
    if answer is None or answer.status != 200:
        raise SystemExit("no station list")
    found: list[dict[str, Any]] = loads_exact(answer.body)["stations"]
    return found


def sensors(folder: Path, station: str) -> dict[str, tuple[str, str]]:
    """alias -> (id, unit). Empty if the station did not answer."""
    answer = load(folder, f"{station}-sensors")
    if answer is None or answer.status != 200:
        return {}
    (found,) = loads_exact(answer.body)["stations"]
    return {s["sensor_alias"]: (s["id_weatherstationsensor"], s["unit"]) for s in found["sensors"]}


def samples(answer: Answer | None) -> list[Sample]:
    """Rows with a raw value. The time is only read as if it were UTC."""
    if answer is None or answer.status != 200:
        return []
    found = []
    for sensor in loads_exact(answer.body)["readings"]["sensors"]:
        for row in sensor["values"]:
            try:
                at = datetime.fromisoformat(row["observation_date"]).replace(tzinfo=UTC)
                found.append((at, float(row["observation_value"])))
            except (ValueError, TypeError, KeyError):
                continue
    return found


async def collect(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient() as client:
        await ask(client, folder, "stations", f"{cabildo.BASE_URL}/stations")
        for row in stations(folder):
            station = row["id_weatherstation"]
            await ask(
                client,
                folder,
                f"{station}-sensors",
                cabildo.sensors_url(cabildo.BASE_URL, station),
            )
            have = sensors(folder, station)
            for name, alias, window in _questions(have, datetime.now(UTC).date()):
                url = cabildo.readings_url(cabildo.BASE_URL, station, have[alias][0], *window)
                await ask(client, folder, f"{station}-{name}", url)


def _questions(
    have: dict[str, tuple[str, str]], today: date
) -> Iterator[tuple[str, str, tuple[date, date]]]:
    any_alias = "TEMP" if "TEMP" in have else next(iter(have), None)
    if any_alias is not None:
        yield "now", any_alias, (today, today + timedelta(days=1))
        yield "spring", any_alias, SPRING
    if "RAD" in have:
        yield "summer", "RAD", SUMMER


def checks(folder: Path, row: dict[str, Any]) -> list[Check]:
    station = row["id_weatherstation"]
    today = load(folder, f"{station}-now")
    return [
        timeproof.spring(samples(load(folder, f"{station}-spring"))),
        timeproof.now(samples(today), today.received_at if today else datetime.now(UTC)),
        timeproof.summer(
            samples(load(folder, f"{station}-summer")),
            float(row["latitude"]),
            float(row["longitude"]),
        ),
    ]


def report(folder: Path) -> str:
    """Markdown tables: what the catalogue lists, what was fresh, whose clock is proven."""
    lines = [
        "| Állomás | Név | Község | m | Szenzorok | Legutóbbi mérés (UTC) | Kora"
        " | Tavaszi átállás | Nyári fény | Óra |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in sorted(stations(folder), key=lambda row: int(row["id_weatherstation"])):
        station = row["id_weatherstation"]
        found = checks(folder, row)
        spring, _, summer = found
        today = load(folder, f"{station}-now")
        newest = max((at for at, _ in samples(today)), default=None)
        if today is None:
            last, age = "nem válaszolt", "ismeretlen"
        elif newest is None:
            last, age = "ma nincs", "nincs friss"
        else:
            minutes = (today.received_at - newest).total_seconds() / 60
            last = f"{newest:%m-%d %H:%M}"
            age = f"{minutes:.0f} perc" + ("" if minutes <= 30 else ", régi")
        verdict = "UTC" if timeproof.proven(found) else "nem igazolt"
        if any(check.verdict is timeproof.Verdict.NOT_UTC for check in found):
            verdict = "**nem UTC**"
        cells = [
            station,
            row["name"],
            row["municipality_name"],
            row["altitude"],
            ", ".join(sorted(sensors(folder, station))) or "?",
            last,
            age,
            spring.detail,
            summer.detail,
            verdict,
        ]
        lines.append("| " + " | ".join(str(cell).replace("|", "/") for cell in cells) + " |")
    return "\n".join(lines)


def catalogue(folder: Path) -> str:
    """The station list as the JSON file of providers/stations.py."""
    listed = load(folder, "stations")
    assert listed is not None
    rows = [
        {
            "station": row["id_weatherstation"],
            "name": row["name"].strip(),
            "municipality": row["municipality_name"].strip(),
            "altitude": row["altitude"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "installed_on": row["date_install"][:10],
            "sensors": sorted(sensors(folder, row["id_weatherstation"])),
        }
        for row in sorted(stations(folder), key=lambda row: int(row["id_weatherstation"]))
    ]
    found = {"catalogued_on": f"{listed.received_at:%Y-%m-%d}", "stations": rows}
    return json.dumps(found, ensure_ascii=False, indent=1)


def main() -> int:
    match sys.argv[1:]:
        case ["fetch", folder]:
            asyncio.run(collect(Path(folder)))
        case ["report", folder]:
            print(report(Path(folder)))
        case ["stations", folder]:
            print(catalogue(Path(folder)))
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
