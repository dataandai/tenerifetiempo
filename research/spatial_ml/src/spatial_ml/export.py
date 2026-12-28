"""Read-only export from the ledger. The only module that knows the backend.

The decision log already says who won. Nothing here looks at raw messages.
"""

import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection, IsolationLevel
from tenerife.providers import cabildo
from tenerife.providers.stations import STATIONS

from .snapshot import (
    AS_KNOWN,
    CUTOFF,
    RETROSPECTIVE,
    STEP,
    WINDOW,
    DecisionRow,
    Snapshot,
    SnapshotError,
    Station,
    on_grid,
    select,
    stamp,
    write,
)

TERMS = (
    "Cabildo de Tenerife, datos.tenerife.es. Station catalogue CC BY. The licence of the"
    " measurement API is not separately proven (docs/discovery.md): local use, name the source"
)
# How long before the cut-off a live snapshot is taken.
MARGIN = timedelta(seconds=15)

QUERY = """
SELECT s.provider, s.station, s.sensor, d.stream_id, d.seq, d.observed_at, d.recorded_at,
       d.state, d.value_text, d.unit, d.rule_version,
       coalesce(v.evidence, ''), v.first_received_at
FROM ledger.stream s
JOIN ledger.decision d USING (stream_id)
LEFT JOIN LATERAL (
    SELECT string_agg(DISTINCT g.assertion_id::text, ' ') AS evidence,
           min(r.received_at) AS first_received_at
    FROM ledger.decision_evidence g
    LEFT JOIN ledger.source_row e USING (assertion_id)
    LEFT JOIN ledger.receipt r ON r.receipt_id = split_part(e.event_id, '/', 1)::uuid
    WHERE (g.stream_id, g.seq) = (d.stream_id, d.seq)
) v ON true
WHERE s.provider = %(provider)s AND s.measurement = 'TEMP'
  AND d.observed_at > %(after)s AND d.observed_at <= %(until)s
  AND d.recorded_at <= %(limit)s
ORDER BY d.stream_id, d.seq
"""


def stations() -> list[Station]:
    return [
        Station(
            provider=s.provider,
            station=s.source_id,
            name=s.source_name,
            municipality=s.municipality or "",
            longitude=s.longitude,
            latitude=s.latitude,
            altitude_m=s.altitude_m or "",
            clock_proven=s.clock_proven,
            has_sensor="TEMP" in s.sensors,
        )
        for s in STATIONS.values()
        if s.provider == cabildo.PROVIDER
    ]


def connect(url: str) -> Connection:
    """The server itself refuses any writing on this connection."""
    connection = psycopg.connect(
        url,
        autocommit=True,
        options="-c timezone=UTC -c default_transaction_read_only=on -c statement_timeout=300s",
    )
    connection.isolation_level = IsolationLevel.REPEATABLE_READ
    connection.read_only = True
    return connection


def _clock(connection: Connection) -> datetime:
    row = connection.execute("SELECT clock_timestamp()").fetchone()
    assert row is not None
    found: datetime = row[0]
    return found.astimezone(UTC)


def _decisions(
    connection: Connection, first: datetime, last: datetime, limit: datetime
) -> list[DecisionRow]:
    found: list[tuple[Any, ...]] = connection.execute(
        QUERY,
        {
            "provider": cabildo.PROVIDER,
            "after": first - WINDOW,
            "until": last,
            "limit": limit,
        },
    ).fetchall()
    return [DecisionRow(*row) for row in found]


def retrospective(
    connection: Connection,
    target: Path,
    times: Sequence[datetime],
    known: str | datetime,
    cutoff: timedelta = CUTOFF,
) -> Snapshot:
    """``known``: "cutoff" keeps to what was recorded by T + ``cutoff``, a time to that time.

    A record's time is a little before its commit, so even "cutoff" proves nothing about
    what could be read then. Hence never "as known".
    """
    if not times:
        raise SnapshotError("no T")
    with connection.transaction():
        # The first statement fixes what this transaction sees.
        now = _clock(connection)
        if isinstance(known, datetime) and known > now:
            raise SnapshotError("the limit of knowledge is in the future")
        if max(times) + cutoff > now:
            raise SnapshotError("the last T is not over yet")
        found = _decisions(
            connection, min(times), max(times), known if isinstance(known, datetime) else now
        )
    by_time: dict[datetime, list[DecisionRow]] = {}
    for d in found:
        by_time.setdefault(d.observed_at, []).append(d)
    observed = sorted(by_time)
    rows = []
    listed = stations()
    for t in sorted(set(times)):
        near = [d for at in observed if t - WINDOW < at <= t for d in by_time[at]]
        limit = t + cutoff if known == "cutoff" else known
        assert isinstance(limit, datetime)
        rows += select(t, limit, listed, near, cutoff)
    return write(
        target,
        origin="ledger",
        mode=RETROSPECTIVE,
        knowledge=known if isinstance(known, str) else stamp(known),
        stations=listed,
        rows=rows,
        source_terms=TERMS,
        extra={"exported_at": stamp(now)},
        cutoff=cutoff,
    )


def as_known(connection: Connection, folder: Path) -> Snapshot:
    """Wait until just before the next cut-off and keep what can be read then.

    All of it was committed before the clock was read, and that was before the cut-off.
    """
    now = _clock(connection)
    t = datetime.fromtimestamp(now.timestamp() // 600 * 600, UTC)
    if now > t + CUTOFF - MARGIN:
        t += STEP
    time.sleep(max(0.0, (t + CUTOFF - MARGIN - now).total_seconds()))
    with connection.transaction():
        seen = _clock(connection)
        if not t <= seen <= t + CUTOFF or not on_grid(t):
            raise SnapshotError(f"missed the cut-off of {stamp(t)}, nothing kept")
        found = _decisions(connection, t, t, seen)
    listed = stations()
    return write(
        folder / f"{t:%Y%m%dT%H%MZ}",
        origin="ledger",
        mode=AS_KNOWN,
        knowledge=stamp(seen),
        stations=listed,
        rows=select(t, seen, listed, found),
        source_terms=TERMS,
    )
