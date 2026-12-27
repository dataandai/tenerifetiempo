"""Point to a stored row instead of storing an identical one again (review/ADR-006.md).

Decided once for each response, before anything of it is sent. A position may point to a
row only if all of this holds, and in any doubt it goes the full way:

* it states a value. Missing and refused positions are always stored,
* same stream (provider, station, sensor, installation, measurement, statistic, time rule),
  same adapter and version, same time of measurement,
* the complete original text is the same, compared as text and not by a checksum: number
  tokens, order, unknown fields, unit, and what stands around the row in the response,
* read again as of its own arrival, it means the same,
* that time has exactly one claim so far. Where the source ever said two things, every
  occurrence is stored in full,
* the row was committed before, and its response arrived no later than this one.

Rows are never changed or deleted, so what was checked stays true without a lock.
"""

import json
import logging
import os
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

import psycopg
from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg.types.multirange import Int4Multirange
from psycopg.types.range import Range

from tenerife.domain.model import MissingRow, Row, SourceRow
from tenerife.domain.reading import JsonConstant, JsonNumber
from tenerife.providers.base import Adapter, ResponseError, SourceItem, UnknownAdapter
from tenerife.providers.registry import adapter_for

from .ledger import StreamKey, content, find_stream

log = logging.getLogger("tenerife.reuse")

SPAN = timedelta(days=10)  # as in the table
NAMES = ("station", "sensor", "alias", "unit")
ANCHORS_KEPT = timedelta(days=30)  # the source is not asked about older days

# The receipts of the active references to a row ``e`` whose fact has the time ``a.observed_at``.
REFERRING = (
    "SELECT u.receipt_id FROM ledger.reuse u WHERE u.active AND u.stream_id = e.stream_id"
    " AND u.last_at BETWEEN a.observed_at AND a.observed_at + interval '10 days'"
    " AND u.first_at <= a.observed_at AND e.row_no = ANY(u.rows)"
)


class Mode(StrEnum):
    OFF = "off"
    SHADOW = "shadow"  # decide and record it, but send everything
    ACTIVE = "active"


class NotPermitted(Exception):
    """The owner has not allowed references in this database."""


def configured(environment: Mapping[str, str] = os.environ) -> Mode:
    """Off unless said otherwise. A misspelt mode is an error, not "off"."""
    return Mode(environment.get("TENERIFE_DEDUP_MODE") or "off")


def require_permit(connection: Connection) -> None:
    if connection.execute("SELECT FROM ledger.reuse_permit LIMIT 1").fetchone() is None:
        raise NotPermitted(
            "TENERIFE_DEDUP_MODE=active, but this database has no permit"
            " (tenerife.storage.dedup permit)"
        )


@dataclass(frozen=True, slots=True)
class Position:
    """One place of a response, read as of its own arrival."""

    key: StreamKey
    row: Row
    original: str


def exact(value: object) -> str:
    """JSON text that is equal only for equal source text, apart from white space."""
    match value:
        case JsonNumber() | JsonConstant():
            return str(value)
        case dict():
            return "{" + ",".join(f"{exact(k)}:{exact(v)}" for k, v in value.items()) + "}"
        case list():
            return "[" + ",".join(map(exact, value)) + "]"
        case _:
            return json.dumps(value)


def original(work: Mapping[str, str], item: SourceItem) -> str:
    names = item.names or work
    whole = item.content if item.record is None else item.record
    return exact([[names[name] for name in NAMES], whole, item.around])


def name_of(adapter: Adapter) -> str:
    return f"{adapter.provider}/{adapter.version}"


def has_repeated_names(body: bytes) -> bool:
    """An object with one name twice: a parser shows only one of the two values."""

    repeated = False

    def pairs(found: list[tuple[str, object]]) -> None:
        nonlocal repeated
        repeated |= len({name for name, _ in found}) < len(found)

    try:
        text = body.decode()
    except UnicodeDecodeError:
        text = body.decode("latin-1")
    json.loads(text, object_pairs_hook=pairs)
    return repeated


def decide(
    connection: Connection,
    mode: Mode,
    receipt_id: UUID,
    received_at: datetime,
    body: bytes,
    adapter: Adapter,
    positions: Callable[[], Sequence[Position]],
) -> frozenset[int]:
    """The positions that need not be sent, because a reference stands for them now.

    The first decision about a response is final, whatever the mode is later.
    """
    with connection.transaction():
        plan = connection.execute(
            "SELECT active FROM ledger.reuse_plan WHERE receipt_id = %s", [receipt_id]
        ).fetchone()
        if plan is not None:
            return frozenset(references(connection, receipt_id)) if plan[0] else frozenset()
    if mode is Mode.OFF:
        return frozenset()
    try:
        return _decide(connection, mode, receipt_id, received_at, body, adapter, positions())
    except psycopg.Error:
        raise
    except Exception as error:  # a fault of this file must not hold up a measurement
        log.error("receipt %s goes the full way: %s", receipt_id, type(error).__name__)
        return frozenset()


