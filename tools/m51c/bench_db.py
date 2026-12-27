"""Which way to the database disturbs the collector least? Throwaway test server only.

    PYTHONPATH=backend/src;backend/tests python tools/m51c/bench_db.py

The same small transaction (one stored response) in four ways, by four workers, and what
happens to the event loop when a table is locked for two seconds.
"""

import asyncio
import hashlib
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import quantiles
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from conftest import Database, _create, _drop
from psycopg_pool import AsyncConnectionPool, ConnectionPool

WORKERS, EACH = 4, 250
OPTIONS = {"autocommit": True, "options": "-c timezone=UTC -c lock_timeout=10s"}


def statements(n: int):
    body = (b'{"n":%d,' % n) + uuid4().hex.encode() * 700  # about 22 kB, as an AEMET answer
    digest, receipt = hashlib.sha256(body).digest(), uuid4()
    yield "INSERT INTO ledger.raw_body VALUES (%s, %s) ON CONFLICT DO NOTHING", [digest, body]
    yield (
        "INSERT INTO ledger.receipt (receipt_id, provider, url, started_at, received_at,"
        " http_status, body_sha256) VALUES (%s, 'x', 'http://x', now(), now(), 200, %s)",
        [receipt, digest],
    )
    yield "INSERT INTO queue.outbox (receipt_id, payload) VALUES (%s, '{}')", [receipt]


def sync_save(connection, n):
    with connection.transaction():
        for query, values in statements(n):
            connection.execute(query, values)


async def measure(name, save, lock):
    lags, times = [], []

    async def ticks():
        while True:
            before = time.perf_counter()
            await asyncio.sleep(0.005)
            lags.append(time.perf_counter() - before - 0.005)

    async def worker():
        for n in range(EACH):
            before = time.perf_counter()
            await save(n)
            times.append(time.perf_counter() - before)

    ticker = asyncio.create_task(ticks())
    await asyncio.sleep(0.05)
    lags.clear()
    if lock:
        lock()
    began = time.perf_counter()
    async with asyncio.TaskGroup() as group:
        for _ in range(WORKERS):
            group.create_task(worker())
    took = time.perf_counter() - began
    ticker.cancel()
    p = quantiles(times, n=100)
    print(
        f"{name:34} {len(times) / took:7.0f} tx/s  p50 {p[49] * 1000:6.1f}  p95"
        f" {p[94] * 1000:6.1f}  p99 {p[98] * 1000:6.1f} ms  loop lag max {max(lags) * 1000:7.1f} ms"
    )


def main():
    db = Database("m51c_bench_db")
    _create(db.name, "template0")
    config = Config(Path(__file__).parents[2] / "backend" / "alembic.ini")
    config.attributes["url"] = db.owner
    command.upgrade(config, "head")

    def locked():
        held = threading.Event()

        def hold():
            with psycopg.connect(db.owner) as other:
                other.execute("LOCK ledger.receipt IN ACCESS EXCLUSIVE MODE")
                held.set()
                time.sleep(2)

        threading.Thread(target=hold).start()
        held.wait()

    async def direct(lock):
        with psycopg.connect(db.app, **OPTIONS) as c:

            async def save(n):
                sync_save(c, n)

            await measure("sync call in the loop", save, lock)

    async def threads(size, lock):
        with (
            ConnectionPool(db.app, kwargs=OPTIONS, min_size=size, max_size=size) as pool,
            ThreadPoolExecutor(size) as executor,
        ):
            pool.wait()

            def one(n):
                with pool.connection() as c:
                    sync_save(c, n)

            async def save(n):
                await asyncio.get_running_loop().run_in_executor(executor, one, n)

            await measure(f"{size} threads, {size} pooled connections", save, lock)

    async def native(lock):
        async with AsyncConnectionPool(
            db.app, kwargs=OPTIONS, min_size=2, max_size=2, open=False
        ) as pool:
            await pool.wait()

            async def save(n):
                async with pool.connection() as c, c.transaction():
                    for query, values in statements(n):
                        await c.execute(query, values)

            await measure("AsyncConnectionPool, 2 connections", save, lock)

    selector = asyncio.SelectorEventLoop
    try:
        for lock in (None, locked):
            print("a table locked for 2 s" if lock else "undisturbed")
            asyncio.run(direct(lock))
            asyncio.run(threads(1, lock))
            asyncio.run(threads(2, lock))
            asyncio.run(native(lock), loop_factory=selector)
    finally:
        _drop(db.name)
    print(sys.platform, "psycopg", psycopg.__version__)


main()
