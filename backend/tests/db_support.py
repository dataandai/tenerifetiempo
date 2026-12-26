from datetime import UTC, datetime

from tenerife.domain.model import Fact, FactStatus, ParsedReadings, ReportedValue, SourceRow
from tenerife.storage.ledger import StreamKey

KEY = StreamKey(
    "synthetic", "9999", "8888", "test", "air_temperature", "unknown", "synthetic-utc-v1"
)


def at(minute: int) -> datetime:
    return datetime(2026, 1, 15, 12, minute, tzinfo=UTC)


def row(
    event_id: str, minute: int, status: str, text: str | None, revision: int | None = None
) -> SourceRow:
    value = None if text is None else ReportedValue(text, "°C")
    return SourceRow(event_id, Fact(at(minute), FactStatus(status), value, revision))


def raw(event_id: str, minute: int, text: str) -> SourceRow:
    return row(event_id, minute, "raw", text)


def batch(*rows: SourceRow) -> ParsedReadings:
    return ParsedReadings(list(rows), [], [])
