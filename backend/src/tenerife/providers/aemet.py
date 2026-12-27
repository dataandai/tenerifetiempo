"""AEMET OpenData, conventional observation: the last 12 hours of one station.

One record per hour. ``fint`` is the end of the hour, with its UTC offset written out.
A quantity the station does not measure, or did not send, is simply not in the record:
that is no row here, and never a zero.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tenerife.domain.model import Fact, FactStatus, MissingRow, QuarantinedRow, Row, SourceRow
from tenerife.domain.reading import InvalidReading, loads_exact, select_reading
from tenerife.domain.times import InvalidTime, parse_observed_at
from tenerife.providers.base import EmptyResponse, ResponseError, SourceItem
from tenerife.storage.ledger import StreamKey

PROVIDER = "aemet"
BASE_URL = "https://opendata.aemet.es/opendata/api/observacion/convencional/datos/estacion"
EVERY = timedelta(hours=1)
DELAY = timedelta(minutes=90)  # published 30 to 40 minutes after the hour, asked half-hourly

# field -> (measurement, unit, statistic), from the provider's own description of the
# fields. A name of its own for every meaning: a daily or hourly extreme is not a TEMP.
# Left out on purpose:
#   tpr, pres_nmar, geo700, geo850, geo925: calculated by the provider, not measured
#   stdvv, stddv: scatter of the wind samples, no quantity for a reader
#   inso: described as hours, but sent with values up to 60
FIELDS = {
    "ta": ("TEMP", "°C", "instant"),
    "tamin": ("TEMP_MIN_1H", "°C", "min-60min"),
    "tamax": ("TEMP_MAX_1H", "°C", "max-60min"),
    "hr": ("HUM", "%", "instant"),
    "prec": ("RAIN_1H", "mm", "sum-60min"),
    "pacutp": ("RAIN_1H_DISDROMETER", "mm", "sum-60min"),
    "vv": ("WSP", "m/s", "mean-10min"),
    "dv": ("WDR", "°", "mean-10min"),
    "vmax": ("GUST_1H", "m/s", "max-60min"),
    "dmax": ("GUST_DIR_1H", "°", "max-60min"),
    "pres": ("PRES", "hPa", "instant"),
    "vis": ("VIS", "km", "mean-10min"),
    "ts": ("TEMP_SURFACE", "°C", "unknown"),
    "tss5cm": ("TEMP_SOIL_5CM", "°C", "unknown"),
    "tss20cm": ("TEMP_SOIL_20CM", "°C", "unknown"),
}
_UTC = "+0000"


def url(station: str) -> str:
    return f"{BASE_URL}/{station}"


@dataclass(frozen=True, slots=True)
class AemetV1:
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
            time_rule="aemet-utc-v1",
        )

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        station = work["station"]
        try:
            records = loads_exact(body, "latin-1")
        except ValueError as error:
            raise ResponseError(f"unexpected response: {error!r}") from error
        if records == []:
            raise EmptyResponse("no record")
        if not isinstance(records, list):
            raise ResponseError("not a list of records")
        items = []
        for index, record in enumerate(records):
            if not isinstance(record, dict) or record.get("idema") != station:
                raise ResponseError(f"record {index} is not one of station {station}")
            at = record.get("fint")
            for field, (alias, unit, _) in FIELDS.items():
                if field in record:
                    items.append(
                        SourceItem(
                            f"[{index}].{field}",
                            _plain(at),
                            {"fint": at, field: record[field]},
                            {"station": station, "sensor": field, "alias": alias, "unit": unit},
                            record=record,
                        )
                    )
        return items

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        assert isinstance(content, dict)
        try:
            at = _plain(content["fint"])
            if at is None:
                raise InvalidTime("time_basis_unknown", repr(content["fint"])[:200])
            observed_at = parse_observed_at(at, UTC, received_at=received_at)
            reading = select_reading(content[work["sensor"]], None, work["unit"])
        except (InvalidReading, InvalidTime) as error:
            return QuarantinedRow(event_id, error.code, str(error))
        if reading is None:
            return MissingRow(event_id, observed_at)
        return SourceRow(event_id, Fact(observed_at, FactStatus.RAW, reading.value))


def _plain(text: object) -> str | None:
    """The time without its offset, only if that offset says UTC."""
    if isinstance(text, str) and text.endswith(_UTC):
        return text.removesuffix(_UTC)
    return None


V1 = AemetV1()
