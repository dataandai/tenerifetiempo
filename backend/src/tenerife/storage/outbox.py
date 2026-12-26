"""Life of a stored response: waiting -> sent -> delivered, or unusable."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from tenerife.messaging import contract
from tenerife.providers import cabildo

from . import audit
from .ledger import lock_stream


@dataclass(frozen=True, slots=True)
class Job:
    receipt_id: UUID
    work: dict[str, str]
    received_at: datetime
    body: bytes


def next_unsent(connection: Connection) -> Job | None:
    row = connection.execute(
        "SELECT o.receipt_id, o.payload, r.received_at, b.body"
        " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
        " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256"
        " WHERE o.result IS NULL AND o.sent_at IS NULL ORDER BY o.position LIMIT 1"
    ).fetchone()
    return None if row is None else Job(*row)


def mark_sent(connection: Connection, receipt_id: UUID) -> None:
    connection.execute(
        "UPDATE queue.outbox SET sent_at = clock_timestamp() WHERE receipt_id = %s",
        [receipt_id],
    )


def known(connection: Connection, receipts: Iterable[UUID]) -> set[UUID]:
    """Those of ``receipts`` whose response was stored here for processing."""
    found = connection.execute(
        "SELECT receipt_id FROM queue.outbox WHERE receipt_id = ANY(%s)", [list(receipts)]
    )
    return {receipt_id for (receipt_id,) in found}


def finish(connection: Connection, receipt_id: UUID, result: str, detail: str | None) -> None:
    connection.execute(
        "UPDATE queue.outbox SET result = %s, detail = %s, done_at = clock_timestamp()"
        " WHERE receipt_id = %s AND result IS NULL",
        [result, detail, receipt_id],
    )


def settle(connection: Connection, receipt_id: UUID, rows: int) -> bool:
    """Close the response if the ledger has every one of its rows."""
    with connection.transaction():
        job = connection.execute(
            "SELECT o.payload, r.received_at, b.body FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id)"
            " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256"
            " WHERE o.receipt_id = %s AND o.result IS NULL FOR UPDATE OF o",
            [receipt_id],
        ).fetchone()
        if job is None:
            return False
        ids = [cabildo.event_id(str(receipt_id), n) for n in range(rows)]
        stored = connection.execute(
            "SELECT count(*) FROM ledger.source_row WHERE event_id = ANY(%s)", [ids]
        ).fetchone()
        assert stored is not None
        if stored[0] < rows:
            return False
        work, received_at, body = job
        if "audit_from" in work:
            window = (
                datetime.fromisoformat(work["audit_from"]),
                datetime.fromisoformat(work["audit_to"]),
            )
            stream_id = lock_stream(connection, contract.stream_key(work))
            source = contract.parse(work, body, receipt_id, received_at)
            audit.save(connection, receipt_id, stream_id, window, source)
        finish(connection, receipt_id, "delivered", None)
        return True


def resend(connection: Connection, older_than: timedelta) -> int:
    """Send again what was sent long ago and never arrived. Repeating is harmless."""
    return connection.execute(
        "UPDATE queue.outbox SET sent_at = NULL"
        " WHERE result IS NULL AND sent_at < clock_timestamp() - %s",
        [older_than],
    ).rowcount


def unfinished(connection: Connection) -> tuple[int, int, timedelta | None]:
    """Waiting, sent but incomplete, and the age of the oldest of both."""
    row = connection.execute(
        "SELECT count(*) FILTER (WHERE o.sent_at IS NULL),"
        " count(*) FILTER (WHERE o.sent_at IS NOT NULL),"
        " clock_timestamp() - min(r.received_at)"
        " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id) WHERE o.result IS NULL"
    ).fetchone()
    assert row is not None
    return row[0], row[1], row[2]
