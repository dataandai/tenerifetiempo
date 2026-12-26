"""TX1: a request attempt, its original body and its follow-up work, together."""

import hashlib
from collections.abc import Mapping

from psycopg import Connection
from psycopg.types.json import Jsonb

from tenerife.ingestion.http import Attempt


def save(
    connection: Connection, provider: str, attempt: Attempt, work: Mapping[str, str] | None = None
) -> None:
    """Store one attempt. ``work`` says how to read the body and queues it."""
    with connection.transaction():
        digest = None
        if attempt.body is not None:
            digest = hashlib.sha256(attempt.body).digest()
            connection.execute(
                "INSERT INTO ledger.raw_body VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [digest, attempt.body],
            )
        connection.execute(
            "INSERT INTO ledger.receipt (receipt_id, provider, url, started_at, received_at,"
            " http_status, failure, body_sha256) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                attempt.receipt_id,
                provider,
                attempt.url,
                attempt.started_at,
                attempt.received_at,
                attempt.status,
                attempt.failure,
                digest,
            ],
        )
        if work is not None:
            connection.execute(
                "INSERT INTO queue.outbox (receipt_id, payload) VALUES (%s, %s)",
                [attempt.receipt_id, Jsonb(dict(work))],
            )
