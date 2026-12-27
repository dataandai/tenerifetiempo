"""Relay and sink with a list in between, so that every order and every loss can be chosen."""

import random
from collections import Counter
from collections.abc import Mapping
from datetime import timedelta
from uuid import UUID, uuid4

from confluent_kafka import KafkaError, KafkaException
from test_collect_db import NOW, WORK
from test_contract import flink
from test_sink_db import Message

from tenerife.ingestion.http import Attempt
from tenerife.messaging import sink
from tenerife.messaging.relay import relay_next
from tenerife.storage import dedup, outbox
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.reuse import Mode
from tenerife.storage.verify import verify


def row(minute: int, value: str = "22.60", validated: str = '""', more: str = "") -> str:
    """A row of the Cabildo at 12:``minute``, as text."""
    return (
        f'{{"observation_date":"2026-01-15T12:{minute:02}:00",'
        f'"observation_value":{value},"validated_value":{validated}{more}}}'
    )


def body(*rows: str, station: str = "7", sensor: str = "668", around: str = "") -> bytes:
    return (
        f'{{{around}"readings":{{"id_weatherstation":{station},"sensors":'
        f'[{{"id_weatherstationsensor":{sensor},"values":[{",".join(rows)}]}}]}}}}'
    ).encode()


class Line:
    """One database with its own relay, sink and what is on the way between them."""

    def __init__(self, url: str, mode: Mode = Mode.OFF) -> None:
        self.c = connect(url)
        self.mode = mode
        self.under_way: list[bytes] = []
        self.sent = 0
        self.up = True
        self.turns: list[str] = []

    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        if not self.up:
            raise KafkaException(KafkaError(KafkaError._MSG_TIMED_OUT))
        self.under_way += [value for _, value in messages]
        self.sent += len(messages)

    def reachable(self) -> bool:
        return self.up

    def receive(
        self,
        content: bytes,
        minutes: float = 0,
        work: Mapping[str, str] = WORK,
        provider: str = "cabildo",
        receipt: UUID | None = None,
    ) -> UUID:
        at = NOW + timedelta(minutes=minutes)
        receipt = receipt or uuid4()
        attempt = Attempt("http://synthetic/x", at, at, 200, content, receipt_id=receipt)
        save(self.c, provider, attempt, work)
        return receipt

    def relay(self) -> None:
        while relay_next(self.c, self, self.turns, self.mode):
            pass

    def sink(self, order: random.Random | None = None, batch: int = 500) -> None:
        messages = [Message(flink(value, n), n) for n, value in enumerate(self.under_way)]
        self.under_way.clear()
        if order:
            order.shuffle(messages)
        for start in range(0, len(messages), batch):
            sink.store_each(self.c, messages[start : start + batch])  # type: ignore[arg-type]

    def through(self) -> None:
        self.relay()
        self.sink()

    def pending(self) -> int:
        now = outbox.unfinished(self.c)
        return now.waiting + now.incomplete

    def problems(self) -> list[object]:
        return list(verify(self.c, Counter()))

    def reasons(self) -> dict[str, int]:
        """Of the last decision."""
        found = self.c.execute(
            "SELECT kept FROM ledger.reuse_plan ORDER BY recorded_at DESC LIMIT 1"
        ).fetchone()
        assert found is not None
        return dict(found[0])


def allow(owner_url: str) -> None:
    with connect(owner_url) as owner:
        dedup.permit(owner, "test")
