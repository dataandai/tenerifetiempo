"""Collect the sources that always answer with their last few hours, until stopped.

    python -m tenerife.ingestion.sources run aemet metar        # these, nothing else
    python -m tenerife.ingestion.sources run aemet metar air    # air: for local use only
    python -m tenerife.ingestion.sources status                 # exit code 1 if one is silent

Needs the app role's URL in TENERIFE_DATABASE_URL, and AEMET_API_KEY for aemet. ``run``
sends live requests. There is no task table: an answer covers 3 to 24 hours, so asking
again soon enough misses nothing, and what was missed for longer cannot be asked for.

The AEMET key goes into one request header. It is never stored, printed or logged, and
neither is the signed address that AEMET gives for the data.
"""

import asyncio
import logging
import os
import random
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
from psycopg import Connection
from psycopg.types.json import Jsonb

from tenerife.domain.reading import loads_exact
from tenerife.ingestion.collector import retry_after
from tenerife.ingestion.http import Attempt, Limits, fetch
from tenerife.providers import aemet, air, metar
from tenerife.providers.base import ResponseError
from tenerife.providers.registry import adapter_for
from tenerife.providers.stations import AEMET
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.tasks import clock

log = logging.getLogger("tenerife.sources")

# Between any two questions. AEMET allows 40 connections a minute and needs two for each.
SPACING_SECONDS = 4.0
IDLE_SECONDS = 2.0
REFUSED = timedelta(hours=1)  # after 401 or 403, for the whole provider
SILENT = timedelta(hours=3)
LINK_HOSTS = (".aemet.es", ".cloudfront.net")  # where AEMET keeps the data itself


@dataclass(slots=True)
class Source:
    """One address that is asked again and again, and how its last tries went."""

    provider: str
    url: str
    work: Mapping[str, str]
    every: timedelta
    due: datetime = datetime.min.replace(tzinfo=UTC)
    failures: int = 0


def sources(providers: Sequence[str]) -> list[Source]:
    version = {"adapter": "1"}
    known = {
        aemet.PROVIDER: [
            Source(
                aemet.PROVIDER,
                aemet.url(station),
                version | {"station": station},
                timedelta(minutes=30),
            )
            for station in AEMET
        ],
        metar.PROVIDER: [
            Source(metar.PROVIDER, metar.URL, {"adapter": "2"}, timedelta(minutes=10))
        ],
        air.PROVIDER: [Source(air.PROVIDER, air.URL, version, timedelta(hours=1))],
    }
    return [source for provider in providers for source in known[provider]]


def resume(connection: Connection, found: Sequence[Source]) -> None:
    """Go on from the last answer that was good, so that a restart asks nothing twice."""
    for source in found:
        row = connection.execute(
            "SELECT r.started_at FROM ledger.receipt r"
            " JOIN queue.outbox o USING (receipt_id)"
            " WHERE (r.provider, r.url) = (%s, %s) AND o.payload = %s"
            " ORDER BY o.position DESC LIMIT 1",
            [source.provider, source.url, Jsonb(dict(source.work))],
        ).fetchone()
        if row is not None:
            source.due = row[0] + source.every


@dataclass(frozen=True, slots=True)
class Answer:
    attempt: Attempt  # what is stored
    status: int | None  # of the request that decided, also where nothing of it is stored


async def ask(
    client: httpx.AsyncClient, source: Source, key: str | None, limits: Limits | None = None
) -> Answer:
    """One question. For AEMET two requests: where the data is, then the data."""
    if source.provider != aemet.PROVIDER:
        attempt = await fetch(client, source.url, limits)
        return Answer(attempt, attempt.status)
    assert key
    first = await fetch(client, source.url, limits, {"api_key": key})
    link, status = _link(first)
    if link is None:
        # Its body is not kept: it may hold the signed address.
        failure = first.failure or (f"link_http_{status}" if status != 200 else "link_unusable")
        return Answer(replace(first, status=None, body=None, failure=failure), status)
    try:
        second = await fetch(client, link, limits)
    except (httpx.InvalidURL, ValueError):  # its text would hold the address
        failure = "link_unusable"
        return Answer(replace(first, status=None, body=None, failure=failure), None)
    return Answer(replace(second, url=source.url), second.status)


def _link(first: Attempt) -> tuple[str | None, int | None]:
    """The address of the data, and the status that counts: AEMET also puts it in the body."""
    if first.status != 200 or first.body is None:
        return None, first.status
    try:
        found = loads_exact(first.body, "latin-1")
        status = int(found["estado"])
        if status != 200:
            return None, status
        parts = urlsplit(found["datos"])
        host = parts.hostname or ""
        good = parts.scheme == "https" and host.endswith(LINK_HOSTS)
        return (found["datos"] if good else None), 200
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, 200


