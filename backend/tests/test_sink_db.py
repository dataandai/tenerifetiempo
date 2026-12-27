"""The sink's transaction side, with hand-made messages instead of Kafka."""

from datetime import timedelta

import pytest
from conftest import Database
from test_collect_db import GOOD, NOW, WORK, one
from test_contract import flink

from tenerife.ingestion.http import Attempt
from tenerife.messaging import sink
from tenerife.messaging.contract import RESULT_TOPIC, raw_messages
from tenerife.providers.cabildo import V1
from tenerife.storage import outbox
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
