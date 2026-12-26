"""Rebuild the projection from the ledger into a separate schema and compare.

    python -m tenerife.storage.rebuild NEW_SCHEMA

The live projection is only read. Needs the owner URL in TENERIFE_MIGRATION_URL.
"""

import os
import sys
from datetime import datetime

from psycopg import Connection, IsolationLevel, sql

from tenerife.domain.decide import decide

from .ledger import connect, facts_by_time

TABLES = ("stream_head", "observation")


def rebuild(connection: Connection, schema: str) -> dict[str, int]:
    """Fill an empty, new ``schema`` and return the differing row count per table.

    Values are decided again from the stored facts. Only seq comes from the
    decision log, so a log that disagrees with its facts shows up as well.
    """
    connection.isolation_level = IsolationLevel.REPEATABLE_READ
    with connection.transaction():
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        for table in TABLES:
            connection.execute(
                sql.SQL("CREATE TABLE {} (LIKE {} INCLUDING ALL)").format(
                    sql.Identifier(schema, table), sql.Identifier("projection", table)
                )
            )
        streams = connection.execute("SELECT stream_id FROM ledger.stream").fetchall()
        for (stream_id,) in streams:
            _rebuild_stream(connection, schema, stream_id)
        return {table: _differences(connection, schema, table) for table in TABLES}


def _rebuild_stream(connection: Connection, schema: str, stream_id: int) -> None:
    last_seq: dict[datetime, int] = dict(
        connection.execute(
            "SELECT observed_at, max(seq) FROM ledger.decision"
            " WHERE stream_id = %s GROUP BY observed_at",
            [stream_id],
        ).fetchall()
    )
    decisions = {
        at: decide(facts.keys()) for at, facts in facts_by_time(connection, stream_id).items()
    }
    with connection.cursor() as cursor:
        cursor.executemany(
            sql.SQL(
                "INSERT INTO {}"
                " (stream_id, observed_at, seq, state, value_text, value_number, unit)"
                " VALUES (%s, %s, %s, %s, %s, %s::numeric, %s)"
            ).format(sql.Identifier(schema, "observation")),
            [
                (
                    stream_id,
                    at,
                    last_seq.get(at, 0),
                    d.state.value,
                    d.value.text if d.value else None,
                    d.value.text if d.value else None,
                    d.value.unit if d.value else None,
                )
                for at, d in decisions.items()
            ],
        )
    connection.execute(
        sql.SQL("INSERT INTO {} (stream_id, seq, latest_observed_at) VALUES (%s, %s, %s)").format(
            sql.Identifier(schema, "stream_head")
        ),
        [stream_id, max(last_seq.values(), default=0), max(decisions, default=None)],
    )


def _differences(connection: Connection, schema: str, table: str) -> int:
    live = sql.Identifier("projection", table)
    built = sql.Identifier(schema, table)
    # numeric 15.6 = 15.60, but value_text is compared too, so no form is lost.
    row = connection.execute(
        sql.SQL(
            "SELECT count(*) FROM ((TABLE {live} EXCEPT TABLE {built})"
            " UNION ALL (TABLE {built} EXCEPT TABLE {live})) AS difference"
        ).format(live=live, built=built)
    ).fetchone()
    assert row is not None
    count: int = row[0]
    return count


def main() -> int:
    with connect(os.environ["TENERIFE_MIGRATION_URL"]) as connection:
        differences = rebuild(connection, sys.argv[1])
    print(differences)
    return 1 if any(differences.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
