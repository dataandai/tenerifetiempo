"""Store the results of Flink: results.v1 -> ledger (TX2).

    python -m tenerife.messaging.sink

Needs TENERIFE_DATABASE_URL (app role) and TENERIFE_KAFKA (host:port).
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Sequence

from confluent_kafka import Consumer, KafkaException, Message
from psycopg import Connection

from tenerife.domain.model import QuarantinedRow, collect
from tenerife.messaging.contract import RESULT_TOPIC, BadMessage, Result, read_result
from tenerife.messaging.run import until_stopped
from tenerife.storage import outbox
from tenerife.storage.ledger import StreamKey, connect, record

log = logging.getLogger("tenerife.sink")

GROUP = "tenerife-sink"
BATCH = 500
RECONNECT_SECONDS = 5.0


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
    readable: list[tuple[Message, Result]] = []
    for message in messages:
        partition, offset = message.partition(), message.offset()
        assert partition is not None and offset is not None
        try:
            readable.append((message, read_result(message.value(), partition, offset)))
        except BadMessage as error:
            _reject(connection, message, str(error))
    known = outbox.known(connection, {result.receipt_id for _, result in readable})
    results: dict[StreamKey, list[Result]] = {}
    for message, result in readable:
        if result.receipt_id in known:
            results.setdefault(result.key, []).append(result)
        else:
            # Without the original response the number could never be traced back.
            _reject(connection, message, f"unknown receipt {result.receipt_id}")
    for key, found in results.items():
        recorded = record(
            connection,
            key,
            collect(result.row for result in found),
            {result.row.event_id: result.route for result in found},
        )
        bad = sum(isinstance(result.row, QuarantinedRow) for result in found)
        level = logging.ERROR if recorded.anomalies else logging.INFO
        log.log(
            level, "station=%s %s %s quarantined=%s", key.station, key.measurement, recorded, bad
        )
        for receipt_id, rows in {(result.receipt_id, result.rows) for result in found}:
            if outbox.settle(connection, receipt_id, rows):
                log.info("receipt %s complete, %s rows", receipt_id, rows)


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


def step(connection: Connection, source: Consumer, wait_seconds: float = 1.0) -> int:
    """Store one batch, then acknowledge it. Never the other way round.

    After a KafkaException the good messages are safe, but ``source`` is not to
    be used again.
    """
    received = source.consume(BATCH, wait_seconds)
    messages = [message for message in received if message.error() is None]
    if messages:
        store(connection, messages)
        source.commit(asynchronous=False)
    for message in received:
        if (error := message.error()) is not None:
            raise KafkaException(error)
    return len(messages)


def run(
    connection: Connection, connect_kafka: Callable[[], Consumer], stopping: list[bool]
) -> None:
    source = connect_kafka()
    try:
        while not stopping:
            try:
                step(connection, source)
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
    servers = os.environ["TENERIFE_KAFKA"]
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        until_stopped(lambda stopping: run(connection, lambda: consumer(servers), stopping))
    return 0


if __name__ == "__main__":
    sys.exit(main())