def _decide(
    connection: Connection,
    mode: Mode,
    receipt_id: UUID,
    received_at: datetime,
    body: bytes,
    adapter: Adapter,
    positions: Sequence[Position],
) -> frozenset[int]:
    kept: Counter[str] = Counter()
    chosen: dict[int, dict[int, tuple[datetime, int]]] = {}
    with connection.transaction():
        if has_repeated_names(body):
            kept["repeated_name"] = len(positions)
        else:
            by_stream: dict[StreamKey, dict[int, Position]] = {}
            for index, position in enumerate(positions):
                if isinstance(position.row, SourceRow):
                    by_stream.setdefault(position.key, {})[index] = position
                else:
                    missing = isinstance(position.row, MissingRow)
                    kept["missing" if missing else "quarantined"] += 1
            origins = Origins(connection)
            for key, asked in by_stream.items():
                stream_id = find_stream(connection, key)
                if stream_id is None:
                    kept["new"] += len(asked)
                    continue
                found = _find(
                    connection, stream_id, receipt_id, received_at, adapter, asked, origins, kept
                )
                times = [at for at, _ in found.values()]
                if found and max(times) - min(times) > SPAN:
                    kept["span"] += len(found)
                elif found:
                    chosen[stream_id] = found
        reused = sum(map(len, chosen.values()))
        # Another relay may have been faster: then its decision counts.
        done = connection.execute(
            "INSERT INTO ledger.reuse_plan (receipt_id, active, adapter, positions, reused, kept)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [
                receipt_id,
                mode is Mode.ACTIVE,
                name_of(adapter),
                len(positions),
                reused,
                Jsonb(dict(kept)),
            ],
        )
        if done.rowcount == 1:
            for stream_id, found in sorted(chosen.items()):
                times = [at for at, _ in found.values()]
                connection.execute(
                    "INSERT INTO ledger.reuse"
                    " (receipt_id, stream_id, active, first_at, last_at, positions, rows)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [
                        receipt_id,
                        stream_id,
                        mode is Mode.ACTIVE,
                        min(times),
                        max(times),
                        _ranges(found),
                        [row_no for _, (_, row_no) in sorted(found.items())],
                    ],
                )
    # What is recorded and committed counts, not what was calculated here.
    return frozenset(references(connection, receipt_id))


def _find(
    connection: Connection,
    stream_id: int,
    receipt_id: UUID,
    received_at: datetime,
    adapter: Adapter,
    asked: Mapping[int, Position],
    origins: "Origins",
    kept: Counter[str],
) -> dict[int, tuple[datetime, int]]:
    """Position -> time and number of the identical row."""
    times = {index: _time(position.row) for index, position in asked.items()}
    wanted = sorted(set(times.values()))
    claims: dict[datetime, int] = dict(
        connection.execute(
            "SELECT observed_at, count(*) FROM ledger.assertion"
            " WHERE stream_id = %s AND observed_at = ANY(%s) GROUP BY observed_at",
            [stream_id, wanted],
        ).fetchall()
    )
    single = [at for at, count in claims.items() if count == 1]
    anchors = _anchors(connection, stream_id, single)
    if absent := [at for at in single if at not in anchors]:
        _add_anchors(connection, stream_id, absent, origins)
        anchors = _anchors(connection, stream_id, single)
    found = {}
    for index, position in asked.items():
        at = times[index]
        if at not in claims:
            reason = "new"
        elif claims[at] > 1:
            reason = "several_claims"
        elif (anchor := anchors.get(at)) is None:
            reason = "no_anchor"
        elif anchor.receipt_id == receipt_id:
            reason = "own"
        elif anchor.adapter != name_of(adapter):
            reason = "other_adapter"
        elif anchor.received_at > received_at:
            reason = "arrived_later"
        elif anchor.content != content(position.row):
            reason = "other_meaning"
        elif anchor.original != position.original:
            reason = "other_text"
        else:
            found[index] = (at, anchor.row_no)
            continue
        kept[reason] += 1
    return found


@dataclass(frozen=True, slots=True)
class Anchor:
    row_no: int
    receipt_id: UUID
    received_at: datetime
    adapter: str
    original: str
    content: str


def _anchors(
    connection: Connection, stream_id: int, times: Sequence[datetime]
) -> dict[datetime, Anchor]:
    return {
        at: Anchor(row_no, UUID(event_id.partition("/")[0]), *rest)
        for at, row_no, event_id, *rest in connection.execute(
            "SELECT n.observed_at, n.row_no, e.event_id, n.received_at, n.adapter, n.original,"
            " e.content FROM projection.anchor n JOIN ledger.source_row e USING (row_no)"
            " WHERE n.stream_id = %s AND n.observed_at = ANY(%s) AND e.stream_id = n.stream_id",
            [stream_id, times],
        )
    }


