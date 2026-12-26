"""T10: the difference of two sets of times, not of two row counts."""

from datetime import UTC, datetime, timedelta

from tenerife.domain.model import (
    Decision,
    DecisionState,
    Fact,
    FactStatus,
    MissingRow,
    ParsedReadings,
    QuarantinedRow,
    ReportedValue,
    SourceRow,
)
from tenerife.domain.reconcile import Comparison, compare

START = datetime(2026, 1, 15, tzinfo=UTC)
END = START + timedelta(hours=1)


def at(minute: int) -> datetime:
    return START + timedelta(minutes=minute)


def source(values: dict[int, str], missing: tuple[int, ...] = (), bad: int = 0) -> ParsedReadings:
    return ParsedReadings(
        [
            SourceRow(f"r/{m}", Fact(at(m), FactStatus.RAW, ReportedValue(text, "°C")))
            for m, text in values.items()
        ],
        [MissingRow(f"m/{m}", at(m)) for m in missing],
        [QuarantinedRow(f"q/{n}", "time_malformed", "x") for n in range(bad)],
    )


def local(values: dict[int, str]) -> dict[datetime, Decision]:
    return {
        at(m): Decision(DecisionState.RAW, ReportedValue(text, "°C")) for m, text in values.items()
    }


def test_same_length_with_other_times_is_seen_from_both_sides() -> None:
    result = compare(
        source({0: "1.0", 10: "2.0", 20: "3.0", 30: "4.0"}, missing=(40,)),
        local({0: "1.0", 10: "2.00", 20: "3.0", 50: "5.0"}),
        START,
        END,
    )
    assert result == Comparison(
        equal=[at(0), at(20)],
        different=[at(10)],  # 2.0 and 2.00 are different claims
        local_missing=[at(30)],
        local_extra=[at(50)],
        source_missing=[at(40)],
    )


def test_an_unreadable_row_makes_absence_unknown_but_not_an_explicit_gap() -> None:
    result = compare(source({0: "1.0"}, missing=(10,), bad=1), local({20: "2.0"}), START, END)
    assert result.source_missing == [at(10)]
    assert result.unknown == [at(20), at(30), at(40), at(50)]
    assert result.local_extra == []


def test_the_closing_midnight_belongs_to_the_next_window() -> None:
    result = compare(source({60: "1.0"}), local({-10: "1.0", 60: "9.0"}), START, END)
    assert result == Comparison(source_missing=[at(m) for m in range(0, 60, 10)])
