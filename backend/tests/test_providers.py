"""The adapters of M5.1b: what a row means, and what is never made up. Synthetic bodies."""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from tenerife.domain.model import MissingRow, QuarantinedRow, Row, SourceRow
from tenerife.messaging.contract import by_stream, expected, parse, raw_messages
from tenerife.providers import aemet, air, metar
from tenerife.providers.base import Adapter, EmptyResponse, ResponseError
from tenerife.providers.metar_text import read_report
from tenerife.providers.stations import AEMET, STATIONS, public_id, shown

NOW = datetime(2026, 1, 15, 12, 40, tzinfo=UTC)
SUMMER = datetime(2026, 7, 15, 12, 40, tzinfo=UTC)
RECEIPT = UUID(int=1)
IZANA = {"adapter": "1", "station": "C430E"}
WORK = {"adapter": "1"}


def read(
    adapter: Adapter, work: dict[str, str], body: str, now: datetime = NOW
) -> dict[tuple[str, str], list[str]]:
    """(station, measurement) -> what every row says, in source order."""

    def text(row: Row) -> str:
        match row:
            case SourceRow(fact=fact):
                assert fact.value is not None
                return f"{fact.observed_at:%dT%H:%M} {fact.value.text} {fact.value.unit}"
            case MissingRow():
                return f"{row.observed_at:%dT%H:%M} missing"
            case QuarantinedRow():
                return row.code

    source = expected(adapter, work, body.encode("latin-1"), RECEIPT, now)
    return {
        (key.station, key.measurement): [text(row) for row in rows]
        for key, rows in by_stream(adapter, source).items()
    }


def hour(at: str = "2026-01-15T12:00:00+0000", station: str = "C430E", rest: str = "") -> str:
    return f'{{"idema":"{station}","lon":-16.5,"alt":2368.93,"fint":"{at}","ubi":"IZA\xd1A"{rest}}}'


def test_aemet_only_what_the_record_has() -> None:
    body = f"[{hour(rest=',"ta":15.60,"prec":0.0,"hr":null')},{hour(rest=',"vv":0')}]"
    assert read(aemet.V1, IZANA, body) == {
        ("C430E", "TEMP"): ["15T12:00 15.60 °C"],
        ("C430E", "RAIN_1H"): ["15T12:00 0.0 mm"],
        ("C430E", "HUM"): ["15T12:00 missing"],
        ("C430E", "WSP"): ["15T12:00 0 m/s"],
    }


def test_aemet_extremes_and_calculated_numbers_are_no_temperature() -> None:
    rest = ',"tamin":1.0,"tamax":3.0,"tpr":-9.0,"pres_nmar":1020.0,"geo700":3100,"inso":60.0'
    assert read(aemet.V1, IZANA, f"[{hour(rest=rest)}]") == {
        ("C430E", "TEMP_MIN_1H"): ["15T12:00 1.0 °C"],
        ("C430E", "TEMP_MAX_1H"): ["15T12:00 3.0 °C"],
    }


@pytest.mark.parametrize(
    ("at", "code"),
    [
        ("2026-01-15T12:00:00", "time_basis_unknown"),
        ("2026-01-15T12:00:00+0100", "time_basis_unknown"),
        ("2026-01-15T14:00:00+0000", "time_in_future"),
        ("2026-13-15T12:00:00+0000", "time_malformed"),
    ],
)
def test_aemet_a_doubtful_time_is_no_measurement(at: str, code: str) -> None:
    assert read(aemet.V1, IZANA, f"[{hour(at, rest=',"ta":1')}]") == {("C430E", "TEMP"): [code]}


@pytest.mark.parametrize(
    "body",
    [
        '{"descripcion":"No hay datos","estado":404}',
        "[]",
        "[1]",
        "<html>",
        f"[{hour(station='C447A')}]",
    ],
)
def test_aemet_another_answer_is_unusable(body: str) -> None:
    with pytest.raises(ResponseError):
        read(aemet.V1, IZANA, body)


