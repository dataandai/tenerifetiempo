"""Collect the watched Cabildo streams until stopped.

    python -m tenerife.ingestion.collector watch 7 TEMP 10              # every 10 minutes
    python -m tenerife.ingestion.collector watch 7 TEMP 10 2026-12-01   # and the days since
    python -m tenerife.ingestion.collector run

Needs the app role's URL in TENERIFE_DATABASE_URL. ``run`` sends live requests.
"""

import asyncio
import logging
import os
import random
import signal
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from psycopg import Connection

from tenerife.ingestion.deliver import deliver_next
from tenerife.ingestion.http import Attempt, Limits, fetch
from tenerife.providers import cabildo
from tenerife.storage import tasks
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.tasks import Outcome, Task

log = logging.getLogger("tenerife.collector")

SPACING = timedelta(seconds=60 / 8)  # the provider documents 10 requests a minute
IDLE_SECONDS = 2.0


def retry_after(header: str | None, now: datetime) -> timedelta | None:
    """The wait a server asks for, at most a day. None if it says nothing usable."""
    if header is None:
        return None
    try:
        if header.strip().isdecimal():
            wait = timedelta(seconds=min(int(header), 86400))
        else:
            wait = parsedate_to_datetime(header).astimezone(UTC) - now
    except (ValueError, OverflowError):
        return None
    return min(max(wait, timedelta(0)), timedelta(days=1))


def judge(
    attempt: Attempt, unusable: str | None, tries: int, now: datetime, jitter: float
) -> Outcome:
    """Decide what one attempt means. ``jitter`` is a random number in [0, 1)."""
    if attempt.status == 200 and unusable is None:
        return Outcome("done")
    error = attempt.failure or unusable or f"http_{attempt.status}"
    if attempt.status in (401, 403):
        # Repeating does not help. Look again in an hour, for all streams.
        return Outcome("failed", error, pause_until=now + timedelta(hours=1))
    if attempt.status is not None and attempt.status != 200:
        if attempt.status != 429 and attempt.status < 500:
            return Outcome("failed", error)
    asked = retry_after(attempt.retry_after, now) if attempt.status in (429, 503) else None
    if attempt.status == 429:
        asked = max(asked or timedelta(0), timedelta(minutes=1))
    wait = timedelta(seconds=jitter * min(600, 30 * 2**tries))
    again = now + max(wait, asked or timedelta(0))
    pause = None if asked is None else now + asked
    if tries >= tasks.MAX_ATTEMPTS:
        return Outcome("failed", error, pause_until=pause)
    return Outcome("open", error, again, pause)


async def step(
    connection: Connection,
    client: httpx.AsyncClient,
    now: Callable[[], datetime],
    *,
    base_url: str,
    limits: Limits | None = None,
    jitter: Callable[[], float] = random.random,
) -> bool:
    """Process waiting responses, then make at most one request. False if idle."""
    while (result := deliver_next(connection)) is not None:
        log.info("delivered %s", result)
    tasks.plan(connection, cabildo.PROVIDER, now())
    task = tasks.claim(connection, cabildo.PROVIDER, now(), SPACING)
    if task is None:
        return False
    # No transaction is open here.
    attempt = await fetch(client, _url(base_url, task), limits)
    _store(connection, task, attempt, now(), jitter())
    return True


def _url(base_url: str, task: Task) -> str:
    if task.kind == "catalogue":
        return cabildo.sensors_url(base_url, task.station)
    assert task.sensor and task.window_from and task.window_to
    return cabildo.readings_url(
        base_url, task.station, task.sensor, task.window_from, task.window_to
    )


def _store(
    connection: Connection, task: Task, attempt: Attempt, now: datetime, jitter: float
) -> None:
    """TX1: receipt, body, follow-up work and the state of the task, together."""
    with connection.transaction():
        unusable: str | None = None
        work = None
        sensors: dict[str, tuple[str, str] | None] = {}
        if attempt.status == 200 and attempt.body is not None:
            try:
                if task.kind == "catalogue":
                    for alias in tasks.watched_aliases(connection, cabildo.PROVIDER, task.station):
                        try:
                            found = cabildo.find_sensor(attempt.body, task.station, alias)
                        except cabildo.UnknownSensor as error:
                            # One wrong name must not stop the station's other streams.
                            log.error("station=%s: %s", task.station, error)
                            found = None
                        sensors[alias] = found
                else:
                    assert task.sensor and task.alias and task.unit
                    cabildo.check_readings(attempt.body, task.station, task.sensor)
                    work = {
                        "station": task.station,
                        "sensor": task.sensor,
                        "alias": task.alias,
                        "unit": task.unit,
                    }
                    if task.kind == "audit":
                        work["audit_from"] = f"{task.window_from}T00:00:00+00:00"
                        work["audit_to"] = f"{task.window_to}T00:00:00+00:00"
            except cabildo.ResponseError as error:
                unusable = f"unusable: {error}"[:500].encode("ascii", "backslashreplace").decode()
        save(connection, cabildo.PROVIDER, attempt, work)
        outcome = judge(attempt, unusable, task.attempts, now, jitter)
        owned = tasks.finish(connection, cabildo.PROVIDER, task, outcome, now, attempt.receipt_id)
        if owned and outcome.state == "done" and task.kind == "catalogue":
            tasks.set_sensors(connection, cabildo.PROVIDER, task.station, sensors, now)
    log.log(
        logging.INFO if outcome.state == "done" else logging.WARNING,
        "%s station=%s alias=%s window=%s..%s try=%s receipt=%s -> %s %s%s",
        task.kind,
        task.station,
        task.alias,
        task.window_from,
        task.window_to,
        task.attempts,
        attempt.receipt_id,
        outcome.state,
        outcome.error or "",
        "" if owned else " (lease lost)",
    )


async def run(connection: Connection, stop: asyncio.Event) -> None:
    """Work until ``stop`` is set. A request in progress is finished and stored."""
    async with httpx.AsyncClient() as client:
        while not stop.is_set():
            busy = await step(
                connection,
                client,
                lambda: tasks.clock(connection),
                base_url=cabildo.BASE_URL,
            )
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), IDLE_SECONDS)
                except TimeoutError:
                    pass
    while deliver_next(connection) is not None:
        pass


async def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        match sys.argv[1:]:
            case ["watch", station, alias, minutes, *since] if len(since) < 2:
                if station not in cabildo.PROVEN_UTC:
                    print(f"station {station}: its clock is not proven, see docs/allomasok.md")
                    return 1
                today = tasks.clock(connection).date()
                first = date.fromisoformat(since[0]) if since else today
                every = timedelta(minutes=int(minutes))
                tasks.watch(connection, cabildo.PROVIDER, station, alias, every, first)
            case ["run"]:
                stop = asyncio.Event()
                loop = asyncio.get_running_loop()
                for name in (signal.SIGINT, signal.SIGTERM):
                    signal.signal(name, lambda *_: loop.call_soon_threadsafe(stop.set))
                await run(connection, stop)
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
