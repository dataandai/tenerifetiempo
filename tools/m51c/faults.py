"""Cases of the fault matrix that need more than a unit test: T01, T08, T14, T15.

    cd backend; PYTHONPATH="src;tests" .venv/Scripts/python.exe ../tools/m51c/faults.py [T01 ...]

Only throwaway databases and answers made here. T15 uses a PostgreSQL of its own on a disk of
fixed size and really fills it. Times are real unless a line says "simulated".
"""

import asyncio
import os
import subprocess
import sys
import threading
import time
from datetime import timedelta

import httpx
import psycopg
from alembic import command
from alembic.config import Config
from conftest import Database, _create, _drop
from reuse_support import Line, body, row
from test_async_db import METAR, Running, aemet, receipts, until
from test_sources_db import later, ok, only, take

from tenerife.ingestion.http import Limits
from tenerife.ingestion.sources import prepare
from tenerife.storage.ledger import connect


async def metar(_):
    return httpx.Response(200, content=METAR)


def answer_metar(_):
    return httpx.Response(200, content=METAR)


def t01(db):
    """AEMET takes 60 s for every answer. The real limits: 10 s without a byte, 30 s in all."""
    cancelled = []

    async def slow(_):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(time.monotonic())
            raise
        return httpx.Response(500)

    async def go():
        began = time.monotonic()
        async with Running(db, "aemet", slow, limits=Limits()):
            await asyncio.sleep(1)
            async with Running(db, "metar", metar):
                wait = await until(lambda: receipts(db, "metar") == 1)
            await until(lambda: receipts(db, "aemet") >= 5, 90)
            took = time.monotonic() - began
        with connect(db.app) as c:
            rows = c.execute(
                "SELECT failure, count(*) FROM ledger.receipt WHERE provider = 'aemet' GROUP BY 1"
            ).fetchall()
            state = c.execute(
                "SELECT provider, circuit FROM queue.quota WHERE provider IN ('aemet', 'metar')"
                " ORDER BY 1"
            ).fetchall()
        print(f"T01 AEMET 60 s: recorded {rows} within {took:.0f} s, METAR stored after"
              f" {wait:.2f} s, circuits {state}")  # fmt: skip

    asyncio.run(go())


def t08(db):
    """A lock of 15 s, longer than lock_timeout: the store fails once and is repeated."""

    def lock():
        with psycopg.connect(db.owner) as other:
            other.execute("LOCK ledger.receipt IN ACCESS EXCLUSIVE MODE")
            held.set()
            time.sleep(15)

    held = threading.Event()

    async def go():
        with connect(db.app) as c:
            prepare(c, "aemet", only("aemet"))
        holder = threading.Thread(target=lock)
        holder.start()
        await asyncio.to_thread(held.wait)
        asked = 0

        async def counted(request):
            nonlocal asked
            asked += request.url.host == "opendata.aemet.es"
            return await aemet(request)

        async with Running(db, "aemet", counted) as running:
            await asyncio.sleep(13)
            during = asked
            took = await until(lambda: receipts(db, "aemet") == 17, 60)
            report = running.metrics.report()
        holder.join()
        print(f"T08 lock of 15 s: {during} questions asked and held during it, all 17 stored"
              f" {13 + took:.0f} s after the start, {report['db_retries']:.0f} repeated stores,"
              f" {asked} questions in all, loop late by at most"
              f" {report['event_loop_lag']['max'] * 1000:.0f} ms")  # fmt: skip

    asyncio.run(go())


def t14(db):
    """The collectors were off for 12 hours. What can still be asked for, and what not."""
    began = time.monotonic()
    with connect(db.app) as c:
        reports = answer_metar
        first = take(c, only("aemet"), ok) + take(c, only("metar"), reports)
        later(c, timedelta(hours=12))
        again = take(c, only("aemet"), ok) + take(c, only("metar"), reports)
        waiting = take(c, only("aemet"), ok)
    print(f"T14 12 hours simulated in {time.monotonic() - began:.1f} s real: {first} questions"
          f" before, {again} after (one each, no pile), then {waiting}")  # fmt: skip


