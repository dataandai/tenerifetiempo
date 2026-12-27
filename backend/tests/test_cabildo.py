from datetime import UTC, datetime, tzinfo
from pathlib import Path

import pytest

from tenerife.domain.decide import project
from tenerife.domain.model import ParsedReadings
from tenerife.providers.base import ResponseError
from tenerife.providers.cabildo import find_sensor, parse_readings

BODY = (Path(__file__).parent / "fixtures" / "cabildo_mixed.synthetic.json").read_bytes()


def parse(
    body: bytes = BODY, *, receipt: str = "r1", sensor: str = "8888", basis: tzinfo | None = UTC
) -> ParsedReadings:
    return parse_readings(
        body,
        receipt_id=receipt,
        station_id="9999",
        sensor_id=sensor,
        unit="°C",
        time_basis=basis,
        received_at=datetime(2026, 1, 16, 0, 2, tzinfo=UTC),
    )


def test_every_row_is_accounted_for_and_bad_rows_do_not_hide_good_ones() -> None:
    parsed = parse()
    got = [
        (f"{r.fact.observed_at:%d %H:%M}", r.fact.status.value, r.fact.value and r.fact.value.text)
        for r in parsed.rows
    ]
    assert got == [
        ("15 00:00", "validated", "15.60"),
        ("15 00:10", "validated", "37.0"),
        ("15 00:30", "raw", "43.0"),
        ("15 00:50", "raw", "0.0"),
        ("16 00:00", "raw", "16.4"),
    ]
    assert [m.observed_at.minute for m in parsed.missing] == [40]
    assert [(q.event_id[-3:], q.code) for q in parsed.quarantined] == [
        ("[2]", "validated_without_observation"),
        ("[6]", "value_not_a_number"),
        ("[7]", "time_malformed"),
    ]


def test_overlapping_receipts_add_evidence_but_no_new_facts() -> None:
    once = project(parse().rows)
    twice = project(parse(receipt="r2").rows + parse(receipt="r1").rows)
    assert twice.by_time == once.by_time
    assert (twice.fact_count, twice.source_row_count) == (5, 10)


def test_unproven_station_time_quarantines_every_row() -> None:
    parsed = parse(basis=None)
    assert parsed.rows == []
    assert len(parsed.quarantined) == 9


@pytest.mark.parametrize(
    "body",
    [BODY[:-20], b"<html>error</html>", b"{}", b"[]", b'{"readings":{}}', b"\xff"],
)
def test_unusable_body_is_an_error_not_an_empty_result(body: bytes) -> None:
    with pytest.raises(ResponseError):
        parse(body)


def test_answer_for_another_sensor_is_rejected() -> None:
    with pytest.raises(ResponseError):
        parse(sensor="1")


@pytest.mark.parametrize("token", ["1e99999999999999999999", "1e200000", "-1e-200000", "1" * 500])
def test_an_absurd_number_is_quarantined_and_does_not_hide_good_rows(token: str) -> None:
    parsed = parse(
        BODY.replace(b'"observation_value":0.0', f'"observation_value":{token}'.encode())
    )
    assert len(parsed.rows) == 4
    assert [q.code for q in parsed.quarantined].count("value_not_a_number") == 2


def catalogue(*sensors: str, station: str = "7") -> bytes:
    listed = ",".join(sensors)
    return f'{{"stations":[{{"id_weatherstation":{station},"sensors":[{listed}]}}]}}'.encode()


TEMP = '{"id_weatherstationsensor":668,"sensor_alias":"TEMP","unit":"ºC"}'
WIND = '{"id_weatherstationsensor":666,"sensor_alias":"WSP","unit":"m/s"}'


def test_sensor_id_and_unit_come_from_the_catalogue() -> None:
    assert find_sensor(catalogue(WIND, TEMP), "7", "TEMP") == ("668", "ºC")


@pytest.mark.parametrize(
    "body",
    [
        catalogue(WIND),
        catalogue(TEMP, TEMP),
        catalogue(TEMP, station="8"),
        catalogue(TEMP.replace('"ºC"', "null")),
        b"<html>",
        b"[]",
    ],
    ids=["absent", "twice", "other station", "no unit", "html", "list"],
)
def test_a_doubtful_catalogue_is_refused(body: bytes) -> None:
    with pytest.raises(ResponseError):
        find_sensor(body, "7", "TEMP")
