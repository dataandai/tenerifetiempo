"""The database for asyncio programs: a few threads, each with its own pooled connection.

psycopg's own calls would stop the event loop for as long as a lock or a slow disk lasts
(measured: review/M5.1c-BENCHMARK.md). Here only the caller waits. A transaction begins and
ends inside one call, so no two callers ever share one, and none is open during a request.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Concatenate

import psycopg
from psycopg import Connection
from psycopg_pool import ConnectionPool

from tenerife.ingestion.metrics import Metrics

log = logging.getLogger("tenerife.database")

CONNECTIONS = 2
WAIT_SECONDS = 10.0
OPTIONS = "-c timezone=UTC -c lock_timeout=10s -c statement_timeout=30s"


class Database:
    def __init__(self, url: str, metrics: Metrics, size: int = CONNECTIONS) -> None:
        self._metrics = metrics
        self._threads = ThreadPoolExecutor(size, "database")
        self.pool = ConnectionPool(
            url,
            kwargs={"autocommit": True, "options": OPTIONS, "connect_timeout": 5},
            min_size=1,
            max_size=size,
            timeout=WAIT_SECONDS,
            max_waiting=size,
            open=False,
            check=ConnectionPool.check_connection,
        )

    def open(self) -> None:
        self.pool.open()

    def close(self) -> None:
        self._threads.shutdown()
        self.pool.close()

    async def call[**P, R](
        self, work: Callable[Concatenate[Connection, P], R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        """Run one short piece of work. If the caller is cancelled, the work still ends first:
        it is either committed or rolled back, and nobody has to guess which later."""
        asked = time.monotonic()

        def run() -> R:
            with self.pool.connection() as connection:
                began = time.monotonic()
                self._metrics.seen("db_pool_wait_time", began - asked)
                try:
                    return work(connection, *args, **kwargs)
                finally:
                    self._metrics.seen("db_transaction_duration", time.monotonic() - began)

        task = asyncio.get_running_loop().run_in_executor(self._threads, run)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.wait({task})
            if not task.cancelled():
                task.exception()  # seen, so that nobody complains about it
            raise

    async def insist[**P, R](
        self,
        stop: asyncio.Event,
        grace: float,
        work: Callable[Concatenate[Connection, P], R],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> R:
        """As ``call``, again and again while the database is away.

        The caller holds one answer and takes nothing new meanwhile, so memory stays bounded.
        After ``stop`` it goes on for ``grace`` seconds, then the last error is raised.
        """
        pause, deadline = 0.5, None
        while True:
            try:
                return await self.call(work, *args, **kwargs)
            except psycopg.OperationalError as error:
                self._metrics.add("db_retries")
                log.warning("database: %s, again in %.1f s", type(error).__name__, pause)
                if stop.is_set():
                    deadline = deadline or time.monotonic() + grace
                    if time.monotonic() + min(pause, 1.0) > deadline:
                        raise
                    await asyncio.sleep(min(pause, 1.0))
                else:
                    await wait_or_stop(stop, pause)
                pause = min(pause * 2, 15.0)


async def wait_or_stop(stop: asyncio.Event, seconds: float) -> bool:
    """Sleep, on the monotonic clock. True at once if the program is to stop."""
    try:
        await asyncio.wait_for(stop.wait(), max(seconds, 0))
    except TimeoutError:
        return False
    return True
