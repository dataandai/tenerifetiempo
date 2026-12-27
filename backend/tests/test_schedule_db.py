"""Schedule, lease, quota and catch-up on a real PostgreSQL, with a scripted clock."""

import asyncio
import json
import re
import threading
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler

import httpx
import pytest
from conftest import Database
from local_delivery import deliver_all
from psycopg import Connection
from psycopg.pq import TransactionStatus
from simulator import Answer, Simulator, reply, simulator
from test_cabildo import TEMP, catalogue
from test_collect_db import FAST, GOOD, one

from tenerife.ingestion import collector
from tenerife.ingestion.collector import SPACING, _store, step
from tenerife.ingestion.http import Attempt
from tenerife.providers import cabildo
from tenerife.storage import tasks
from tenerife.storage.ledger import connect
from tenerife.storage.tasks import LEASE, MAX_ATTEMPTS, Outcome, Task, claim, finish, plan, watch

pytestmark = pytest.mark.db

START = datetime(2026, 1, 15, 12, 22, tzinfo=UTC)
TEN = timedelta(minutes=10)


class Clock:
    def __init__(self, at: datetime = START) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def archive(clock: Clock, *, first: datetime | None = None) -> Answer:
    """A source that has a value for every ten minutes up to two minutes ago."""

    def answer(request: BaseHTTPRequestHandler) -> None:
        found = re.fullmatch(
            r"/readings/station/(\d+)/sensor/(\d+)/from/(\S+)/to/(\S+)/1", request.path
        )
        assert found
        station, sensor, start, end = found.groups()
        at = datetime.fromisoformat(start).replace(tzinfo=UTC)
        last = min(datetime.fromisoformat(end).replace(tzinfo=UTC), clock() - timedelta(minutes=2))
        values = []
        while at <= last:
            if first is None or at >= first:
                values.append(
                    {
                        "observation_date": f"{at:%Y-%m-%dT%H:%M:%S}",
                        "observation_value": at.hour,
                        "validated_value": "",
                    }
                )
            at += TEN
        body = {
            "readings": {
                "id_weatherstation": int(station),
                "sensors": [{"id_weatherstationsensor": int(sensor), "values": values}],
            }
        }
        if values:
            reply(200, json.dumps(body).encode())(request)
        else:
            reply(404, b"{}")(request)

    return answer


def add(c: Connection, source: Simulator, *stations: str, since: date = date(2026, 1, 15)) -> None:
    for station in stations:
        watch(c, "cabildo", station, "TEMP", TEN, since)
        source.answers[f"/stations/{station}/sensors"] = reply(
            200, catalogue(TEMP.replace("668", f"668{station}"), station=station)
        )


def drive(c: Connection, source: Simulator, clock: Clock, until: datetime) -> list[datetime]:
    """Run the collector while the scripted clock moves on. Returns the request times."""
    sent = []

    async def go() -> None:
        async with httpx.AsyncClient() as client:
            while clock.at < until:
                deliver_all(c)
                if await step(
                    c, client, clock, base_url=source.url, limits=FAST, jitter=lambda: 1.0
                ):
                    sent.append(clock.at)
                clock.at += timedelta(seconds=2.5)

    asyncio.run(go())
    return sent


