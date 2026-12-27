"""Send stored responses to Kafka, row by row.

    python -m tenerife.messaging.relay run         # until stopped
    python -m tenerife.messaging.relay status      # exit code 1 if work is old or parked
    python -m tenerife.messaging.relay resend 60   # sent an hour ago, still incomplete
    python -m tenerife.messaging.relay release     # try parked responses again (all, or one id)

The providers take turns, so a flood from one does not hold the others up.
A response that Kafka or this program refuses waits on its own; the others go on.
While Kafka itself is away, nothing is counted against any response.

Needs TENERIFE_DATABASE_URL (app role) and TENERIFE_KAFKA (host:port).
"""

import logging
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

import psycopg
from confluent_kafka import KafkaError, KafkaException, Message, Producer
from psycopg import Connection

from tenerife.messaging.contract import RAW_TOPIC, raw_messages
from tenerife.messaging.run import until_stopped, with_database
from tenerife.providers.base import ResponseError, UnknownAdapter
from tenerife.providers.registry import adapter_for
from tenerife.storage import outbox, pacing
from tenerife.storage.heartbeat import beat
from tenerife.storage.ledger import connect

log = logging.getLogger("tenerife.relay")

IDLE_SECONDS = 1.0
BEAT_SECONDS = 15.0
STALE = timedelta(hours=1)
ATTEMPTS = 8  # over about 20 minutes
# These are about the message, whatever the state of the broker.
REFUSED = {
    KafkaError.MSG_SIZE_TOO_LARGE,
    KafkaError.INVALID_MSG,
    KafkaError.INVALID_RECORD,
    KafkaError.RECORD_LIST_TOO_LARGE,
}


class Sender(Protocol):
    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        """Return only when every message is acknowledged, raise KafkaException otherwise."""

    def reachable(self) -> bool:
        """Whether the broker would take messages for the topic now."""


class KafkaSender:
    def __init__(self, servers: str, topic: str = RAW_TOPIC) -> None:
        self._topic = topic
        self._servers = servers
        self._producer = self._connect()

    def _connect(self) -> Producer:
        return Producer(
            {
                "bootstrap.servers": self._servers,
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
                except KafkaException as error:
                    errors.append(error.args[0])
                    break
            self._producer.poll(0)
        # Longer than delivery.timeout.ms: every message has its verdict by then.
        left = self._producer.flush(40)
        if any(error.fatal() for error in errors):
            self._producer = self._connect()  # the old one refuses everything from now on
        if errors or left:
            errors.sort(key=lambda error: error.code() not in REFUSED)
            raise KafkaException(errors[0] if errors else KafkaError(KafkaError._TIMED_OUT))

    def reachable(self) -> bool:
        try:
            topic = self._producer.list_topics(self._topic, timeout=5).topics[self._topic]
        except KafkaException:
            return False
        leaders = [partition.leader for partition in topic.partitions.values()]
        return topic.error is None and bool(leaders) and min(leaders) >= 0


def relay_next(
    connection: Connection, sender: Sender, turns: list[str] | None = None
) -> str | None:
    """Send the oldest response that is due. No transaction is open while Kafka works.

    ``turns``: the providers in the order of their last turn, kept here between two calls.
    KafkaException: Kafka is away. Nothing changed, the same response is next.
    """
    turns = [] if turns is None else turns
    job = outbox.next_unsent(connection, turns)
    if job is None:
        return None
    if job.provider in turns:
        turns.remove(job.provider)
    turns.append(job.provider)
    try:
        adapter = adapter_for(job.provider, job.work)
        messages = list(raw_messages(adapter, job.work, job.body, job.receipt_id, job.received_at))
    except ResponseError as error:
        outbox.finish(connection, job.receipt_id, "unusable", ascii(str(error)))
        return f"{job.receipt_id} unusable"
    except UnknownAdapter as error:  # repeating does not help, a newer program and release do
        return _postpone(connection, job.receipt_id, str(error), 1)
    except Exception as error:  # a fault of this program, for this content only
        return _postpone(connection, job.receipt_id, repr(error), ATTEMPTS)
    try:
        if messages:
            sender.send(messages)
    except KafkaException as error:
        refused = error.args[0].code() in REFUSED
        if not refused and not sender.reachable():
            raise
        return _postpone(connection, job.receipt_id, str(error), ATTEMPTS if refused else None)
    # A crash before this line sends the same events again.
    outbox.mark_sent(connection, job.receipt_id)
    if not messages:
        outbox.settle(connection, job.receipt_id)
    return f"{job.receipt_id} {len(messages)} rows"


def _postpone(connection: Connection, receipt_id: UUID, error: str, limit: int | None) -> str:
    log.error("receipt %s not sent: %s", receipt_id, error)
    outbox.postpone(connection, receipt_id, ascii(error)[1:-1][:500], limit)
    return f"{receipt_id} postponed"


def run(connection: Connection, sender: Sender, stopping: list[bool]) -> None:
    turns: list[str] = []
    started_at, beaten = datetime.now(UTC), 0.0
    while not stopping:
        if time.monotonic() - beaten > BEAT_SECONDS:
            beat(connection, "relay", started_at, {})
            beaten = time.monotonic()
        try:
            sent = relay_next(connection, sender, turns)
        except KafkaException as error:
            log.warning("not acknowledged, will repeat: %s", error)
            time.sleep(5)
            continue
        if sent is None:
            time.sleep(IDLE_SECONDS)
        else:
            log.info("%s", sent)


class OnlyOne(psycopg.OperationalError):
    """The lock is held. Perhaps by our own lost session, which the server ends soon."""


def take_lock(connection: Connection) -> None:
    # Held by the session, so a killed relay frees it.
    row = connection.execute("SELECT pg_try_advisory_lock(hashtext('tenerife.relay'))").fetchone()
    if row != (True,):
        raise OnlyOne


def _locked(work: Callable[[Connection], None]) -> Callable[[Connection], None]:
    def with_lock(connection: Connection) -> None:
        take_lock(connection)
        work(connection)

    return with_lock


def main() -> int:
    url = os.environ["TENERIFE_DATABASE_URL"]
    if sys.argv[1:] == ["run"]:
        with connect(url) as connection:
            if not pacing.ready(connection):
                print("the database is older than this program: migrate it first (docs/LOCAL.md)")
                return 1
            try:
                take_lock(connection)
            except OnlyOne:
                print("another relay is running")
                return 1
        sender = KafkaSender(os.environ["TENERIFE_KAFKA"])
        until_stopped(
            lambda stopping: with_database(
                lambda: connect(url), _locked(lambda c: run(c, sender, stopping)), stopping
            )
        )
        return 0
    with connect(url) as connection:
        match sys.argv[1:]:
            case ["status"]:
                now = outbox.unfinished(connection)
                print(
                    f"waiting {now.waiting} (postponed {now.postponed}, parked {now.parked}),"
                    f" sent but incomplete {now.incomplete}, oldest {now.oldest},"
                    f" last sent {now.last_sent}, last delivered {now.last_delivered}"
                )
                return 1 if now.parked or (now.oldest or STALE) > STALE else 0
            case ["resend", minutes]:
                print(outbox.resend(connection, timedelta(minutes=int(minutes))))
            case ["release", *receipt] if len(receipt) < 2:
                print(outbox.release(connection, UUID(receipt[0]) if receipt else None))
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
