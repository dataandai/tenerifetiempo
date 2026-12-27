"""Write source rows and decisions of one stream in one short transaction."""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import astuple, dataclass, fields
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg import Connection, IsolationLevel

from tenerife.domain.decide import decide
from tenerife.domain.model import (
    Decision,
    DecisionState,
    Fact,
    FactStatus,
    MissingRow,
    ParsedReadings,
    QuarantinedRow,
    ReportedValue,
    Row,
    SourceRow,
)

RULE_VERSION = "decide-v1"

type View = dict[datetime, Decision]


@dataclass(frozen=True, slots=True)
class StreamKey:
    """What exactly is measured. A different meaning is a different stream."""

    provider: str
    station: str
    sensor: str
    installation: str
    measurement: str
    statistic: str
    time_rule: str


@dataclass(frozen=True, slots=True)
class Recorded:
    """Each distinct delivered row is new, repeated or an anomaly."""

    stream_id: int
    new_rows: int
    repeated_rows: int
    anomalies: int
    decisions: int


def connect(url: str) -> Connection:
    """Autocommit: a lone SELECT never leaves a transaction open behind it."""
    connection = psycopg.connect(
        url, autocommit=True, options="-c timezone=UTC -c lock_timeout=10s"
    )
    # record() must see, after the lock, what the previous writer committed.
    connection.isolation_level = IsolationLevel.READ_COMMITTED
    return connection


def record(
    connection: Connection,
    key: StreamKey,
    readings: ParsedReadings,
    routes: Mapping[str, str] | None = None,
) -> Recorded:
    """Store the rows, then the decisions they change. All of it or nothing.

    ``routes`` says, by event_id, which way a row came. It has no influence.
    """
    if connection.isolation_level is not IsolationLevel.READ_COMMITTED:
        raise ValueError("record() needs a READ COMMITTED connection, use connect()")
    with connection.transaction():
        stream_id = lock_stream(connection, key)
        # Separate statement on purpose: a fresh snapshot, taken after the lock.
        delivered = _distinct([*readings.rows, *readings.missing, *readings.quarantined])
        stored = {
            event_id: (owner, content)
            for event_id, owner, content in connection.execute(
                "SELECT event_id, stream_id, content FROM ledger.source_row"
                " WHERE event_id = ANY(%s)",
                [[event_id for event_id, _ in delivered]],
            )
        }
        first = dict(stored)
        new: dict[str, tuple[str, Row]] = {}
        anomalies: list[tuple[str, int, str]] = []
        for (event_id, content), row in delivered.items():
            if first.setdefault(event_id, (stream_id, content)) != (stream_id, content):
                anomalies.append((event_id, stream_id, content))
            elif event_id not in stored:
                new[event_id] = (content, row)

        facts = {row.fact for _, row in new.values() if isinstance(row, SourceRow)}
        assertions = _store_facts(connection, stream_id, facts)
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ledger.source_row"
                " (event_id, stream_id, outcome, assertion_id, content, route)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (
                        event_id,
                        stream_id,
                        *_outcome(row, assertions),
                        content,
                        (routes or {}).get(event_id),
                    )
                    for event_id, (content, row) in sorted(new.items())
                ],
            )
            cursor.executemany(
                "INSERT INTO ledger.anomaly (event_id, stream_id, content)"
                " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                anomalies,
            )
        decisions = _store_decisions(connection, stream_id, assertions)
        return Recorded(
            stream_id=stream_id,
            new_rows=len(new),
            repeated_rows=len(delivered) - len(new) - len(anomalies),
            anomalies=len(anomalies),
            decisions=decisions,
        )


def current(
    connection: Connection, stream_id: int, window: tuple[datetime, datetime] | None = None
) -> View:
    """The projection of every known time or of a half-open window, from one statement."""
    start, end = window or (None, None)
    return _view(
        connection.execute(
            "SELECT observed_at, state, value_text, unit FROM projection.observation"
            " WHERE stream_id = %s AND observed_at >= coalesce(%s::timestamptz, '-infinity')"
            " AND observed_at < coalesce(%s::timestamptz, 'infinity')",
            [stream_id, start, end],
        )
    )


