"""One stream from a simulated source to the ledger, on a real PostgreSQL."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from conftest import Database
from psycopg import Connection, errors
from simulator import Answer, Simulator, reply, simulator
from test_cabildo import TEMP, WIND, catalogue

from tenerife.ingestion import deliver
from tenerife.ingestion.collect import CollectError, collect
from tenerife.ingestion.http import Attempt, Limits
from tenerife.providers import cabildo
from tenerife.storage.ledger import Recorded, connect, latest
from tenerife.storage.receipts import save

pytestmark = pytest.mark.db

NOW = datetime(2026, 1, 15, 12, 21, tzinfo=UTC)
FAST = Limits(timeout_seconds=0.5, deadline_seconds=1.0)


def readings(*rows: tuple[str, str], sensor: str = "668", station: str = "7") -> bytes:
    values = ",".join(
        f'{{"observation_date":"{at}","observation_value":{text},"validated_value":""}}'
        for at, text in rows
    )
    return (
        f'{{"readings":{{"id_weatherstation":{station},"sensors":'
        f'[{{"id_weatherstationsensor":{sensor},"values":[{values}]}}]}}}}'
    ).encode()


GOOD = readings(("2026-01-15T12:10:00", "22.1"), ("2026-01-15T12:20:00", "22.80"))


def path(station: str = "7") -> str:
    return f"/readings/station/{station}/sensor/668/from/2026-01-14/to/2026-01-16/1"


def run(c: Connection, source: Simulator, station: str = "7") -> None:
    async def go() -> None:
        async with httpx.AsyncClient() as client:
            await collect(c, client, station, "TEMP", base_url=source.url, now=NOW, limits=FAST)

    source.answers.setdefault(
        f"/stations/{station}/sensors", reply(200, catalogue(WIND, TEMP, station=station))
    )
    asyncio.run(go())


def one(c: Connection, query: str) -> Any:
    found = c.execute(query).fetchone()
    assert found is not None
    return found[0] if len(found) == 1 else found


def test_a_reading_travels_from_the_response_to_the_ledger(db: Database) -> None:
    with simulator() as source, connect(db.app) as c:
        source.answers[path()] = reply(200, GOOD)
        run(c, source)
        assert source.requests == ["/stations/7/sensors", path()]
        # Before any parsing the exact bytes are already safe.
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 0
        assert (
            one(
                c,
                "SELECT body FROM ledger.raw_body JOIN ledger.receipt ON sha256 = body_sha256"
                " JOIN queue.outbox USING (receipt_id)",
            )
            == GOOD
        )

        result = deliver.deliver_next(c)
        assert isinstance(result, Recorded)
        assert (result.new_rows, result.decisions) == (2, 2)
        newest = latest(c, result.stream_id)
        assert newest is not None and newest[1].value is not None
        assert (newest[0], newest[1].value.text, newest[1].value.unit) == (
            datetime(2026, 1, 15, 12, 20, tzinfo=UTC),
            "22.80",
            "ºC",
        )
        assert deliver.deliver_next(c) is None


def test_same_body_twice_is_two_receipts_and_no_new_decision(db: Database) -> None:
    with simulator() as source, connect(db.app) as c:
        source.answers[path()] = reply(200, GOOD)
        run(c, source)
        run(c, source)
        first, second = deliver.deliver_next(c), deliver.deliver_next(c)
        assert isinstance(first, Recorded) and isinstance(second, Recorded)
        assert (second.new_rows, second.decisions) == (2, 0)
        assert one(c, "SELECT count(*) FROM ledger.receipt") == 4
        assert one(c, "SELECT count(*) FROM ledger.raw_body") == 2
        assert one(c, "SELECT count(*) FROM ledger.assertion") == 2


@pytest.mark.parametrize(
    ("answer", "status", "failure"),
    [
        (reply(404, b'{"error":[]}'), 404, None),
        (reply(429, b"slow down"), 429, None),
        (reply(503, b""), 503, None),
        (reply(200, GOOD[:-9], declared=len(GOOD)), None, "RemoteProtocolError"),
    ],
    ids=["404", "429", "503", "cut"],
)
def test_a_failed_attempt_is_recorded_and_queues_nothing(
    db: Database, answer: Answer, status: int | None, failure: str | None
) -> None:
    with simulator() as source, connect(db.app) as c:
        source.answers[path()] = answer
        with pytest.raises(CollectError):
            run(c, source)
        assert one(
            c, "SELECT http_status, failure FROM ledger.receipt ORDER BY recorded_at DESC LIMIT 1"
        ) == (status, failure)
        assert deliver.deliver_next(c) is None
        assert one(c, "SELECT count(*) FROM ledger.stream") == 0


@pytest.mark.parametrize(
    "body", [b"<html>ok</html>", readings(sensor="999"), b"\xff\x00"], ids=["html", "other", "bin"]
)
def test_a_wrong_200_is_unusable_and_does_not_block_the_next(db: Database, body: bytes) -> None:
    with simulator() as source, connect(db.app) as c:
        source.answers[path()] = reply(200, body)
        run(c, source)
        source.answers[path()] = reply(200, GOOD)
        run(c, source)
        assert deliver.deliver_next(c) == "unusable"
        assert one(c, "SELECT count(*) FROM ledger.stream") == 0
        assert isinstance(deliver.deliver_next(c), Recorded)
        assert one(c, "SELECT count(*) FROM queue.outbox WHERE detail IS NOT NULL") == 1


def test_a_station_without_proven_time_shows_no_number(db: Database) -> None:
    with simulator() as source, connect(db.app) as c:
        source.answers[path("64")] = reply(
            200, readings(("2026-01-15T12:20:00", "22.80"), station="64")
        )
        run(c, source, "64")
        result = deliver.deliver_next(c)
        assert isinstance(result, Recorded)
        assert (result.new_rows, result.decisions, latest(c, result.stream_id)) == (1, 0, None)
        assert "time_basis_unknown" in one(c, "SELECT content FROM ledger.source_row")


def attempt(body: bytes = GOOD) -> Attempt:
    return Attempt("http://synthetic/x", NOW, NOW, 200, body)


WORK = {"station": "7", "sensor": "668", "alias": "TEMP", "unit": "ºC"}


def test_receipt_body_and_work_are_stored_together_or_not_at_all(db: Database) -> None:
    tables = ("ledger.raw_body", "ledger.receipt", "queue.outbox")
    with connect(db.app) as c, connect(db.app) as other:
        with c.transaction() as outer:
            save(c, "cabildo", attempt(), WORK)
            assert [one(other, f"SELECT count(*) FROM {t}") for t in tables] == [0, 0, 0]
            raise psycopg.Rollback(outer)
        assert [one(c, f"SELECT count(*) FROM {t}") for t in tables] == [0, 0, 0]
        save(c, "cabildo", attempt(), WORK)
        c.commit()
        assert [one(other, f"SELECT count(*) FROM {t}") for t in tables] == [1, 1, 1]


def test_a_crash_after_the_ledger_write_leaves_the_work_waiting(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> None:
        raise RuntimeError("stopped here")

    with connect(db.app) as c:
        save(c, "cabildo", attempt(), WORK)
        with monkeypatch.context() as patch:
            patch.setattr(deliver, "_finish", crash)
            with pytest.raises(RuntimeError):
                deliver.deliver_next(c)
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 0
        result = deliver.deliver_next(c)
        assert isinstance(result, Recorded) and result.decisions == 2


def test_two_deliverers_never_take_the_same_work(db: Database) -> None:
    with connect(db.app) as one_c, connect(db.app) as two:
        save(one_c, "cabildo", attempt(), WORK)
        one_c.commit()
        with one_c.transaction():
            assert isinstance(deliver.deliver_next(one_c), Recorded)
            assert deliver.deliver_next(two) is None
        two.commit()
        assert deliver.deliver_next(two) is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ledger.receipt SET http_status = 200",
        "DELETE FROM ledger.raw_body",
        "UPDATE queue.outbox SET payload = '{}'",
        "DELETE FROM queue.outbox",
    ],
)
def test_app_role_cannot_rewrite_receipts_or_work(db: Database, statement: str) -> None:
    with connect(db.app) as c, pytest.raises(errors.InsufficientPrivilege):
        c.execute(statement)


def test_a_body_must_match_its_digest(db: Database) -> None:
    with connect(db.app) as c, pytest.raises(errors.CheckViolation):
        c.execute("INSERT INTO ledger.raw_body VALUES (%s, %s)", [uuid4().bytes * 2, b"x"])


def test_provider_name_is_stored(db: Database) -> None:
    with connect(db.app) as c:
        save(c, cabildo.PROVIDER, attempt(), None)
        assert one(c, "SELECT provider FROM ledger.receipt") == "cabildo"
        assert deliver.deliver_next(c) is None
