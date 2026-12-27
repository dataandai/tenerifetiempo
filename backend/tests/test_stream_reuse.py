"""M5.1c on the real Kafka and Flink: faults while references are written.

Every case ends with the same question as test_reuse_db.py: the same responses, delivered the
full way into another database, mean exactly the same. Run with -s to see the measurements.
"""

import json
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from conftest import Database
from local_delivery import deliver_all
from psycopg import Connection
from reuse_support import allow
from stream_support import KAFKA, ask, checkpoint, compose, new_group, running_job, wait
from test_async_db import outage
from test_providers import report
from test_stream import OWN_REJECTED, body, one, receive

from tenerife import status
from tenerife.ingestion.http import Attempt
from tenerife.messaging import relay, sink
from tenerife.messaging.relay import KafkaSender
from tenerife.messaging.run import with_database
from tenerife.storage import outbox, replay
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.reuse import Mode
from tenerife.storage.verify import verify

pytestmark = pytest.mark.stream


@contextmanager
def programs(db: Database, mode: Mode, group: str) -> Iterator[list[BaseException]]:
    """Relay and sink as they run for real, with their reconnecting."""
    failures: list[BaseException] = []
    stopping: list[bool] = []
    sender = KafkaSender(KAFKA)

    def working(loop: Callable[[Connection], None]) -> None:
        try:
            with_database(lambda: connect(db.app), loop, stopping)
        except BaseException as error:
            failures.append(error)

    loops: list[Callable[[Connection], None]] = [
        lambda c: relay.run(c, sender, stopping, mode),
        lambda c: sink.run(c, lambda: sink.consumer(KAFKA, group), stopping),
    ]
    threads = [threading.Thread(target=working, args=(loop,)) for loop in loops]
    for thread in threads:
        thread.start()
    try:
        yield failures
    finally:
        stopping.append(True)
        for thread in threads:
            thread.join()


def finished(c: Connection) -> bool:
    return outbox.unfinished(c)[:2] == (0, 0)


def assert_same_as_the_full_way(db: Database, other: Database) -> int:
    with connect(db.app) as c, connect(other.app) as copy:
        replay.copy_input(c, copy)
        deliver_all(copy)
        found = replay.compare(c, copy)
        assert found.same, found
        assert list(verify(c, Counter())) == []
        assert one(c, "SELECT count(*) FROM ledger.anomaly") == 0
        return int(one(c, "SELECT coalesce(sum(cardinality(rows)), 0) FROM ledger.reuse"))


@pytest.mark.parametrize("service", ["taskmanager", "jobmanager", "kafka", "postgres", "none"])
def test_an_outage_while_references_are_written(
    db: Database, other_db: Database, service: str
) -> None:
    allow(db.owner)
    wait(running_job, 90)
    began = time.monotonic()
    with programs(db, Mode.ACTIVE, new_group()) as failures:
        for n in range(30):
            if n == 15 and service == "postgres":
                outage(db, True)
                time.sleep(5)
                outage(db, False)
            elif n == 15 and service != "none":
                compose("kill", service)
                time.sleep(3)
                compose("start", service)
            with connect(db.app) as c:
                receive(c, body({(n + m) % 144: "1.5" for m in range(40)}))
            time.sleep(0.5)
        with connect(db.app) as c:
            wait(lambda: failures or finished(c), 150)
            time.sleep(3)
            assert one(c, OWN_REJECTED) == 0
    assert failures == []
    count = assert_same_as_the_full_way(db, other_db)
    assert count > 300
    print(f"\n{service}: 1200 occurrences, {count} by reference, {time.monotonic() - began:.0f} s")
    wait(running_job, 90)


