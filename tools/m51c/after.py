"""The findings A1-A6 of reproduce.py, tried in the same way on the present code.

    docker compose -f compose.test.yaml up -d --wait
    PYTHONPATH=backend/src:backend/tests backend/.venv/Scripts/python.exe tools/m51c/after.py

Only the throwaway test server and answers made here.
"""

import asyncio
import threading
import time
from datetime import timedelta

import httpx
import psycopg
from alembic import command
from alembic.config import Config
from conftest import ADMIN_URL, Database, _create, _drop
from test_async_db import FAST, METAR, Running, receipts, until
from test_sources_db import later, only, take

import tenerife
from tenerife.ingestion.http import Limits
from tenerife.ingestion.sources import prepare
from tenerife.storage.ledger import connect

BACKEND = tenerife.__path__[0] + "/../.."


async def metar(_):
    return httpx.Response(200, content=METAR)


def a1(db):
    began = 0.0
    first = {}

    async def slow(request):
        first.setdefault("aemet", time.monotonic() - began)
        await asyncio.sleep(6)
        return httpx.Response(500)

    async def quick(request):
        first.setdefault("metar", time.monotonic() - began)
        return await metar(request)

    async def go():
        nonlocal began
        began = time.monotonic()
        async with Running(db, "aemet", slow, limits=Limits(10, 10)), Running(db, "metar", quick):
            await until(lambda: receipts(db, "metar") == 1)

    asyncio.run(go())
    print(f"A1 AEMET answers in 6 s. METAR was first asked at {first['metar']:.2f} s")


def a2(db):
    held = threading.Event()

    def lock():
        with psycopg.connect(db.owner) as other:
            other.execute("LOCK ledger.receipt IN ACCESS EXCLUSIVE MODE")
            held.set()
            time.sleep(4)

    async def go():
        with connect(db.app) as c:
            prepare(c, "metar", only("metar"))
        async with Running(db, "metar", metar) as running:
            holder = threading.Thread(target=lock)
            holder.start()
            await asyncio.to_thread(held.wait)
            running.collector.metrics = type(running.metrics)()
            await asyncio.sleep(3.5)
            lag = running.collector.metrics.report()["event_loop_lag"]["max"]
            await asyncio.to_thread(holder.join)
        print(f"A2 a table was locked for 4 s. The event loop was late by {lag:.3f} s at most")

    asyncio.run(go())


def a3(db):
    asked = []

    def busy(request):
        asked.append(request)
        return httpx.Response(429, headers={"Retry-After": "1800"})

    with connect(db.app) as c:
        take(c, only("metar"), busy)
        later(c, timedelta(minutes=5))
        take(c, only("metar"), busy)
        at_five = len(asked)
        later(c, timedelta(minutes=25))
        take(c, only("metar"), busy)
    print(f"A3 429 with Retry-After 1800 and a restart: {at_five} request up to 5 minutes,"
          f" {len(asked)} up to 30 minutes")  # fmt: skip


def a4(db):
    with connect(db.app) as one, connect(db.app) as two:
        query = "SELECT pg_try_advisory_lock(hashtext('tenerife.sources.' || %s))"
        print(f"A4 a lock for each provider: aemet {one.execute(query, ['aemet']).fetchone()},"
              f" metar {two.execute(query, ['metar']).fetchone()},"
              f" a second metar {one.execute(query, ['metar']).fetchone()}")  # fmt: skip


def a5(db):
    def end():
        with psycopg.connect(ADMIN_URL, autocommit=True) as other:
            other.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                [db.name],
            )

    async def cut(request):
        await asyncio.to_thread(end)
        return await metar(request)

    async def go():
        async with Running(db, "metar", cut) as running:
            took = await until(lambda: receipts(db, "metar") == 1)
            print(
                f"A5 every connection broke during the request: the answer was stored after"
                f" {took:.1f} s, the collector is {'gone' if running.task.done() else 'alive'}"
            )

    asyncio.run(go())


def a6(db):
    async def nested(_):
        return httpx.Response(200, content=b"[" * 100_000)

    async def go():
        async with Running(db, "metar", nested, policy=FAST) as running:
            await until(lambda: receipts(db, "metar") == 1)
            await asyncio.sleep(0.5)
            alive = not running.task.done()
        with connect(db.app) as c:
            row = c.execute(
                "SELECT failure, body_sha256 IS NOT NULL, queue.resource.last_error, circuit"
                " FROM ledger.receipt JOIN queue.resource USING (provider)"
                " JOIN queue.quota USING (provider)"
            ).fetchone()
        print(
            f"A6 a deeply nested body: collector {'alive' if alive else 'gone'},"
            f" body kept {row[1]}, address {row[2]!r}, circuit {row[3]}"
        )

    asyncio.run(go())


def main():
    template = Database("m51c_after_template")
    _create(template.name, "template0")
    config = Config(BACKEND + "/alembic.ini")
    config.attributes["url"] = template.owner
    command.upgrade(config, "head")
    try:
        for check in (a1, a2, a3, a4, a5, a6):
            db = Database(f"m51c_after_{check.__name__}")
            _create(db.name, template.name)
            try:
                check(db)
            finally:
                _drop(db.name)
    finally:
        _drop(template.name)


main()
