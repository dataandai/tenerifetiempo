"""The collector as a whole: providers side by side, a slow or missing database, stopping.

Servers are functions in memory, the database is real. Waits are short, limits are generous:
a test may be slower on a busy computer, but not wrong.
"""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Coroutine
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from conftest import ADMIN_URL, Database
from test_collect_db import one
from test_providers import hour, report
from test_sources_db import KEY, SIGNED, later, link, only, wait

from tenerife.ingestion import offload, sources
from tenerife.ingestion.http import Attempt, Limits
from tenerife.ingestion.metrics import Metrics
from tenerife.ingestion.sources import (
    POLICIES,
    Answer,
    Collector,
    Policy,
    Source,
    prepare,
    store,
)
from tenerife.ingestion.verdict import Verdict, judge
from tenerife.storage import pacing
from tenerife.storage.ledger import connect

pytestmark = pytest.mark.db

METAR = json.dumps([report({})]).encode()
FAST = Policy(4, timedelta(0))
PATIENT = Limits(timeout_seconds=5, deadline_seconds=5)

type Handler = Callable[[httpx.Request], Coroutine[None, None, httpx.Response]]


async def metar(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=METAR)


async def aemet(request: httpx.Request) -> httpx.Response:
    if request.url.host == "opendata.aemet.es":
        return link(f"{SIGNED}&station={request.url.path.rsplit('/', 1)[-1]}")
    row = hour(rest=',"ta":4.20').replace("C430E", request.url.params["station"])
    return httpx.Response(200, content=f"[{row}]".encode("latin-1"))


class Running:
    """One collector process, as far as one test process can have it."""

    def __init__(
        self,
        db: Database,
        provider: str,
        handler: Handler,
        *,
        group: list[Source] | None = None,
        policy: Policy = FAST,
        limits: Limits = PATIENT,
    ) -> None:
        self.metrics = Metrics()
        self.stop = asyncio.Event()
        self.database = offload.Database(db.app, self.metrics)
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.collector = Collector(
            self.database,
            self.client,
            provider,
            group or only(provider),
            KEY,
            policy,
            self.metrics,
            limits,
        )

    async def __aenter__(self) -> "Running":
        self.database.open()
        self.task = asyncio.create_task(self.collector.run(self.stop))
        return self

    async def __aexit__(self, *_: object) -> None:
        self.stop.set()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(self.task, 30)
        await self.client.aclose()
        await asyncio.to_thread(self.database.close)


async def until(condition: Callable[[], bool], seconds: float = 20) -> float:
    began = time.monotonic()
    while not await asyncio.to_thread(condition):
        assert time.monotonic() - began < seconds, "it did not happen"
        await asyncio.sleep(0.02)
    return time.monotonic() - began


def count(db: Database, query: str) -> Any:
    with connect(db.app) as c:
        return one(c, query)


def receipts(db: Database, provider: str) -> int:
    return int(count(db, f"SELECT count(*) FROM ledger.receipt WHERE provider = '{provider}'"))


def leases(db: Database) -> int:
    return int(count(db, "SELECT count(*) FROM queue.resource WHERE lease_owner IS NOT NULL"))


def outage(db: Database, on: bool) -> None:
    """PostgreSQL is away, as far as this one database is concerned."""
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'ALTER DATABASE "{db.name}" ALLOW_CONNECTIONS {str(not on).lower()}')
        if on:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                [db.name],
            )


# --- side by side -------------------------------------------------------------


