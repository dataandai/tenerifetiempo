"""Delivery without Kafka, for tests of the parts before and after it."""

from psycopg import Connection

from tenerife.domain.model import collect
from tenerife.messaging import contract
from tenerife.providers.base import ResponseError
from tenerife.providers.registry import adapter_for
from tenerife.storage import outbox
from tenerife.storage.ledger import Recorded, record


def deliver_next(connection: Connection) -> Recorded | str | None:
    with connection.transaction():
        job = outbox.next_unsent(connection)
        if job is None:
            return None
        adapter = adapter_for(job.provider, job.work)
        try:
            source = contract.expected(adapter, job.work, job.body, job.receipt_id, job.received_at)
        except ResponseError as error:
            outbox.finish(connection, job.receipt_id, "unusable", ascii(str(error)))
            return "unusable"
        # Also one that has no row at all, so that the Cabildo tests can ask for its stream.
        streams = contract.by_stream(adapter, source) or {adapter.stream_key(job.work): []}
        for key, rows in streams.items():
            recorded = record(connection, key, collect(rows))
        assert outbox.settle(connection, job.receipt_id)
        return recorded


def deliver_all(connection: Connection) -> None:
    while deliver_next(connection) is not None:
        pass
