import json
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import pytest

from tenerife.domain.times import CANARY, InvalidTime, day_bounds, parse_observed_at, utc_candidates

CONTRACT = json.loads(
    (Path(__file__).parents[2] / "contracts" / "cases.json").read_text(encoding="utf-8")
)
RECEIVED = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("case", CONTRACT["local_times"], ids=lambda c: c["local"])
def test_local_time_candidates(case: dict[str, Any]) -> None:
    want = [datetime.fromisoformat(text) for text in case["utc_candidates"]]
    assert utc_candidates(datetime.fromisoformat(case["local"]), CANARY) == want


@pytest.mark.parametrize("case", CONTRACT["calendar_days"], ids=lambda c: c["day"])
def test_calendar_day_length(case: dict[str, Any]) -> None:
    start, end = day_bounds(date.fromisoformat(case["day"]))
    assert (end - start) / timedelta(minutes=10) == case["slots_10min"]


def test_midnight_belongs_to_exactly_one_day() -> None:
    first, second = day_bounds(date(2026, 7, 14)), day_bounds(date(2026, 7, 15))
    assert first[1] == second[0] == datetime(2026, 7, 14, 23, tzinfo=UTC)


def test_summer_source_time_in_utc_is_not_shifted() -> None:
    at = parse_observed_at("2026-07-15T12:00:00", UTC, received_at=RECEIVED)
    assert at == datetime(2026, 7, 15, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "basis", "code"),
    [
        ("2026-07-15T12:00:00", None, "time_basis_unknown"),
        ("2026-03-29T01:30:00", CANARY, "time_nonexistent"),
        ("2026-10-25T01:30:00", CANARY, "time_ambiguous"),
        ("2026-12-25T12:05:01", UTC, "time_in_future"),
        ("2026-07-15T12:00:00Z", UTC, "time_malformed"),
        ("2026-07-15", UTC, "time_malformed"),
        ("", UTC, "time_malformed"),
    ],
)
def test_doubtful_time_gets_its_own_code(text: str, basis: tzinfo | None, code: str) -> None:
    with pytest.raises(InvalidTime) as error:
        parse_observed_at(text, basis, received_at=RECEIVED)
    assert error.value.code == code


def test_small_clock_difference_is_tolerated() -> None:
    at = parse_observed_at("2026-12-25T12:05:00", UTC, received_at=RECEIVED)
    assert at == RECEIVED + timedelta(minutes=5)
