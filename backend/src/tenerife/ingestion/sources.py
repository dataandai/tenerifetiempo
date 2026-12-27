"""Collect one of the sources that always answer with their last few hours, until stopped.

    python -m tenerife.ingestion.collector run --provider aemet    # or metar, or air
    python -m tenerife.ingestion.sources status                    # exit code 1 if one is silent

One process per provider: a slow, refused or broken one cannot hold up another. Inside,
a planner leases what is due (storage/pacing.py) into a short queue, and a fixed number of
workers each ask one question, store the answer, and only then take the next. While the
database is away they keep what they hold and take nothing new.

Needs the app role's URL in TENERIFE_DATABASE_URL, and AEMET_API_KEY for aemet. Sends live
requests. An answer covers 3 to 24 hours, so asking again soon enough misses nothing, and
what was missed for longer cannot be asked for.

The AEMET key goes into one request header. It is never stored, printed or logged, and
neither is the signed address that AEMET gives for the data.
"""

import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import psycopg
from psycopg import Connection
from psycopg.types.json import Jsonb

from tenerife.domain.reading import loads_exact
from tenerife.ingestion.http import Attempt, Limits, fetch
from tenerife.ingestion.metrics import Metrics
from tenerife.ingestion.offload import Database, wait_or_stop
from tenerife.ingestion.verdict import judge
from tenerife.providers import aemet, air, metar
from tenerife.providers.base import EmptyResponse, ResponseError
from tenerife.providers.registry import adapter_for
from tenerife.providers.stations import AEMET
from tenerife.storage import pacing
from tenerife.storage.heartbeat import beat
from tenerife.storage.ledger import connect
from tenerife.storage.pacing import Claim
from tenerife.storage.receipts import save
from tenerife.storage.tasks import clock

log = logging.getLogger("tenerife.sources")

SILENT = timedelta(hours=3)
LINK_HOSTS = (".aemet.es", ".cloudfront.net")  # where AEMET keeps the data itself
IDLE_SECONDS = 2.0
BEAT_SECONDS = 15.0
LAG_SECONDS = 0.1
PATIENCE = timedelta(seconds=30)  # a longer wait gives the address back
STORE_GRACE = 10.0  # for the database, after the program was asked to stop
STOP_GRACE = 80.0  # two requests at their deadline and the storing


@dataclass(frozen=True, slots=True)
class Source:
    """One address that is asked again and again."""

    provider: str
    url: str
    work: Mapping[str, str]
    every: timedelta


@dataclass(frozen=True, slots=True)
class Policy:
    """How one provider may be asked, by all workers together."""

    workers: int  # so many requests at once at most
    spacing: timedelta  # between any two requests, both steps of AEMET counted


POLICIES = {
    # 40 connections a minute are allowed, this makes 30.
    aemet.PROVIDER: Policy(4, timedelta(seconds=2)),
    metar.PROVIDER: Policy(1, timedelta(seconds=4)),
    air.PROVIDER: Policy(1, timedelta(seconds=4)),
}


def sources(providers: Sequence[str]) -> list[Source]:
    known = {
        aemet.PROVIDER: [
            Source(
                aemet.PROVIDER,
                aemet.url(station),
                {"adapter": "1", "station": station},
                timedelta(minutes=30),
            )
            for station in AEMET
        ],
        metar.PROVIDER: [
            Source(metar.PROVIDER, metar.URL, {"adapter": "2"}, timedelta(minutes=10))
        ],
        air.PROVIDER: [Source(air.PROVIDER, air.URL, {"adapter": "1"}, timedelta(hours=1))],
    }
    return [source for provider in providers for source in known[provider]]


def prepare(connection: Connection, provider: str, group: Sequence[Source]) -> None:
    """Make the addresses known. A new one goes on from its last good answer, if it has one."""
    known = {
        key
        for (key,) in connection.execute(
            "SELECT resource_key FROM queue.resource WHERE provider = %s", [provider]
        )
    }
    first = {}
    for source in group:
        if source.url in known:
            continue
        row = connection.execute(
            "SELECT r.started_at FROM ledger.receipt r"
            " JOIN queue.outbox o USING (receipt_id)"
            " WHERE (r.provider, r.url) = (%s, %s) AND o.payload = %s"
            " ORDER BY o.position DESC LIMIT 1",
            [source.provider, source.url, Jsonb(dict(source.work))],
        ).fetchone()
        first[source.url] = clock(connection) if row is None else row[0] + source.every
    pacing.register(connection, provider, first)


@dataclass(frozen=True, slots=True)
class Answer:
    attempt: Attempt  # what is stored
    status: int | None  # of the request that decided, also where nothing of it is stored


class Blocked(Exception):
    """The provider may not be asked now. Nobody's fault and no answer."""