def test_a_flood_from_one_provider_through_kafka(db: Database) -> None:
    """A hundred times the traffic of one provider. How long does another one wait?"""
    wait(running_job, 90)
    group = new_group()
    reports = json.dumps([report({}), report({"temp": 19}, "GCTS", degrees="19/06")]).encode()
    at = datetime(2026, 1, 15, 12, 5, tzinfo=UTC)
    with connect(db.app) as c:

        def metar() -> None:
            save(c, "metar", Attempt("http://x", at, at, 200, reports), {"adapter": "2"})

        def seconds(provider: str) -> list[float]:
            return sorted(
                float(s)
                for (s,) in c.execute(
                    "SELECT extract(epoch FROM o.done_at - r.recorded_at)"
                    " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
                    " WHERE r.provider = %s AND o.result = 'delivered'",
                    [provider],
                )
            )

        with programs(db, Mode.OFF, group) as failures:
            for _ in range(5):
                metar()
                time.sleep(1)
            wait(lambda: finished(c))
            calm = seconds("metar")
            for n in range(200):
                receive(c, body({m: f"{n}.5" for m in range(144)}))
            for _ in range(5):
                metar()
                time.sleep(1)
            wait(lambda: failures or len(seconds("metar")) == 10, 120)
            waiting = outbox.unfinished(c)
            lag = status.sink_lag(KAFKA, group)
            wait(lambda: failures or finished(c), 300)
        assert failures == []
        flooded = [s for s in seconds("metar") if s not in calm]
        flood = seconds("cabildo")
    print(
        f"\nMETAR alone: {calm[2]:.1f} s (median of 5). During a flood of 28 800 rows:"
        f" {flooded[len(flooded) // 2]:.1f} s, at most {flooded[-1]:.1f} s."
        f" The flood itself took {flood[-1]:.1f} s."
        f" When the last METAR was there: {waiting.waiting} responses unsent,"
        f" lag by partition {lag}"
    )
    assert flooded[-1] < flood[-1]


def test_failing_checkpoints_are_seen_and_lose_nothing(db: Database, other_db: Database) -> None:
    allow(db.owner)
    job = wait(running_job, 90)
    folder = "/checkpoints"
    with connect(db.app) as c, programs(db, Mode.ACTIVE, new_group()) as failures:
        receive(c, body({n: "1.5" for n in range(20)}))
        wait(lambda: finished(c))
        failed = ask(f"/jobs/{job}/checkpoints")["counts"]["failed"]
        compose("exec", "-T", "-u", "root", "jobmanager", "chmod", "-R", "a-w", folder)
        try:
            receive(c, body({n: "1.5" for n in range(40)}))

            def noticed() -> bool:
                now = running_job()
                if now != job:  # Flink gave the job up and began another one
                    return True
                return bool(ask(f"/jobs/{job}/checkpoints")["counts"]["failed"] > failed)

            took = time.monotonic()
            wait(noticed, 120)
            print(f"\na failing checkpoint was visible after {time.monotonic() - took:.0f} s")
        finally:
            compose("exec", "-T", "-u", "root", "jobmanager", "chmod", "-R", "u+w", folder)
        receive(c, body({n: "1.5" for n in range(60)}))
        wait(lambda: failures or finished(c), 150)
        after = wait(running_job, 90)
        assert wait(lambda: checkpoint(after), 60)
    assert failures == []
    assert_same_as_the_full_way(db, other_db)


def test_the_state_of_the_real_job_can_be_read(db: Database) -> None:
    wait(running_job, 90)
    group = new_group()
    with connect(db.app) as c, programs(db, Mode.OFF, group):
        receive(c, body({n: "1.5" for n in range(20)}))
        wait(lambda: finished(c))
        time.sleep(2)
        found = status.flink("http://127.0.0.1:58082")
        assert found["state"] == "RUNNING" and found["checkpoints_completed"] is not None
        assert any("watermarks" in operator for operator in found["operators"].values())
        assert wait(lambda: set(status.sink_lag(KAFKA, group).values()) == {0}, 20)
        print("\n" + json.dumps(found, indent=1)[:3000])


def test_twelve_hours_of_backlog(db: Database, other_db: Database) -> None:
    """Simulated: 72 rounds of 5 stations, all received before anything is sent."""
    allow(db.owner)
    wait(running_job, 90)
    with connect(db.app) as c:
        start = datetime(2026, 1, 16, tzinfo=UTC)
        for n in range(72):
            for station in ("1", "2", "5", "7", "9"):
                at = start + timedelta(minutes=10 * n)
                text = body({m: "1.5" for m in range(144)}, station)
                work = {"station": station, "sensor": "668", "alias": "TEMP", "unit": "ºC"}
                save(c, "cabildo", Attempt("http://x", at, at, 200, text), work)
        began = time.monotonic()
        with programs(db, Mode.ACTIVE, new_group()) as failures:
            wait(lambda: failures or finished(c), 300)
        took = time.monotonic() - began
        assert failures == []
    count = assert_same_as_the_full_way(db, other_db)
    print(
        f"\n12 hours simulated, {took:.1f} s real: 360 responses, 51 840 occurrences,"
        f" {count} by reference"
    )
