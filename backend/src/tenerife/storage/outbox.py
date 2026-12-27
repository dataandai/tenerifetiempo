"""Life of a stored response: waiting -> sent -> delivered, or unusable."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import UUID

from psycopg import Connection

from tenerife.domain.model import collect
from tenerife.messaging import contract
from tenerife.providers.base import ResponseError, UnknownAdapter
from tenerife.providers.registry import adapter_for

from . import audit, reuse
from .ledger import differences, lock_stream

log = logging.getLogger("tenerife.outbox")


@dataclass(frozen=True, slots=True)
class Job:
    receipt_id: UUID
    provider: str  # as the receipt says, together with the body
    work: dict[str, str]
    received_at: datetime
    body: bytes


_JOB = (
    "SELECT o.receipt_id, r.provider, o.payload, r.received_at, b.body"
    " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
    " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256"
)


def next_unsent(connection: Connection, turns: Sequence[str] = ()) -> Job | None:
    """The oldest one that is due, of the provider whose last turn is longest ago.

    ``turns``: the providers in the order of their last turn. The order has no influence on
    any result, only on who waits for whom.
    """
    row = connection.execute(
        _JOB + " WHERE o.receipt_id = (SELECT w.receipt_id FROM queue.outbox w"
        " JOIN ledger.receipt USING (receipt_id)"
        " WHERE w.result IS NULL AND w.sent_at IS NULL"
        " AND (w.next_try_at IS NULL OR w.next_try_at <= clock_timestamp())"
        " ORDER BY array_position(%s::text[], provider) NULLS FIRST, w.position LIMIT 1)",
        [list(turns)],
    ).fetchone()
    return None if row is None else Job(*row)


def mark_sent(connection: Connection, receipt_id: UUID) -> None:
    connection.execute(
        "UPDATE queue.outbox SET sent_at = clock_timestamp(), attempts = 0, next_try_at = NULL"
        " WHERE receipt_id = %s",
        [receipt_id],
    )


def postpone(connection: Connection, receipt_id: UUID, error: str, limit: int | None) -> None:
    """Try this one again later, each time after a longer pause. Parked at ``limit``."""
    connection.execute(
        "UPDATE queue.outbox SET attempts = attempts + 1, last_error = %s,"
        " next_try_at = CASE WHEN attempts + 1 >= %s THEN 'infinity'"
        " ELSE clock_timestamp() + least(interval '10 seconds' * 2 ^ least(attempts, 20),"
        " interval '15 minutes') END WHERE receipt_id = %s",
        [error, limit, receipt_id],
    )


def release(connection: Connection, receipt_id: UUID | None = None) -> int:
    """Send postponed and parked responses again at once, with their original ids."""
    return connection.execute(
        "UPDATE queue.outbox SET attempts = 0, next_try_at = NULL"
        " WHERE result IS NULL AND next_try_at IS NOT NULL"
        " AND receipt_id = coalesce(%s, receipt_id)",
        [receipt_id],
    ).rowcount


def stored(connection: Connection, receipt_id: UUID) -> Job | None:
    """The original response, if it was stored here for processing."""
    row = connection.execute(_JOB + " WHERE o.receipt_id = %s", [receipt_id]).fetchone()
    return None if row is None else Job(*row)


def finish(connection: Connection, receipt_id: UUID, result: str, detail: str | None) -> None:
    connection.execute(
        "UPDATE queue.outbox SET result = %s, detail = %s, done_at = clock_timestamp()"
        " WHERE receipt_id = %s AND result IS NULL",
        [result, detail, receipt_id],
    )


def settle(connection: Connection, receipt_id: UUID) -> bool:
    """Close the response if the ledger has all of it.

    "delivered" means: for every position of the stored response the ledger holds,
    in the right stream, exactly what the response says there: a fact, a missing
    value or a quarantined row. Either as its own row, or by the recorded reference of this
    response to an earlier row with the same meaning (storage/reuse.py). What a message says
    about the number of rows has no influence.
    """
    with connection.transaction():
        row = connection.execute(
            _JOB + " WHERE o.receipt_id = %s AND o.result IS NULL FOR UPDATE OF o", [receipt_id]
        ).fetchone()
        if row is None:
            return False
        job = Job(*row)
        try:
            adapter = adapter_for(job.provider, job.work)
            source = contract.expected(adapter, job.work, job.body, receipt_id, job.received_at)
        except UnknownAdapter as error:
            log.error("receipt %s not closed: %s", receipt_id, error)
            return False
        except ResponseError:
            return False  # the relay closes it as unusable
        referred = reuse.references(connection, receipt_id)
        own = [m["event_id"] for n, m in enumerate(source) if n not in referred]
        found = connection.execute(
            "SELECT count(*) FROM ledger.source_row WHERE event_id = ANY(%s)", [own]
        ).fetchone()
        assert found is not None
        if found[0] < len(own):
            return False
        rows = contract.rows_of(adapter, source)
        bad = reuse.broken(connection, receipt_id, job.received_at, referred, rows)
        wrong = {f"position {position}": what for position, what in bad.items()}
        for key, stored_rows in contract.grouped(
            row for n, row in enumerate(rows) if n not in referred
        ).items():
            wrong |= differences(connection, key, stored_rows)
        if wrong:
            log.error("receipt %s not closed, the ledger differs: %s", receipt_id, wrong)
            return False
        if "audit_from" in job.work:
            window = (
                datetime.fromisoformat(job.work["audit_from"]),
                datetime.fromisoformat(job.work["audit_to"]),
            )
            # An audited response has one stream, and may have no row at all.
            key = adapter.stream_key(job.work)
            stream_id = lock_stream(connection, key)
            audit.save(connection, receipt_id, stream_id, window, collect(row for _, row in rows))
        finish(connection, receipt_id, "delivered", None)
        return True


def resend(connection: Connection, older_than: timedelta) -> int:
    """Send again what was sent long ago and never arrived. Repeating is harmless."""
    return connection.execute(
        "UPDATE queue.outbox SET sent_at = NULL"
        " WHERE result IS NULL AND sent_at < clock_timestamp() - %s",
        [older_than],
    ).rowcount


class Progress(NamedTuple):
    waiting: int  # not sent, with the postponed and the parked ones
    incomplete: int  # sent, but not every row is in the ledger
    oldest: timedelta | None  # age of the oldest of both
    postponed: int
    parked: int
    last_sent: datetime | None
    last_delivered: datetime | None


def unfinished(connection: Connection) -> Progress:
    row = connection.execute(
        "SELECT count(*) FILTER (WHERE o.result IS NULL AND o.sent_at IS NULL),"
        " count(*) FILTER (WHERE o.result IS NULL AND o.sent_at IS NOT NULL),"
        " clock_timestamp() - min(r.received_at) FILTER (WHERE o.result IS NULL),"
        " count(*) FILTER (WHERE o.result IS NULL AND isfinite(o.next_try_at)),"
        " count(*) FILTER (WHERE o.result IS NULL AND o.next_try_at = 'infinity'),"
        " max(o.sent_at), max(o.done_at) FILTER (WHERE o.result = 'delivered')"
        " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
    ).fetchone()
    assert row is not None
    return Progress(*row)
