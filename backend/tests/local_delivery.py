"""Delivery without Kafka, for tests of the parts before and after it."""

from psycopg import Connection

from tenerife.domain.model import collect
from tenerife.messaging import contract
from tenerife.providers.cabildo import ResponseError
from tenerife.storage import outbox
from tenerife.storage.ledger import Recorded, record


def deliver_next(connection: Connection) -> Recorded | str | None:
    with connection.transaction():
        job = outbox.next_unsent(connection)
        if job is None:
            return None
        try:
            source = contract.expected(job.work, job.body, job.receipt_id, job.received_at)
        except ResponseError as error:
            outbox.finish(connection, job.receipt_id, "unusable", ascii(str(error)))
            return "unusable"
        readings = collect(contract.source_row(message) for message in source)
        recorded = record(connection, contract.stream_key(job.work), readings)
        assert outbox.settle(connection, job.receipt_id)
        return recorded


def deliver_all(connection: Connection) -> None:
    while deliver_next(connection) is not None:
        pass