def t15(_):
    """A disk of 100 MB that really runs full."""
    name, port = "tenerife-disk-test", 55436
    env = os.environ | {"MSYS_NO_PATHCONV": "1"}
    subprocess.run(
        ["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:5432", "-m", "400m",
         "--tmpfs", "/var/lib/postgresql/data:size=130m", "-e", "POSTGRES_PASSWORD=test-only",
         "-e", "TENERIFE_OWNER_PASSWORD=test-only", "-e", "TENERIFE_APP_PASSWORD=test-only",
         "-v", os.path.abspath("../infra/postgres").replace("\\", "/")
         + ":/docker-entrypoint-initdb.d:ro",
         "postgres:17.12", "-c", "max_wal_size=32MB", "-c", "min_wal_size=32MB"],
        check=True, capture_output=True, env=env,
    )  # fmt: skip
    server = f"127.0.0.1:{port}/tenerife"
    owner = f"postgresql://tenerife_owner:test-only@{server}"
    app = f"postgresql://tenerife_app:test-only@{server}"
    try:
        for _ in range(120):
            try:
                psycopg.connect(owner, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                time.sleep(1)
        config = Config("alembic.ini")
        config.attributes["url"] = owner
        command.upgrade(config, "head")
        line = Line(app)
        line.receive(body(row(0)))
        line.through()
        # Something else takes the space, as it would on a real server.
        with psycopg.connect(owner, autocommit=True) as c:
            c.execute("CREATE TABLE public.filler (t text)")
            c.execute("ALTER TABLE public.filler ALTER t SET STORAGE EXTERNAL")
            block, error = 2000, None
            while block >= 1:
                try:
                    c.execute(
                        "INSERT INTO public.filler SELECT repeat(md5(random()::text), 250)"
                        " FROM generate_series(1, %s)", [block])  # fmt: skip
                except psycopg.OperationalError as found:
                    error = type(found).__name__
                    if c.closed:
                        break
                    block //= 2
        stored = failed = 0
        try:
            for n in range(400):
                text = os.urandom(20_000).hex().encode()
                line.receive(b'{"x":"' + text + b'"}', n)
                stored += 1
        except psycopg.OperationalError as found:
            failed, why = 1, type(found).__name__
        line.c.close()
        time.sleep(5)
        for _ in range(60):
            try:
                with psycopg.connect(owner, autocommit=True, connect_timeout=2) as c:
                    c.execute("TRUNCATE public.filler")
                    break
            except psycopg.OperationalError:
                time.sleep(1)
        line = Line(app)
        whole = line.c.execute(
            "SELECT (SELECT count(*) FROM ledger.receipt), (SELECT count(*) FROM queue.outbox),"
            " (SELECT count(*) FROM ledger.raw_body)"
        ).fetchone()
        line.receive(body(row(0), row(10)), 500)
        line.through()
        print(f"T15 disk of 130 MB filled (filler stopped by {error}): then {stored} responses"
              f" stored, the next {'refused by ' + why if failed else 'also stored'}; receipts,"
              f" work and bodies {whole}, equal: {whole[0] == whole[1] == whole[2]};"
              f" after making room new rows"
              f" {line.c.execute('SELECT count(*) FROM ledger.source_row').fetchone()[0]},"
              f" differences {len(line.problems())}")  # fmt: skip
        line.c.close()
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)


def main():
    chosen = sys.argv[1:] or ["T01", "T08", "T14", "T15"]
    template = Database("m51c_fault_template")
    _create(template.name, "template0")
    config = Config("alembic.ini")
    config.attributes["url"] = template.owner
    command.upgrade(config, "head")
    try:
        for name in chosen:
            db = Database(f"m51c_fault_{name.lower()}")
            _create(db.name, template.name)
            try:
                globals()[name.lower()](db)
            finally:
                _drop(db.name)
    finally:
        _drop(template.name)


main()
