"""The two message formats, and how they map to source rows. Pure, no Kafka here.

raw.v1      relay -> Flink   one source row of a stored response, uninterpreted
results.v1  Flink -> sink    the same message, with Flink's verdict about it

Flink checks the envelope and the time. Which value counts is decided in one
place only, by the Python rules (domain/), whichever way the row came.

A message only claims something about a row. The stored response is what counts:
the sink makes the expected message from it again and accepts nothing else
(review/ADR-004.md).
"""

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any
from uuid import UUID

from tenerife.domain.model import ParsedReadings, QuarantinedRow, Row, SourceRow
from tenerife.providers import cabildo
from tenerife.storage.ledger import StreamKey

SCHEMA = "1"
RAW_TOPIC = "raw.v1"
RESULT_TOPIC = "results.v1"
MAX_ROW_CHARS = 10_000  # a normal row has about 150, Kafka accepts 1 MB


class BadMessage(Exception):
    """Not a message of this contract, or not what the stored response says."""


@dataclass(frozen=True, slots=True)
class Result:
    """What a message claims. Nothing in it is trusted before ``confirm``."""

    receipt_id: UUID
    position: int
    message: dict[str, Any]
    observed_at: str | None  # Flink's reading of the time
    route: str
    late: bool


def time_basis(station: str) -> tzinfo | None:
    return UTC if station in cabildo.PROVEN_UTC else None


def stream_key(work: Mapping[str, str]) -> StreamKey:
    return StreamKey(
        provider=cabildo.PROVIDER,
        station=work["station"],
        sensor=work["sensor"],
        installation="unknown",
        measurement=work["alias"],
        statistic="unknown",
        time_rule=cabildo.TIME_RULE,
    )


def parse(
    work: Mapping[str, str], body: bytes, receipt_id: UUID, received_at: datetime
) -> ParsedReadings:
    """The rows of a stored response, without the detour. Same input, same rows."""
    return cabildo.parse_readings(
        body,
        receipt_id=str(receipt_id),
        station_id=work["station"],
        sensor_id=work["sensor"],
        unit=work["unit"],
        time_basis=time_basis(work["station"]),
        received_at=received_at,
    )


def expected(
    work: Mapping[str, str], body: bytes, receipt_id: UUID, received_at: datetime
) -> list[dict[str, str | None]]:
    """The one right message for every row, by position. ResponseError if there are none."""
    items = cabildo.split_rows(body, work["station"], work["sensor"])
    messages = []
    for index, item in enumerate(items):
        row: str | None = json.dumps(item, ensure_ascii=False)
        if row is not None and len(row) > MAX_ROW_CHARS:
            row = None
        date = item.get("observation_date") if isinstance(item, dict) else None
        messages.append(
            {
                "schema": SCHEMA,
                "event_id": cabildo.event_id(str(receipt_id), index),
                "receipt_id": str(receipt_id),
                "position": str(index),
                "rows": str(len(items)),
                "station": work["station"],
                "sensor": work["sensor"],
                "alias": work["alias"],
                "unit": work["unit"],
                "received_at": received_at.astimezone(UTC).isoformat(),
                "observation_date": date if isinstance(date, str) and len(date) < 100 else None,
                "row": row,
            }
        )
    return messages


def raw_messages(
    work: Mapping[str, str], body: bytes, receipt_id: UUID, received_at: datetime
) -> Iterator[tuple[bytes, bytes]]:
    """(key, value) for every row. Repeating it gives the same bytes."""
    # One key per stream: its rows stay in one partition, in order.
    key = "/".join([cabildo.PROVIDER, work["station"], work["sensor"], work["alias"]])
    for message in expected(work, body, receipt_id, received_at):
        # ASCII only: half a surrogate pair is legal in JSON but has no UTF-8 form.
        yield key.encode(), json.dumps(message).encode()


def read_result(value: bytes | None, partition: int, offset: int) -> Result:
    """Read one message of results.v1, or raise BadMessage."""
    try:
        result: dict[str, Any] = json.loads(value or b"")
        if result["rejected"] is not None:
            raise BadMessage(f"flink: {result['rejected']}")
        message = json.loads(result["message"])
        if message["schema"] != SCHEMA:
            raise BadMessage("unsupported schema")
        return Result(
            receipt_id=UUID(message["receipt_id"]),
            position=int(message["position"]),
            message=message,
            observed_at=result["observed_at"],
            route=f"{RAW_TOPIC}/{result['raw_partition']}/{result['raw_offset']}"
            f" {RESULT_TOPIC}/{partition}/{offset}" + (" late" if result["late"] else ""),
            late=bool(result["late"]),
        )
    except BadMessage:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise BadMessage(f"unreadable: {error!r}"[:500]) from error


def confirm(result: Result, source: Sequence[Mapping[str, str | None]]) -> Row:
    """The row this message stands for, if it says exactly what the response says.

    A damaged message is refused as a whole. It leaves no trace in the ledger, so
    the real one can still take the place.
    """
    if not 0 <= result.position < len(source):
        raise BadMessage(f"position {result.position} of {len(source)} rows")
    right = source[result.position]
    if result.message != right:
        names = sorted(
            name for name in right.keys() | result.message if _differs(name, right, result.message)
        )
        raise BadMessage(f"not what the response says: {', '.join(names)}"[:500])
    row = source_row(right)
    if not isinstance(row, QuarantinedRow):
        at = row.fact.observed_at if isinstance(row, SourceRow) else row.observed_at
        # Two independent readings of the same text. Never pick one silently.
        if not _same_time(result.observed_at, at):
            raise BadMessage(f"time_disagrees: python {at}, flink {result.observed_at}"[:500])
    return row


def source_row(message: Mapping[str, str | None]) -> Row:
    """The meaning of one ``expected`` message."""
    event_id, station, unit = message["event_id"], message["station"], message["unit"]
    received_at = message["received_at"]
    assert event_id and station and unit is not None and received_at
    if message["row"] is None:
        return QuarantinedRow(event_id, "row_too_large", f"over {MAX_ROW_CHARS} characters")
    return cabildo.parse_row(
        event_id,
        json.loads(message["row"]),
        unit,
        time_basis(station),
        datetime.fromisoformat(received_at),
    )


def _differs(name: str, left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return name not in left or name not in right or left[name] != right[name]


def _same_time(text: object, at: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(text)).replace(tzinfo=UTC) == at
    except ValueError:
        return False
