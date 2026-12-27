"""Time and memory of one response on its way in, for two versions of the program.

    python tools/adapter/bench.py OLD_BACKEND NEW_BACKEND

Each argument is a ``backend`` folder with its own .venv. Every run is a new process with a
new database on the throwaway server of compose.test.yaml. The versions take turns, so a slow
moment of the computer hits both. Only entry points that both versions have are used.
"""

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

RUNS = {144: 11, 8784: 7}
BATCH = 500


def peak_mb() -> float:
    """Largest working set of this process so far. Windows only."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (f"f{n}", ctypes.c_size_t) for n in range(8)
        ]

    found = Counters()
    found.cb = ctypes.sizeof(found)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    ask = kernel.K32GetProcessMemoryInfo
    ask.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    assert ask(kernel.GetCurrentProcess(), ctypes.byref(found), found.cb)
    return float(found.f0) / 1e6


def one_run(count: int) -> None:
    from datetime import UTC, datetime, timedelta

    from alembic import command
    from alembic.config import Config
    from conftest import Database, _create, _drop
    from golden_capture import RECEIVED, WORK, Broker, Message, answer, flink
    from tenerife.ingestion.http import Attempt
    from tenerife.messaging import sink
    from tenerife.messaging.relay import relay_next
    from tenerife.storage.ledger import connect
    from tenerife.storage.receipts import save

    start = datetime(2025, 10, 1, tzinfo=UTC)
    body = answer(
        *(
            f'{{"observation_date":"{start + n * timedelta(minutes=10):%Y-%m-%dT%H:%M:%S}",'
            f'"observation_value":{n % 30}.{n % 10}0,"validated_value":""}}'
            for n in range(count)
        )
    ).encode()
    database = Database(f"bench_{os.getpid()}")
    _create(database.name, "template0")
    try:
        config = Config("alembic.ini")
        config.attributes["url"] = database.owner
        command.upgrade(config, "head")
        with connect(database.app) as c:
            save(c, "cabildo", Attempt("http://synthetic/x", RECEIVED, RECEIVED, 200, body), WORK)
            broker = Broker()
            t0 = time.perf_counter()
            relay_next(c, broker)
            t1 = time.perf_counter()
            batch = [Message(flink(value, n), n) for n, (_, value) in enumerate(broker.sent)]
            t2 = time.perf_counter()
            for first in range(0, count, BATCH):
                sink.store(c, batch[first : first + BATCH])  # type: ignore[arg-type]
            t3 = time.perf_counter()
            result = c.execute("SELECT result FROM queue.outbox").fetchone()
            assert result == ("delivered",), result
        print(json.dumps({"relay": (t1 - t0) * 1e3, "sink": (t3 - t2) * 1e3, "peak": peak_mb()}))
    finally:
        _drop(database.name)


def main() -> None:
    here = Path(__file__).resolve()
    helper = here.parents[2] / "backend" / "tests"  # golden_capture.py, for both versions
    for count, runs in RUNS.items():
        found: dict[str, list[dict[str, float]]] = {"old": [], "new": []}
        for turn in range(runs):
            sides = list(zip(found, sys.argv[1:3], strict=True))
            for name, backend in sides if turn % 2 else reversed(sides):
                root = Path(backend).resolve()
                out = subprocess.run(
                    [root / ".venv/Scripts/python.exe", here, "one", str(count)],
                    cwd=root,
                    env=os.environ
                    | {"PYTHONPATH": f"{root / 'tests'}{os.pathsep}{helper}", "PYTHONUTF8": "1"},
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
                found[name].append(json.loads(out.splitlines()[-1]))
        for name, rows in found.items():
            print(
                f"{count} rows, {name}, {runs} runs: "
                + ", ".join(
                    f"{key} median {statistics.median(r[key] for r in rows):.1f}"
                    f" ({min(r[key] for r in rows):.1f}-{max(r[key] for r in rows):.1f})"
                    for key in ("relay", "sink", "peak")
                )
            )


if __name__ == "__main__":
    if sys.argv[1] == "one":
        one_run(int(sys.argv[2]))
    else:
        main()
