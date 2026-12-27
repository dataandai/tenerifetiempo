"""What the references of storage/reuse.py do in this database.

    python -m tenerife.storage.dedup status           # one JSON object
    python -m tenerife.storage.dedup permit "reason"  # owner: allow TENERIFE_DEDUP_MODE=active
    python -m tenerife.storage.dedup expand           # a full row for every reference

``status`` and ``expand`` need TENERIFE_DATABASE_URL (app role), ``permit`` the owner URL in
TENERIFE_MIGRATION_URL. ``expand`` is the way back to a program that knows no references:
afterwards every position has its own row again, as if there had never been a reference.
Only adds rows, can be stopped and repeated. The numbers of whole tables, not for polling.
"""

import json
import os
import sys
from typing import Any
from uuid import UUID

from psycopg import Connection

from tenerife.providers.registry import adapter_for

from .ledger import connect
from .reuse import name_of, references


def status(connection: Connection) -> dict[str, Any]:
    """Counts of positions. ``estimated_bytes_saved`` is an estimate, as the name says."""
    result: dict[str, Any] = {}
    for active, responses, positions, reused in connection.execute(
        "SELECT active, count(*), sum(positions), sum(reused) FROM ledger.reuse_plan"
        " GROUP BY active"
    ):
        kept: dict[str, int] = dict(
            connection.execute(
                "SELECT key, sum(value::bigint)::bigint FROM ledger.reuse_plan,"
                " jsonb_each_text(kept) WHERE active = %s GROUP BY key ORDER BY key",
                [active],
            ).fetchall()
        )
        result["active" if active else "shadow"] = {
            "responses": responses,
            "received_occurrences": int(positions),
            "duplicate_occurrences": int(reused),
            "full_processing_fallback_count": int(positions - reused),
            "fallback_reasons": kept,
            "dedup_ratio": round(float(reused / positions), 4) if positions else None,
        }
    row = connection.execute(
        "SELECT (SELECT coalesce(sum(cardinality(rows)), 0) FROM ledger.reuse WHERE active),"
        " (SELECT count(*) FROM ledger.assertion),"
        " (SELECT count(*) FROM projection.observation WHERE state = 'conflict'),"
        " (SELECT count(*) FROM (SELECT FROM ledger.assertion GROUP BY stream_id, observed_at"
        "  HAVING count(*) > 1) c),"
        " (SELECT pg_total_relation_size('ledger.source_row')::float8"
        "  / nullif(count(*), 0) FROM ledger.source_row),"
        " (SELECT sum(pg_total_relation_size(t)) FROM unnest(ARRAY['ledger.reuse',"
        "  'ledger.reuse_plan', 'projection.anchor']::regclass[]) t),"
        " (SELECT count(*) FROM ledger.reuse_permit) > 0"
    ).fetchone()
    assert row is not None
    referred, facts, conflicts, corrected, row_bytes, own_bytes, permitted = row
    return result | {
        "permitted": permitted,
        "reference_count": int(referred),
        "unique_assertions": facts,
        "conflict_count": conflicts,
        "correction_count": corrected,  # times with more than one claim, whatever came of it
        "bytes_per_full_row": round(row_bytes or 0),
        "estimated_bytes_saved": round(int(referred) * (row_bytes or 0) - int(own_bytes)),
    }


def permit(connection: Connection, reason: str) -> None:
    connection.execute("INSERT INTO ledger.reuse_permit (reason) VALUES (%s)", [reason])


def expand(connection: Connection) -> int:
    """Store what the full way would have stored, for every active reference."""
    receipts = connection.execute(
        "SELECT receipt_id, adapter FROM ledger.reuse_plan WHERE active AND reused > 0"
    ).fetchall()
    return sum(_expand(connection, receipt_id, name) for receipt_id, name in receipts)


def _expand(connection: Connection, receipt_id: UUID, name: str) -> int:
    with connection.transaction():
        row = connection.execute(
            "SELECT r.provider, o.payload, b.body FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id)"
            " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256 WHERE o.receipt_id = %s",
            [receipt_id],
        ).fetchone()
        assert row is not None
        provider, work, body = row
        adapter = adapter_for(provider, work)
        if name_of(adapter) != name:
            raise ValueError(f"{receipt_id} was read by {name}")
        items = adapter.split(work, body)
        found = references(connection, receipt_id)
        return connection.execute(
            "INSERT INTO ledger.source_row"
            " (event_id, stream_id, outcome, assertion_id, content, route)"
            " SELECT n.event_id, e.stream_id, e.outcome, e.assertion_id, e.content,"
            "  'as row ' || e.row_no FROM unnest(%s::text[], %s::bigint[]) AS n (event_id, row_no)"
            "  JOIN ledger.source_row e USING (row_no) ON CONFLICT DO NOTHING",
            [
                [f"{receipt_id}/{items[position].locator}" for position in found],
                list(found.values()),
            ],
        ).rowcount


def main() -> int:
    match sys.argv[1:]:
        case ["status"]:
            with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
                print(json.dumps(status(connection), indent=2))
        case ["permit", reason]:
            with connect(os.environ["TENERIFE_MIGRATION_URL"]) as connection:
                permit(connection, reason)
        case ["expand"]:
            with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
                print(f"rows added: {expand(connection)}")
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
