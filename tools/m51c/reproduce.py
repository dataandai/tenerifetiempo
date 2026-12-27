"""The findings of the M5.1c review, tried on the code as it was (24c768e).

    git worktree add --detach ../base 24c768e
    docker compose -f compose.test.yaml up -d --wait
    PYTHONPATH=../base/backend/src:../base/backend/tests python tools/m51c/reproduce.py

Only the throwaway test server and answers made here. Nothing leaves this computer.
Every line says what was measured, the judgement is in review/M5.1c-RESPONSE.md.
"""

import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
from alembic import command
from alembic.config import Config
from conftest import Database, _create, _drop

import tenerife
from tenerife.ingestion import sources
from tenerife.providers import aemet, metar
from tenerife.storage.ledger import connect

BACKEND = tenerife.__path__[0] + "/../.."
REPORT = {
    "icaoId": "GCXO",
    "obsTime": 1768478400,
    "temp": 0,
    "wdir": 120,
    "wspd": 11,
    "rawOb": "METAR GCXO 151200Z 12011KT 9999 14/09 Q1030 NOSIG",
}
AFTER = datetime(2026, 1, 15, 12, 40, tzinfo=UTC)


def group(*providers):
    found = sources.sources(providers)
    return [s for s in found if s.provider != "aemet"] + [
        s for s in found if s.provider == "aemet"
    ][:1]


async def run_for(c, handler, chosen, seconds):
    """The real loop, for a while."""
    stop = asyncio.Event()
    real = httpx.AsyncClient
    sources.httpx.AsyncClient = lambda: real(transport=httpx.MockTransport(handler))
    try:
        task = asyncio.create_task(sources.run(c, chosen, "synthetic", stop))
        await asyncio.wait({task}, timeout=seconds)
        stop.set()
        await asyncio.wait({task}, timeout=20)
        return task.exception() if task.done() else "still running"
    finally:
        sources.httpx.AsyncClient = real


def slow_aemet_holds_metar(db):
    asked = {}
    began = time.monotonic()

    async def handler(request):
        asked.setdefault(request.url.host, time.monotonic() - began)
        if "aemet" in request.url.host:
            await asyncio.sleep(6)
        return httpx.Response(200, content=json.dumps([REPORT]).encode())

    with connect(db.app) as c:
        chosen = group("aemet", "metar")
        chosen.sort(key=lambda s: s.provider != "aemet")
        asyncio.run(run_for(c, handler, chosen, 12))
    print(
        f"A1 AEMET answers in 6 s. METAR, due at 0 s, was first asked at"
        f" {asked.get('aviationweather.gov', float('nan')):.1f} s"
    )


def lock_stops_the_loop(db):
    lags = []

    async def ticks():
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.05)
            lags.append(time.monotonic() - before - 0.05)

    async def main():
        ticker = asyncio.create_task(ticks())

        async def handler(request):
            return httpx.Response(200, content=json.dumps([REPORT]).encode())

        with connect(db.app) as c:
            await run_for(c, handler, group("metar"), 5)
        ticker.cancel()

    def lock():
        with psycopg.connect(db.owner) as other:
            other.execute("LOCK ledger.receipt IN ACCESS EXCLUSIVE MODE")
            held.set()
            time.sleep(4)

    held = threading.Event()
    holder = threading.Thread(target=lock)
    holder.start()
    held.wait()
    asyncio.run(main())
    holder.join()
    print(f"A2 a table was locked for 4 s. The event loop stood still for {max(lags):.1f} s")


def restart_forgets_retry_after(db):
    now = datetime.now(UTC)
    hits = []

    def handler(request):
        hits.append(request)
        return httpx.Response(429, headers={"Retry-After": "1800"}, content=b"slow down")

    async def once(c, chosen, at):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.step(c, client, chosen, None, lambda: at)

    with connect(db.app) as c:
        chosen = group("metar")
        asyncio.run(once(c, chosen, now))
        kept = chosen[0].due - now
        chosen = group("metar")  # a new process, five minutes later
        sources.resume(c, chosen)
        asyncio.run(once(c, chosen, now + timedelta(minutes=5)))
    print(
        f"A3 429 with Retry-After 1800: planned wait {kept.total_seconds():.0f} s."
        f" After a restart at 5 minutes: {len(hits)} requests in all, 1 would be right"
    )


def one_lock_for_all(db):
    with connect(db.app) as one, connect(db.app) as two:
        query = "SELECT pg_try_advisory_lock(hashtext('tenerife.sources'))"
        print(
            f"A4 the lock has one name for all providers: aemet {one.execute(query).fetchone()},"
            f" metar in another process {two.execute(query).fetchone()}"
        )


def lost_database_ends_everyone(db):
    hits = []

    def handler(request):
        hits.append(request.url.host)
        with psycopg.connect(admin, autocommit=True) as other:
            other.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                " WHERE datname = %s AND pid <> pg_backend_pid()", [db.name])  # fmt: skip
        return httpx.Response(200, content=json.dumps([REPORT]).encode())

    from conftest import ADMIN_URL as admin

    c = connect(db.app)
    result = asyncio.run(run_for(c, handler, group("aemet", "metar"), 8))
    print(
        f"A5 the database connection broke once: the loop of all providers ended with"
        f" {type(result).__name__}"
    )


def program_fault_ends_everyone(db):
    body = b"[" * 100_000

    def handler(request):
        return httpx.Response(200, content=body)

    with connect(db.app) as c:
        result = asyncio.run(run_for(c, handler, group("metar", "air"), 8))
        kept = c.execute("SELECT count(*) FROM ledger.receipt").fetchone()[0]
    print(
        f"A6 a deeply nested body from METAR: the loop of all providers ended with"
        f" {type(result).__name__}, responses kept: {kept}"
    )


def metar_contradiction():
    row = metar.V1.split({}, json.dumps([REPORT]).encode())[0]
    said = metar.V1.read("e", row.content, row.names, AFTER)
    print(f"M1 the report says 14/09, the field says 0. Accepted as: {said}")
    other = REPORT | {"rawOb": REPORT["rawOb"].replace("GCXO", "GCLP"), "wspd": 40}
    rows = metar.V1.split({}, json.dumps([other]).encode())
    said = [metar.V1.read("e", r.content, r.names, AFTER) for r in rows]
    print(f"M2 a report of GCLP under the name GCXO, 11 kt against 40: {said[1]}")


def main():
    template = Database("m51c_base_template")
    _create(template.name, "template0")
    config = Config(BACKEND + "/alembic.ini")
    config.attributes["url"] = template.owner
    command.upgrade(config, "head")
    try:
        for n, check in enumerate(
            (slow_aemet_holds_metar, lock_stops_the_loop, restart_forgets_retry_after,
             one_lock_for_all, lost_database_ends_everyone, program_fault_ends_everyone)
        ):  # fmt: skip
            db = Database(f"m51c_base_{n}")
            _create(db.name, template.name)
            try:
                check(db)
            finally:
                _drop(db.name)
    finally:
        _drop(template.name)
    metar_contradiction()
    print("code:", BACKEND, "aemet url", aemet.BASE_URL[:30])


main()
