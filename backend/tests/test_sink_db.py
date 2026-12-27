"""The sink's transaction side, with hand-made messages instead of Kafka."""

from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import ADMIN_URL, Database
from psycopg import Connection
from test_collect_db import GOOD, NOW, WORK, one
from test_contract import flink

from tenerife.ingestion.http import Attempt
from tenerife.messaging import contract, sink
from tenerife.messaging.contract import RESULT_TOPIC, raw_messages
from tenerife.messaging.run import with_database
from tenerife.providers.cabildo import V1
from tenerife.storage import ledger, outbox
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save

pytestmark = pytest.mark.db


class Message:
    def __init__(self, value: bytes, offset: int) -> None:
        self._value, self._offset = value, offset

    def value(self) -> bytes:
        return self._value

    def topic(self) -> str:
        return RESULT_TOPIC

    def partition(self) -> int:
        return 0

    def offset(self) -> int:
        return self._offset

    def error(self) -> None:
        return None


def test_a_response_is_delivered_only_with_its_last_row(db: Database) -> None:
    attempt = Attempt("http://synthetic/x", NOW, NOW, 200, GOOD)
    messages = [
        Message(flink(value, n), n)
        for n, (_, value) in enumerate(raw_messages(V1, WORK, GOOD, attempt.receipt_id, NOW))
    ]
    with connect(db.app) as c:
        save(c, "cabildo", attempt, WORK)
        outbox.mark_sent(c, attempt.receipt_id)
        first, last = messages
        for _ in range(2):  # the same row twice is still one row
            sink.store(c, [first])  # type: ignore[list-item]
            assert outbox.unfinished(c)[:2] == (0, 1)
        # Nothing arrives any more: it is sent again, not forgotten.
        assert outbox.resend(c, timedelta(0)) == 1
        assert outbox.next_unsent(c) is not None
        sink.store(c, [first, last])  # type: ignore[list-item]
        assert outbox.unfinished(c)[:2] == (0, 0)
        assert one(c, "SELECT result FROM queue.outbox") == "delivered"
        assert one(c, "SELECT count(*) FROM ledger.decision") == 2
        assert outbox.resend(c, timedelta(0)) == 0


def prepared(c: Connection) -> list[Message]:
    attempt = Attempt("http://synthetic/x", NOW, NOW, 200, GOOD)
    save(c, "cabildo", attempt, WORK)
    outbox.mark_sent(c, attempt.receipt_id)
    return [
        Message(flink(value, n), n)
        for n, (_, value) in enumerate(raw_messages(V1, WORK, GOOD, attempt.receipt_id, NOW))
    ]


def test_a_message_that_breaks_the_program_is_put_aside_alone(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = contract.read_result
    with connect(db.app) as c:
        good, bad = prepared(c)

        def fragile(value: bytes, partition: int, offset: int) -> object:
            if offset == 1:
                raise ZeroDivisionError
            return real(value, partition, offset)

        monkeypatch.setattr(sink, "read_result", fragile)
        sink.store_each(c, [good, bad])  # type: ignore[list-item]
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 1
        assert one(c, "SELECT reason FROM ledger.rejected_message") == "internal: ZeroDivisionError"
        assert outbox.unfinished(c)[:2] == (0, 1)  # visible, not delivered
        monkeypatch.undo()
        sink.store_each(c, [good, bad])  # type: ignore[list-item]
        assert one(c, "SELECT result FROM queue.outbox") == "delivered"


@pytest.mark.parametrize("trouble", [psycopg.OperationalError, psycopg.errors.UndefinedTable])
def test_trouble_of_the_database_blames_no_message(
    db: Database, monkeypatch: pytest.MonkeyPatch, trouble: type[Exception]
) -> None:
    def broken(*_: object) -> None:
        raise trouble

    monkeypatch.setattr(sink, "store", broken)
    with connect(db.app) as c:
        with pytest.raises(trouble):
            sink.store_each(c, [Message(b"x", 0), Message(b"y", 1)])  # type: ignore[list-item]
        assert one(c, "SELECT count(*) FROM ledger.rejected_message") == 0


class Topic:
    """One partition: gives everything after the last acknowledged offset to a new consumer."""

    def __init__(self, messages: list[Message]) -> None:
        self.messages, self.acknowledged, self.opened = messages, 0, 0

    def __call__(self) -> "Topic.Consumer":
        self.opened += 1
        return Topic.Consumer(self)

    class Consumer:
        def __init__(self, topic: "Topic") -> None:
            self.topic, self.at = topic, topic.acknowledged

        def consume(self, *_: object) -> list[Message]:
            found = self.topic.messages[self.at : self.at + 1]
            self.at += len(found)
            return found

        def commit(self, **_: object) -> None:
            self.topic.acknowledged = self.at

        def close(self) -> None:
            pass


def test_the_sink_goes_on_after_the_database_was_away(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The connection breaks in the middle of a batch, twice. Nothing is acknowledged early."""
    stopping: list[bool] = []
    broken = 0
    real = ledger.record
    with connect(db.app) as c:
        topic = Topic(prepared(c))

        def cut(connection: Connection, *args: object) -> object:
            nonlocal broken
            if broken < 2:
                broken += 1
                assert topic.acknowledged == 0
                with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
                    pid = connection.info.backend_pid
                    admin.execute("SELECT pg_terminate_backend(%s)", [pid])
            found = real(connection, *args)  # type: ignore[arg-type]
            return found

        monkeypatch.setattr(sink, "record", cut)

        def work(connection: Connection) -> None:
            real_settle = outbox.settle

            def settle(inner: Connection, receipt_id: UUID) -> bool:
                if done := real_settle(inner, receipt_id):
                    stopping.append(True)
                return done

            with monkeypatch.context() as patch:
                patch.setattr(outbox, "settle", settle)
                sink.run(connection, topic, stopping)  # type: ignore[arg-type]

        with_database(lambda: connect(db.app), work, stopping)
        assert (broken, topic.opened, topic.acknowledged) == (2, 3, 2)
        assert one(c, "SELECT result FROM queue.outbox") == "delivered"
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 2