def latest(connection: Connection, stream_id: int) -> tuple[datetime, Decision] | None:
    view = _view(
        connection.execute(
            "SELECT o.observed_at, o.state, o.value_text, o.unit FROM projection.stream_head h"
            " JOIN projection.observation o ON (o.stream_id, o.observed_at)"
            " = (h.stream_id, h.latest_observed_at) WHERE h.stream_id = %s",
            [stream_id],
        )
    )
    return next(iter(view.items()), None)


def known_at(connection: Connection, stream_id: int, seq: int) -> View:
    """What the projection said right after decision ``seq``, from the log alone."""
    return _view(
        connection.execute(
            "SELECT DISTINCT ON (observed_at) observed_at, state, value_text, unit"
            " FROM ledger.decision WHERE stream_id = %s AND seq <= %s"
            " ORDER BY observed_at, seq DESC",
            [stream_id, seq],
        )
    )


def facts_by_time(
    connection: Connection, stream_id: int, times: Sequence[datetime] | None = None
) -> dict[datetime, dict[Fact, int]]:
    """Every stored fact with its assertion_id, for the given times or for all."""
    result: defaultdict[datetime, dict[Fact, int]] = defaultdict(dict)
    for assertion_id, at, status, text, unit, revision in connection.execute(
        "SELECT assertion_id, observed_at, status, value_text, unit, revision"
        " FROM ledger.assertion"
        " WHERE stream_id = %s AND (%s::timestamptz[] IS NULL OR observed_at = ANY(%s))",
        [stream_id, times, times],
    ):
        value = None if text is None else ReportedValue(text, unit)
        fact = Fact(at.astimezone(UTC), FactStatus(status), value, revision)
        result[fact.observed_at][fact] = assertion_id
    return dict(result)


def differences(connection: Connection, key: StreamKey, rows: Sequence[Row]) -> dict[str, str]:
    """By event_id, where the ledger does not hold exactly ``rows`` in this stream."""
    stored = {
        event_id: (StreamKey(*owner), content)
        for event_id, content, *owner in connection.execute(
            "SELECT e.event_id, e.content, s.provider, s.station, s.sensor, s.installation,"
            " s.measurement, s.statistic, s.time_rule"
            " FROM ledger.source_row e JOIN ledger.stream s USING (stream_id)"
            " WHERE e.event_id = ANY(%s)",
            [[row.event_id for row in rows]],
        )
    }
    result = {}
    for row in rows:
        if (found := stored.get(row.event_id)) is None:
            result[row.event_id] = "not in the ledger"
        elif found[0] != key:
            result[row.event_id] = f"in another stream: {found[0]}"
        elif found[1] != content(row):
            result[row.event_id] = f"stored {found[1]}, the response says {content(row)}"
    return result


def find_stream(connection: Connection, key: StreamKey) -> int | None:
    row = connection.execute(
        "SELECT stream_id FROM ledger.stream WHERE (provider, station, sensor, installation,"
        " measurement, statistic, time_rule) = (%s, %s, %s, %s, %s, %s, %s)",
        astuple(key),
    ).fetchone()
    return None if row is None else row[0]


def lock_stream(connection: Connection, key: StreamKey) -> int:
    """Create the stream if needed and hold its writer lock until the transaction ends."""
    columns = [field.name for field in fields(key)]
    values = astuple(key)
    connection.execute(
        f"INSERT INTO ledger.stream ({', '.join(columns)})"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        values,
    )
    stream_id = find_stream(connection, key)
    assert stream_id is not None
    connection.execute(
        "INSERT INTO projection.stream_head (stream_id) VALUES (%s) ON CONFLICT DO NOTHING",
        [stream_id],
    )
    connection.execute(
        "SELECT 1 FROM projection.stream_head WHERE stream_id = %s FOR UPDATE", [stream_id]
    )
    return stream_id


def _distinct(rows: Iterable[Row]) -> dict[tuple[str, str], Row]:
    return {(row.event_id, content(row)): row for row in rows}


