"""Follow one observation back to the bytes of the source, and check every step.

    python -m tenerife.trace OBSERVATION_ID

Needs the app role's URL in TENERIFE_DATABASE_URL. Read-only. The id comes from
the API. Exit code 1 if any step disagrees with the others.
"""

import hashlib
import os
import sys
from datetime import UTC, datetime

from psycopg import Connection

from tenerife.domain.decide import decide
from tenerife.domain.model import Decision, DecisionState, Fact, FactStatus, ReportedValue
from tenerife.messaging.contract import parse
from tenerife.providers.base import UnknownAdapter
from tenerife.providers.registry import adapter_for
from tenerife.storage import read
from tenerife.storage.ledger import connect
from tenerife.storage.reuse import REFERRING, references


def trace(connection: Connection, stream_id: int, at: datetime) -> tuple[list[str], list[str]]:
    """What was found, and what does not fit."""
    shown = read.observation(connection, stream_id, at)
    if shown is None:
        return [], ["no such observation"]
    lines = [
        f"observation {shown.observation_id}: {shown.source} station {shown.station},"
        f" sensor {shown.sensor} ({shown.measurement})",
        f"measured {at:%Y-%m-%d %H:%M:%S} UTC by rule {shown.time_rule}",
    ]
    problems = []
    facts: set[Fact] = set()
    for (
        receipt_id,
        provider,
        event_id,
        route,
        status,
        text,
        unit,
        received_at,
        url,
        digest,
        body,
        work,
        referred,
        revision,
    ) in connection.execute(
        "SELECT r.receipt_id, r.provider, e.event_id, e.route, a.status, a.value_text, a.unit,"
        " r.received_at, r.url, r.body_sha256, b.body, x.payload, said.row_no, a.revision"
        " FROM ledger.assertion a"
        " JOIN ledger.source_row e USING (assertion_id)"
        " CROSS JOIN LATERAL (SELECT split_part(e.event_id, '/', 1)::uuid AS receipt_id,"
        "  NULL::bigint AS row_no"
        f"  UNION ALL SELECT f.receipt_id, e.row_no FROM ({REFERRING}) f) said"
        " JOIN ledger.receipt r ON r.receipt_id = said.receipt_id"
        " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256"
        " JOIN queue.outbox x ON x.receipt_id = r.receipt_id"
        " WHERE (a.stream_id, a.observed_at) = (%s, %s) ORDER BY r.received_at",
        [stream_id, at],
    ):
        value = None if text is None else ReportedValue(text, unit)
        stored = Fact(at, FactStatus(status), value, revision)
        facts.add(stored)
        # Read the original bytes again, as if they had just arrived.
        try:
            adapter = adapter_for(provider, work)
        except UnknownAdapter as error:
            problems.append(f"receipt {receipt_id}: {error}")
            continue
        parsed = parse(adapter, work, body, receipt_id, received_at)
        if referred is not None:  # the occurrence itself has no row: which position is it?
            items = adapter.split(work, body)
            places = [p for p, row in references(connection, receipt_id).items() if row == referred]
            event_id, route = f"{receipt_id}/{items[places[0]].locator}", f"same as row {referred}"
        again = [row.fact for row in parsed.rows if row.event_id == event_id]
        if hashlib.sha256(body).digest() != digest:
            problems.append(f"receipt {receipt_id}: body does not match its SHA-256")
        if again != [stored]:
            problems.append(f"{event_id}: the body says {again}, the ledger {stored}")
        lines.append(
            f"received {received_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC: {status} {text} {unit}"
            f"\n    {url}\n    sha256 {digest.hex()}\n    row {event_id}"
            f"\n    way {route or 'direct, without Kafka'}"
        )
    for change in shown.changes:
        lines.append(
            f"decision {change.projection_version} ({change.rule_version}):"
            f" {change.state} {change.value_text} {change.unit}"
        )
    value = None if shown.value_text is None else ReportedValue(shown.value_text, shown.unit or "")
    projected = Decision(DecisionState(shown.state), value)
    lines.append(f"shown: {shown.state} {shown.value_text} {shown.unit}")
    if not facts or decide(facts) != projected:
        problems.append(f"the evidence does not give {projected}")
    last = shown.changes[-1] if shown.changes else None
    if last is None or (last.state, last.value_text, last.unit) != (
        shown.state,
        shown.value_text,
        shown.unit,
    ):
        problems.append("the last decision differs from what is shown")
    return lines, problems


def main() -> int:
    key = read.parse_id(sys.argv[1]) if len(sys.argv) == 2 else None
    if key is None:
        print(__doc__)
        return 2
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        read.snapshot_reads(connection)
        with connection.transaction():
            lines, problems = trace(connection, *key)
    print("\n".join(lines))
    print("\n".join(f"PROBLEM {p}" for p in problems) or "OK: every step agrees")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