async def ask(
    client: httpx.AsyncClient,
    source: Source,
    key: str | None,
    slot: Callable[[], Awaitable[None]],
    limits: Limits | None = None,
) -> Answer:
    """One question. For AEMET two requests, where the data is and then the data.

    ``slot`` waits for the right to send one request, or raises Blocked.
    """
    await slot()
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
    await slot()
    try:
        second = await fetch(client, link, limits)
    except (httpx.InvalidURL, ValueError):  # its text would hold the address
        failed = replace(first, status=None, body=None, failure="link_unusable")
        return Answer(failed, 200)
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
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None, 200


def store(connection: Connection, source: Source, claim: Claim, answer: Answer) -> str:
    """TX1 with the state of the address and of its provider: all of it or nothing."""
    attempt = answer.attempt
    failure = attempt.failure
    work: Mapping[str, str] | None = None
    empty = False
    if attempt.body is not None and attempt.status == 200:
        try:
            adapter_for(source.provider, source.work).split(source.work, attempt.body)
            work = source.work
        except EmptyResponse:
            empty = True
        except ResponseError as error:
            failure = f"unusable: {error}"[:300]
        except Exception as error:  # a fault of this program, not of the response
            # Queued all the same: the relay parks it, a repaired program releases it.
            work = source.work
            failure = f"internal: {type(error).__name__}"
    with connection.transaction():
        if connection.execute(
            "SELECT 1 FROM ledger.receipt WHERE receipt_id = %s", [attempt.receipt_id]
        ).fetchone():
            # The connection broke after the commit: everything is there already.
            return "stored before"
        # Also when nothing in it is new: every occurrence is kept (ADR-004).
        save(connection, source.provider, attempt, work)
        now = clock(connection)
        verdict = judge(answer.status, failure, attempt.retry_after, now)
        due = pacing.settle(connection, claim, verdict, source.every)
    if verdict.good:
        return "empty" if empty else "stored"
    said = ascii(failure or verdict.category)[1:-1]
    return f"failed {said}, again at {due:%H:%M:%S}"


class Collector:
    """All of one provider, for as long as ``stop`` is not set."""

    def __init__(
        self,
        database: Database,
        client: httpx.AsyncClient,
        provider: str,
        group: Sequence[Source],
        key: str | None,
        policy: Policy,
        metrics: Metrics,
        limits: Limits | None = None,
    ) -> None:
        self.owner: UUID = uuid4()
        self.started_at = datetime.now(UTC)
        self.metrics = metrics
        self._database, self._client, self._provider = database, client, provider
        self._sources = {source.url: source for source in group}
        self._key, self._policy, self._limits = key, policy, limits
        # As long as the pool of workers: what waits here is leased, so it must be little.
        self._queue: asyncio.Queue[tuple[Claim, float] | None] = asyncio.Queue(policy.workers)
        self._busy = 0

    async def run(self, stop: asyncio.Event) -> None:
        """Ends when every worker has stored what it was busy with."""
        watching = [asyncio.create_task(self._lag()), asyncio.create_task(self._beats())]
        try:
            addresses = list(self._sources.values())
            await self._database.insist(stop, 0, prepare, self._provider, addresses)
            async with asyncio.TaskGroup() as group:
                group.create_task(self._plan(stop))
                for _ in range(self._policy.workers):
                    group.create_task(self._work(stop))
        finally:
            for task in watching:
                task.cancel()
            await asyncio.gather(*watching, return_exceptions=True)
            await self._give_back()

    async def _plan(self, stop: asyncio.Event) -> None:
        known = list(self._sources)
        while not stop.is_set():
            try:
                claim = await self._database.call(pacing.claim, self._provider, self.owner, known)
            except psycopg.OperationalError as error:
                log.warning("%s: nothing planned, %s", self._provider, type(error).__name__)
                claim = None
            if claim is None:
                await wait_or_stop(stop, IDLE_SECONDS)
            else:
                # Full queue: the workers are behind, nothing more is leased until one is free.
                await self._queue.put((claim, time.monotonic()))
        for _ in range(self._policy.workers):
            await self._queue.put(None)

    async def _work(self, stop: asyncio.Event) -> None:
        while (item := await self._queue.get()) is not None:
            claim, since = item
            self.metrics.seen("queue_wait_time", time.monotonic() - since)
            self._busy += 1
            done = False
            try:
                if not stop.is_set():
                    done = await self._one(claim, stop)
            except Exception as error:
                # Whatever it was, it concerns this one question only.
                log.error("%s: %s", self._provider, type(error).__name__)
                self.metrics.add("worker_errors")
                await wait_or_stop(stop, IDLE_SECONDS)
            finally:
                self._busy -= 1
                if not done:
                    await self._release(claim)

    async def _one(self, claim: Claim, stop: asyncio.Event) -> bool:
        source = self._sources[claim.resource_key]
        question = uuid4()

        async def slot() -> None:
            await self._slot(question, stop)

        began = time.monotonic()
        try:
            answer = await ask(self._client, source, self._key, slot, self._limits)
        except Blocked:
            return False
        self.metrics.seen("request_duration", time.monotonic() - began)
        try:
            said = await self._database.insist(stop, STORE_GRACE, store, source, claim, answer)
        except psycopg.OperationalError:
            # Not silent, and nothing is lost for ever: the address was never marked as asked.
            self.metrics.add("answers_not_stored")
            log.error("%s: an answer could not be stored before the end", self._provider)
            return False
        level = logging.WARNING if said.startswith("failed") else logging.INFO
        log.log(
            level,
            "%s %s receipt=%s %s",
            source.provider,
            source.work.get("station", ""),
            answer.attempt.receipt_id,
            said,
        )
        return True

    async def _slot(self, question: UUID, stop: asyncio.Event) -> None:
        while True:
            slot = await self._database.call(
                pacing.take_slot, self._provider, question, self._policy.spacing
            )
            if slot.granted:
                return
            if slot.blocked or slot.wait > PATIENCE:
                raise Blocked
            if await wait_or_stop(stop, slot.wait.total_seconds()):
                raise Blocked

    async def _release(self, claim: Claim) -> None:
        try:
            await self._database.call(pacing.release, claim)
        except psycopg.OperationalError:
            pass  # the lease ends by itself

    async def _give_back(self) -> None:
        try:
            await self._database.call(pacing.release_all, self.owner)
        except psycopg.OperationalError:
            pass  # the leases end by themselves

    async def _lag(self) -> None:
        """How late the loop wakes up: long if anything blocks it."""
        while True:
            before = time.monotonic()
            await asyncio.sleep(LAG_SECONDS)
            self.metrics.seen("event_loop_lag", time.monotonic() - before - LAG_SECONDS)

    async def _beats(self) -> None:
        while True:
            self.metrics.put("in_flight_requests", self._busy)
            self.metrics.put("queue_depth", self._queue.qsize())
            self.metrics.put("active_tasks", len(asyncio.all_tasks()))
            try:
                await self._database.call(
                    beat, f"collector/{self._provider}", self.started_at, self.metrics.report()
                )
            except psycopg.OperationalError:
                pass
            await asyncio.sleep(BEAT_SECONDS)


