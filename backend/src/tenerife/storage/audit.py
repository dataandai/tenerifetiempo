"""Results of the daily second look at finished days.

    python -m tenerife.storage.audit

Needs the app role's URL in TENERIFE_DATABASE_URL. Read-only. Exit code 1 if a
stream's last audit left a difference or could not be made.
"""

import os
import sys
from collections.abc import Mapping
from dataclasses import fields
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from tenerife.domain.model import Decision, ParsedReadings
from tenerife.domain.reconcile import Comparison, compare

from .ledger import connect

RULE_VERSION = "reconcile-v1"
CATEGORIES = [field.name for field in fields(Comparison)]


def save(
    connection: Connection,
    receipt_id: UUID,
    stream_id: int,
    window: tuple[datetime, datetime],
    source: ParsedReadings,
    before: Mapping[datetime, Decision],
    after: Mapping[datetime, Decision],
) -> None:
    connection.execute(
        "INSERT INTO ledger.reconciliation (receipt_id, stream_id, window_from, window_to,"
        " rule_version, before, after) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [
            receipt_id,
            stream_id,
            *window,
            RULE_VERSION,
            _json(compare(source, before, *window)),
            _json(compare(source, after, *window)),
        ],
    )


def _json(comparison: Comparison) -> Jsonb:
    result: dict[str, object] = {
        name: [at.isoformat() for at in getattr(comparison, name)] for name in CATEGORIES
    }
    result["equal"] = len(comparison.equal)  # the rows themselves are in the ledger
    return Jsonb(result)


def report(connection: Connection) -> tuple[list[str], bool]:
    """One line per stream, and whether every last audit was made and left no difference."""
    lines, clean = [], True
    for station, alias, state, error, start, end, before, after in connection.execute(
        "SELECT w.station, w.alias, t.state, t.last_error, t.window_from, t.window_to,"
        " r.before, r.after FROM queue.watch w LEFT JOIN LATERAL (SELECT * FROM queue.task t"
        "  WHERE t.watch_id = w.watch_id AND t.kind = 'audit' AND t.state <> 'open'"
        "  ORDER BY t.round_at DESC LIMIT 1) t ON true"
        " LEFT JOIN ledger.reconciliation r USING (receipt_id)"
        " WHERE w.enabled ORDER BY w.station, w.alias"
    ):
        name = f"{station}/{alias}"
        if state is None:
            lines.append(f"{name}: not audited yet")
        elif after is None:
            # Not a gap of the source: we simply do not know.
            clean = False
            lines.append(f"{name}: {start}..{end} unknown, {error or 'waiting for delivery'}")
        else:
            counts = []
            for category in CATEGORIES:
                was, now = (
                    x[category] if category == "equal" else len(x[category])
                    for x in (before, after)
                )
                counts.append(f"{category} {was}->{now}")
            clean &= not (after["different"] or after["local_missing"] or after["local_extra"])
            lines.append(f"{name}: {start}..{end} {', '.join(counts)}")
    return lines, clean


def main() -> int:
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        lines, clean = report(connection)
    print("\n".join(lines))
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