def report(
    change: dict[str, Any],
    station: str = "GCXO",
    text: str = "151200Z",
    wind: str = "12011KT",
    degrees: str = "14/09",
) -> dict[str, Any]:
    base = {
        "icaoId": station,
        "obsTime": 1768478400,
        "temp": 14,
        "dewp": 9,
        "wdir": 120,
        "wspd": 11,
        "altim": 1030,
        "visib": "6+",
        "rawOb": f"METAR {station} {text} {wind} 9999 {degrees} Q1030 NOSIG",
    }
    return base | change


@pytest.mark.parametrize("adapter", [metar.V1, metar.V2])
def test_metar_two_airports_in_one_answer(adapter: Adapter) -> None:
    body = json.dumps(
        [
            report({"wgst": 25}, wind="12011G25KT"),
            report({"temp": 0}, "GCTS", degrees="M00/M02"),
        ]
    )
    assert read(adapter, WORK, body) == {
        ("GCXO", "TEMP"): ["15T12:00 14 °C"],
        ("GCXO", "WSP"): ["15T12:00 11 kt"],
        ("GCXO", "WDR"): ["15T12:00 120 °"],
        ("GCXO", "GUST"): ["15T12:00 25 kt"],
        ("GCTS", "TEMP"): ["15T12:00 0 °C"],
        ("GCTS", "WSP"): ["15T12:00 11 kt"],
        ("GCTS", "WDR"): ["15T12:00 120 °"],
    }


@pytest.mark.parametrize(
    ("change", "direction"),
    [
        ({"wdir": "VRB", "wspd": 2}, "15T12:00 missing"),
        ({"wdir": 0, "wspd": 0}, "15T12:00 missing"),
        ({"wdir": 360, "wspd": 5}, "15T12:00 360 °"),
        ({"wdir": None}, "15T12:00 missing"),
        ({"wdir": "north"}, "value_not_a_number"),
    ],
)
def test_metar_no_direction_is_not_north(change: dict[str, Any], direction: str) -> None:
    found = read(metar.V1, WORK, json.dumps([report(change)]))
    assert found[("GCXO", "WDR")] == [direction]


def test_metar_the_two_times_must_agree() -> None:
    found = read(metar.V1, WORK, json.dumps([report({}, text="151130Z")]))
    assert set(map(tuple, found.values())) == {("time_disagrees",)}
    found = read(metar.V1, WORK, json.dumps([report({"obsTime": "soon"})]))
    assert set(map(tuple, found.values())) == {("time_malformed",)}


def metar_v2(change: dict[str, Any], now: datetime = NOW, **text: Any) -> dict[str, str]:
    found = read(metar.V2, WORK, json.dumps([report(change, **text)]), now)
    return {measurement: says for (_, measurement), (says,) in found.items()}


GOOD = {"TEMP": "15T12:00 14 °C", "WSP": "15T12:00 11 kt", "WDR": "15T12:00 120 °"}


def test_metar_a_number_the_report_does_not_say_was_accepted_and_is_not_any_more() -> None:
    body = json.dumps([report({"temp": 0})])  # its text says 14/09
    assert read(metar.V1, WORK, body)[("GCXO", "TEMP")] == ["15T12:00 0 °C"]
    assert metar_v2({"temp": 0}) == GOOD | {"TEMP": "value_disagrees"}