async def collect(url: str, provider: str, key: str | None, stop: asyncio.Event) -> int:
    """The program for one provider. 1: another one already collects it."""
    metrics = Metrics()
    policy = POLICIES[provider]
    pool = httpx.Limits(max_connections=policy.workers, max_keepalive_connections=policy.workers)
    with connect(url) as lock:
        # Held by the session, so a killed collector frees it. If it is lost, or somebody
        # starts a second one all the same, the leases and the shared quota still hold.
        row = lock.execute(
            "SELECT pg_try_advisory_lock(hashtext('tenerife.sources.' || %s))", [provider]
        ).fetchone()
        if row != (True,):
            print(f"another collector of {provider} is running")
            return 1
        if not pacing.ready(lock):
            print("the database is older than this program: migrate it first (docs/LOCAL.md)")
            return 1
        database = Database(url, metrics)
        database.open()
        try:
            async with httpx.AsyncClient(limits=pool) as client:
                collector = Collector(
                    database, client, provider, sources([provider]), key, policy, metrics
                )
                work = asyncio.create_task(collector.run(stop))
                stopping = asyncio.create_task(stop.wait())
                await asyncio.wait({work, stopping}, return_when=asyncio.FIRST_COMPLETED)
                stopping.cancel()
                if not work.done():
                    await asyncio.wait({work}, timeout=STOP_GRACE)
                if not work.done():
                    log.warning("%s: still busy after %.0f s, cancelled", provider, STOP_GRACE)
                    work.cancel()
                    await asyncio.wait({work})
                    return 1
                work.result()
        finally:
            await asyncio.to_thread(database.close)
    return 0


def status(connection: Connection) -> list[tuple[str, int, datetime, datetime | None]]:
    """Provider, addresses, last question and last good answer, of all that was ever asked."""
    return connection.execute(
        "SELECT provider, count(DISTINCT url), max(started_at),"
        " max(received_at) FILTER (WHERE http_status = 200)"
        " FROM ledger.receipt WHERE provider = ANY(%s) GROUP BY provider ORDER BY provider",
        [[aemet.PROVIDER, metar.PROVIDER, air.PROVIDER]],
    ).fetchall()


async def run(provider: str) -> int:
    key = os.environ.get("AEMET_API_KEY") or None
    if provider == aemet.PROVIDER and key is None:
        print("AEMET_API_KEY is not set")
        return 1
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: loop.call_soon_threadsafe(stop.set))
    return await collect(os.environ["TENERIFE_DATABASE_URL"], provider, key, stop)


def main() -> int:
    match sys.argv[1:]:
        case ["status"]:
            with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
                now, silent = clock(connection), False
                for provider, count, asked, good in status(connection):
                    silent |= good is None or now - good > SILENT
                    print(f"{provider}: {count} addresses, last asked {asked}, last answer {good}")
            return 1 if silent else 0
        case _:
            print(__doc__)
            return 2


if __name__ == "__main__":
    sys.exit(main())
