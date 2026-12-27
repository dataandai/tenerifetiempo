"""Airport reports (METAR, SPECI) of the two airports, from the NOAA/NWS AWC data API.

The numbers are those of the report: whole degrees and whole knots. ``obsTime`` must be
the time in the original report text too, otherwise the row is not used.

Version 2 also holds every number against the text of the report. That is not a formality:
the service documents 0 as the default of ``temp``, so a missing temperature can look like
a measured 0. Version 1 stays for the responses that were stored with it.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from tenerife.domain.model import Fact, FactStatus, MissingRow, QuarantinedRow, Row, SourceRow
from tenerife.domain.reading import InvalidReading, JsonNumber, loads_exact, select_reading
from tenerife.domain.times import InvalidTime, parse_observed_at
from tenerife.providers.base import EmptyResponse, ResponseError, SourceItem
from tenerife.providers.metar_text import Claim, Said, read_report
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
# The text of a report has no month. An old one cannot prove its date.
OLDEST = timedelta(days=2)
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
        if reports == []:
            raise EmptyResponse("no report")
        if not isinstance(reports, list):
            raise ResponseError("not a list of reports")
        items = []
        for index, report in enumerate(reports):
            if not isinstance(report, dict) or report.get("icaoId") not in STATIONS:
                raise ResponseError(f"report {index} is not from {STATIONS}")
            common = {name: report.get(name) for name in ("obsTime", "rawOb")}
            for field, (alias, unit, _) in FIELDS.items():
                if self._left_out(field, report):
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
                        record=report,
                    )
                )
        return items

    def _left_out(self, field: str, report: Mapping[str, object]) -> bool:
        # A report without a gust says there was none. The others belong to it.
        return field == "wgst" and report.get(field) is None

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


@dataclass(frozen=True, slots=True)
class MetarV2(MetarV1):
    """As version 1, but a number the report itself does not say is quarantined."""

    version: str = "2"

    def _left_out(self, field: str, report: Mapping[str, object]) -> bool:
        if field != "wgst" or report.get(field) is not None:
            return False
        said = read_report(str(report.get("rawOb")))
        return said is None or not said.gust  # a gust that only the text has is no silence

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        row = MetarV1.read(self, event_id, content, work, received_at)
        if isinstance(row, QuarantinedRow):
            return row
        assert isinstance(content, dict)
        at = row.fact.observed_at if isinstance(row, SourceRow) else row.observed_at
        if received_at - at > OLDEST:
            return QuarantinedRow(event_id, "time_disagrees", f"time_disagrees: {at} is too old")
        text = str(content["rawOb"])
        said = read_report(text)
        if said is None or said.station != work["station"]:
            detail = f"report_unreadable: not one report of {work['station']}: {text[:120]!r}"
            return QuarantinedRow(event_id, "report_unreadable", detail)
        field = work["sensor"]
        if not _agrees(content[field], _claim(said, field)):
            detail = f"value_disagrees: {field} {content[field]!r}, the report: {text[:120]!r}"
            return QuarantinedRow(event_id, "value_disagrees", detail)
        return row


def _claim(said: Said, field: str) -> Claim:
    return {
        "temp": said.temperature,
        "wdir": said.direction,
        "wspd": said.speed,
        "wgst": said.gust,
    }[field]


def _agrees(token: object, claim: Claim) -> bool:
    if token is None or token == "":
        return not claim
    if token == "VRB":
        return "VRB" in claim
    # select_reading has already refused everything that is not a plain number.
    return Decimal(str(token)) in claim


V1 = MetarV1()
V2 = MetarV2()
