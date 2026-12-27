"""Parse the Cabildo ten-minute readings response. Pure: bytes in, rows out.

The published OpenAPI schema does not match the real response. This follows the
shape observed on 2026-12-25 (docs/discovery.md, section 2).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from tenerife.domain.model import (
    Fact,
    MissingRow,
    ParsedReadings,
    QuarantinedRow,
    Row,
    SourceRow,
    collect,
)
from tenerife.domain.reading import InvalidReading, loads_exact, select_reading
from tenerife.domain.times import InvalidTime, parse_observed_at
from tenerife.providers.base import ResponseError, SourceItem
from tenerife.storage.ledger import StreamKey


class UnknownSensor(ResponseError):
    """A readable catalogue that does not list exactly one such sensor."""


PROVIDER = "cabildo"
BASE_URL = "https://datos.tenerife.es/api/meteo/latest"
TIME_RULE = "cabildo-utc-v1"
EVERY = timedelta(minutes=10)  # one measurement per sensor
# Stations whose clock passed all three checks of timeproof.py on 2026-12-26
# (docs/allomasok.md, review/ADR-002.md). Any other station is not collected.
# Adding a proven station keeps the meaning of the others. Changing or removing one, or
# adding one that already has stored rows, needs a new adapter version.
PROVEN_UTC = frozenset(
    "1 2 5 7 9 10 11 12 13 54 55 56 58 61 62 63 64 65 66 67 68 69 70 71 73 74 75 76 77 78 80 81"
    " 82 83 85 86 87 88 90 92 93 94 96 97 98 101 102 103 105 106 181 190 194 201 207 210 211 212"
    " 213".split()
)


def sensors_url(base: str, station: str) -> str:
    return f"{base}/stations/{station}/sensors"


def readings_url(
    base: str, station: str, sensor: str, start: date, end: date, page: int = 1
) -> str:
    """Pages start at 1. Of the ``end`` day only the 00:00 row is returned."""
    return f"{base}/readings/station/{station}/sensor/{sensor}/from/{start}/to/{end}/{page}"


def find_sensor(body: bytes, station_id: str, alias: str) -> tuple[str, str]:
    """The id and unit the catalogue gives for the one sensor with this alias."""
    try:
        (station,) = loads_exact(body)["stations"]
        if station["id_weatherstation"] != station_id:
            raise ResponseError(f"asked for station {station_id}")
        matches = [s for s in station["sensors"] if s["sensor_alias"] == alias]
        if len(matches) != 1:
            raise UnknownSensor(f"{len(matches)} sensors named {alias!r}")
        (sensor,) = matches
        found = (sensor["id_weatherstationsensor"], sensor["unit"])
    except (ValueError, KeyError, TypeError) as error:
        raise ResponseError(f"unexpected catalogue: {error!r}") from error
    if not all(isinstance(part, str) and part for part in found):
        raise ResponseError(f"unexpected sensor: {found}")
    return str(found[0]), str(found[1])


def check_readings(body: bytes, station_id: str, sensor_id: str) -> None:
    """Raise ResponseError unless this is an answer to the question asked."""
    split_rows(body, station_id, sensor_id)


def parse_readings(
    body: bytes,
    *,
    receipt_id: str,
    station_id: str,
    sensor_id: str,
    unit: str,
    time_basis: tzinfo | None,
    received_at: datetime,
) -> ParsedReadings:
    return collect(
        parse_row(event_id(receipt_id, index), item, unit, time_basis, received_at)
        for index, item in enumerate(split_rows(body, station_id, sensor_id))
    )


def event_id(receipt_id: str, index: int) -> str:
    """Names one source row for ever: the response and the place in it."""
    return f"{receipt_id}/{locator(index)}"


def locator(index: int) -> str:
    return f"readings.sensors[0].values[{index}]"


def parse_row(
    event_id: str, item: object, unit: str, time_basis: tzinfo | None, received_at: datetime
) -> Row:
    try:
        if not isinstance(item, dict):
            raise InvalidReading("row_not_an_object", repr(item))
        observed_at = parse_observed_at(
            str(item.get("observation_date")), time_basis, received_at=received_at
        )
        if "observation_value" not in item:
            raise InvalidReading("field_missing", "observation_value")
        reading = select_reading(item["observation_value"], item.get("validated_value"), unit)
    except (InvalidReading, InvalidTime) as error:
        return QuarantinedRow(event_id, error.code, str(error))
    if reading is None:
        return MissingRow(event_id, observed_at)
    return SourceRow(event_id, Fact(observed_at, reading.status, reading.value))


def split_rows(body: bytes, station_id: str, sensor_id: str) -> list[Any]:
    """The rows in source order, numbers as their exact text."""
    return _open(body, station_id, sensor_id)[0]


def _open(body: bytes, station_id: str, sensor_id: str) -> tuple[list[Any], object]:
    """The rows, and everything of the response that stands around them."""
    try:
        whole = loads_exact(body)
        readings = whole["readings"]
        station = readings["id_weatherstation"]
        (sensor,) = readings["sensors"]
        found = (station, sensor["id_weatherstationsensor"])
        values = sensor["values"]
    except (ValueError, KeyError, TypeError) as error:
        raise ResponseError(f"unexpected response: {error!r}") from error
    if found != (station_id, sensor_id):
        raise ResponseError(f"asked for {(station_id, sensor_id)}, got {found}")
    if not isinstance(values, list):
        raise ResponseError("values is not a list")
    station_part = {name: value for name, value in readings.items() if name != "sensors"}
    sensor_part = {name: value for name, value in sensor.items() if name != "values"}
    others = {name: value for name, value in whole.items() if name != "readings"}
    return values, [others, station_part, sensor_part]


@dataclass(frozen=True, slots=True)
class CabildoV1:
    """The reading rules in use since M1, behind the common interface."""

    provider: str = PROVIDER
    version: str = "1"

    def stream_key(self, work: Mapping[str, str]) -> StreamKey:
        return StreamKey(
            provider=PROVIDER,
            station=work["station"],
            sensor=work["sensor"],
            installation="unknown",
            measurement=work["alias"],
            statistic="unknown",
            time_rule=TIME_RULE,
        )

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        values, around = _open(body, work["station"], work["sensor"])
        return [
            SourceItem(
                locator(index),
                item.get("observation_date") if isinstance(item, dict) else None,
                item,
                around=around,
            )
            for index, item in enumerate(values)
        ]

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        return parse_row(event_id, content, work["unit"], time_basis(work["station"]), received_at)


V1 = CabildoV1()


def time_basis(station: str) -> tzinfo | None:
    return UTC if station in PROVEN_UTC else None
