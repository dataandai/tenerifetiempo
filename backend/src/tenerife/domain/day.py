"""What a stretch of measurements shows: its lowest, its highest and its gaps. Pure."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from tenerife.domain.freshness import FRESH

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Point:
    """The decision about one measurement time. A conflict or withdrawal has no value."""

    observed_at: datetime
    state: str
    value_text: str | None
    unit: str | None
    number: Decimal | None


class Reason(StrEnum):
    SOURCE_EMPTY = "source_empty"  # the source sent this row without a value
    NOT_RECEIVED = "not_received"


@dataclass(frozen=True, slots=True)
class Missing:
    observed_at: datetime
    reason: Reason


@dataclass(frozen=True, slots=True)
class Summary:
    lowest: Point | None
    highest: Point | None
    missing: list[Missing]
    complete: bool  # every expected time has a value


def summarise(
    points: Sequence[Point],
    empty: Collection[datetime],
    start: datetime,
    end: datetime,
    as_of: datetime,
    step: timedelta,
    delay: timedelta = FRESH,
) -> Summary:
    """``points`` in time order, inside [start, end), none later than ``as_of``.

    A measurement is expected at every whole ``step`` of the clock. What is
    younger than ``delay`` is not called missing yet, unless something later has arrived.
    """
    due = as_of - delay
    known = [point.observed_at for point in points] + [at for at in empty if at <= as_of]
    until = min(max([due, *known]), end - timedelta.resolution)
    first = start + (EPOCH - start) % step
    expected = {first + n * step for n in range((until - first) // step + 1)}
    have = {point.observed_at for point in points}
    missing = [
        Missing(at, Reason.SOURCE_EMPTY if at in empty else Reason.NOT_RECEIVED)
        for at in sorted((expected | {at for at in empty if start <= at <= until}) - have)
    ]
    measured = [point for point in points if point.number is not None]
    lowest = highest = None
    # Numbers in different units cannot be compared.
    if len({point.unit for point in measured}) == 1:
        # min and max keep the first of equals, so the earliest one.
        lowest = min(measured, key=_number)
        highest = max(measured, key=_number)
    return Summary(lowest, highest, missing, not missing and len(measured) == len(points))


def _number(point: Point) -> Decimal:
    assert point.number is not None
    return point.number