@pytest.mark.parametrize(
    ("change", "text", "says"),
    [
        ({}, {}, {}),
        ({"temp": 14.0}, {}, {"TEMP": "15T12:00 14.0 °C"}),
        ({"temp": -4}, {"degrees": "M04/M10"}, {"TEMP": "15T12:00 -4 °C"}),
        ({"temp": 4}, {"degrees": "M04/M10"}, {"TEMP": "value_disagrees"}),
        ({"temp": 0}, {"degrees": "M00/M02"}, {"TEMP": "15T12:00 0 °C"}),
        ({"temp": 0}, {"degrees": "00/M02"}, {"TEMP": "15T12:00 0 °C"}),
        # The documented default of the service is 0: a missing temperature is not a zero.
        ({"temp": 0}, {"degrees": "/////"}, {"TEMP": "value_disagrees"}),
        ({"temp": None}, {"degrees": "/////"}, {"TEMP": "15T12:00 missing"}),
        ({"temp": None}, {}, {"TEMP": "value_disagrees"}),
        ({"temp": 14}, {"degrees": "14/"}, {}),
        ({"wspd": 40}, {}, {"WSP": "value_disagrees"}),
        (
            {"wspd": None, "wdir": None},
            {"wind": "/////KT"},
            {"WSP": "15T12:00 missing", "WDR": "15T12:00 missing"},
        ),
        ({"wdir": 210}, {}, {"WDR": "value_disagrees"}),
        ({"wdir": "VRB"}, {}, {"WDR": "value_disagrees"}),
        (
            {"wdir": "VRB", "wspd": 2},
            {"wind": "VRB02KT"},
            {"WDR": "15T12:00 missing", "WSP": "15T12:00 2 kt"},
        ),
        (
            {"wdir": 0, "wspd": 2},
            {"wind": "VRB02KT"},
            {"WDR": "value_disagrees", "WSP": "15T12:00 2 kt"},
        ),
        (
            {"wdir": 0, "wspd": 0},
            {"wind": "00000KT"},
            {"WDR": "15T12:00 missing", "WSP": "15T12:00 0 kt"},
        ),
        ({"wgst": 25}, {"wind": "12011G25KT"}, {"GUST": "15T12:00 25 kt"}),
        ({"wgst": 25}, {}, {"GUST": "value_disagrees"}),
        ({"wgst": 25}, {"wind": "12011G35KT"}, {"GUST": "value_disagrees"}),
        ({}, {"wind": "12011G35KT"}, {"GUST": "value_disagrees"}),
        # Another unit in the text, whole knots from the service: not an error.
        ({"wspd": 21}, {"wind": "12011MPS"}, {"WSP": "15T12:00 21 kt"}),
        ({"wspd": 11}, {"wind": "12011MPS"}, {"WSP": "value_disagrees"}),
        ({}, {"wind": "12011KT 090V150"}, {}),
    ],
)
def test_metar_every_number_is_held_against_the_report(
    change: dict[str, Any], text: dict[str, Any], says: dict[str, str]
) -> None:
    assert metar_v2(change, **text) == GOOD | says


@pytest.mark.parametrize(
    "form",
    [
        "METAR GCXO 151200Z 12011KT 9999 14/09 Q1030 NOSIG",
        "SPECI GCXO 151200Z 12011KT 9999 14/09 Q1030",
        "METAR COR GCXO 151200Z 12011KT 9999 14/09 Q1030",
        "METAR GCXO 151200Z COR 12011KT 9999 14/09 Q1030=",
        "METAR GCXO 151200Z AUTO 12011KT 9999 14/09 Q1030",
        "GCXO 151200Z 12011KT 9999 14/09 Q1030",
        "METAR GCXO 151200Z 12011KT 9999 14/09 Q1030 TEMPO 30020G35KT",
        "METAR GCXO 151200Z 12011KT 9999 14/09 Q1030 RMK AO2 T01440090",
    ],
)
def test_metar_all_the_usual_forms_say_the_same(form: str) -> None:
    assert metar_v2({"rawOb": form}) == GOOD


def test_metar_tenths_only_where_the_report_has_them() -> None:
    form = "METAR GCXO 151200Z 12011KT 9999 14/09 Q1030 RMK AO2 T01440090"
    assert metar_v2({"temp": 14.4, "rawOb": form})["TEMP"] == "15T12:00 14.4 °C"
    assert metar_v2({"temp": 14.4})["TEMP"] == "value_disagrees"