def test_a_provider_that_never_answers_holds_up_only_itself(db: Database) -> None:
    async def silent(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(3600)
        raise AssertionError

    async def go() -> None:
        async with Running(db, "aemet", silent, limits=Limits(3, 3)):
            await asyncio.sleep(0.3)
            async with Running(db, "metar", metar):
                assert await until(lambda: receipts(db, "metar") == 1) < 2
            await until(lambda: receipts(db, "aemet") >= 5)

    asyncio.run(go())
    with connect(db.app) as c:
        rows = c.execute(
            "SELECT provider, circuit, faults > 0, blocked_until IS NULL FROM queue.quota"
            " WHERE provider IN ('aemet', 'metar') ORDER BY 1"
        ).fetchall()
    assert rows == [("aemet", "open", True, False), ("metar", "closed", False, True)]


def test_every_provider_fails_in_its_own_way_and_comes_back_alone(db: Database) -> None:
    """All at once: AEMET refuses the key, METAR is busy, the air network is unreachable."""
    asked = {"aemet": 0, "metar": 0, "air": 0}

    async def refuses(_: httpx.Request) -> httpx.Response:
        asked["aemet"] += 1
        return httpx.Response(401)

    async def busy(_: httpx.Request) -> httpx.Response:
        asked["metar"] += 1
        return httpx.Response(429, headers={"Retry-After": "1800"})

    async def unreachable(_: httpx.Request) -> httpx.Response:
        asked["air"] += 1
        raise httpx.ConnectError("getaddrinfo failed")

    def state() -> list[Any]:
        with connect(db.app) as c:
            return c.execute(
                "SELECT provider, last_error, circuit,"
                " round(extract(epoch FROM blocked_until - last_attempt_at) / 60)"
                " FROM queue.quota WHERE provider IN ('aemet', 'air', 'metar') ORDER BY 1"
            ).fetchall()

    async def go() -> None:
        async with (
            Running(db, "aemet", refuses, policy=Policy(1, timedelta(0))),
            Running(db, "metar", busy),
            Running(db, "air", unreachable),
        ):
            await until(lambda: all(receipts(db, p) == 1 for p in asked))
            await asyncio.sleep(0.5)
        assert asked == {"aemet": 1, "metar": 1, "air": 1}
        failing = state()
        assert failing == [
            ("aemet", "refused", "open", 60),
            ("air", "ConnectError", "closed", None),
            ("metar", "busy", "open", 30),
        ]
        # The pause of one is over: only its own row changes.
        with connect(db.owner) as c:
            c.execute(
                "UPDATE queue.quota SET blocked_until = clock_timestamp(),"
                " next_at = clock_timestamp() WHERE provider = 'metar'"
            )
            c.execute(
                "UPDATE queue.resource SET next_due_at = clock_timestamp() WHERE provider = 'metar'"
            )
        async with Running(db, "metar", metar):
            await until(lambda: receipts(db, "metar") == 2)
        assert state() == [*failing[:2], ("metar", None, "closed", None)]

    asyncio.run(go())


def test_questions_run_in_parallel_up_to_the_limit(db: Database) -> None:
    now = most = 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal now, most
        now += 1
        most = max(most, now)
        try:
            await asyncio.sleep(0.1)
            return await aemet(request)
        finally:
            now -= 1

    async def go() -> None:
        async with Running(db, "aemet", slow):
            await until(lambda: receipts(db, "aemet") == 17)

    asyncio.run(go())
    assert most == 4
    assert count(db, "SELECT count(*) FROM queue.outbox") == 17


def test_the_spacing_holds_for_every_request_of_two_processes(db: Database) -> None:
    times: list[float] = []

    async def noted(request: httpx.Request) -> httpx.Response:
        times.append(time.monotonic())
        return await aemet(request)

    policy = Policy(4, timedelta(seconds=0.2))

    async def go() -> None:
        async with Running(db, "aemet", noted, policy=policy):
            async with Running(db, "aemet", noted, policy=policy):
                await until(lambda: receipts(db, "aemet") == 17)

    asyncio.run(go())
    assert len(times) == 34  # both steps of 17 addresses, none twice
    assert times[-1] - times[0] >= 33 * 0.2 * 0.95
    assert count(db, "SELECT requests FROM queue.quota WHERE provider = 'aemet'") == 34


def test_the_policy_stays_under_the_limit_of_aemet() -> None:
    assert timedelta(minutes=1) / POLICIES["aemet"].spacing <= 40 * 0.8


# --- the database is slow or away ---------------------------------------------


def test_a_locked_table_does_not_stop_the_event_loop(db: Database) -> None:
    held, free = threading.Event(), threading.Event()

    def lock() -> None:
        with psycopg.connect(db.owner) as other:
            other.execute("LOCK ledger.receipt IN ACCESS EXCLUSIVE MODE")
            held.set()
            free.wait(20)

    async def go() -> float:
        thread = threading.Thread(target=lock)
        asked = asyncio.Event()

        async def noted(request: httpx.Request) -> httpx.Response:
            asked.set()
            return await metar(request)

        # ``prepare`` reads the receipts too, so it must be over before.
        with connect(db.app) as c:
            prepare(c, "metar", only("metar"))
        async with Running(db, "metar", noted) as running:
            await running.database.call(lambda c: None)
            thread.start()
            await asyncio.to_thread(held.wait, 10)
            running.metrics = running.collector.metrics = Metrics()
            await asyncio.sleep(2.5)
            lag = running.metrics.report()["event_loop_lag"]
            free.set()
            await until(lambda: receipts(db, "metar") == 1)
        thread.join()
        assert asked.is_set()
        return float(lag["max"])

    assert asyncio.run(go()) < 0.5


def test_an_answer_survives_an_outage_and_nothing_new_is_asked(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(offload, "WAIT_SECONDS", 0.5)
    questions = 0

    async def cut(request: httpx.Request) -> httpx.Response:
        nonlocal questions
        if request.url.host != "opendata.aemet.es":
            questions += 1
            if questions == 4:
                await asyncio.to_thread(outage, db, True)
            else:
                await asyncio.sleep(1.5)
        return await aemet(request)

    async def go() -> None:
        async with Running(db, "aemet", cut) as running:
            await asyncio.sleep(5)
            # Four workers hold four answers. No fifth question, however long it lasts.
            assert questions == 4
            await asyncio.to_thread(outage, db, False)
            await until(lambda: receipts(db, "aemet") == 17, 40)
            assert running.metrics.report()["db_retries"] >= 4

    asyncio.run(go())
    assert questions == 17  # none was lost and asked again
    assert count(db, "SELECT count(*) FROM queue.outbox") == 17


def test_stopping_during_an_outage_is_not_silent_and_loses_no_time(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("tenerife.ingestion.sources.STORE_GRACE", 1.0)
    monkeypatch.setattr(offload, "WAIT_SECONDS", 1.0)

    async def cut(request: httpx.Request) -> httpx.Response:
        await asyncio.to_thread(outage, db, True)
        return await metar(request)

    async def go() -> None:
        async with Running(db, "metar", cut) as running:
            await asyncio.sleep(2)
            running.stop.set()
            await asyncio.wait_for(running.task, 15)
            assert running.metrics.report()["answers_not_stored"] == 1

    asyncio.run(go())
    assert "could not be stored" in caplog.text
    outage(db, False)
    assert receipts(db, "metar") == 0
    # The address is still due. Only the lease of the lost program has to end.
    assert count(db, "SELECT next_due_at < clock_timestamp() FROM queue.resource")


def test_a_commit_whose_answer_was_lost_is_not_repeated(db: Database) -> None:
    (source,) = only("metar")
    now = datetime.now(UTC)
    answer = Answer(Attempt(source.url, now, now, 200, METAR), 200)
    with connect(db.app) as c:
        prepare(c, "metar", [source])
        claim = pacing.claim(c, "metar", uuid4(), [source.url])
        assert claim is not None
        assert store(c, source, claim, answer) == "stored"
        assert store(c, source, claim, answer) == "stored before"
        assert receipts(db, "metar") == 1
        assert one(c, "SELECT answers FROM queue.quota WHERE provider = 'metar'") == 1


@pytest.mark.parametrize("table", ["queue.outbox", "queue.quota", "queue.resource"])
def test_everything_of_an_answer_or_nothing(db: Database, table: str) -> None:
    """Also when the very last statement of the transaction fails."""
    (source,) = only("metar")
    now = datetime.now(UTC)
    with connect(db.owner) as owner:
        owner.execute(
            "CREATE FUNCTION no() RETURNS trigger LANGUAGE plpgsql AS"
            " $$ BEGIN RAISE disk_full; END $$"
        )
    with connect(db.app) as c:
        prepare(c, "metar", [source])
        claim = pacing.claim(c, "metar", uuid4(), [source.url])
        assert claim is not None
        with connect(db.owner) as owner:
            owner.execute(
                f"CREATE TRIGGER no BEFORE INSERT OR UPDATE ON {table}"
                " FOR EACH ROW EXECUTE FUNCTION no()"
            )
        with pytest.raises(psycopg.errors.DiskFull):
            store(c, source, claim, Answer(Attempt(source.url, now, now, 200, METAR), 200))
        assert one(c, "SELECT count(*) FROM ledger.receipt") == 0
        assert one(c, "SELECT count(*) FROM ledger.raw_body") == 0
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0


# --- faults of one question ---------------------------------------------------


def test_a_fault_of_this_program_keeps_the_body_and_the_others_go_on(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tenerife.providers.aemet import V1

    real = type(V1).split

    def broken(self: Any, work: Any, body: bytes) -> Any:
        if work["station"] == "C430E":
            raise RecursionError
        return real(self, work, body)

    monkeypatch.setattr(type(V1), "split", broken)

    async def go() -> None:
        async with Running(db, "aemet", aemet):
            await until(lambda: receipts(db, "aemet") == 17)

    asyncio.run(go())
    assert count(db, "SELECT count(*) FROM queue.outbox") == 17  # for a repaired program
    assert count(db, "SELECT count(*) FROM queue.resource WHERE last_error LIKE 'internal%'") == 1
    assert count(db, "SELECT count(*) FROM ledger.receipt WHERE body_sha256 IS NULL") == 0
    assert count(db, "SELECT circuit FROM queue.quota WHERE provider = 'aemet'") == "closed"


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (httpx.ConnectError("getaddrinfo failed"), "ConnectError"),
        (httpx.ReadError("reset"), "ReadError"),
        (httpx.RemoteProtocolError("cut short"), "RemoteProtocolError"),
        (httpx.ConnectTimeout(""), "timeout"),
        (httpx.PoolTimeout(""), "timeout"),
    ],
)
def test_no_answer_is_recorded_as_what_it_was(
    db: Database, error: httpx.HTTPError, category: str
) -> None:
    async def fails(_: httpx.Request) -> httpx.Response:
        raise error

    async def go() -> None:
        async with Running(db, "metar", fails):
            await until(lambda: receipts(db, "metar") == 1)

    asyncio.run(go())
    assert count(db, "SELECT failure FROM ledger.receipt") == category
    assert count(db, "SELECT last_error FROM queue.quota WHERE provider = 'metar'") == category


# --- stopping -----------------------------------------------------------------


def test_stop_finishes_what_is_in_progress_and_gives_the_rest_back(db: Database) -> None:
    begun = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        begun.set()
        await asyncio.sleep(0.5)
        return await aemet(request)

    async def go() -> int:
        async with Running(db, "aemet", slow, policy=Policy(2, timedelta(0))) as running:
            await begun.wait()
            running.stop.set()
            await asyncio.wait_for(running.task, 10)
            return len(asyncio.all_tasks())

    assert asyncio.run(go()) == 1
    assert 1 <= receipts(db, "aemet") <= 2
    assert count(db, "SELECT count(*) FROM queue.outbox") == receipts(db, "aemet")
    assert leases(db) == 0


def test_cancelling_at_any_moment_leaves_no_half_and_no_connection(db: Database) -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return await aemet(request)

    async def go() -> None:
        for n in range(12):
            async with Running(db, "aemet", slow) as running:
                await asyncio.sleep(0.05 + n * 0.03)
                running.task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await running.task
                stats = running.database.pool.get_stats()
                assert stats["pool_available"] == stats["pool_size"]  # none is still lent out
            assert await asyncio.to_thread(leases, db) == 0
            with connect(db.app) as c:
                later(c, timedelta(hours=1))

    asyncio.run(go())
    # What was stored has its follow-up work, and nothing else has.
    assert count(
        db,
        "SELECT count(*) = 0 FROM ledger.receipt r FULL JOIN queue.outbox o USING (receipt_id)"
        " WHERE r.receipt_id IS NULL OR o.receipt_id IS NULL",
    )
    time.sleep(0.5)
    assert (
        count(
            db,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
            " AND pid <> pg_backend_pid() AND backend_type = 'client backend'",
        )
        == 0
    )


# --- pauses and the circuit ---------------------------------------------------


def fault(c: psycopg.Connection, provider: str = "metar") -> None:
    pacing.note(c, provider, Verdict("timeout", fault=True))


def quota(c: psycopg.Connection, provider: str = "metar") -> Any:
    return one(c, f"SELECT circuit, trips, failures FROM queue.quota WHERE provider = '{provider}'")


def test_the_circuit_opens_tries_once_and_closes(db: Database) -> None:
    with connect(db.app) as c:
        prepare(c, "metar", only("metar"))
        prepare(c, "aemet", only("aemet"))
        known = [s.url for s in only("aemet")]
        for _ in range(4):
            fault(c, "aemet")
        assert quota(c, "aemet") == ("closed", 0, 4)
        fault(c, "aemet")
        assert quota(c, "aemet") == ("open", 1, 5)
        fault(c, "aemet")  # late news of the same trouble counts no second opening
        assert quota(c, "aemet") == ("open", 1, 6)
        assert pacing.claim(c, "aemet", uuid4(), known) is None
        assert pacing.take_slot(c, "aemet", uuid4(), timedelta(0)).blocked
        # The other one notices nothing.
        assert quota(c) == ("closed", 0, 0)
        assert pacing.take_slot(c, "metar", uuid4(), timedelta(0)).granted

        later(c, timedelta(minutes=2))
        first, second = uuid4(), uuid4()
        assert pacing.claim(c, "aemet", first, known) is not None
        assert pacing.claim(c, "aemet", second, known) is not None
        assert pacing.take_slot(c, "aemet", first, timedelta(0)).granted
        assert pacing.take_slot(c, "aemet", second, timedelta(0)).blocked  # one tries it out
        assert pacing.take_slot(c, "aemet", first, timedelta(0)).granted  # its second step
        assert pacing.claim(c, "aemet", second, known) is None
        fault(c, "aemet")
        assert quota(c, "aemet") == ("open", 2, 7)
        assert 1.9 < pacing.take_slot(c, "aemet", first, timedelta(0)).wait.total_seconds() / 60

        later(c, timedelta(minutes=5))
        assert pacing.take_slot(c, "aemet", first, timedelta(0)).granted
        pacing.note(c, "aemet", Verdict("good", good=True))
        assert quota(c, "aemet") == ("closed", 0, 0)
        assert pacing.take_slot(c, "aemet", second, timedelta(0)).granted


def test_an_older_answer_does_not_lift_a_pause(db: Database) -> None:
    with connect(db.app) as c:
        prepare(c, "metar", only("metar"))
        pacing.note(c, "metar", Verdict("busy", fault=True, pause=timedelta(minutes=30)))
        pacing.note(c, "metar", Verdict("good", good=True))
        assert quota(c) == ("open", 1, 1)
        assert 29 < wait(c, "metar") <= 30


def test_a_worker_that_lost_its_lease_changes_nothing_of_the_address(db: Database) -> None:
    (source,) = only("metar")
    every = timedelta(minutes=10)
    with connect(db.app) as c:
        prepare(c, "metar", [source])
        old = pacing.claim(c, "metar", uuid4(), [source.url])
        assert old is not None
        assert pacing.claim(c, "metar", uuid4(), [source.url]) is None
        c.execute("UPDATE queue.resource SET lease_until = clock_timestamp()")
        new = pacing.claim(c, "metar", uuid4(), [source.url])
        assert new is not None and new.generation == old.generation + 1
        pacing.settle(c, new, Verdict("good", good=True), every)
        due = one(c, "SELECT next_due_at FROM queue.resource")
        assert pacing.settle(c, old, Verdict("schema"), every) == due
        pacing.release(c, old)
        assert one(c, "SELECT next_due_at, failures FROM queue.resource") == (due, 0)


NOW = datetime(2026, 1, 15, 12, tzinfo=UTC)
IN_AN_HOUR = format_datetime(NOW + timedelta(hours=1), usegmt=True)


@pytest.mark.parametrize(
    ("status", "failure", "asked", "want"),
    [
        (429, None, "1800", Verdict("busy", fault=True, pause=timedelta(minutes=30))),
        (429, None, IN_AN_HOUR, Verdict("busy", fault=True, pause=timedelta(hours=1))),
        (429, None, "soon", Verdict("busy", fault=True, pause=timedelta(minutes=1))),
        (429, None, "-5", Verdict("busy", fault=True, pause=timedelta(minutes=1))),
        (429, None, "0", Verdict("busy", fault=True, pause=timedelta(minutes=1))),
        (429, None, "9" * 30, Verdict("busy", fault=True, pause=timedelta(days=1))),
        (401, "link_http_401", None, Verdict("refused", fault=True, pause=timedelta(hours=1))),
        (403, None, None, Verdict("refused", fault=True, pause=timedelta(hours=1))),
        (500, None, "60", Verdict("http_500", fault=True)),
        (502, None, None, Verdict("http_502", fault=True)),
        (503, None, None, Verdict("http_503", fault=True)),
        (503, None, "600", Verdict("http_503", fault=True, pause=timedelta(minutes=10))),
        (504, None, None, Verdict("http_504", fault=True)),
        (404, None, None, Verdict("http_404")),
        (None, "deadline", None, Verdict("deadline", fault=True)),
        (200, "unusable: not JSON", None, Verdict("unusable: not JSON")),
        (200, None, None, Verdict("good", good=True)),
    ],
)
def test_what_an_answer_means_for_the_provider(
    status: int | None, failure: str | None, asked: str | None, want: Verdict
) -> None:
    assert judge(status, failure, asked, NOW) == want


def test_many_processes_never_hold_the_same_address(db: Database) -> None:
    taken: list[tuple[str, int]] = []

    def claims() -> None:
        with connect(db.app) as c:
            known = [s.url for s in only("aemet")]
            while (claim := pacing.claim(c, "aemet", uuid4(), known)) is not None:
                taken.append((claim.resource_key, claim.generation))

    with connect(db.app) as c:
        prepare(c, "aemet", only("aemet"))
    threads = [threading.Thread(target=claims) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # A claimer may give up early while another one has the row, but none is taken twice.
    assert len(taken) == len(set(taken)) == len({key for key, _ in taken}) <= 17
    assert len(taken) >= 11


# --- the program --------------------------------------------------------------


def test_one_process_for_each_provider_and_a_clean_end(
    db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real = httpx.AsyncClient
    monkeypatch.setattr(
        "tenerife.ingestion.sources.httpx.AsyncClient",
        lambda limits: real(transport=httpx.MockTransport(metar), limits=limits),
    )

    async def go() -> None:
        stop = asyncio.Event()
        program = asyncio.create_task(sources.collect(db.app, "metar", None, stop))
        await until(lambda: receipts(db, "metar") == 1)
        assert await sources.collect(db.app, "metar", None, stop) == 1
        assert "another collector of metar" in capsys.readouterr().out
        stop.set()
        assert await asyncio.wait_for(program, 10) == 0

    asyncio.run(go())
    assert count(db, "SELECT count(*) FROM queue.heartbeat WHERE program = 'collector/metar'") == 1


def test_an_older_database_is_named_and_not_touched(
    db: Database, capsys: pytest.CaptureFixture[str]
) -> None:
    with connect(db.owner) as owner:
        owner.execute("DROP TABLE queue.resource")
    assert asyncio.run(sources.collect(db.app, "metar", None, asyncio.Event())) == 1
    assert "migrate it first" in capsys.readouterr().out