def content(row: Row) -> str:
    """The identity of a delivery: same event_id must always mean this same text."""
    match row:
        case SourceRow(fact=fact):
            parts: list[Any] = [
                "fact",
                fact.observed_at.isoformat(),
                fact.status.value,
                fact.value.text if fact.value else None,
                fact.value.unit if fact.value else None,
                fact.revision,
            ]
        case MissingRow():
            parts = ["missing", row.observed_at.isoformat()]
        case QuarantinedRow():
            parts = ["quarantined", row.code, row.detail]
    return json.dumps(parts)  # ASCII only, so PostgreSQL accepts any source text


def _outcome(row: Row, assertions: dict[datetime, dict[Fact, int]]) -> tuple[str, int | None]:
    match row:
        case SourceRow(fact=fact):
            return "fact", assertions[fact.observed_at][fact]
        case MissingRow():
            return "missing", None
        case QuarantinedRow():
            return "quarantined", None


def _store_facts(
    connection: Connection, stream_id: int, facts: set[Fact]
) -> dict[datetime, dict[Fact, int]]:
    """Insert unseen facts and return all facts of the touched times."""
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO ledger.assertion"
            " (stream_id, observed_at, status, value_text, value_number, unit, revision)"
            " VALUES (%s, %s, %s, %s, %s::numeric, %s, %s) ON CONFLICT DO NOTHING",
            [
                (
                    stream_id,
                    fact.observed_at,
                    fact.status.value,
                    fact.value.text if fact.value else None,
                    fact.value.text if fact.value else None,
                    fact.value.unit if fact.value else None,
                    fact.revision,
                )
                for fact in facts
            ],
        )
    return facts_by_time(connection, stream_id, sorted({fact.observed_at for fact in facts}))


def _store_decisions(
    connection: Connection, stream_id: int, assertions: dict[datetime, dict[Fact, int]]
) -> int:
    before = _view(
        connection.execute(
            "SELECT observed_at, state, value_text, unit FROM projection.observation"
            " WHERE stream_id = %s AND observed_at = ANY(%s)",
            [stream_id, list(assertions)],
        )
    )
    after = {at: decide(facts.keys()) for at, facts in sorted(assertions.items())}
    changed = [(at, decision) for at, decision in after.items() if before.get(at) != decision]
    if not changed:
        return 0
    head = connection.execute(
        "SELECT seq FROM projection.stream_head WHERE stream_id = %s", [stream_id]
    ).fetchone()
    assert head is not None
    numbered = list(enumerate(changed, start=head[0] + 1))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO ledger.decision"
            " (stream_id, seq, observed_at, state, value_text, unit, rule_version)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [(stream_id, seq, at, *_columns(d), RULE_VERSION) for seq, (at, d) in numbered],
        )
        cursor.executemany(
            "INSERT INTO ledger.decision_evidence (stream_id, seq, assertion_id)"
            " VALUES (%s, %s, %s)",
            [
                (stream_id, seq, assertion_id)
                for seq, (at, _) in numbered
                for assertion_id in assertions[at].values()
            ],
        )
        cursor.executemany(
            "INSERT INTO projection.observation"
            " (stream_id, observed_at, seq, state, value_text, unit, value_number)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s::numeric)"
            " ON CONFLICT (stream_id, observed_at) DO UPDATE SET"
            " (seq, state, value_text, unit, value_number)"
            " = (EXCLUDED.seq, EXCLUDED.state, EXCLUDED.value_text, EXCLUDED.unit,"
            " EXCLUDED.value_number)",
            [
                (stream_id, at, seq, *_columns(d), d.value.text if d.value else None)
                for seq, (at, d) in numbered
            ],
        )
    connection.execute(
        "UPDATE projection.stream_head SET seq = %s,"
        " latest_observed_at = greatest(latest_observed_at, %s) WHERE stream_id = %s",
        [numbered[-1][0], max(after), stream_id],
    )
    return len(changed)


def _columns(decision: Decision) -> tuple[str, str | None, str | None]:
    value = decision.value
    return decision.state.value, value.text if value else None, value.unit if value else None


def _view(rows: Iterable[tuple[Any, ...]]) -> View:
    return {
        at.astimezone(UTC): Decision(
            DecisionState(state), None if text is None else ReportedValue(text, unit)
        )
        for at, state, text, unit in rows
    }
