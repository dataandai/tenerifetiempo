"""Local delivery: stored response -> parsed rows -> ledger. Kafka replaces it in M3."""

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from psycopg import Connection

from tenerife.domain.model import ParsedReadings
from tenerife.providers import cabildo
from tenerife.storage import audit
from tenerife.storage.ledger import Recorded, StreamKey, current, lock_stream, record


def parse(
    work: Mapping[str, str], body: bytes, receipt_id: UUID, received_at: datetime
) -> ParsedReadings:
    """The rows of a stored response. Same input, same rows, also years later."""
    return cabildo.parse_readings(
        body,
        receipt_id=str(receipt_id),
        station_id=work["station"],
        sensor_id=work["sensor"],
        unit=work["unit"],
        time_basis=UTC if work["station"] in cabildo.PROVEN_UTC else None,
        received_at=received_at,
    )


def deliver_next(connection: Connection) -> Recorded | str | None:
    """Process the oldest waiting response, or return None if there is none.

    The result is committed together with the ledger rows. An unexpected error
    rolls back, leaves the work waiting and stays visible to the caller.
    """
    with connection.transaction():
        job = connection.execute(
            "SELECT o.receipt_id, o.payload, r.received_at, b.body"
            " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
            " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256"
            " WHERE o.result IS NULL ORDER BY o.position LIMIT 1 FOR UPDATE OF o SKIP LOCKED"
        ).fetchone()
        if job is None:
            return None
        receipt_id, work, received_at, body = job
        try:
            readings = parse(work, body, receipt_id, received_at)
        except cabildo.ResponseError as error:
            # The whole answer is unusable. It is a receipt-level failure, not zero rows.
            _finish(connection, receipt_id, "unusable", ascii(str(error)))
            return "unusable"
        key = StreamKey(
            provider=cabildo.PROVIDER,
            station=work["station"],
            sensor=work["sensor"],
            installation="unknown",
            measurement=work["alias"],
            statistic="unknown",
            time_rule=cabildo.TIME_RULE,
        )
        if "audit_from" in work:
            window = (
                datetime.fromisoformat(work["audit_from"]),
                datetime.fromisoformat(work["audit_to"]),
            )
            # Nobody may write between the two looks.
            stream_id = lock_stream(connection, key)
            before = current(connection, stream_id, window)
            recorded = record(connection, key, readings)
            after = current(connection, stream_id, window)
            audit.save(connection, receipt_id, stream_id, window, readings, before, after)
        else:
            recorded = record(connection, key, readings)
        _finish(connection, receipt_id, "delivered", None)
        return recorded


def _finish(connection: Connection, receipt_id: object, result: str, detail: str | None) -> None:
    connection.execute(
        "UPDATE queue.outbox SET result = %s, detail = %s, done_at = clock_timestamp()"
        " WHERE receipt_id = %s",
        [result, detail, receipt_id],
    )
