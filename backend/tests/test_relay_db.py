"""M4.5: one response that cannot be sent must not hold up the others."""

import json
from datetime import timedelta
from uuid import UUID

import pytest
from confluent_kafka import KafkaError, KafkaException
from conftest import Database
from psycopg import Connection
from test_collect_db import NOW, WORK, one
from test_integrity_db import day, status, store
from test_providers import report

from tenerife.ingestion.http import Attempt
from tenerife.messaging import contract, relay
from tenerife.messaging.relay import relay_next
from tenerife.storage import outbox
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save

pytestmark = pytest.mark.db


class Broker:
    """Refuses some stations for good, or everything while it is down."""

    def __init__(self, refused: str = "", code: int = KafkaError.MSG_SIZE_TOO_LARGE) -> None:
        self.refused, self.code = refused, code
        self.up = True
        self.acknowledged: list[bytes] = []
        self.tries: list[str] = []

    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        station = messages[0][0].decode().split("/")[1]
        self.tries.append(station)
        if not self.up:
            raise KafkaException(KafkaError(KafkaError._MSG_TIMED_OUT))
        if station == self.refused:
            # Half of it got through before the refusal.
            self.acknowledged += [value for _, value in messages[: len(messages) // 2]]
            raise KafkaException(KafkaError(self.code))
        self.acknowledged += [value for _, value in messages]

    def reachable(self) -> bool:
        return self.up


def receive(c: Connection, station: str, value: str = "1.5", minutes: int = 0) -> UUID:
    body = day(4, value).replace(
        b'"id_weatherstation":7', f'"id_weatherstation":{station}'.encode()
    )
    at = NOW + timedelta(minutes=minutes)
    attempt = Attempt("http://synthetic/x", at, at, 200, body)
    save(c, "cabildo", attempt, WORK | {"station": station})
    return attempt.receipt_id


def rounds(c: Connection, broker: Broker, count: int) -> None:
    for _ in range(count):
        try:
            relay_next(c, broker)
        except KafkaException:
            pass


def due_now(c: Connection) -> None:
    """Let the waiting time of every refused response pass."""
    c.execute("UPDATE queue.outbox SET next_try_at = now() WHERE next_try_at < 'infinity'")


def is_sent(c: Connection, receipt: UUID) -> bool:
    return bool(
        one(c, f"SELECT sent_at IS NOT NULL FROM queue.outbox WHERE receipt_id = '{receipt}'")
    )


@pytest.mark.parametrize("code", [KafkaError.MSG_SIZE_TOO_LARGE, KafkaError._MSG_TIMED_OUT])
def test_the_others_go_on(db: Database, code: int) -> None:
    broker = Broker("1", code)
    with connect(db.app) as c:
        a, b, d = receive(c, "1"), receive(c, "2"), receive(c, "5")
        rounds(c, broker, 5)
        assert [is_sent(c, r) for r in (a, b, d)] == [False, True, True]
        assert broker.tries == ["1", "2", "5"]


def test_attempts_are_bounded_survive_a_restart_and_a_person_can_release_it(db: Database) -> None:
    broker = Broker("1")
    with connect(db.app) as c:
        a = receive(c, "1")
    for _ in range(relay.ATTEMPTS + 3):
        with connect(db.app) as c:  # a new process every time
            rounds(c, broker, 2)
            due_now(c)
    assert len(broker.tries) == relay.ATTEMPTS
    with connect(db.app) as c:
        state = outbox.unfinished(c)
        assert (state.parked, state.waiting) == (1, 1)
        attempts, error = (
            c.execute("SELECT attempts, last_error FROM queue.outbox").fetchone() or ()
        )
        assert attempts == relay.ATTEMPTS and "MSG_SIZE_TOO_LARGE" in error
        # The first half is in the topic already. The same ids come again, all of them.
        store(c, broker.acknowledged[:2])
        assert status(c, a) is None
        broker.refused, broker.acknowledged = "", []
        assert outbox.release(c) == 1
        rounds(c, broker, 1)
        store(c, broker.acknowledged)
        assert status(c, a) == "delivered"
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 4


def test_an_outage_blames_no_response(db: Database) -> None:
    broker = Broker()
    broker.up = False
    with connect(db.app) as c:
        receipts = [receive(c, s) for s in ("1", "2", "5")]
        rounds(c, broker, relay.ATTEMPTS * 4)
        assert one(c, "SELECT sum(attempts) FROM queue.outbox") == 0
        broker.up = True
        rounds(c, broker, 3)
        assert all(is_sent(c, r) for r in receipts)


def test_an_unclear_refusal_is_repeated_for_ever_but_rarely(db: Database) -> None:
    broker = Broker("1", KafkaError._MSG_TIMED_OUT)
    with connect(db.app) as c:
        receive(c, "1")
        for _ in range(relay.ATTEMPTS + 3):
            rounds(c, broker, 3)
            due_now(c)
        assert len(broker.tries) == relay.ATTEMPTS + 3
        assert outbox.unfinished(c).parked == 0


def test_a_response_that_cannot_be_turned_into_messages_does_not_stop_the_relay(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker, original = Broker(), contract.raw_messages

    def fails(adapter, work, *rest):  # type: ignore[no-untyped-def]
        if work["station"] == "1":
            raise UnicodeEncodeError("utf-8", "x", 0, 1, "a programming error")
        return original(adapter, work, *rest)

    monkeypatch.setattr(relay, "raw_messages", fails)
    with connect(db.app) as c:
        a, b = receive(c, "1"), receive(c, "2")
        rounds(c, broker, 3)
        assert [is_sent(c, r) for r in (a, b)] == [False, True]


def test_a_late_delivery_in_the_same_stream_keeps_the_final_state(db: Database) -> None:
    """B overtakes A, which belongs to the same stream and was collected earlier."""
    results = []
    for overtaken in (False, True):
        with connect(db.app) as c:
            c.execute("SELECT 1")
            station = "1" if overtaken else "2"
            a, b = receive(c, station, "1.5"), receive(c, station, "2.5", 1)
            broker = Broker()
            rounds(c, broker, 2)
            first, second = broker.acknowledged[:4], broker.acknowledged[4:]
            store(c, second + first if overtaken else first + second)
            assert status(c, a) == status(c, b) == "delivered"
            results.append(
                c.execute(
                    "SELECT o.observed_at, o.state, o.value_text FROM projection.observation o"
                    " JOIN ledger.stream s USING (stream_id) WHERE s.station = %s ORDER BY 1",
                    [station],
                ).fetchall()
            )
    assert results[0] == results[1] != []


def test_a_flood_from_one_provider_does_not_hold_the_others_up(db: Database) -> None:
    broker, turns = Broker(), list[str]()
    with connect(db.app) as c:
        flood = [receive(c, "7", minutes=n) for n in range(100)]
        at = NOW + timedelta(hours=9)
        late = Attempt("http://synthetic/m", at, at, 200, json.dumps([report({})]).encode())
        save(c, "metar", late, {"adapter": "2"})
        for _ in range(3):
            relay_next(c, broker, turns)
        assert is_sent(c, late.receipt_id)  # the newest of 101, sent as the second one
        assert is_sent(c, flood[0]) and is_sent(c, flood[1])
        while relay_next(c, broker, turns):
            pass
        assert one(c, "SELECT count(*) FROM queue.outbox WHERE sent_at IS NULL") == 0
