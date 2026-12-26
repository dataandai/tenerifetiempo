"""Fetch one Cabildo stream once and store it.

    python -m tenerife.ingestion.collect 7 TEMP

Sends two live requests. Needs the app role's URL in TENERIFE_DATABASE_URL.
"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta

import httpx
from psycopg import Connection

from tenerife.ingestion.deliver import deliver_next
from tenerife.ingestion.http import Attempt, Limits, fetch
from tenerife.providers import cabildo
from tenerife.storage.ledger import connect, latest
from tenerife.storage.receipts import save


class CollectError(Exception):
    """The source gave no usable answer. The attempt itself is stored."""


async def collect(
    connection: Connection,
    client: httpx.AsyncClient,
    station: str,
    alias: str,
    *,
    base_url: str,
    now: datetime,
    limits: Limits | None = None,
) -> None:
    """Look up the sensor, then store yesterday's and today's readings as work."""
    catalogue = await fetch(client, cabildo.sensors_url(base_url, station), limits)
    await asyncio.to_thread(save, connection, cabildo.PROVIDER, catalogue)
    sensor, unit = cabildo.find_sensor(_body(catalogue), station, alias)

    # Yesterday too: rows of 23:50 may arrive, and be validated, after midnight.
    start, end = now.date() - timedelta(days=1), now.date() + timedelta(days=1)
    url = cabildo.readings_url(base_url, station, sensor, start, end)
    readings = await fetch(client, url, limits)
    work = {"station": station, "sensor": sensor, "alias": alias, "unit": unit}
    await asyncio.to_thread(
        save, connection, cabildo.PROVIDER, readings, work if readings.status == 200 else None
    )
    _body(readings)


def _body(attempt: Attempt) -> bytes:
    if attempt.status != 200 or attempt.body is None:
        raise CollectError(f"{attempt.failure or attempt.status} for {attempt.url}")
    return attempt.body


async def main() -> int:
    station, alias = sys.argv[1:]
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        async with httpx.AsyncClient() as client:
            try:
                await collect(
                    connection,
                    client,
                    station,
                    alias,
                    base_url=cabildo.BASE_URL,
                    now=datetime.now(UTC),
                )
            except (CollectError, cabildo.ResponseError) as error:
                print(f"no usable answer: {error}")
                return 1
        stream_id = None
        while (result := deliver_next(connection)) is not None:
            print(result)
            stream_id = None if isinstance(result, str) else result.stream_id
        if stream_id is None or (newest := latest(connection, stream_id)) is None:
            print("no measurement")
            return 1
        at, decision = newest
        value = f"{decision.value.text} {decision.value.unit}" if decision.value else "no value"
        print(
            f"station {station} {alias}: {value} [{decision.state}]"
            f" measured {at:%Y-%m-%d %H:%M} UTC"
        )
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
