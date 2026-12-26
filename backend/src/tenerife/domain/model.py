"""Value objects for one stream. No I/O, no clock, no floats."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

# Decimal() alone also accepts "NaN", " 5 " and "1_000".
_DECIMAL_TOKEN = re.compile(r"-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]{1,4})?")
# Far beyond any instrument, far inside PostgreSQL NUMERIC.
_MAX_TOKEN_LENGTH = 100


class FactStatus(StrEnum):
    RAW = "raw"
    VALIDATED = "validated"
    WITHDRAWN = "withdrawn"


class DecisionState(StrEnum):
    RAW = "raw"
    VALIDATED = "validated"
    WITHDRAWN = "withdrawn"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class ReportedValue:
    """A number exactly as the source wrote it.

    Equality is by source text and unit: 15.60 and 15.6 are different claims.
    """

    text: str
    unit: str
    number: Decimal = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        if len(self.text) > _MAX_TOKEN_LENGTH or not _DECIMAL_TOKEN.fullmatch(self.text):
            raise ValueError(f"not a plain decimal number: {self.text!r}")
        object.__setattr__(self, "number", Decimal(self.text))


@dataclass(frozen=True, slots=True)
class Fact:
    """One unique claim of the source about one measurement time.

    ``revision`` is only for a documented, comparable version from the source.
    Never derive it from arrival time, offsets or local counters.
    """

    observed_at: datetime
    status: FactStatus
    value: ReportedValue | None
    revision: int | None = None

    def __post_init__(self) -> None:
        if self.observed_at.utcoffset() != timedelta(0):
            raise ValueError("observed_at must be timezone-aware UTC")
        if (self.value is None) != (self.status is FactStatus.WITHDRAWN):
            raise ValueError("exactly the withdrawn facts have no value")


@dataclass(frozen=True, slots=True)
class SourceRow:
    """Evidence: one identified row of a source response that states a fact."""

    event_id: str
    fact: Fact


@dataclass(frozen=True, slots=True)
class MissingRow:
    event_id: str
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class QuarantinedRow:
    event_id: str
    code: str
    detail: str


@dataclass(frozen=True, slots=True)
class ParsedReadings:
    """Every source row is in exactly one of the three lists."""

    rows: list[SourceRow]
    missing: list[MissingRow]
    quarantined: list[QuarantinedRow]


type Row = SourceRow | MissingRow | QuarantinedRow


def collect(rows: Iterable[Row]) -> ParsedReadings:
    result = ParsedReadings([], [], [])
    for row in rows:
        match row:
            case SourceRow():
                result.rows.append(row)
            case MissingRow():
                result.missing.append(row)
            case QuarantinedRow():
                result.quarantined.append(row)
    return result


@dataclass(frozen=True, slots=True)
class Decision:
    """The accepted outcome for one time. Conflict and withdrawal have no value."""

    state: DecisionState
    value: ReportedValue | None


@dataclass(frozen=True, slots=True)
class Projection:
    by_time: Mapping[datetime, Decision]
    latest_at: datetime | None
    fact_count: int
    source_row_count: int