def test_metar_a_report_of_another_airport_is_not_used() -> None:
    form = "METAR GCLP 151200Z 12011KT 9999 14/09 Q1030"
    assert set(metar_v2({"rawOb": form}).values()) == {"report_unreadable"}
    form = "METAR GCXO 151200Z 12011KT 14/09 Q1030 METAR GCXO 151200Z 20011KT 10/09 Q1030"
    assert set(metar_v2({"rawOb": form}).values()) == {"report_unreadable"}


@pytest.mark.parametrize(
    ("at", "text", "received", "good"),
    [
        ("2026-01-31T23:30", "312330Z", "2026-02-01T00:05", True),
        ("2025-12-31T23:30", "312330Z", "2026-01-01T00:05", True),
        ("2026-01-31T23:30", "010000Z", "2026-02-01T00:05", False),
        # The same day and hour one month earlier: the text alone would agree.
        ("2025-12-15T12:00", "151200Z", "2026-01-15T12:05", False),
    ],
)
def test_metar_turn_of_month_and_year(at: str, text: str, received: str, good: bool) -> None:
    epoch = int(datetime.fromisoformat(at).replace(tzinfo=UTC).timestamp())
    now = datetime.fromisoformat(received).replace(tzinfo=UTC)
    found = metar_v2({"obsTime": epoch}, now, text=text)
    assert (found["TEMP"] == f"{at[8:]} 14 °C") is good
    assert good or set(found.values()) == {"time_disagrees"}


def test_metar_nil_and_nonsense() -> None:
    nil = {"temp": None, "wdir": None, "wspd": None, "rawOb": "METAR GCXO 151200Z NIL"}
    assert set(metar_v2(nil).values()) == {"15T12:00 missing"}
    assert set(metar_v2(nil | {"temp": 0}).values()) == {"15T12:00 missing", "value_disagrees"}
    assert read_report("") is None
    assert read_report("Service unavailable") is None


def test_an_empty_answer_is_not_a_damaged_one() -> None:
    for adapter, work, body in (
        (metar.V2, WORK, "[]"),
        (aemet.V1, IZANA, "[]"),
        (air.V1, WORK, '{"parameters":[],"datasets":[]}'),
    ):
        with pytest.raises(EmptyResponse):
            read(adapter, work, body)


@pytest.mark.parametrize("body", ["[]", "{}", "", json.dumps([report({}, "GCLP")])])
def test_metar_another_answer_is_unusable(body: str) -> None:
    with pytest.raises(ResponseError):
        read(metar.V1, WORK, body)


def network(*rows: tuple[int, int, str, object, str], units: tuple[str, ...] = ("°C",)) -> str:
    parameters = [
        {
            "stationId": station,
            "parameter": {"id": number},
            "technique": {"id": 89},
            "unit": {"symbol": unit},
        }
        for station, number in {(row[0], row[1]) for row in rows}
        for unit in units
    ]
    datasets = [
        {
            "stationId": station,
            "parameterId": number,
            "techniqueId": 89,
            "timestamp": at,
            "temporalValue": value,
            "temporalFlag": {"value": flag},
        }
        for station, number, at, value, flag in rows
    ]
    return json.dumps({"parameters": parameters, "datasets": datasets}, ensure_ascii=False)


NOON = "2026-01-15T12:00:00"


def air_body(body: str) -> str:
    return body.encode().decode("latin-1")  # read() encodes as latin-1


def test_air_only_tenerife_and_only_what_is_measured() -> None:
    body = network((39, 83, NOON, 15.6, "T"), (38, 83, NOON, 9.9, "T"), (39, 12, NOON, 5.0, "T"))
    assert read(air.V1, WORK, air_body(body)) == {("39", "TEMP"): ["15T12:00 15.6 °C"]}