def _add_anchors(
    connection: Connection, stream_id: int, times: Sequence[datetime], origins: "Origins"
) -> None:
    """The first stored row of each time, with its text from its own stored response."""
    rows = connection.execute(
        "SELECT a.observed_at, e.row_no, e.event_id FROM ledger.assertion a"
        " CROSS JOIN LATERAL (SELECT row_no, event_id FROM ledger.source_row"
        "  WHERE assertion_id = a.assertion_id ORDER BY row_no LIMIT 1) e"
        " WHERE a.stream_id = %s AND a.observed_at = ANY(%s)",
        [stream_id, times],
    ).fetchall()
    new = []
    for at, row_no, event_id in rows:
        if (origin := origins.of(event_id)) is not None:
            new.append((stream_id, at, row_no, origin.received_at, origin.adapter, origin.text))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO projection.anchor"
            " (stream_id, observed_at, row_no, received_at, adapter, original)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            new,
        )


@dataclass(frozen=True, slots=True)
class Origin:
    received_at: datetime
    adapter: str
    text: str


class Origins:
    """The original text of stored rows, from the stored responses. Keeps the last ones."""

    KEPT = 300

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._responses: dict[str, dict[str, Origin]] = {}

    def of(self, event_id: str) -> Origin | None:
        receipt, _, locator = event_id.partition("/")
        if receipt not in self._responses:
            if len(self._responses) >= self.KEPT:
                del self._responses[next(iter(self._responses))]
            self._responses[receipt] = self._read(receipt)
        return self._responses[receipt].get(locator)

    def _read(self, receipt: str) -> dict[str, Origin]:
        row = self._connection.execute(
            "SELECT r.provider, o.payload, r.received_at, b.body FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id)"
            " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256 WHERE o.receipt_id = %s",
            [receipt],
        ).fetchone()
        if row is None:
            return {}
        provider, work, received_at, body = row
        try:
            adapter = adapter_for(provider, work)
            items = adapter.split(work, body)
            if has_repeated_names(body):
                return {}
        except (ResponseError, UnknownAdapter):
            return {}
        name = name_of(adapter)
        return {item.locator: Origin(received_at, name, original(work, item)) for item in items}


def forget_old_anchors(connection: Connection) -> int:
    return connection.execute(
        "DELETE FROM projection.anchor WHERE observed_at < clock_timestamp() - %s", [ANCHORS_KEPT]
    ).rowcount


def references(connection: Connection, receipt_id: UUID, active: bool = True) -> dict[int, int]:
    """Position -> number of the row that stands for it."""
    result: dict[int, int] = {}
    for positions, rows in connection.execute(
        "SELECT positions, rows FROM ledger.reuse WHERE receipt_id = %s AND active = %s",
        [receipt_id, active],
    ):
        result |= zip(_indexes(positions), rows, strict=True)
    return result


def broken(
    connection: Connection,
    receipt_id: UUID,
    received_at: datetime,
    found: Mapping[int, int],
    rows: Sequence[tuple[StreamKey, Row]],
) -> dict[int, str]:
    """By position, the references that do not lead to a stored row with the same meaning."""
    if not found:
        return {}
    stored = {
        row_no: (StreamKey(*owner), text, event_id, at)
        for row_no, text, event_id, at, *owner in connection.execute(
            "SELECT e.row_no, e.content, e.event_id, r.received_at, s.provider, s.station,"
            " s.sensor, s.installation, s.measurement, s.statistic, s.time_rule"
            " FROM ledger.source_row e JOIN ledger.stream s USING (stream_id)"
            " JOIN ledger.receipt r ON r.receipt_id = split_part(e.event_id, '/', 1)::uuid"
            " WHERE e.row_no = ANY(%s)",
            [sorted(set(found.values()))],
        )
    }
    wrong = {}
    for position, row_no in found.items():
        if not 0 <= position < len(rows):
            wrong[position] = f"a reference for position {position} of {len(rows)}"
            continue
        key, row = rows[position]
        if (base := stored.get(row_no)) is None:
            wrong[position] = f"points to row {row_no}, which is not in the ledger"
        elif base[0] != key:
            wrong[position] = f"points to row {row_no} of another stream: {base[0]}"
        elif base[1] != content(row):
            wrong[position] = f"row {row_no} says {base[1]}, the response says {content(row)}"
        elif base[2].startswith(f"{receipt_id}/") or base[3] > received_at:
            wrong[position] = f"row {row_no} is not from an earlier response"
    return wrong


def _time(row: Row) -> datetime:
    assert isinstance(row, SourceRow)
    return row.fact.observed_at.astimezone(UTC)


def _ranges(positions: Iterable[int]) -> Int4Multirange:
    joined: list[list[int]] = []
    for position in sorted(positions):
        if joined and joined[-1][1] == position:
            joined[-1][1] = position + 1
        else:
            joined.append([position, position + 1])
    return Int4Multirange([Range(start, end) for start, end in joined])


def _indexes(positions: Iterable[Range[Any]]) -> list[int]:
    return [index for part in positions for index in range(part.lower or 0, part.upper or 0)]
