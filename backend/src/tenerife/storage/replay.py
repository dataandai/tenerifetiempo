"""Process every stored response again, in another, empty database.

    python -m tenerife.storage.replay copy      # source -> empty target
    (run relay and sink against the target and a Kafka of its own)
    python -m tenerife.storage.replay compare   # exit code 1 if anything differs

Needs TENERIFE_DATABASE_URL (source, only read) and TENERIFE_REPLAY_URL (target),
both with the app role. Nothing is ever interpreted again in the source itself:
the same event_id with another meaning would be an anomaly there.

``compare`` needs the same responses on both sides. If the source has collected
more since ``copy``, "responses" says so and the rest cannot agree either: compare
with a restored backup instead of a database at work. Each side is read from one
snapshot, in a sorted stream, so the size of the ledger does not matter.

What may differ, because it depends on the order of arrival, is only counted:
the number of decisions, refused messages and anomalies.
"""

import heapq
import os
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from psycopg import Connection

from tenerife.providers.registry import adapter_for

from .ledger import connect
from .reuse import references
from .verify import verify

INPUT = [
    ("ledger.raw_body", "sha256, body", "sha256"),
    (
        "ledger.receipt",
        "receipt_id, provider, url, started_at, received_at, http_status, failure, body_sha256",
        "receipt_id",
    ),
    ("queue.outbox", "receipt_id, payload", "position"),
]

_STREAM = "s.provider, s.station, s.sensor, s.installation, s.measurement, s.statistic, s.time_rule"
_FACT = "a.observed_at, a.status, a.value_text, a.unit, a.revision"

# Compared between the two sides. Meaning only: no local numbers, no processing
# times, no routes, and not whether an occurrence has its own row or a reference
# (storage/reuse.py): both give the same line. Primary keys and ledger.stream's
# UNIQUE already exclude equal rows here; the comparison would count them all the same.
SUBJECTS = {
    "responses": "SELECT r.receipt_id, r.provider, r.url, r.started_at, r.received_at,"
    " r.http_status, r.failure, r.body_sha256, o.payload"
    " FROM ledger.receipt r LEFT JOIN queue.outbox o USING (receipt_id)",
    "results": "SELECT receipt_id, coalesce(result, 'pending'), detail FROM queue.outbox",
    "source rows": f"SELECT e.event_id, {_STREAM}, e.outcome, e.content, {_FACT}"
    " FROM ledger.source_row e JOIN ledger.stream s USING (stream_id)"
    " LEFT JOIN ledger.assertion a USING (assertion_id)",
    "facts": f"SELECT {_STREAM}, {_FACT}, a.value_number"
    " FROM ledger.assertion a JOIN ledger.stream s USING (stream_id)",
    "projection": f"SELECT {_STREAM}, o.observed_at, o.state, o.value_text, o.unit, o.value_number"
    " FROM projection.observation o JOIN ledger.stream s USING (stream_id)",
    "stream heads": f"SELECT {_STREAM}, h.latest_observed_at"
    " FROM projection.stream_head h JOIN ledger.stream s USING (stream_id)",
}

# Must be zero on each side by itself.
CHECKS = {
    # The evidence of a decision is every fact of that time that was stored by then.
    # Which ones that were depends on the order, so the sides cannot be compared. The
    # numbers of facts follow the order of storing. The clock may step back, so it is
    # only asked about facts after the last linked one.
    "evidence links missing or wrong": "SELECT count(*) FROM ("
    " SELECT d.stream_id, d.seq, a.assertion_id FROM (SELECT d.*, (SELECT max(e.assertion_id)"
    "  FROM ledger.decision_evidence e WHERE (e.stream_id, e.seq) = (d.stream_id, d.seq)) AS last"
    "  FROM ledger.decision d) d"
    " JOIN ledger.assertion a ON (a.stream_id, a.observed_at) = (d.stream_id, d.observed_at)"
    " AND (a.assertion_id <= d.last OR a.recorded_at <= d.recorded_at)) must"
    " FULL JOIN ledger.decision_evidence e USING (stream_id, seq, assertion_id)"
    " WHERE must IS NULL OR e IS NULL",
    "decisions without evidence": "SELECT count(*) FROM ledger.decision d WHERE NOT EXISTS"
    " (SELECT FROM ledger.decision_evidence e WHERE (e.stream_id, e.seq) = (d.stream_id, d.seq))",
    "projection is not the last decision": "SELECT count(*) FROM ("
    " SELECT DISTINCT ON (stream_id, observed_at) * FROM ledger.decision"
    " ORDER BY stream_id, observed_at, seq DESC) d"
    " FULL JOIN projection.observation o USING (stream_id, observed_at)"
    " WHERE (d.seq, d.state, d.value_text, d.unit)"
    " IS DISTINCT FROM (o.seq, o.state, o.value_text, o.unit)",
    "stream head is not the last": "SELECT count(*) FROM projection.stream_head h"
    " WHERE h.seq <> (SELECT coalesce(max(seq), 0) FROM ledger.decision d"
    " WHERE d.stream_id = h.stream_id) OR h.latest_observed_at IS DISTINCT FROM"
    " (SELECT max(observed_at) FROM projection.observation o WHERE o.stream_id = h.stream_id)",
}

