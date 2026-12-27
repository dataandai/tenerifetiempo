"""Airport reports (METAR, SPECI) of the two airports, from the NOAA/NWS AWC data API.

The numbers are those of the report: whole degrees and whole knots. ``obsTime`` must be
the time in the original report text too, otherwise the row is not used.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tenerife.domain.model import Fact, FactStatus, MissingRow, QuarantinedRow, Row, SourceRow
from tenerife.domain.reading import InvalidReading, JsonNumber, loads_exact, select_reading
from tenerife.domain.times import InvalidTime, parse_observed_at
from tenerife.providers.base import ResponseError, SourceItem
from tenerife.storage.ledger import StreamKey

PROVIDER = "metar"
STATIONS = ("GCXO", "GCTS")
URL = f"https://aviationweather.gov/api/data/metar?ids={','.join(STATIONS)}&format=json&hours=3"
EVERY = timedelta(minutes=30)
DELAY = timedelta(minutes=30)

# Left out on purpose: dewp and altim (calculated from other measurements), visib and
# clouds (changed or estimated, not the number of an instrument).
FIELDS = {
    "temp": ("TEMP", "°C", "unknown"),
    "wspd": ("WSP", "kt", "mean-10min"),
    "wdir": ("WDR", "°", "mean-10min"),
    "wgst": ("GUST", "kt", "max-10min"),
}
_REPORT_TIME = re.compile(r"\b[A-Z]{4} ([0-9]{2})([0-9]{2})([0-9]{2})Z\b")


@dataclass(frozen=True, slots=True)
class MetarV1:
    provider: str = PROVIDER
    version: str = "1"

    def stream_key(self, work: Mapping[str, str]) -> StreamKey:
        return StreamKey(
            provider=PROVIDER,
            station=work["station"],
            sensor=work["sensor"],
            installation="unknown",
            measurement=work["alias"],
            statistic=FIELDS[work["sensor"]][2],
            time_rule="metar-utc-v1",
        )

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        try:
            reports = loads_exact(body)
        except ValueError as error:
            raise ResponseError(f"unexpected response: {error!r}") from error
        if not isinstance(reports, list) or not reports:
            raise ResponseError("not a list of reports")
        items = []
        for index, report in enumerate(reports):
            if not isinstance(report, dict) or report.get("icaoId") not in STATIONS:
                raise ResponseError(f"report {index} is not from {STATIONS}")
            common = {name: report.get(name) for name in ("obsTime", "rawOb")}
            for field, (alias, unit, _) in FIELDS.items():
                # A report without a gust says there was none. The others belong to it.
                if field == "wgst" and report.get(field) is None:
                    continue
                content = common | {field: report.get(field)}
                if field == "wdir":
                    content["wspd"] = report.get("wspd")
                items.append(
                    SourceItem(
                        f"[{index}].{field}",
                        _plain(report.get("obsTime")),
                        content,
                        {
                            "station": report["icaoId"],
                            "sensor": field,
                            "alias": alias,
                            "unit": unit,
                        },
                    )
                )
        return items

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        assert isinstance(content, dict)
        token = content[work["sensor"]]
        try:
            at = _plain(content["obsTime"])
            if at is None:
                raise InvalidTime("time_malformed", repr(content["obsTime"])[:200])
            observed_at = parse_observed_at(at, UTC, received_at=received_at)
            said = _REPORT_TIME.search(str(content["rawOb"]))
            if said is None or "".join(said.groups()) != f"{observed_at:%d%H%M}":
                raise InvalidTime("time_disagrees", f"{at}, {str(content['rawOb'])[:60]!r}")
            # Variable wind and calm (00000KT) have no direction. North is 360.
            calm = token == "0" and content.get("wspd") == "0"
            if work["sensor"] == "wdir" and (token == "VRB" or calm):
                return MissingRow(event_id, observed_at)
            reading = select_reading(token, None, work["unit"])
        except (InvalidReading, InvalidTime) as error:
            return QuarantinedRow(event_id, error.code, str(error))
        if reading is None:
            return MissingRow(event_id, observed_at)
        return SourceRow(event_id, Fact(observed_at, FactStatus.RAW, reading.value))


def _plain(epoch: object) -> str | None:
    # A number from the body, or its text once it has been in a message.
    if isinstance(epoch, JsonNumber | str) and re.fullmatch("[0-9]{9,10}", epoch):
        return f"{datetime.fromtimestamp(int(epoch), UTC):%Y-%m-%dT%H:%M:%S}"
    return None


V1 = MetarV1()
