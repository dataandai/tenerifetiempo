"""Send stored responses to Kafka, row by row.

    python -m tenerife.messaging.relay run         # until stopped
    python -m tenerife.messaging.relay status      # exit code 1 if work is older than an hour
    python -m tenerife.messaging.relay resend 60   # sent an hour ago, still incomplete

Needs TENERIFE_DATABASE_URL (app role) and TENERIFE_KAFKA (host:port).
"""

import logging
import os
import sys
import time
from datetime import timedelta
from typing import Protocol

from confluent_kafka import KafkaError, KafkaException, Message, Producer
from psycopg import Connection

from tenerife.messaging.contract import RAW_TOPIC, raw_messages
from tenerife.messaging.run import until_stopped
from tenerife.providers.cabildo import ResponseError
from tenerife.storage import outbox
from tenerife.storage.ledger import connect

log = logging.getLogger("tenerife.relay")

IDLE_SECONDS = 1.0
STALE = timedelta(hours=1)


class Sender(Protocol):
    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        """Return only when every message is acknowledged, raise otherwise."""


class KafkaSender:
    def __init__(self, servers: str, topic: str = RAW_TOPIC) -> None:
        self._topic = topic
        self._producer = Producer(
            {
                "bootstrap.servers": servers,
                "enable.idempotence": True,
                "acks": "all",
                "delivery.timeout.ms": 30_000,
                "linger.ms": 20,
                "reconnect.backoff.ms": 1000,
                # The same key goes to the same partition as with the Java client.
                "partitioner": "murmur2_random",
            }
        )

    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        errors: list[KafkaError] = []

        def acknowledged(error: KafkaError | None, _: Message) -> None:
            if error is not None:
                errors.append(error)

        for key, value in messages:
            while True:
                try:
                    self._producer.produce(self._topic, value, key, on_delivery=acknowledged)
                    break
                except BufferError:
                    self._producer.poll(0.5)
            self._producer.poll(0)
        # Longer than delivery.timeout.ms: every message has its verdict by then.
        left = self._producer.flush(40)
        if errors or left:
            raise KafkaException(errors[0] if errors else KafkaError(KafkaError._TIMED_OUT))


def relay_next(connection: Connection, sender: Sender) -> str | None:
    """Send the oldest waiting response. No transaction is open while Kafka works."""
    job = outbox.next_unsent(connection)
    if job is None:
        return None
    try:
        messages = list(raw_messages(job.work, job.body, job.receipt_id, job.received_at))
    except ResponseError as error:
        outbox.finish(connection, job.receipt_id, "unusable", ascii(str(error)))
        return f"{job.receipt_id} unusable"
    sender.send(messages)
    # A crash before this line sends the same events again.
    outbox.mark_sent(connection, job.receipt_id)
    if not messages:
        outbox.settle(connection, job.receipt_id, 0)
    return f"{job.receipt_id} {len(messages)} rows"


def run(connection: Connection, sender: Sender, stopping: list[bool]) -> None:
    while not stopping:
        try:
            sent = relay_next(connection, sender)
        except KafkaException as error:
            log.warning("not acknowledged, will repeat: %s", error)
            time.sleep(5)
            continue
        if sent is None:
            time.sleep(IDLE_SECONDS)
        else:
            log.info("sent %s", sent)


def main() -> int:
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        match sys.argv[1:]:
            case ["run"]:
                # Held by the session, so a killed relay frees it.
                row = connection.execute(
                    "SELECT pg_try_advisory_lock(hashtext('tenerife.relay'))"
                ).fetchone()
                if row != (True,):
                    print("another relay is running")
                    return 1
                sender = KafkaSender(os.environ["TENERIFE_KAFKA"])
                until_stopped(lambda stopping: run(connection, sender, stopping))
            case ["status"]:
                waiting, incomplete, oldest = outbox.unfinished(connection)
                print(f"waiting {waiting}, sent but incomplete {incomplete}, oldest {oldest}")
                return 1 if oldest is not None and oldest > STALE else 0
            case ["resend", minutes]:
                print(outbox.resend(connection, timedelta(minutes=int(minutes))))
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