HISTORY = {
    "pending responses": "SELECT count(*) FROM queue.outbox WHERE result IS NULL",
    "quarantined rows": "SELECT count(*) FROM ledger.source_row WHERE outcome = 'quarantined'",
    "decisions": "SELECT count(*) FROM ledger.decision",
    "refused messages": "SELECT count(*) FROM ledger.rejected_message",
    "anomalies": "SELECT count(*) FROM ledger.anomaly",
}

SHOWN = 5


@dataclass(slots=True)
class Subject:
    rows: int = 0  # in the source
    lost: int = 0  # only in the source
    extra: int = 0  # only in the target
    examples: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Report:
    subjects: dict[str, Subject]
    checks: dict[str, tuple[int, int]]
    history: dict[str, tuple[int, int]]

    @property
    def same(self) -> bool:
        subjects = all(not s.lost and not s.extra for s in self.subjects.values())
        return subjects and not any(a or b for a, b in self.checks.values())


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


def compare(source: Connection, target: Connection) -> Report:
    with source.transaction(), target.transaction():
        for side in (source, target):
            side.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        report = Report(
            {name: _merge(source, target, name) for name in SUBJECTS},
            {name: (_number(source, q), _number(target, q)) for name, q in CHECKS.items()},
            {name: (_number(source, q), _number(target, q)) for name, q in HISTORY.items()},
        )
        report.checks["rows that differ from their response"] = (_wrong(source), _wrong(target))
        return report


def _merge(source: Connection, target: Connection, name: str) -> Subject:
    """Walk through both sorted sides at once. Only a few rows are in memory."""
    result = Subject()
    left, right = _side(source, name), _side(target, name)
    a, b = next(left, None), next(right, None)
    while a is not None or b is not None:
        if a == b:
            result.rows += 1
            a, b = next(left, None), next(right, None)
        elif b is None or (a is not None and a < b):
            result.rows += 1
            result.lost += 1
            if result.lost <= SHOWN:
                result.examples.append(f"only in source: {a}")
            a = next(left, None)
        else:
            result.extra += 1
            if result.extra <= SHOWN:
                result.examples.append(f"only in target: {b}")
            b = next(right, None)
    return result


def _side(connection: Connection, name: str) -> Iterator[str]:
    lines = _sorted(connection, SUBJECTS[name])
    if name != "source rows":
        yield from lines
        return
    before = None
    for line in heapq.merge(lines, _referred(connection)):
        if line != before:  # after ``dedup expand`` an occurrence has both
            yield line
        before = line


def _referred(connection: Connection) -> Iterator[str]:
    """What the full way would have stored for every reference, as the same sorted lines."""
    query = SUBJECTS["source rows"].replace("SELECT e.event_id", "SELECT n.event_id")
    query += " JOIN unnest(%s::text[], %s::bigint[]) AS n (event_id, row_no) USING (row_no)"
    with connection.cursor("referring") as cursor:
        cursor.itersize = 20
        cursor.execute(
            "SELECT p.receipt_id, r.provider, o.payload, b.body FROM ledger.reuse_plan p"
            " JOIN queue.outbox o USING (receipt_id) JOIN ledger.receipt r USING (receipt_id)"
            " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256 WHERE p.active AND p.reused > 0"
            ' ORDER BY p.receipt_id::text COLLATE "C"'
        )
        for receipt_id, provider, work, body in cursor:
            items = adapter_for(provider, work).split(work, body)
            found = references(connection, receipt_id)
            # A damaged position has no name. The comparison must show it, not end.
            events = [
                f"{receipt_id}/{items[n].locator if n < len(items) else f'position {n}'}"
                for n in found
            ]
            lines = connection.execute(
                f"SELECT r::text FROM ({query}) r", [events, list(found.values())]
            )
            yield from sorted(text for (text,) in lines)


def _sorted(connection: Connection, query: str) -> Iterator[str]:
    # As one text: '' and NULL stay apart, and Python sorts it like collation "C".
    with connection.cursor("sorted_side") as cursor:
        cursor.execute(f'SELECT r::text COLLATE "C" FROM ({query}) r ORDER BY 1')
        for (text,) in cursor:
            yield text


def _number(connection: Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    assert row is not None
    return int(row[0])


def _wrong(connection: Connection) -> int:
    """Without the anomalies: those were refused, and they are history."""
    return sum("count" not in f or "stored response" in str(f["problem"])
               for f in verify(connection, Counter()))  # fmt: skip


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
                for name, s in found.subjects.items():
                    print(f"{name}: {s.rows}, only in source {s.lost}, only in target {s.extra}")
                    for example in s.examples:
                        print(f"    {example[:300]}")
                for name, (left, right) in found.checks.items():
                    print(f"must be 0, {name}: source {left}, target {right}")
                for name, (left, right) in found.history.items():
                    print(f"may differ, {name}: source {left}, target {right}")
                return 0 if found.same else 1
            case _:
                print(__doc__)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
