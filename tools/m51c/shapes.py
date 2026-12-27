"""Three shapes of the collector under the same load: A, B and C of the M5.1c request.

    cd backend; PYTHONPATH="src;tests" .venv/Scripts/python.exe ../tools/m51c/shapes.py

A: a process for each provider, one question at a time. B: one process for all, with workers.
C: a process for each provider, with workers. Providers are functions in memory: AEMET takes
one second for each of its 34 requests, the air network's answer keeps the processor busy for
two seconds, METAR answers at once and is asked every 0.2 s. Needs compose.test.yaml.
"""

import asyncio
import itertools
import json
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import httpx
from conftest import Database, _create, _drop

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "adapter"))
SECONDS = 45  # longer than the 34 requests of A take one by one


def part(name: str, providers: list[str], workers: int) -> None:
    """One process of the shape. Prints what it saw."""
    from bench import peak_mb
    from test_async_db import METAR, PATIENT, Running, aemet
    from test_sources_db import only

    from tenerife.ingestion import sources
    from tenerife.ingestion.sources import Policy, Source
    from tenerife.providers import air

    times: dict[str, list[float]] = {p: [] for p in providers}
    sources.IDLE_SECONDS = 0.05
    began = time.monotonic()

    def busy(self, work, body):
        end = time.thread_time() + 2
        while time.thread_time() < end:
            pass
        return []

    type(air.V1).split = busy

    async def answer(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "aemet" in host or "cloudfront" in host:
            await asyncio.sleep(1)
            times["aemet"].append(time.monotonic() - began)
            return await aemet(request)
        if "aviation" in host:
            times["metar"].append(time.monotonic() - began)
            return httpx.Response(200, content=METAR)
        times["air"].append(time.monotonic() - began)
        return httpx.Response(200, content=b"{}")

    async def go() -> None:
        running = []
        for provider in providers:
            every = {"metar": 0.2, "air": 5}.get(provider, 3600)
            group = [
                Source(s.provider, s.url, s.work, timedelta(seconds=every)) for s in only(provider)
            ]
            running.append(
                Running(Database(name), provider, answer, group=group,
                        policy=Policy(workers, timedelta(0)), limits=PATIENT)
            )  # fmt: skip
        for one in running:
            await one.__aenter__()
        await asyncio.sleep(SECONDS)
        lags = [one.metrics.report()["event_loop_lag"]["max"] for one in running]
        asked = times.get("metar", [])
        gaps = [b - a for a, b in itertools.pairwise(asked)]
        print(json.dumps({
            "aemet_round": max(times["aemet"]) if times.get("aemet") else None,
            "aemet_requests": len(times.get("aemet", [])),
            "metar_gap_max": max(gaps) if gaps else None,
            "metar_questions": len(times.get("metar", [])),
            "lag": max(lags), "peak_mb": peak_mb(),
        }))  # fmt: skip
        for one in running:
            await one.__aexit__()

    asyncio.run(go())


def shape(name: str, processes: list[list[str]], workers: int) -> None:
    from alembic import command
    from alembic.config import Config

    database = Database(f"shape_{name.lower()}")
    _create(database.name, "template0")
    try:
        config = Config("alembic.ini")
        config.attributes["url"] = database.owner
        command.upgrade(config, "head")
        children = [
            subprocess.Popen(
                [sys.executable, str(HERE), database.name, ",".join(group), str(workers)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
            for group in processes
        ]  # fmt: skip
        found = [json.loads(child.communicate()[0].splitlines()[-1]) for child in children]
    finally:
        _drop(database.name)
    rounds = [f["aemet_round"] for f in found if f["aemet_round"]]
    requests = sum(f["aemet_requests"] for f in found)
    metar = next(f for f in found if f["metar_questions"])
    print(
        f"{name}: AEMET {requests} requests in {rounds[0]:.1f} s; METAR {metar['metar_questions']}"
        f" questions, longest gap {metar['metar_gap_max']:.2f} s, loop lag of its process"
        f" {metar['lag'] * 1000:.0f} ms; {len(found)} processes,"
        f" {sum(f['peak_mb'] for f in found):.0f} MB together",
        flush=True,
    )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        part(sys.argv[1], sys.argv[2].split(","), int(sys.argv[3]))
    else:
        separate = [["aemet"], ["metar"], ["air"]]
        shape("A", separate, 1)
        shape("B", [["aemet", "metar", "air"]], 4)
        shape("C", separate, 4)
