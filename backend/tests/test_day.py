"""Lowest, highest and gaps of a day. T17: a corrected extreme and the double hour."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from tenerife.domain.day import Missing, Point, Reason, Summary, summarise
from tenerife.domain.times import day_bounds
from tenerife.providers.stations import OROTAVA, STATIONS

START = datetime(2026, 1, 15, tzinfo=UTC)
STEP = timedelta(minutes=10)


def at(slot: int) -> datetime:
    return START + slot * STEP


def point(slot: int, text: str | None, unit: str = "ºC", state: str = "raw") -> Point:
    if text is None:
        return Point(at(slot), state, None, None, None)
    return Point(at(slot), state, text, unit, Decimal(text))


def day(points: list[Point], as_of: datetime, empty: tuple[datetime, ...] = ()) -> Summary:
    return summarise(points, empty, START, START + timedelta(days=1), as_of, STEP)


def test_extremes_keep_their_text_and_ties_take_the_earliest() -> None:
    points = [point(0, "9.5"), point(1, "10.0"), point(2, "9.50"), point(3, "10")]
    found = day(points, at(3))
    assert found.lowest is points[0] and found.highest is points[1]
    assert found.complete


def test_numbers_are_compared_not_their_text() -> None:
    found = day([point(0, "9.9"), point(1, "10.1"), point(2, "-2.5"), point(3, "-10")], at(3))
    assert found.lowest and found.highest
    assert (found.lowest.value_text, found.highest.value_text) == ("-10", "10.1")


def test_a_conflict_is_no_extreme_and_makes_the_day_incomplete() -> None:
    found = day([point(0, "9.5"), point(1, None, state="conflict"), point(2, "9.7")], at(2))
    assert (found.missing, found.complete) == ([], False)
    assert found.highest and found.highest.value_text == "9.7"


def test_different_units_have_no_extremes() -> None:
    found = day([point(0, "9.5"), point(1, "50", "ºF")], at(1))
    assert found.lowest is None and found.highest is None


def test_gaps_say_whether_the_source_was_empty() -> None:
    found = day([point(0, "0"), point(4, "1")], at(4), empty=(at(2),))
    assert found.missing == [
        Missing(at(1), Reason.NOT_RECEIVED),
        Missing(at(2), Reason.SOURCE_EMPTY),
        Missing(at(3), Reason.NOT_RECEIVED),
    ]
    assert not found.complete


@pytest.mark.parametrize(("minutes", "gaps"), [(0, 0), (29, 0), (30, 1), (39, 1), (40, 2)])
def test_a_measurement_is_missing_only_after_half_an_hour(minutes: int, gaps: int) -> None:
    assert len(day([], START + timedelta(minutes=minutes)).missing) == gaps


def test_a_station_that_stopped_in_the_morning_has_an_incomplete_day() -> None:
    found = day([point(n, "9.5") for n in range(10)], at(30))
    assert [m.observed_at for m in found.missing] == [at(n) for n in range(10, 28)]


def test_a_value_wins_over_an_earlier_empty_row() -> None:
    assert day([point(0, "9.5")], at(0), empty=(at(0),)).complete


@pytest.mark.parametrize(
    ("local", "slots"), [("2026-10-25", 150), ("2026-03-29", 138), ("2026-07-01", 144)]
)
def test_a_day_has_as_many_measurements_as_it_has_hours(local: str, slots: int) -> None:
    start, end = day_bounds(date.fromisoformat(local))
    found = summarise([], (), start, end, end + timedelta(days=1), STEP)
    assert len(found.missing) == slots
    assert found.missing[0].observed_at == start
    assert found.missing[-1].observed_at == end - STEP


def test_the_expected_times_do_not_depend_on_where_the_window_starts() -> None:
    start = START + timedelta(minutes=5)
    found = summarise([], (), start, START + timedelta(hours=1), at(100), STEP)
    assert [m.observed_at for m in found.missing] == [at(n) for n in range(1, 6)]


def test_catalogue() -> None:
    assert len(STATIONS) == 68 + 17 + 2 + 18
    assert [s.station for s in OROTAVA] == [
        *("207", "87", "70", "106", "71", "69", "58"),
        *("aemet-C458Z", "7"),
    ]
    assert STATIONS["106"].municipality == "Los Realejos"
    assert STATIONS["106"].source_name == "REALETH_N"
    assert sum(s.clock_proven for s in STATIONS.values() if s.provider == "cabildo") == 59
    assert "TEMP" not in STATIONS["60"].sensors
