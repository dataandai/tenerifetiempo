"""What the API may show. Read-only: no rule about values lives here, except hiding."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg import Connection, IsolationLevel
from psycopg.rows import class_row

from tenerife.domain.day import Missing, Point, Summary, summarise
from tenerife.domain.freshness import FRESH, Freshness, freshness

from .reuse import REFERRING

_ID = re.compile(r"([1-9][0-9]{0,17})-([0-9]{8}T[0-9]{6}Z)")

# When the first response stating the accepted claim had fully arrived. A conflict has none.
_RECEIVED = """(SELECT min(r.received_at) FROM ledger.assertion a
    -- Without the references: they never point to a later response.
    JOIN ledger.source_row e USING (assertion_id)
    JOIN ledger.receipt r ON r.receipt_id = split_part(e.event_id, '/', 1)::uuid
    WHERE (a.stream_id, a.observed_at, a.status) = (o.stream_id, o.observed_at, o.state)
    AND (a.value_text, a.unit) IS NOT DISTINCT FROM (o.value_text, o.unit))"""


def snapshot_reads(connection: Connection) -> None:
    """All statements of one transaction see the same moment of the database."""
    connection.isolation_level = IsolationLevel.REPEATABLE_READ


def observation_id(stream_id: int, observed_at: datetime) -> str:
    """Names the measurement, not a version of it, so it survives a correction."""
    return f"{stream_id}-{observed_at.astimezone(UTC):%Y%m%dT%H%M%SZ}"


def parse_id(text: str) -> tuple[int, datetime] | None:
    if (match := _ID.fullmatch(text)) is None:
        return None
    try:
        at = datetime.strptime(match[2], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return int(match[1]), at


@dataclass(frozen=True, slots=True)
class Latest:
    stream_id: int
    observation_id: str
    sensor: str
    measurement: str
    value_text: str | None
    unit: str | None
    observed_at: datetime
    received_at: datetime | None
    as_of: datetime
    state: str
    freshness: Freshness
    source_empty_at: datetime | None  # the source has later rows, without a value
    source: str
    projection_version: int


def station_latest(
    connection: Connection, provider: str, station: str, as_of: datetime
) -> list[Latest]:
    return latest(connection, provider, as_of, [station]).get(station, [])


def latest(
    connection: Connection,
    provider: str,
    as_of: datetime,
    stations: list[str],
    measurement: str | None = None,
) -> dict[str, list[Latest]]:
    """station -> the newest decision of every measurement, or of one, from one statement.

    A replaced sensor starts a new stream. Only the one measured last is current.
    """
    rows = connection.execute(
        "SELECT s.stream_id, s.sensor, s.measurement, o.value_text, o.unit, o.observed_at,"
        f" o.state, s.seq, s.station, {_RECEIVED},"
        " (SELECT max((m.content::jsonb->>1)::timestamptz) FROM ledger.source_row m"
        "  WHERE m.stream_id = s.stream_id AND m.outcome = 'missing'"
        "  AND m.recorded_at > %(as_of)s - interval '1 day')"
        " FROM (SELECT DISTINCT ON (station, measurement) * FROM ledger.stream"
        "  JOIN projection.stream_head USING (stream_id)"
        "  WHERE provider = %(provider)s AND station = ANY(%(stations)s)"
        "  AND measurement = coalesce(%(measurement)s, measurement)"
        "  AND latest_observed_at IS NOT NULL"
        "  ORDER BY station, measurement, latest_observed_at DESC, stream_id DESC) s"
        " JOIN projection.observation o"
        "  ON (o.stream_id, o.observed_at) = (s.stream_id, s.latest_observed_at)"
        " ORDER BY s.measurement",
        {
            "provider": provider,
            "stations": stations,
            "measurement": measurement,
            "as_of": as_of,
        },
    ).fetchall()
    result: dict[str, list[Latest]] = {}
    for row in rows:
        stream_id, sensor, measured, text, unit, at, state, seq, station, received_at, empty = row
        age = freshness(at, as_of)
        shown = age in (Freshness.FRESH, Freshness.OLDER)
        result.setdefault(station, []).append(
            Latest(
                stream_id=stream_id,
                observation_id=observation_id(stream_id, at),
                sensor=sensor,
                measurement=measured,
                value_text=text if shown else None,
                unit=unit if shown else None,
                observed_at=at,
                received_at=received_at,
                as_of=as_of,
                state=state,
                freshness=age,
                source_empty_at=empty if empty is not None and empty > at else None,
                source=provider,
                projection_version=seq,
            )
        )
    return result


@dataclass(frozen=True, slots=True)
class Measured:
    observation_id: str
    observed_at: datetime
    state: str
    value_text: str | None
    unit: str | None


@dataclass(frozen=True, slots=True)
class History:
    """Every decision in [start, end) up to ``as_of``, in time order. Age hides nothing."""

    stream_id: int
    measurement: str
    start: datetime
    end: datetime
    as_of: datetime
    projection_version: int
    points: list[Measured]
    missing: list[Missing]
    complete: bool
    lowest: Measured | None
    highest: Measured | None


def history(
    connection: Connection,
    provider: str,
    station: str,
    stream_id: int,
    window: tuple[datetime, datetime],
    as_of: datetime,
    step: timedelta,
    delay: timedelta = FRESH,
) -> History | None:
    """None: this station has no such stream. Call it inside one transaction."""
    start, end = window
    found = connection.execute(
        "SELECT s.measurement, h.seq FROM ledger.stream s"
        " JOIN projection.stream_head h USING (stream_id)"
        " WHERE (s.provider, s.station, s.stream_id) = (%s, %s, %s)",
        [provider, station, stream_id],
    ).fetchone()
    if found is None:
        return None
    with connection.cursor(row_factory=class_row(Point)) as cursor:
        points = cursor.execute(
            "SELECT observed_at, state, value_text, unit, value_number AS number"
            " FROM projection.observation WHERE stream_id = %s"
            " AND observed_at >= %s AND observed_at < %s AND observed_at <= %s"
            " ORDER BY observed_at",
            [stream_id, start, end, as_of],
        ).fetchall()
    # A row cannot be recorded before the time it speaks about, so this uses the index.
    empty = {
        at
        for (at,) in connection.execute(
            "SELECT DISTINCT at FROM (SELECT (content::jsonb->>1)::timestamptz AS at"
            "  FROM ledger.source_row WHERE stream_id = %s AND outcome = 'missing'"
            "  AND recorded_at >= %s - interval '1 day') m WHERE at >= %s AND at < %s",
            [stream_id, start, start, end],
        )
    }
    summary: Summary = summarise(points, empty, start, end, as_of, step, delay)

    def measured(point: Point | None) -> Measured | None:
        if point is None:
            return None
        return Measured(
            observation_id(stream_id, point.observed_at),
            point.observed_at,
            point.state,
            point.value_text,
            point.unit,
        )

    return History(
        stream_id=stream_id,
        measurement=found[0],
        start=start,
        end=end,
        as_of=as_of,
        projection_version=found[1],
        points=[m for p in points if (m := measured(p)) is not None],
        missing=summary.missing,
        complete=summary.complete,
        lowest=measured(summary.lowest),
        highest=measured(summary.highest),
    )


@dataclass(frozen=True, slots=True)
class Change:
    projection_version: int
    state: str
    value_text: str | None
    unit: str | None
    rule_version: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class Claim:
    status: str
    value_text: str | None
    unit: str | None
    first_received_at: datetime
    last_received_at: datetime
    responses: int


@dataclass(frozen=True, slots=True)
class Observation:
    """One measurement time with its evidence. History: age hides nothing here."""

    observation_id: str
    stream_id: int
    source: str
    station: str
    sensor: str
    measurement: str
    observed_at: datetime
    time_rule: str
    state: str
    value_text: str | None
    unit: str | None
    changes: list[Change]
    claims: list[Claim]


def observation(connection: Connection, stream_id: int, at: datetime) -> Observation | None:
    if connection.isolation_level is not IsolationLevel.REPEATABLE_READ:
        raise ValueError("observation() reads several statements, use snapshot_reads()")
    with connection.transaction():
        found = connection.execute(
            "SELECT s.provider, s.station, s.sensor, s.measurement, o.observed_at, s.time_rule,"
            " o.state, o.value_text, o.unit FROM projection.observation o"
            " JOIN ledger.stream s USING (stream_id)"
            " WHERE (o.stream_id, o.observed_at) = (%s, %s)",
            [stream_id, at],
        ).fetchone()
        if found is None:
            return None
        with connection.cursor(row_factory=class_row(Change)) as cursor:
            changes = cursor.execute(
                "SELECT seq AS projection_version, state, value_text, unit, rule_version,"
                " recorded_at FROM ledger.decision"
                " WHERE (stream_id, observed_at) = (%s, %s) ORDER BY seq",
                [stream_id, at],
            ).fetchall()
        with connection.cursor(row_factory=class_row(Claim)) as cursor:
            claims = cursor.execute(
                "SELECT a.status, a.value_text, a.unit, min(r.received_at) AS first_received_at,"
                " max(r.received_at) AS last_received_at,"
                " count(DISTINCT r.receipt_id) AS responses FROM ledger.assertion a"
                " JOIN ledger.source_row e USING (assertion_id) CROSS JOIN LATERAL"
                "  (SELECT split_part(e.event_id, '/', 1)::uuid AS receipt_id"
                f"  UNION ALL {REFERRING}) said"
                " JOIN ledger.receipt r USING (receipt_id)"
                " WHERE (a.stream_id, a.observed_at) = (%s, %s)"
                " GROUP BY a.assertion_id ORDER BY first_received_at, a.assertion_id",
                [stream_id, at],
            ).fetchall()
    return Observation(
        observation_id=observation_id(stream_id, at),
        stream_id=stream_id,
        source=found[0],
        station=found[1],
        sensor=found[2],
        measurement=found[3],
        observed_at=found[4],
        time_rule=found[5],
        state=found[6],
        value_text=found[7],
        unit=found[8],
        changes=changes,
        claims=claims,
    )