def store(
    connection: Connection, group: Sequence[Source], source: Source, answer: Answer, now: datetime
) -> str:
    """TX1, then when to ask again. Says what happened."""
    attempt = answer.attempt
    failure = attempt.failure
    if attempt.body is not None and attempt.status != 200:
        failure = f"http_{attempt.status}"
    elif attempt.body is not None:
        try:
            adapter_for(source.provider, source.work).split(source.work, attempt.body)
        except ResponseError as error:
            failure = f"unusable: {error}"[:300]
    if failure is not None:
        save(connection, source.provider, attempt)
        _later(group, source, answer, now)
        return f"failed {ascii(failure)[1:-1]}, again at {source.due:%H:%M:%S}"
    # Also when nothing in it is new: every occurrence keeps its own rows (ADR-004).
    save(connection, source.provider, attempt, source.work)
    source.due, source.failures = now + source.every, 0
    return "stored"


def _later(group: Sequence[Source], source: Source, answer: Answer, now: datetime) -> None:
    source.failures += 1
    wait = min(source.every, timedelta(minutes=1) * 2 ** min(source.failures - 1, 10))
    source.due = now + wait * (0.75 + random.random() / 2)
    pause = None
    if answer.status in (401, 403):
        pause = REFUSED
    elif answer.status in (429, 503):
        pause = retry_after(answer.attempt.retry_after, now)
        if answer.status == 429:
            pause = max(pause or timedelta(0), timedelta(minutes=2))
    if pause is not None:
        for other in group:
            if other.provider == source.provider:
                other.due = max(other.due, now + pause)


async def step(
    connection: Connection,
    client: httpx.AsyncClient,
    group: Sequence[Source],
    key: str | None,
    now: Callable[[], datetime],
    limits: Limits | None = None,
) -> bool:
    """Ask the one that has waited longest, and store the answer. False if none is due."""
    source = min(group, key=lambda source: source.due)
    if source.due > now():
        return False
    answer = await ask(client, source, key, limits)  # no transaction is open here
    said = store(connection, group, source, answer, now())
    log.log(
        logging.WARNING if said.startswith("failed") else logging.INFO,
        "%s %s receipt=%s %s",
        source.provider,
        source.work.get("station", ""),
        answer.attempt.receipt_id,
        said,
    )
    return True


async def run(
    connection: Connection, group: Sequence[Source], key: str | None, stop: asyncio.Event
) -> None:
    """Work until ``stop`` is set. A request in progress is finished and stored."""
    resume(connection, group)
    async with httpx.AsyncClient() as client:
        while not stop.is_set():
            busy = await step(connection, client, group, key, lambda: clock(connection))
            try:
                await asyncio.wait_for(stop.wait(), SPACING_SECONDS if busy else IDLE_SECONDS)
            except TimeoutError:
                pass


def status(connection: Connection) -> list[tuple[str, int, datetime, datetime | None]]:
    """Provider, addresses, last question and last good answer, of all that was ever asked."""
    return connection.execute(
        "SELECT provider, count(DISTINCT url), max(started_at),"
        " max(received_at) FILTER (WHERE http_status = 200)"
        " FROM ledger.receipt WHERE provider = ANY(%s) GROUP BY provider ORDER BY provider",
        [[aemet.PROVIDER, metar.PROVIDER, air.PROVIDER]],
    ).fetchall()


async def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # These write whole addresses.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    providers = (aemet.PROVIDER, metar.PROVIDER, air.PROVIDER)
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        match sys.argv[1:]:
            case ["run", *chosen] if chosen and set(chosen) <= set(providers):
                key = os.environ.get("AEMET_API_KEY") or None
                if aemet.PROVIDER in chosen and key is None:
                    print("AEMET_API_KEY is not set")
                    return 1
                # Held by the session, so a killed collector frees it.
                row = connection.execute(
                    "SELECT pg_try_advisory_lock(hashtext('tenerife.sources'))"
                ).fetchone()
                if row != (True,):
                    print("another collector of these sources is running")
                    return 1
                stop = asyncio.Event()
                loop = asyncio.get_running_loop()
                for name in (signal.SIGINT, signal.SIGTERM):
                    signal.signal(name, lambda *_: loop.call_soon_threadsafe(stop.set))
                await run(connection, sources(sorted(set(chosen))), key, stop)
            case ["status"]:
                now, silent = clock(connection), False
                for provider, count, asked, good in status(connection):
                    silent |= good is None or now - good > SILENT
                    print(f"{provider}: {count} addresses, last asked {asked}, last answer {good}")
                return 1 if silent else 0
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
