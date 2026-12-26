from datetime import UTC, datetime, timedelta

import pytest

from tenerife.domain.freshness import freshness


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(seconds=-1), "time_error"),
        (timedelta(0), "fresh"),
        (timedelta(minutes=30), "fresh"),
        (timedelta(minutes=30, seconds=1), "older"),
        (timedelta(hours=3), "older"),
        (timedelta(hours=3, seconds=1), "expired"),
    ],
)
def test_limits(age: timedelta, expected: str) -> None:
    now = datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert freshness(now - age, now) == expected
