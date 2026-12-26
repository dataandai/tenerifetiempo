from datetime import UTC, date, datetime, timedelta

import pytest

from tenerife.domain.times import CANARY
from tenerife.providers.timeproof import (
    SPRING_DAY,
    Check,
    Sample,
    Verdict,
    now,
    proven,
    spring,
    summer,
    sun,
)

PLACE = (28.4, -16.5)
TEN = timedelta(minutes=10)


def station(start: date, days: int, clock: str, shade: int = 0) -> list[Sample]:
    """Light sensor whose clock shows UTC, Canary time, or UTC+1 all year."""
    at = datetime(start.year, start.month, start.day, tzinfo=UTC) - timedelta(hours=2)
    samples = []
    while at.date() < start + timedelta(days=days):
        rise, down = sun(at.date(), *PLACE)
        lit = rise + timedelta(minutes=shade) <= at <= down
        shown = {
            "utc": at,
            "local": at.astimezone(CANARY).replace(tzinfo=UTC),
            "fixed": at + timedelta(hours=1),
        }[clock]
        samples.append((shown, 100.0 if lit else 0.0))
        at += TEN
    return [s for s in samples if s[0].date() >= start]


def test_sunrise_agrees_with_the_published_time() -> None:
    # Santa Cruz de Tenerife, 21 June: 07:09 and 21:05 local summer time.
    rise, down = sun(date(2026, 6, 21), 28.47, -16.25)
    assert abs(rise - datetime(2026, 6, 21, 6, 9, tzinfo=UTC)) < timedelta(minutes=3)
    assert abs(down - datetime(2026, 6, 21, 20, 5, tzinfo=UTC)) < timedelta(minutes=3)


@pytest.mark.parametrize(
    ("clock", "expected"),
    [
        ("utc", ("utc", "utc", "utc")),
        ("local", ("not_utc", "utc", "not_utc")),
        ("fixed", ("utc", "not_utc", "not_utc")),
    ],
)
def test_each_wrong_clock_fails_at_least_one_check(clock: str, expected: tuple[str, ...]) -> None:
    received = datetime(2026, 12, 26, 12, 3, tzinfo=UTC)
    today = [s for s in station(received.date(), 1, "utc") if s[0] <= received]
    if clock == "fixed":
        today = [(at + timedelta(hours=1), v) for at, v in today]
    checks = [
        spring(station(SPRING_DAY, 1, clock)),
        now(today, received),
        summer(station(date(2026, 6, 19), 5, clock), *PLACE),
    ]
    assert tuple(c.verdict.value for c in checks) == expected
    assert proven(checks) == (clock == "utc")


def test_a_mountain_in_the_east_is_not_taken_for_proof() -> None:
    samples = station(date(2026, 6, 19), 5, "utc", shade=60)
    assert summer(samples, *PLACE).verdict is Verdict.UNKNOWN


def test_missing_data_proves_nothing() -> None:
    received = datetime(2026, 12, 26, 12, 3, tzinfo=UTC)
    late = [(received - timedelta(hours=1), 1.0)]
    for check in (
        spring([]),
        spring(station(SPRING_DAY, 1, "utc")[:9]),
        now([], received),
        now(late, received),
        summer([], *PLACE),
    ):
        assert check.verdict is Verdict.UNKNOWN
    assert not proven([Check(Verdict.UTC, ""), Check(Verdict.UNKNOWN, "")])
