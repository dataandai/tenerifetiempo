"""The detour through messages must give exactly the rows of the direct way."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from tenerife.domain.model import QuarantinedRow, Row, collect
from tenerife.messaging.contract import (
    BadMessage,
    confirm,
    expected,
    parse,
    raw_messages,
    read_result,
)
from tenerife.providers.cabildo import V1

BODY = (Path(__file__).parent / "fixtures" / "cabildo_mixed.synthetic.json").read_bytes()
BODY = BODY.replace(b"9999", b"7")
WORK = {"station": "7", "sensor": "8888", "alias": "TEMP", "unit": "ºC"}
RECEIPT = UUID("00000000-0000-4000-8000-000000000001")
RECEIVED = datetime(2026, 1, 16, 0, 2, tzinfo=UTC)


def flink(value: bytes, offset: int = 0, **changes: Any) -> bytes:
    """A stand-in for a well-behaved job. The real one is tested in test_stream.py."""
    message = json.loads(value)
    try:
        at = datetime.strptime(message["observation_date"], "%Y-%m-%dT%H:%M:%S")  # noqa: DTZ007
        observed_at = at.isoformat()
    except (ValueError, TypeError):
        observed_at = None
    result = {
        "rejected": None,
        "observed_at": observed_at,
        "late": False,
        "raw_partition": 0,
        "raw_offset": offset,
        "message": value.decode(),
    }
    return json.dumps(result | changes).encode()


def through(body: bytes, work: dict[str, str] = WORK) -> list[Row]:
    source = expected(V1, work, body, RECEIPT, RECEIVED)
    messages = raw_messages(V1, work, body, RECEIPT, RECEIVED)
    results = [read_result(flink(value, n), 0, n) for n, (_, value) in enumerate(messages)]
    return [confirm(V1, result, source) for result in results]


def first() -> tuple[bytes, list[dict[str, str | None]]]:
    (_, value), *_ = raw_messages(V1, WORK, BODY, RECEIPT, RECEIVED)
    return value, expected(V1, WORK, BODY, RECEIPT, RECEIVED)


@pytest.mark.parametrize("station", ["7", "999"])
def test_both_ways_give_the_same_rows(station: str) -> None:
    body = BODY.replace(b'"id_weatherstation": 7', f'"id_weatherstation": {station}'.encode())
    body = body.replace(b'"id_weatherstation":7', f'"id_weatherstation":{station}'.encode())
    work = WORK | {"station": station}
    found = through(body, work)
    assert len(found) == 9
    assert collect(found) == parse(V1, work, body, RECEIPT, RECEIVED)


@pytest.mark.parametrize(
    "item",
    [
        "5",
        "null",
        '"x"',
        "[1]",
        "{}",
        '{"observation_date":1}',
        '{"observation_date":"ñ"}',
        "NaN",
        r'{"x":"\ud800"}',
    ],
)
def test_strange_rows_are_the_same_both_ways(item: str) -> None:
    body = (
        '{"readings":{"id_weatherstation":7,"sensors":[{"id_weatherstationsensor":8888,'
        f'"values":[{item}]}}]}}}}'
    ).encode()
    (row,) = through(body)
    assert isinstance(row, QuarantinedRow)
    assert collect([row]) == parse(V1, WORK, body, RECEIPT, RECEIVED)


@pytest.mark.parametrize("token", ["15.60", "0", "-0.0", "1.50e1", "NaN", '"15.60"', "true"])
def test_the_number_text_survives(token: str) -> None:
    body = BODY.replace(b'"observation_value":0.0', f'"observation_value":{token}'.encode())
    assert body != BODY
    assert collect(through(body)) == parse(V1, WORK, body, RECEIPT, RECEIVED)


def test_repeating_gives_the_same_bytes_and_one_key() -> None:
    found = list(raw_messages(V1, WORK, BODY, RECEIPT, RECEIVED))
    assert found == list(raw_messages(V1, WORK, BODY, RECEIPT, RECEIVED))
    assert {key for key, _ in found} == {b"cabildo/7/8888/TEMP"}


def test_a_huge_row_is_accounted_for_and_not_sent() -> None:
    body = BODY.replace(b'"observation_value":0.0', b'"observation_value":' + b"1" * 100_000)
    messages = list(raw_messages(V1, WORK, body, RECEIPT, RECEIVED))
    assert max(len(value) for _, value in messages) < 100_000
    rows = through(body)
    assert [r.code for r in rows if isinstance(r, QuarantinedRow)].count("row_too_large") == 1
    assert len(rows) == 9


@pytest.mark.parametrize("flink_time", [None, "2026-01-15T01:00:00", "x", 5])
def test_another_reading_of_the_time_hides_the_number(flink_time: object) -> None:
    value, source = first()
    assert not isinstance(confirm(V1, read_result(flink(value), 0, 0), source), QuarantinedRow)
    with pytest.raises(BadMessage, match="time_disagrees"):
        confirm(V1, read_result(flink(value, observed_at=flink_time), 0, 0), source)


def test_route_and_lateness_are_kept() -> None:
    (_, value), *_ = raw_messages(V1, WORK, BODY, RECEIPT, RECEIVED)
    result = read_result(flink(value, 5, late=True, raw_partition=2), 1, 9)
    assert (result.route, result.late) == ("raw.v1/2/5 results.v1/1/9 late", True)


@pytest.mark.parametrize(
    "value",
    [
        None,
        b"",
        b"<html>",
        b"\xff",
        b"[]",
        b"{}",
        b'{"rejected":"not_json","message":"x"}',
        b'{"rejected":null,"message":null}',
        b'{"rejected":null,"message":"{}"}',
    ],
)
def test_garbage_is_a_bad_message(value: bytes | None) -> None:
    with pytest.raises(BadMessage):
        read_result(value, 0, 0)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema": "2"},
        {"position": "1"},
        {"position": "-1"},
        {"position": "9"},
        {"rows": "0"},
        {"receipt_id": "x"},
        {"more": "x"},
        {"row": 5},
    ],
)
def test_a_message_that_differs_from_the_response_is_bad(changes: dict[str, Any]) -> None:
    value, source = first()
    with pytest.raises(BadMessage):
        changed = json.dumps(json.loads(value) | changes).encode()
        confirm(V1, read_result(flink(changed), 0, 0), source)
