"""The rules of the collector that need no database."""

from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tenerife.ingestion.collector import judge
from tenerife.ingestion.http import Attempt
from tenerife.ingestion.verdict import retry_after
from tenerife.storage.tasks import DAY, MAX_ATTEMPTS, MAX_WINDOW_DAYS, Outcome, day_windows

NOW = datetime(2026, 1, 15, 12, 21, tzinfo=UTC)


def verdict(
    status: int | None = None,
    *,
    failure: str | None = None,
    header: str | None = None,
    tries: int = 1,
    jitter: float = 0.5,
    unusable: str | None = None,
) -> Outcome:
    attempt = Attempt("x", NOW, NOW, status, b"", failure, header)
    return judge(attempt, unusable, tries, NOW, jitter)


def after(outcome: Outcome) -> float | None:
    return None if outcome.not_before is None else (outcome.not_before - NOW).total_seconds()


def test_success() -> None:
    assert verdict(200) == Outcome("done")


@pytest.mark.parametrize("status", [302, 400, 404, 410])
def test_a_definite_refusal_is_not_repeated(status: int) -> None:
    assert verdict(status) == Outcome("failed", f"http_{status}")


@pytest.mark.parametrize("status", [401, 403])
def test_a_forbidden_source_is_left_alone_for_an_hour(status: int) -> None:
    outcome = verdict(status)
    assert (outcome.state, outcome.pause_until) == ("failed", NOW + timedelta(hours=1))


def test_temporary_errors_wait_longer_each_time_and_end() -> None:
    waits = [after(verdict(503, tries=n, jitter=1.0)) for n in range(1, MAX_ATTEMPTS)]
    assert waits == [60, 120, 240, 480]
    assert after(verdict(failure="timeout", jitter=0.0)) == 0
    assert verdict(500, tries=MAX_ATTEMPTS) == Outcome("failed", "http_500")
    assert verdict(200, unusable="unusable: html").state == "open"


def test_retry_after_is_a_lower_bound_and_pauses_the_provider() -> None:
    outcome = verdict(429, header="300", jitter=0.0)
    assert after(outcome) == 300
    assert outcome.pause_until == NOW + timedelta(seconds=300)
    # Without a usable header a 429 still slows everything down.
    assert verdict(429, header="soon").pause_until == NOW + timedelta(minutes=1)
    # The pause also holds when this was the last try.
    last = verdict(429, header="300", tries=MAX_ATTEMPTS)
    assert (last.state, last.pause_until) == ("failed", NOW + timedelta(seconds=300))


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        (None, None),
        ("", None),
        ("-5", None),
        ("abc", None),
        ("0", 0),
        ("120", 120),
        ("9" * 400, 86400),
        ("Thu, 15 Jan 2026 12:23:00 GMT", 120),
        ("Thu, 15 Jan 2026 12:00:00 GMT", 0),
        ("Thu, 15 Jan 2099 12:00:00 GMT", 86400),
    ],
)
def test_retry_after_forms(header: str | None, seconds: int | None) -> None:
    wait = retry_after(header, NOW)
    assert (None if wait is None else wait.total_seconds()) == seconds


@given(st.sets(st.integers(0, 60)))
def test_day_windows_cover_exactly_the_missing_days(offsets: set[int]) -> None:
    days = {date(2026, 1, 1) + timedelta(days=n) for n in offsets}
    windows = day_windows(days)
    covered = [start + n * DAY for start, end in windows for n in range((end - start).days)]
    assert sorted(covered) == sorted(days)
    assert all(0 < (end - start).days <= MAX_WINDOW_DAYS for start, end in windows)


def test_a_long_gap_is_a_few_requests() -> None:
    days = [date(2026, 1, 1) + timedelta(days=n) for n in range(30)]
    assert len(day_windows(days)) == 4
