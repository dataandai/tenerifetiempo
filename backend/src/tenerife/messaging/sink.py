"""Store the results of Flink: results.v1 -> ledger (TX2).

    python -m tenerife.messaging.sink

Goes on by itself after Kafka or the database was away. A message that this program cannot
handle is put aside (ledger.rejected_message), and its neighbours are stored.

Needs TENERIFE_DATABASE_URL (app role) and TENERIFE_KAFKA (host:port).
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import UUID

import psycopg
from confluent_kafka import Consumer, KafkaException, Message
from psycopg import Connection

from tenerife.domain.model import QuarantinedRow, Row, collect
from tenerife.ingestion.metrics import Metrics
from tenerife.messaging import contract
from tenerife.messaging.contract import RESULT_TOPIC, BadMessage, Result, read_result
from tenerife.messaging.run import until_stopped, with_database
from tenerife.providers.base import ResponseError, UnknownAdapter
from tenerife.providers.registry import adapter_for
from tenerife.storage import outbox, pacing
from tenerife.storage.heartbeat import beat
from tenerife.storage.ledger import StreamKey, connect, record

log = logging.getLogger("tenerife.sink")

GROUP = "tenerife-sink"
BATCH = 500
RECONNECT_SECONDS = 5.0
BEAT_SECONDS = 15.0


def consumer(servers: str, group: str = GROUP, topic: str = RESULT_TOPIC) -> Consumer:
    found = Consumer(
        {
            "bootstrap.servers": servers,
            "group.id": group,
            "enable.auto.commit": False,
            "reconnect.backoff.ms": 1000,
            # Rows lost to retention stay visible as incomplete responses (relay status).
            "auto.offset.reset": "earliest",
        }
    )
    found.subscribe([topic])
    return found


def store(connection: Connection, messages: Sequence[Message]) -> None:
    """Everything of this batch is durable when it returns. Repeating changes nothing."""
    claims: dict[UUID, list[tuple[Message, Result]]] = {}
    for message in messages:
        partition, offset = message.partition(), message.offset()
        assert partition is not None and offset is not None
        try:
            result = read_result(message.value(), partition, offset)
        except BadMessage as error:
            _reject(connection, message, str(error))
        else:
            claims.setdefault(result.receipt_id, []).append((message, result))
    streams: dict[StreamKey, list[tuple[Row, str]]] = {}
    touched: set[UUID] = set()
    # One response at a time, split once per batch and not once per row.
    for receipt_id, claimed in claims.items():
        job = outbox.stored(connection, receipt_id)
        if job is None:
            # Without the original response the number could never be traced back.
            for message, _ in claimed:
                _reject(connection, message, f"unknown receipt {receipt_id}")
            continue
        try:
            adapter = adapter_for(job.provider, job.work)
        except UnknownAdapter as error:
            for message, _ in claimed:
                _reject(connection, message, str(error))
            continue
        try:
            source = contract.expected(adapter, job.work, job.body, receipt_id, job.received_at)
        except ResponseError:
            source = []  # no row can be right
        for message, result in claimed:
            try:
                row = contract.confirm(adapter, result, source)
            except BadMessage as error:
                _reject(connection, message, str(error))
                continue
            key = contract.stream_of(adapter, source[result.position])
            streams.setdefault(key, []).append((row, result.route))
            touched.add(receipt_id)
    for key, found in streams.items():
        recorded = record(
            connection,
            key,
            collect(row for row, _ in found),
            {row.event_id: route for row, route in found},
        )
        bad = sum(isinstance(row, QuarantinedRow) for row, _ in found)
        level = logging.ERROR if recorded.anomalies else logging.INFO
        log.log(
            level, "station=%s %s %s quarantined=%s", key.station, key.measurement, recorded, bad
        )
    for receipt_id in touched:
        if outbox.settle(connection, receipt_id):
            log.info("receipt %s complete", receipt_id)


def store_each(connection: Connection, messages: Sequence[Message]) -> None:
    """As ``store``, but a message that breaks this program is put aside alone.

    Trouble of the database itself is not the fault of a message and is raised.
    """
    try:
        store(connection, messages)
    except (psycopg.DataError, psycopg.IntegrityError) as error:
        _divide(connection, messages, error)
    except (psycopg.Error, KafkaException):
        raise
    except Exception as error:
        _divide(connection, messages, error)


def _divide(connection: Connection, messages: Sequence[Message], error: Exception) -> None:
    if len(messages) == 1:
        # Its response stays incomplete and visible. A repaired program gets it with resend.
        _reject(connection, messages[0], f"internal: {type(error).__name__}")
        return
    half = len(messages) // 2
    store_each(connection, messages[:half])
    store_each(connection, messages[half:])


def _reject(connection: Connection, message: Message, reason: str) -> None:
    log.error("results %s/%s rejected: %s", message.partition(), message.offset(), reason)
    connection.execute(
        "INSERT INTO ledger.rejected_message VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        [
            message.topic(),
            message.partition(),
            message.offset(),
            ascii(reason)[1:-1],
            message.value() or b"",
        ],
    )


def step(
    connection: Connection,
    source: Consumer,
    wait_seconds: float = 1.0,
    metrics: Metrics | None = None,
) -> int:
    """Store one batch, then acknowledge it. Never the other way round.

    After a KafkaException the good messages are safe, but ``source`` is not to
    be used again.
    """
    received = source.consume(BATCH, wait_seconds)
    messages = [message for message in received if message.error() is None]
    if messages:
        began = time.monotonic()
        store_each(connection, messages)
        source.commit(asynchronous=False)
        if metrics:
            metrics.seen("batch_duration", time.monotonic() - began)
            metrics.add("messages_stored", len(messages))
    for message in received:
        if (error := message.error()) is not None:
            raise KafkaException(error)
    return len(messages)


def run(
    connection: Connection, connect_kafka: Callable[[], Consumer], stopping: list[bool]
) -> None:
    """A database error ends it: the batch is not acknowledged, and a new consumer gets it."""
    started_at, beaten, metrics = datetime.now(UTC), 0.0, Metrics()
    source = connect_kafka()
    try:
        while not stopping:
            if time.monotonic() - beaten > BEAT_SECONDS:
                beat(connection, "sink", started_at, metrics.report())
                beaten = time.monotonic()
            try:
                step(connection, source, metrics=metrics)
            except KafkaException as error:
                # Seen when the broker restarts: the old consumer reports one error and
                # then stays silent for ever. A new one reads the unacknowledged rows again.
                log.warning("new consumer after: %s", error)
                source.close()
                time.sleep(RECONNECT_SECONDS)
                source = connect_kafka()
    finally:
        source.close()


def main() -> int:
    servers, url = os.environ["TENERIFE_KAFKA"], os.environ["TENERIFE_DATABASE_URL"]
    with connect(url) as connection:
        if not pacing.ready(connection):
            print("the database is older than this program: migrate it first (docs/LOCAL.md)")
            return 1
    until_stopped(
        lambda stopping: with_database(
            lambda: connect(url), lambda c: run(c, lambda: consumer(servers), stopping), stopping
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
