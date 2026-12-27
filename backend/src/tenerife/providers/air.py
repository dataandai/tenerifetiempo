"""Air quality network of the Canary Islands Government: hourly means of the last 24 hours.

For local use only until the owner has permission to show it to others
(review/ADR-007.md). The collector and the API must both be told to use it.

The times have no zone. In winter Canary time is UTC, so both readings of the text are the
same moment. In summer they are not, and nobody has proven which one is meant: those rows
are quarantined.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tenerife.domain.model import Fact, FactStatus, MissingRow, QuarantinedRow, Row, SourceRow
from tenerife.domain.reading import InvalidReading, loads_exact, select_reading
from tenerife.domain.times import CANARY, InvalidTime, parse_observed_at, utc_candidates
from tenerife.providers.base import EmptyResponse, ResponseError, SourceItem
from tenerife.storage.ledger import StreamKey

PROVIDER = "air"
URL = "https://www3.gobiernodecanarias.org/calidadambiental/calidadaire/assets/data/realtime.json"
EVERY = timedelta(hours=1)
DELAY = timedelta(minutes=90)
# On Tenerife. The same file also holds the other islands, those rows are not read.
STATIONS = frozenset("1 12 13 14 17 18 19 20 21 22 37 39 43 112 117 119 123 140".split())
# The source's own parameter number -> measurement
PARAMETERS = {
    "1": "SO2",
    "6": "CO",
    "7": "NO",
    "8": "NO2",
    "9": "PM25",
    "10": "PM10",
    "11": "PM1",
    "14": "O3",
    "20": "TOLUENE",
    "30": "BENZENE",
    "66": "TRS",
    "81": "WSP",
    "82": "WDR",
    "83": "TEMP",
    "86": "HUM",
    "87": "PRES",
    "88": "RAD",
    "89": "RAIN_1H",
    "431": "XYLENE",
}
NOT_MEASURED = frozenset({"12"})  # NOx is the sum of NO and NO2
UNKNOWN = "unknown"
# New in every response, or read by nobody. Any other part may change what a row means.
_PASSING = {"generatedAt", "referenceTimestamp", "datasets", "stations", "parameters"}


@dataclass(frozen=True, slots=True)
class AirV1:
    provider: str = PROVIDER
    version: str = "1"

    def stream_key(self, work: Mapping[str, str]) -> StreamKey:
        return StreamKey(
            provider=PROVIDER,
            station=work["station"],
            sensor=work["sensor"],
            installation="unknown",
            measurement=work["alias"],
            statistic="sum-60min" if work["alias"] == "RAIN_1H" else "mean-60min",
            time_rule="air-canary-winter-v1",
        )

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        try:
            found = loads_exact(body)
            described = _described(found["parameters"])
            units = _units(described)
            datasets = found["datasets"]
            if datasets == []:
                raise EmptyResponse("no datasets")
            if not isinstance(datasets, list):
                raise ResponseError("no datasets")
            frame = {name: value for name, value in found.items() if name not in _PASSING}
            items = []
            for index, row in enumerate(datasets):
                station, parameter = str(row["stationId"]), str(row["parameterId"])
                if station not in STATIONS or parameter in NOT_MEASURED:
                    continue
                technique = str(row["techniqueId"])
                items.append(
                    SourceItem(
                        f"datasets[{index}]",
                        row.get("timestamp"),
                        row,
                        {
                            "station": station,
                            "sensor": f"{parameter}-{technique}",
                            "alias": PARAMETERS.get(parameter, UNKNOWN),
                            "unit": units.get((station, parameter, technique), UNKNOWN),
                        },
                        around=[frame, described.get((station, parameter, technique))],
                    )
                )
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ResponseError(f"unexpected response: {error!r}") from error
        return items

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        assert isinstance(content, dict)
        try:
            if UNKNOWN in (work["alias"], work["unit"]):
                raise InvalidReading("parameter_unknown", f"{work['sensor']} in {work['unit']}")
            observed_at = parse_observed_at(
                str(content.get("timestamp")), UTC, received_at=received_at
            )
            if utc_candidates(observed_at.replace(tzinfo=None), CANARY) != [observed_at]:
                raise InvalidTime("time_basis_unknown", str(content.get("timestamp")))
            reading = select_reading(content.get("temporalValue"), None, work["unit"])
            flag = content.get("temporalFlag")
            said = flag.get("value") if isinstance(flag, dict) else None
            if said != ("N" if reading is None else "T"):
                raise InvalidReading("flag_unexpected", repr(flag)[:200])
        except (InvalidReading, InvalidTime) as error:
            return QuarantinedRow(event_id, error.code, str(error))
        if reading is None:
            return MissingRow(event_id, observed_at)
        return SourceRow(event_id, Fact(observed_at, FactStatus.RAW, reading.value))


type Sensor = tuple[str, str, str]  # station, parameter, technique


def _described(parameters: list[dict[str, Any]]) -> dict[Sensor, list[dict[str, Any]]]:
    found: dict[Sensor, list[dict[str, Any]]] = {}
    for row in parameters:
        key = (str(row["stationId"]), str(row["parameter"]["id"]), str(row["technique"]["id"]))
        found.setdefault(key, []).append(row)
    return found


def _units(described: Mapping[Sensor, list[dict[str, Any]]]) -> dict[Sensor, str]:
    """The unit the response itself gives. None at all if it gives two different ones."""
    units = {key: {str(row["unit"]["symbol"]) for row in rows} for key, rows in described.items()}
    return {key: found.pop() for key, found in units.items() if len(found) == 1}


V1 = AirV1()
