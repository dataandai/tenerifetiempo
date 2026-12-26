"""Process every stored response again, in another, empty database.

    python -m tenerife.storage.replay copy      # source -> empty target
    (run relay and sink against the target and a Kafka of its own)
    python -m tenerife.storage.replay compare   # exit code 1 if anything differs

Needs TENERIFE_DATABASE_URL (source, only read) and TENERIFE_REPLAY_URL (target),
both with the app role. Nothing is ever interpreted again in the source itself:
the same event_id with another meaning would be an anomaly there.
"""

import os
import sys

from psycopg import Connection

from .ledger import connect

INPUT = [
    ("ledger.raw_body", "sha256, body", "sha256"),
    (
        "ledger.receipt",
        "receipt_id, provider, url, started_at, received_at, http_status, failure, body_sha256",
        "receipt_id",
    ),
    ("queue.outbox", "receipt_id, payload", "position"),
]

# Meaning only: no local numbers, no processing times, no routes.
OUTCOME = {
    "source rows": "SELECT event_id, outcome, content FROM ledger.source_row",
    "projection": "SELECT s.provider, s.station, s.sensor, s.installation, s.measurement,"
    " s.statistic, s.time_rule, o.observed_at::text, o.state, o.value_text, o.unit"
    " FROM projection.observation o JOIN ledger.stream s USING (stream_id)",
}


def copy_input(source: Connection, target: Connection) -> dict[str, int]:
    counts = {}
    with source.transaction(), target.transaction():
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for table, columns, order in INPUT:
            if target.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
                raise ValueError(f"the target is not empty: {table}")
            with (
                source.cursor() as reader,
                target.cursor() as writer,
                reader.copy(
                    f"COPY (SELECT {columns} FROM {table} ORDER BY {order}) TO STDOUT"
                ) as out,
                writer.copy(f"COPY {table} ({columns}) FROM STDIN") as into,
            ):
                for block in out:
                    into.write(block)
            found = target.execute(f"SELECT count(*) FROM {table}").fetchone()
            assert found is not None
            counts[table] = found[0]
    return counts


def compare(source: Connection, target: Connection) -> dict[str, tuple[int, int, int]]:
    """Per subject: rows in the source, only in the source, only in the target."""
    result = {}
    for name, query in OUTCOME.items():
        left, right = (set(c.execute(query).fetchall()) for c in (source, target))
        result[name] = (len(left), len(left - right), len(right - left))
    return result


def main() -> int:
    with (
        connect(os.environ["TENERIFE_DATABASE_URL"]) as source,
        connect(os.environ["TENERIFE_REPLAY_URL"]) as target,
    ):
        match sys.argv[1:]:
            case ["copy"]:
                print(copy_input(source, target))
            case ["compare"]:
                found = compare(source, target)
                for name, (rows, lost, extra) in found.items():
                    print(f"{name}: {rows}, only in source {lost}, only in target {extra}")
                return 1 if any(lost or extra for _, lost, extra in found.values()) else 0
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