def test_an_hour_of_collection_asks_each_round_once_and_keeps_the_quota(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7", "87", "207")
        sent = drive(c, source, clock, START + timedelta(hours=1))
        paths = Counter(source.requests)
        assert [n for p, n in paths.items() if "sensors" in p] == [1, 1, 1]
        assert [n for p, n in paths.items() if "readings" in p] == [6, 6, 6]
        for n, at in enumerate(sent):
            assert sum(at <= other < at + timedelta(minutes=1) for other in sent[n:]) <= 8
        assert one(c, "SELECT count(*) FROM queue.task WHERE state <> 'done'") == 0
        assert one(c, "SELECT count(*) FROM projection.observation") == 3 * (144 + 13 * 6 + 2)


def test_twelve_hours_asleep_make_one_live_request_per_stream(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7", "87")
        drive(c, source, clock, START + timedelta(minutes=5))
        source.requests.clear()
        clock.at += timedelta(hours=12)
        wake = clock.at
        drive(c, source, clock, wake + timedelta(minutes=5))
        assert len(source.requests) == 2
        newest = one(c, "SELECT min(latest_observed_at) FROM projection.stream_head")
        assert wake - newest < timedelta(minutes=15)


def test_days_offline_are_filled_with_few_requests_and_live_comes_first(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7")
        drive(c, source, clock, START + timedelta(minutes=5))
        source.requests.clear()
        clock.at += timedelta(days=21)
        wake = clock.at
        drive(c, source, clock, wake + timedelta(minutes=2))
        windows = [re.findall(r"\d{4}-\d\d-\d\d", p) for p in source.requests if "readings" in p]
        assert windows == [
            ["2026-02-04", "2026-02-06"],
            ["2026-01-15", "2026-01-24"],
            ["2026-01-24", "2026-02-02"],
            ["2026-02-02", "2026-02-04"],
            ["2026-01-27", "2026-02-05"],  # the daily audit, once the gap is filled
        ]
        gaps = one(
            c,
            "SELECT count(*) FROM (SELECT observed_at - lag(observed_at)"
            " OVER (ORDER BY observed_at) AS gap FROM projection.observation) g"
            " WHERE gap <> interval '10 minutes'",
        )
        assert gaps == 0
        source.requests.clear()
        drive(c, source, clock, wake + timedelta(minutes=4))
        assert source.requests == []


def test_a_part_of_the_archive_that_is_gone_stays_open_with_its_reason(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock, first=datetime(2026, 1, 12, tzinfo=UTC))
        add(c, source, "7", since=date(2025, 12, 30))
        drive(c, source, clock, START + timedelta(minutes=5))
        states = c.execute(
            "SELECT window_from::text, window_to::text, state, last_error FROM queue.task"
            " WHERE kind = 'backfill' ORDER BY window_from"
        ).fetchall()
        assert states == [
            ("2025-12-30", "2026-01-08", "failed", "http_404"),
            ("2026-01-08", "2026-01-14", "done", None),
        ]
        # Not asked again at once, but not forgotten either.
        plan(c, "cabildo", clock.at + timedelta(hours=7))
        assert (
            one(c, "SELECT count(*) FROM queue.task WHERE kind = 'backfill' AND state = 'open'")
            == 1
        )


def test_backfill_gets_its_share_when_live_work_never_ends(db: Database) -> None:
    with connect(db.app) as c:
        for n in range(20):
            watch(c, "p", str(n), "T", timedelta(minutes=1), date(2026, 1, 1))
            tasks.set_sensors(c, "p", str(n), {"T": ("1", "C")}, START)
        kinds = []
        for n in range(50):
            now = START + n * SPACING
            plan(c, "p", now)
            task = claim(c, "p", now, SPACING)
            assert task
            kinds.append(task.kind)
            finish(c, "p", task, Outcome("done"), now, None)
        assert Counter(kinds) == {"live": 40, "backfill": 10}


# --- failures of the source ---------------------------------------------------


def test_429_slows_every_stream_of_the_provider(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = reply(429, b"", headers={"Retry-After": "300"})
        add(c, source, "7", "87")
        sent = drive(c, source, clock, START + timedelta(minutes=5))
        assert len(sent) == 3  # two catalogues and one refused request
        source.default = archive(clock)
        sent = drive(c, source, clock, sent[-1] + timedelta(minutes=6))
        assert len(sent) == 2


def test_a_broken_stream_does_not_stop_the_healthy_one(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7", "87")
        source.answers["/readings/station/7/sensor/6687/from/2026-01-14/to/2026-01-16/1"] = reply(
            500, b"broken"
        )
        drive(c, source, clock, START + timedelta(hours=1))
        done: dict[str, int] = dict(
            c.execute(
                "SELECT station, count(*) FROM queue.task WHERE kind = 'live' AND state = 'done'"
                " GROUP BY station"
            ).fetchall()
        )
        assert done == {"87": 6}
        # Finite: at most five tries for each task.
        assert one(c, "SELECT max(attempts) FROM queue.task") <= MAX_ATTEMPTS
        assert one(c, "SELECT count(*) FROM queue.task WHERE last_error = 'http_500'") > 0
        assert one(c, "SELECT count(*) FROM ledger.stream") == 1


def test_an_unknown_sensor_name_stops_only_itself(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7")
        watch(c, "cabildo", "7", "NOPE", TEN, START.date())
        drive(c, source, clock, START + timedelta(minutes=2))
        assert c.execute("SELECT alias, sensor FROM queue.watch ORDER BY alias").fetchall() == [
            ("NOPE", None),
            ("TEMP", "6687"),
        ]
        assert one(c, "SELECT count(*) FROM ledger.stream") == 1


# --- leases -------------------------------------------------------------------


def leased(c: Connection, now: datetime = START) -> Task:
    watch(c, "cabildo", "7", "TEMP", TEN, START.date())
    tasks.set_sensors(c, "cabildo", "7", {"TEMP": ("668", "ºC")}, START)
    plan(c, "cabildo", now)
    task = claim(c, "cabildo", now, SPACING)
    assert task and task.kind == "live"
    return task


def test_a_lost_worker_is_replaced_and_cannot_close_the_new_task(db: Database) -> None:
    with connect(db.app) as old, connect(db.app) as new:
        first = leased(old)
        early = START + LEASE - timedelta(seconds=1)
        plan(new, "cabildo", early)
        assert claim(new, "cabildo", early, SPACING) is None
        late = START + LEASE
        plan(new, "cabildo", late)
        second = claim(new, "cabildo", late, SPACING)
        assert second and (second.task_id, second.generation) == (first.task_id, 2)

        # The old worker wakes up with a genuine answer: evidence yes, closing no.
        answer = Attempt("http://synthetic/x", START, START, 200, GOOD)
        _store(old, first, answer, late, 0.0)
        assert one(new, "SELECT state, generation FROM queue.task") == ("open", 2)
        assert one(new, "SELECT count(*) FROM queue.outbox") == 1
        assert finish(new, "cabildo", second, Outcome("done"), late, None)
        assert not finish(old, "cabildo", first, Outcome("failed", "late"), late, None)
        assert one(new, "SELECT state FROM queue.task") == "done"


def test_a_task_that_keeps_killing_its_worker_is_given_up(db: Database) -> None:
    with connect(db.app) as c:
        leased(c)
        now = START
        for _ in range(MAX_ATTEMPTS - 1):
            now += LEASE
            plan(c, "cabildo", now)
            assert claim(c, "cabildo", now, SPACING)
        now += LEASE
        plan(c, "cabildo", now)
        assert one(c, "SELECT count(*) FROM queue.task WHERE last_error = 'worker lost'") == 1


def test_two_workers_share_one_quota(db: Database) -> None:
    with connect(db.app) as one_c, connect(db.app) as two:
        for n in range(5):
            watch(one_c, "p", str(n), "T", TEN, START.date())
        plan(one_c, "p", START)
        assert claim(one_c, "p", START, SPACING) is not None
        assert claim(two, "p", START, SPACING) is None
        assert claim(two, "p", START + SPACING, SPACING) is not None


def test_answer_and_task_state_are_stored_together(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> bool:
        raise RuntimeError("stopped here")

    with connect(db.app) as c:
        task = leased(c)
        answer = Attempt("http://synthetic/x", START, START, 200, GOOD)
        with monkeypatch.context() as patch:
            patch.setattr(tasks, "finish", crash)
            with pytest.raises(RuntimeError):
                _store(c, task, answer, START, 0.0)
        for table in ("ledger.receipt", "ledger.raw_body", "queue.outbox"):
            assert one(c, f"SELECT count(*) FROM {table}") == 0
        assert one(c, "SELECT state FROM queue.task") == "open"


def test_no_transaction_is_open_while_the_source_answers(db: Database) -> None:
    clock = Clock()
    seen = []
    with simulator() as source, connect(db.app) as c, connect(db.app) as spy:

        def answer(request: BaseHTTPRequestHandler) -> None:
            seen.append(
                one(
                    spy,
                    "SELECT state FROM pg_stat_activity WHERE pid = %s",
                    [c.info.backend_pid],
                )
            )
            archive(clock)(request)

        source.default = answer
        add(c, source, "7")
        drive(c, source, clock, START + timedelta(seconds=30))
    assert seen == ["idle"]


def test_a_late_catalogue_answer_does_not_replace_the_newer_one(db: Database) -> None:
    with connect(db.app) as c:
        watch(c, "cabildo", "7", "TEMP", TEN, START.date())
        plan(c, "cabildo", START)
        old = claim(c, "cabildo", START, SPACING)
        new = claim(c, "cabildo", START + LEASE, SPACING)
        assert old and new and old.kind == new.kind == "catalogue"

        def answer(sensor: str) -> Attempt:
            body = catalogue(TEMP.replace("668", sensor))
            return Attempt("http://synthetic/x", START, START, 200, body)

        _store(c, new, answer("700"), START + LEASE, 0.0)
        _store(c, old, answer("668"), START + LEASE, 0.0)
        assert one(c, "SELECT sensor FROM queue.watch") == "700"


def test_stop_finishes_the_request_in_progress_and_stores_it(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock(datetime.now(UTC))
    with simulator() as source, connect(db.app) as c:
        monkeypatch.setattr(cabildo, "BASE_URL", source.url)
        monkeypatch.setattr(collector, "SPACING", timedelta(0))
        add(c, source, "7", since=clock.at.date())

        async def go() -> None:
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()

            def answer(request: BaseHTTPRequestHandler) -> None:
                loop.call_soon_threadsafe(stop.set)
                archive(clock)(request)

            source.default = answer
            await asyncio.wait_for(collector.run(lambda: connect(db.app), stop), 20)

        asyncio.run(go())
        assert len(source.requests) == 2
        assert one(c, "SELECT count(*) FROM queue.task WHERE state = 'open'") == 0
        assert one(c, "SELECT count(*) FROM queue.outbox WHERE result IS NULL") == 1


def test_cancelled_during_a_request_leaves_the_task_for_the_next_worker(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        add(c, source, "7")
        reached = threading.Event()

        def slow(request: BaseHTTPRequestHandler) -> None:
            reached.set()
            time.sleep(0.5)
            archive(clock)(request)

        async def go() -> None:
            async with httpx.AsyncClient() as client:
                await step(c, client, clock, base_url=source.url, limits=FAST)
                clock.at += SPACING
                work = asyncio.create_task(step(c, client, clock, base_url=source.url))
                await asyncio.to_thread(reached.wait, 5)
                work.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await work

        source.default = slow
        asyncio.run(go())
        assert c.info.transaction_status is TransactionStatus.IDLE
        assert one(c, "SELECT state, attempts FROM queue.task WHERE kind = 'live'") == ("open", 1)
        # Exactly the catalogue answer was received in full.
        assert one(c, "SELECT count(*) FROM ledger.receipt") == 1

        source.default = archive(clock)
        clock.at += LEASE
        drive(c, source, clock, clock.at + timedelta(minutes=1))
        assert one(c, "SELECT state, attempts FROM queue.task WHERE kind = 'live'") == ("done", 2)
        assert one(c, "SELECT count(*) FROM projection.observation") > 0


def test_a_station_with_an_unproven_clock_cannot_be_watched(
    db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TENERIFE_DATABASE_URL", db.app)
    for station, code in (("999", 1), ("7", 0)):
        monkeypatch.setattr("sys.argv", ["collector", "watch", station, "TEMP", "10"])
        assert asyncio.run(collector.main()) == code
    monkeypatch.setattr("sys.argv", ["collector", "watch", "7", "TEMP", "10", "2026-12-01"])
    assert asyncio.run(collector.main()) == 0
    assert "not proven" in capsys.readouterr().out
    with connect(db.app) as c:
        assert c.execute("SELECT station, collect_from::text FROM queue.watch").fetchall() == [
            ("7", "2026-12-01")
        ]
