from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from tenerife.domain.decide import DeliveryIntegrityError, project
from tenerife.domain.model import DecisionState, Fact, FactStatus, ReportedValue, SourceRow

NOON = datetime(2026, 1, 15, 12, tzinfo=UTC)


def row(event_id: str, text: str, status: FactStatus = FactStatus.RAW) -> SourceRow:
    return SourceRow(event_id, Fact(NOON, status, ReportedValue(text, "°C")))


def test_two_different_raw_values_conflict_in_both_orders() -> None:
    a, b = row("A", "22.6"), row("B", "22.5")
    for deliveries in ([a, b], [b, a]):
        decision = project(deliveries).by_time[NOON]
        assert decision.state is DecisionState.CONFLICT
        assert decision.value is None


def test_validated_value_resolves_a_raw_conflict() -> None:
    rows = [row("A", "22.6"), row("C", "22.51", FactStatus.VALIDATED), row("B", "22.5")]
    decision = project(rows).by_time[NOON]
    assert decision.value == ReportedValue("22.51", "°C")


def test_same_event_id_with_other_content_is_an_integrity_error() -> None:
    with pytest.raises(DeliveryIntegrityError):
        project([row("A", "22.6"), row("A", "22.5")])


def test_no_deliveries_means_no_latest() -> None:
    projection = project([])
    assert projection.latest_at is None
    assert projection.by_time == {}


@pytest.mark.parametrize("text", ["15.60", "0", "0.0", "-0.4", "15.66"])
def test_source_text_survives_unchanged(text: str) -> None:
    value = ReportedValue(text, "°C")
    assert value.text == text
    assert value.number == Decimal(text)


def test_different_precision_is_a_different_claim() -> None:
    assert ReportedValue("15.60", "°C") != ReportedValue("15.6", "°C")


@pytest.mark.parametrize("text", ["", "NaN", "Infinity", " 5 ", "1_000", "15,6", "٣"])
def test_non_decimal_text_is_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        ReportedValue(text, "°C")


@pytest.mark.parametrize("zone", [None, timezone(timedelta(hours=1))])
def test_only_utc_times_are_accepted(zone: timezone | None) -> None:
    with pytest.raises(ValueError):
        Fact(datetime(2026, 7, 15, 12, tzinfo=zone), FactStatus.RAW, ReportedValue("1", "°C"))