@pytest.mark.parametrize(
    ("value", "flag", "says"),
    [
        (0.0, "T", "15T12:00 0.0 °C"),
        (None, "N", "15T12:00 missing"),
        (None, "T", "flag_unexpected"),
        (1.0, "N", "flag_unexpected"),
        (1.0, "X", "flag_unexpected"),
    ],
)
def test_air_the_flag_must_fit_the_value(value: object, flag: str, says: str) -> None:
    found = read(air.V1, WORK, air_body(network((39, 83, NOON, value, flag))))
    assert found == {("39", "TEMP"): [says]}


def test_air_unknown_quantity_or_unit_is_not_shown() -> None:
    found = read(air.V1, WORK, air_body(network((39, 999, NOON, 1.0, "T"))))
    assert found == {("39", "unknown"): ["parameter_unknown"]}
    found = read(air.V1, WORK, air_body(network((39, 83, NOON, 1.0, "T"), units=("°C", "K"))))
    assert found == {("39", "TEMP"): ["parameter_unknown"]}


@pytest.mark.parametrize(
    ("at", "now"),
    [
        ("2026-07-15T12:00:00", SUMMER),
        ("2026-03-29T01:30:00", SUMMER),  # does not exist on a Canary clock
        ("2026-10-25T01:30:00", datetime(2026, 10, 25, 9, tzinfo=UTC)),  # exists twice there
    ],
)
def test_air_a_summer_time_is_not_guessed(at: str, now: datetime) -> None:
    found = read(air.V1, WORK, air_body(network((39, 83, at, 20.0, "T"))), now)
    assert found == {("39", "TEMP"): ["time_basis_unknown"]}


@pytest.mark.parametrize(
    ("adapter", "work", "body"),
    [
        (aemet.V1, IZANA, f"[{hour(rest=',"ta":15.60,"hr":null')}]"),
        (metar.V1, WORK, json.dumps([report({"wdir": "VRB"}), report({}, "GCTS")])),
        (metar.V2, WORK, json.dumps([report({"wdir": "VRB"}), report({}, "GCTS")])),
        (air.V1, WORK, air_body(network((39, 83, NOON, 15.6, "T"), (1, 83, NOON, None, "N")))),
    ],
)
def test_the_way_through_messages_changes_nothing(
    adapter: Adapter, work: dict[str, str], body: str
) -> None:
    given = (adapter, work, body.encode("latin-1"), RECEIPT, NOW)
    direct = parse(*given)
    streams = by_stream(adapter, expected(*given))
    through = sorted((r for rows in streams.values() for r in rows), key=lambda r: r.event_id)
    every: list[Row] = [*direct.rows, *direct.missing, *direct.quarantined]
    assert through == sorted(every, key=lambda r: r.event_id)
    # One Kafka key for every stream, and only one.
    assert len({key for key, _ in raw_messages(*given)}) == len(streams)


def test_the_catalogue_fits_the_adapters() -> None:
    by_provider: dict[str, set[str]] = {}
    for name, station in STATIONS.items():
        assert name == station.station == public_id(station.provider, station.source_id)
        by_provider.setdefault(station.provider, set()).add(station.source_id)
    assert by_provider["air"] == air.STATIONS
    assert by_provider["metar"] == set(metar.STATIONS)
    assert by_provider["aemet"] == set(AEMET)
    assert len(AEMET) == 17
    aliases = {alias for alias, *_ in aemet.FIELDS.values()}
    aliases |= {alias for alias, *_ in metar.FIELDS.values()} | set(air.PARAMETERS.values())
    others = [station for station in STATIONS.values() if station.provider != "cabildo"]
    assert {sensor for station in others for sensor in station.sensors} <= aliases
    # The same number is another place in another network.
    assert STATIONS["1"].name != STATIONS["air-1"].name


def test_a_source_without_permission_is_only_shown_on_request() -> None:
    assert not [name for name in shown(local_only=False) if name.startswith("air-")]
    assert len([name for name in shown(local_only=True) if name.startswith("air-")]) == 18
