"""The two message formats, and how they map to source rows. Pure, no Kafka here.

raw.v1      relay -> Flink   one source row of a stored response, uninterpreted
results.v1  Flink -> sink    the same message, with Flink's verdict about it

Flink checks the envelope and the time. Which value counts is decided in one
place only, by the Python rules (domain/), whichever way the row came.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any
from uuid import UUID

from tenerife.domain.model import ParsedReadings, QuarantinedRow, Row
from tenerife.providers import cabildo
from tenerife.storage.ledger import StreamKey

SCHEMA = "1"
RAW_TOPIC = "raw.v1"
RESULT_TOPIC = "results.v1"
MAX_ROW_CHARS = 10_000  # a normal row has about 150, Kafka accepts 1 MB


class BadMessage(Exception):
    """Not a message of this contract. It cannot be tied to a source row."""


@dataclass(frozen=True, slots=True)
class Result:
    receipt_id: UUID
    rows: int  # how many rows the response had: the sink knows when it is complete
    key: StreamKey
    row: Row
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


def raw_messages(
    work: Mapping[str, str], body: bytes, receipt_id: UUID, received_at: datetime
) -> Iterator[tuple[bytes, bytes]]:
    """(key, value) for every row. Repeating it gives the same bytes."""
    items = cabildo.split_rows(body, work["station"], work["sensor"])
    # One key per stream: its rows stay in one partition, in order.
    key = "/".join([cabildo.PROVIDER, work["station"], work["sensor"], work["alias"]])
    for index, item in enumerate(items):
        row: str | None = json.dumps(item, ensure_ascii=False)
        if row is not None and len(row) > MAX_ROW_CHARS:
            row = None
        date = item.get("observation_date") if isinstance(item, dict) else None
        message = {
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
        yield key.encode(), json.dumps(message, ensure_ascii=False).encode()


def read_result(value: bytes | None, partition: int, offset: int) -> Result:
    """Turn one message of results.v1 into a ledger row, or raise BadMessage."""
    try:
        result: dict[str, Any] = json.loads(value or b"")
        if result["rejected"] is not None:
            raise BadMessage(f"flink: {result['rejected']}")
        message = json.loads(result["message"])
        if message["schema"] != SCHEMA:
            raise BadMessage("unsupported schema")
        receipt_id, position = UUID(message["receipt_id"]), int(message["position"])
        rows = int(message["rows"])
        event_id = cabildo.event_id(str(receipt_id), position)
        if message["event_id"] != event_id or not 0 <= position < rows:
            raise BadMessage("event_id does not fit the position")
        return Result(
            receipt_id=receipt_id,
            rows=rows,
            key=stream_key(message),
            row=_row(event_id, message, result["observed_at"]),
            route=f"{RAW_TOPIC}/{result['raw_partition']}/{result['raw_offset']}"
            f" {RESULT_TOPIC}/{partition}/{offset}" + (" late" if result["late"] else ""),
            late=bool(result["late"]),
        )
    except BadMessage:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise BadMessage(f"unreadable: {error!r}"[:500]) from error


def _row(event_id: str, message: dict[str, Any], flink_time: str | None) -> Row:
    if message["row"] is None:
        return QuarantinedRow(event_id, "row_too_large", f"over {MAX_ROW_CHARS} characters")
    row = cabildo.parse_row(
        event_id,
        json.loads(message["row"]),
        message["unit"],
        time_basis(message["station"]),
        datetime.fromisoformat(message["received_at"]),
    )
    if isinstance(row, QuarantinedRow):
        return row
    at = row.fact.observed_at if hasattr(row, "fact") else row.observed_at
    # Two independent readings of the same text. Never pick one silently.
    if flink_time is None or datetime.fromisoformat(flink_time).replace(tzinfo=UTC) != at:
        return QuarantinedRow(event_id, "time_disagrees", f"python {at}, flink {flink_time}")
    return row
